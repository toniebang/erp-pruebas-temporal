"""Copias de seguridad cifradas de la base y los adjuntos, y su restauración comprobada.

Estructura de ``BACKUP_DIR``::

    database/<AAAAMMDDTHHMMSSZ>/database.enc   pg_dump (formato custom), cifrado
    database/<AAAAMMDDTHHMMSSZ>/manifest.enc   recuentos y estructura, cifrado
    attachments/<empresa>/<clave>.enc          cada adjunto, una sola vez

La base se copia con un rol propio (``BACKUP_DATABASE_URL``) de solo lectura y BYPASSRLS:
las tablas llevan FORCE ROW LEVEL SECURITY y pg_dump con el dueño falla. Los adjuntos son
inmutables y su borrado es lógico, así que basta copiar los que falten. pg_dump, los
recuentos y la lista de adjuntos usan la misma instantánea de la base.
"""

import base64
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.db import connections
from psycopg import sql

from .files import FILE_TABLES

STAMP_FORMAT = "%Y%m%dT%H%M%SZ"
STAMP = re.compile(r"^\d{8}T\d{6}Z$")
DATABASE_NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
PARTIAL_PREFIX = ".partial-"
# Que la tarea de Windows no abra una consola cada vez.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

KEEP_ALL = timedelta(days=7)
KEEP_DAILY = timedelta(days=30)
KEEP_MONTHS = 12
# Con el reloj del equipo mal puesto, las fechas engañan: las últimas (7 días de copias cada 6
# horas) se conservan siempre.
KEEP_LAST = 28
STALE_PARTIAL = timedelta(days=2)


class BackupError(Exception):
    """La copia o la restauración no se puede hacer o no es correcta."""


# ------------------------------------------------------------------------------- cifrado

# AES-256-GCM por trozos (construcción STREAM): el nonce lleva el número de trozo y si es el
# último, de modo que no se pueden reordenar, quitar ni recortar. ``context`` ata cada
# archivo a su sitio: uno no se puede hacer pasar por otro.
MAGIC = b"OHERPBK1"
CHUNK = 1024 * 1024
TAG = 16


def _keys() -> list[bytes]:
    keys = []
    for value in settings.BACKUP_ENCRYPTION_KEYS:
        try:
            key = base64.urlsafe_b64decode(value)
        except ValueError:
            key = b""
        if len(key) != 32:
            raise BackupError("BACKUP_ENCRYPTION_KEYS contiene una clave no válida.")
        keys.append(key)
    if not keys:
        raise BackupError("Falta BACKUP_ENCRYPTION_KEYS: las copias siempre van cifradas.")
    return keys


def _key_id(key: bytes) -> bytes:
    return hashlib.sha256(b"backup-key-id:" + key).digest()[:8]


def _nonce(prefix: bytes, index: int, last: bool) -> bytes:
    return prefix + index.to_bytes(4, "big") + (b"\x01" if last else b"\x00")


def _read_exactly(source, size: int) -> bytes:
    """Una tubería puede devolver menos de lo pedido sin haber terminado."""
    parts = []
    while size and (data := source.read(size)):
        parts.append(data)
        size -= len(data)
    return b"".join(parts)


def encrypt(source, target, context: str) -> None:
    key = _keys()[0]
    prefix = os.urandom(7)
    header = MAGIC + _key_id(key) + prefix
    target.write(header)
    cipher, aad = AESGCM(key), header + context.encode()
    index, chunk = 0, _read_exactly(source, CHUNK)
    while True:
        following = _read_exactly(source, CHUNK)
        target.write(cipher.encrypt(_nonce(prefix, index, not following), chunk, aad))
        if not following:
            return
        index, chunk = index + 1, following


def decrypt(source, context: str):
    """Genera los trozos en claro. Falla si el archivo está alterado o cortado."""
    header = _read_exactly(source, len(MAGIC) + 15)
    if len(header) != len(MAGIC) + 15 or not header.startswith(MAGIC):
        raise BackupError(f"{context}: no es un archivo de copia válido.")
    key_id, prefix = header[len(MAGIC) : len(MAGIC) + 8], header[-7:]
    key = next((k for k in _keys() if _key_id(k) == key_id), None)
    if key is None:
        raise BackupError(f"{context}: se cifró con una clave que no está configurada.")
    cipher, aad = AESGCM(key), header + context.encode()
    index, chunk = 0, _read_exactly(source, CHUNK + TAG)
    while True:
        following = _read_exactly(source, CHUNK + TAG)
        try:
            yield cipher.decrypt(_nonce(prefix, index, not following), chunk, aad)
        except InvalidTag:
            raise BackupError(f"{context}: el archivo está dañado o alterado.") from None
        if not following:
            return
        index, chunk = index + 1, following


def _write_encrypted(source, path: Path, context: str) -> None:
    """Escribe y mueve al final: nunca queda un archivo a medias con el nombre bueno."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Nombre único: dos copias a la vez no escriben en el mismo archivo.
    partial = path.with_name(f"{PARTIAL_PREFIX}{uuid.uuid4().hex}")
    try:
        with partial.open("wb") as target:
            encrypt(source, target, context)
            target.flush()
            os.fsync(target.fileno())
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)


# ------------------------------------------------------------------------------ conexiones


def _root() -> Path:
    if not settings.BACKUP_DIR:
        raise BackupError("Falta BACKUP_DIR: la carpeta donde se guardan las copias.")
    return Path(settings.BACKUP_DIR)


def _backup_db() -> dict:
    if not settings.BACKUP_DATABASE:
        raise BackupError("Falta BACKUP_DATABASE_URL: el rol de solo lectura para las copias.")
    return settings.BACKUP_DATABASE


def _owner_db() -> dict:
    if "owner" not in settings.DATABASES:
        raise BackupError("Falta DATABASE_OWNER_URL: el rol dueño crea la base restaurada.")
    return settings.DATABASES["owner"]


def _app_db() -> dict:
    return connections["default"].settings_dict


def _connect(db: dict, name: str | None = None, **kwargs):
    options = {k: v for k, v in db.get("OPTIONS", {}).items() if k.startswith("ssl")}
    return psycopg.connect(
        host=db["HOST"] or None,
        port=db["PORT"] or None,
        user=db["USER"],
        password=db["PASSWORD"],
        dbname=name or db["NAME"],
        **options,
        **kwargs,
    )


def _pg_command(program: str, db: dict, name: str, *args: str) -> tuple[list[str], dict]:
    """La contraseña va en el entorno: en los argumentos la vería cualquier proceso."""
    folder = settings.BACKUP_PG_BIN
    executable = shutil.which(program, path=folder or None)
    if executable is None:
        raise BackupError(f"No se encuentra {program}. Indica su carpeta en BACKUP_PG_BIN.")
    env = {**os.environ, "PGPASSWORD": db["PASSWORD"]}
    env |= {f"PG{k.upper()}": str(v) for k, v in db.get("OPTIONS", {}).items() if k[:3] == "ssl"}
    command = [executable, "--no-password", "--username", db["USER"], "--dbname", name]
    if db["HOST"]:
        command += ["--host", db["HOST"]]
    if db["PORT"]:
        command += ["--port", str(db["PORT"])]
    return [*command, *args], env


# ----------------------------------------------------------------------------------- copia

TABLES_SQL = """
    SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
           EXISTS (SELECT 1 FROM pg_attribute a
                   WHERE a.attrelid = c.oid AND a.attname = 'company_id' AND NOT a.attisdropped)
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind = 'r' ORDER BY c.relname
"""
# Lo que protege los datos y no se ve en los recuentos: si algo se pierde al restaurar, la
# base funcionaría igual, pero sin aislamiento o con asientos modificables.
# Al restaurar, Postgres reescribe las conversiones de tipo y los paréntesis de los CHECK
# (``IN`` pasa a ``= ANY``): se comparan sin ellos.
CASTS = r"::(character varying|[a-z_]+)(\(\d+\))?(\[\])?|[()\s]"
SCHEMA_SQL = """
    SELECT
      (SELECT jsonb_object_agg(tgrelid::regclass::text || '.' || tgname, tgenabled)
       FROM pg_trigger WHERE NOT tgisinternal),
      (SELECT jsonb_object_agg(tablename || '.' || policyname,
                               concat_ws(' | ', cmd, roles::text, qual, with_check))
       FROM pg_policies WHERE schemaname = 'public'),
      (SELECT jsonb_object_agg(conrelid::regclass::text || '.' || conname,
                               regexp_replace(pg_get_constraintdef(oid), {casts}, '', 'g'))
       FROM pg_constraint WHERE connamespace = 'public'::regnamespace AND conrelid <> 0),
      (SELECT jsonb_object_agg(indexname, md5(indexdef)) FROM pg_indexes
       WHERE schemaname = 'public'),
      (SELECT jsonb_object_agg(p.oid::regprocedure::text, md5(pg_get_functiondef(p.oid)))
       FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.prokind = 'f'),
      (SELECT jsonb_object_agg(x.name || '.' || x.role, x.privileges) FROM (
         SELECT o.name, coalesce(r.rolname, 'PUBLIC') AS role,
                string_agg(a.privilege_type, ',' ORDER BY a.privilege_type) AS privileges
         FROM (
           SELECT relname::text AS name, relacl AS acl FROM pg_class
           WHERE relnamespace = 'public'::regnamespace
           UNION ALL
           SELECT c.relname || '.' || t.attname, t.attacl
           FROM pg_attribute t JOIN pg_class c ON c.oid = t.attrelid
           WHERE c.relnamespace = 'public'::regnamespace AND NOT t.attisdropped
         ) o CROSS JOIN LATERAL aclexplode(o.acl) a
         LEFT JOIN pg_roles r ON r.oid = a.grantee
         GROUP BY 1, 2) x)
"""
SCHEMA_PARTS = ("triggers", "políticas", "restricciones", "índices", "funciones", "permisos")


def _attachment_rows(cursor) -> list[tuple]:
    """Archivos guardados fuera de la base. Una copia antigua puede no tener alguna tabla."""
    rows = []
    for table in FILE_TABLES:
        if cursor.execute("SELECT to_regclass(%s)", [f"public.{table}"]).fetchone()[0] is None:
            continue
        query = sql.SQL("SELECT company_id, storage_key, sha256 FROM {} ORDER BY id")
        rows += cursor.execute(query.format(sql.Identifier(table))).fetchall()
    return rows


def _describe(cursor) -> dict:
    """Recuento de cada tabla, RLS y estructura de la base a la que apunta ``cursor``."""
    tables = {}
    for name, rls, forced, _ in cursor.execute(TABLES_SQL).fetchall():
        query = sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(name))
        tables[name] = {"rows": cursor.execute(query).fetchone()[0], "rls": [rls, forced]}
    schema = cursor.execute(sql.SQL(SCHEMA_SQL).format(casts=sql.Literal(CASTS))).fetchone()
    return {"tables": tables, "schema": dict(zip(SCHEMA_PARTS, schema, strict=True))}


def _attachment_context(name: str) -> str:
    return f"attachment:{name}"


def _header_key(path: Path) -> bytes | None:
    """Identificador de la clave con la que se cifró ``path``; None si no hay copia válida."""
    try:
        with path.open("rb") as source:
            header = source.read(len(MAGIC) + 8)
    except FileNotFoundError:
        return None
    return header[len(MAGIC) :] if header.startswith(MAGIC) else None


def _copy_attachments(rows) -> list[str]:
    """Copia los adjuntos que falten y vuelve a cifrar los que lleven otra clave, para que
    las claves antiguas se puedan retirar. Devuelve los que no se han podido copiar: nunca
    se detiene por uno, porque la base ya está copiada."""
    problems = []
    current, *previous = (_key_id(key) for key in _keys())
    source_root = Path(settings.PURCHASE_ATTACHMENT_ROOT)
    for company_id, storage_key, sha256 in rows:
        name = f"{company_id}/{storage_key.hex}"
        target = _root() / "attachments" / f"{name}.enc"
        copied_with = _header_key(target)
        if copied_with == current:
            continue
        try:
            with (source_root / name).open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() != sha256:
                    problems.append(f"El adjunto {name} no coincide con su huella.")
                    continue
                source.seek(0)
                _write_encrypted(source, target, _attachment_context(name))
        except FileNotFoundError:
            if copied_with not in previous:
                problems.append(f"Falta el adjunto {name}.")
        except OSError as exc:
            problems.append(f"No se puede copiar el adjunto {name}: {exc.strerror}.")
    return problems


def _dump(snapshot: str, target: Path, context: str) -> None:
    db = _backup_db()
    command, env = _pg_command(
        "pg_dump", db, db["NAME"], "--format=custom", f"--snapshot={snapshot}"
    )
    with tempfile.TemporaryFile() as errors:
        with subprocess.Popen(  # noqa: S603 (programa y argumentos propios)
            command, env=env, stdout=subprocess.PIPE, stderr=errors, creationflags=NO_WINDOW
        ) as process:
            try:
                _write_encrypted(process.stdout, target, context)
            except BaseException:
                process.kill()
                raise
        if process.returncode:
            errors.seek(0)
            detail = errors.read().decode(errors="replace").strip()
            raise BackupError(f"pg_dump ha fallado: {detail}")


def create(now: datetime | None = None) -> tuple[str, list[str]]:
    """Hace una copia. Devuelve su nombre y los problemas de adjuntos (la base ya está a
    salvo aunque los haya)."""
    _keys()  # antes de tocar nada
    source, app = _backup_db(), _app_db()
    if (source["NAME"], str(source["PORT"])) != (app["NAME"], str(app["PORT"])):
        # Tras una recuperación es fácil cambiar una URL y olvidar la otra: se copiaría la vieja.
        raise BackupError("BACKUP_DATABASE_URL y DATABASE_URL no apuntan a la misma base.")
    _root().mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = (now or datetime.now(UTC)).astimezone(UTC).strftime(STAMP_FORMAT)
    folder = _root() / "database"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    final, partial = folder / stamp, folder / (PARTIAL_PREFIX + stamp)
    if final.exists():
        raise BackupError(f"Ya existe la copia {stamp}.")
    partial.mkdir(mode=0o700)
    try:
        with _connect(_backup_db()) as connection, connection.cursor() as cursor:
            connection.read_only = True
            connection.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
            snapshot = cursor.execute("SELECT pg_export_snapshot()").fetchone()[0]
            # Sin BYPASSRLS los recuentos saldrían a cero: mejor pararse aquí con un motivo.
            bypass = "SELECT rolbypassrls OR rolsuper FROM pg_roles WHERE rolname = current_user"
            if not cursor.execute(bypass).fetchone()[0]:
                raise BackupError("El rol de BACKUP_DATABASE_URL no tiene BYPASSRLS.")
            _dump(snapshot, partial / "database.enc", f"database:{stamp}")
            manifest = {"stamp": stamp, **_describe(cursor)}
            attachments = _attachment_rows(cursor)
        problems = _copy_attachments(attachments)
        data = json.dumps(manifest, ensure_ascii=False).encode()
        _write_encrypted(io.BytesIO(data), partial / "manifest.enc", f"manifest:{stamp}")
        partial.rename(final)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    return stamp, problems


# ---------------------------------------------------------------------------- conservación


def stamps() -> list[str]:
    folder = _root() / "database"
    return (
        sorted(p.name for p in folder.iterdir() if STAMP.match(p.name)) if folder.exists() else []
    )


def to_delete(names: list[str], now: datetime) -> list[str]:
    """D-264: todas durante 7 días, una por día durante 30 y una por mes durante 12 meses
    (la última de cada día o mes, en hora local). Las ``KEEP_LAST`` últimas, siempre."""
    zone = ZoneInfo(settings.TIME_ZONE)
    ordered = sorted(names, reverse=True)
    keep, days, months = set(ordered[:KEEP_LAST]), set(), set()
    today = now.astimezone(zone)
    for name in ordered:
        moment = datetime.strptime(name, STAMP_FORMAT).replace(tzinfo=UTC)
        local, age = moment.astimezone(zone), now - moment
        months_old = (today.year - local.year) * 12 + today.month - local.month
        if age <= KEEP_ALL:
            keep.add(name)
        if age <= KEEP_DAILY and local.date() not in days:
            days.add(local.date())
            keep.add(name)
        if months_old <= KEEP_MONTHS and (local.year, local.month) not in months:
            months.add((local.year, local.month))
            keep.add(name)
    return sorted(set(names) - keep)


def prune(now: datetime | None = None) -> list[str]:
    now = now or datetime.now(UTC)
    removed = to_delete(stamps(), now)
    for name in removed:
        shutil.rmtree(_root() / "database" / name)
    # Restos de una copia cortada (apagón o tiempo agotado); las recientes pueden estar en curso.
    for path in _root().rglob(f"{PARTIAL_PREFIX}*"):
        if now.timestamp() - path.stat().st_mtime > STALE_PARTIAL.total_seconds():
            shutil.rmtree(path) if path.is_dir() else path.unlink()
    return removed


# --------------------------------------------------------------------------- restauración


def _load_manifest(stamp: str) -> dict:
    with (_root() / "database" / stamp / "manifest.enc").open("rb") as source:
        return json.loads(b"".join(decrypt(source, f"manifest:{stamp}")))


def _pg_restore(stamp: str, database: str) -> None:
    owner = _owner_db()
    command, env = _pg_command(
        "pg_restore", owner, database, "--exit-on-error", "--single-transaction"
    )
    with tempfile.TemporaryFile() as errors:
        with subprocess.Popen(  # noqa: S603 (programa y argumentos propios)
            command, env=env, stdin=subprocess.PIPE, stderr=errors, creationflags=NO_WINDOW
        ) as process:
            try:
                with (_root() / "database" / stamp / "database.enc").open("rb") as source:
                    for chunk in decrypt(source, f"database:{stamp}"):
                        process.stdin.write(chunk)
            except OSError:
                pass  # pg_restore terminó antes: su mensaje explica el motivo
            except BaseException:
                process.kill()
                raise
            finally:
                # Cerrar puede volver a vaciar el búfer hacia un proceso ya terminado.
                with contextlib.suppress(OSError):
                    process.stdin.close()
        if process.returncode:
            errors.seek(0)
            detail = errors.read().decode(errors="replace").strip()
            raise BackupError(f"pg_restore ha fallado: {detail}")


def _restore_attachments(rows, target_root: Path) -> list[str]:
    problems = []
    for company_id, storage_key, sha256 in rows:
        name = f"{company_id}/{storage_key.hex}"
        target = target_root / name
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        digest = hashlib.sha256()
        try:
            with (
                (_root() / "attachments" / f"{name}.enc").open("rb") as source,
                target.open("xb") as output,
            ):
                for chunk in decrypt(source, _attachment_context(name)):
                    digest.update(chunk)
                    output.write(chunk)
        except FileNotFoundError:
            problems.append(f"El adjunto {name} no está en la copia.")
            continue
        except BackupError as exc:
            target.unlink(missing_ok=True)
            problems.append(str(exc))
            continue
        if digest.hexdigest() != sha256:
            problems.append(f"El adjunto {name} no coincide con su huella.")
    return problems


def drop_database(name: str) -> None:
    """Solo para bases creadas por ``restore``. DROP espera 5 s a que se cierren las sesiones;
    FORCE, si aún queda la de pg_restore (con las de otros roles daría error de permisos)."""
    drop = sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name))
    with _connect(_owner_db(), "postgres", autocommit=True) as connection:
        try:
            connection.execute(drop)
        except psycopg.errors.ObjectInUse:
            connection.execute(drop + sql.SQL(" WITH (FORCE)"))


def restore(stamp: str, database: str, attachments: Path, *, drop: bool = False) -> list[str]:
    """Restaura en una base NUEVA y una carpeta vacía, y las comprueba. Devuelve los
    problemas. Nunca escribe sobre una base ni unos adjuntos que ya existan. Con ``drop``
    (simulacro) borra la base al terminar, también si algo falla."""
    if stamp not in stamps():
        raise BackupError(f"No existe la copia {stamp!r}.")
    if not DATABASE_NAME.match(database):
        raise BackupError("Nombre de base no válido: minúsculas, números y guion bajo.")
    if attachments.exists() and any(attachments.iterdir()):
        raise BackupError(f"La carpeta de adjuntos {attachments} no está vacía.")
    manifest = _load_manifest(stamp)
    with _connect(_owner_db(), "postgres", autocommit=True) as connection:
        name = sql.Identifier(database)
        exists = "SELECT 1 FROM pg_database WHERE datname = %s"
        if connection.execute(exists, [database]).fetchone():
            raise BackupError(f"La base {database} ya existe. Elige un nombre nuevo.")
        create_sql = "CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8'"
        connection.execute(sql.SQL(create_sql).format(name))
    try:
        with _connect(_owner_db(), "postgres", autocommit=True) as connection:
            # Permiso de la base, no de sus tablas: pg_dump no lo incluye (core 0004).
            connection.execute(sql.SQL("REVOKE TEMPORARY ON DATABASE {} FROM PUBLIC").format(name))
        _pg_restore(stamp, database)
        with _connect(_owner_db(), database, autocommit=True) as connection:
            connection.execute("ANALYZE")
    except BaseException:
        drop_database(database)  # la acabamos de crear nosotros y está a medias
        raise
    try:
        with _connect(_backup_db(), database) as connection, connection.cursor() as cursor:
            rows = _attachment_rows(cursor)
            problems = _restore_attachments(rows, attachments)
            return [*verify(cursor, manifest), *_verify_isolation(cursor, database), *problems]
    except (OSError, psycopg.Error) as exc:
        state = "" if drop else f" La base {database} existe, pero está SIN COMPROBAR."
        raise BackupError(f"No se ha podido comprobar la copia: {exc}.{state}") from exc
    finally:
        if drop:
            drop_database(database)


# --------------------------------------------------------------------------- comprobación

UNBALANCED_SQL = """
    SELECT e.id FROM accounting_journalentry e
    LEFT JOIN accounting_journalentryline l ON l.entry_id = e.id
    GROUP BY e.id, e.line_count
    HAVING coalesce(sum(l.debit), 0) <> coalesce(sum(l.credit), 0) OR count(l.id) <> e.line_count
    ORDER BY e.id LIMIT 5
"""
# (nombre, tabla, columna del número, columnas que definen la serie)
SERIES = (
    ("asientos (número general)", "accounting_journalentry", "posting_number", ("company_id",)),
    (
        "asientos (número de registro)",
        "accounting_journalentry",
        "registration_number",
        ("company_id", "fiscal_year_id"),
    ),
    (
        "asientos (número por diario)",
        "accounting_journalentry",
        "sequence_number",
        ("company_id", "journal_id", "year"),
    ),
    ("facturas de venta", "invoicing_invoice", "sequence_number", ("company_id", "fiscal_year_id")),
    (
        "facturas de compra",
        "invoicing_purchaseinvoice",
        "sequence_number",
        ("company_id", "fiscal_year_id"),
    ),
)


def _gaps(cursor, table: str, column: str, group: tuple[str, ...]) -> int:
    query = sql.SQL(
        "SELECT count(*) FROM (SELECT 1 FROM {table} WHERE {column} IS NOT NULL GROUP BY {group} "
        "HAVING min({column}) <> 1 OR max({column}) <> count(DISTINCT {column}) "
        "OR count(*) <> count(DISTINCT {column})) s"
    ).format(
        table=sql.Identifier(table),
        column=sql.Identifier(column),
        group=sql.SQL(", ").join(map(sql.Identifier, group)),
    )
    return cursor.execute(query).fetchone()[0]


def verify(cursor, manifest: dict) -> list[str]:
    """Compara la base restaurada con lo que había al copiar y revisa la contabilidad."""
    problems = []
    current = _describe(cursor)
    expected_tables, tables = manifest["tables"], current["tables"]
    for name in sorted(expected_tables.keys() | tables.keys()):
        expected, found = expected_tables.get(name), tables.get(name)
        if expected != found:
            problems.append(f"Tabla {name}: se esperaba {expected} y hay {found}.")
    for part in SCHEMA_PARTS:
        expected, found = manifest["schema"][part] or {}, current["schema"][part] or {}
        changed = sorted(
            k for k in expected.keys() | found.keys() if expected.get(k) != found.get(k)
        )
        if changed:
            problems.append(f"Diferencias en {part}: {', '.join(changed[:5])} ({len(changed)}).")
    if unbalanced := cursor.execute(UNBALANCED_SQL).fetchall():
        ids = ", ".join(str(r[0]) for r in unbalanced)
        problems.append(f"Asientos descuadrados o incompletos: {ids}.")
    for label, table, column, group in SERIES:
        if count := _gaps(cursor, table, column, group):
            problems.append(f"Numeración de {label}: {count} series con huecos o repetidos.")
    return problems


def _verify_isolation(cursor, database: str) -> list[str]:
    """Con el rol de la aplicación, cada empresa ve sus filas y solo las suyas."""
    problems = []
    found = cursor.execute(TABLES_SQL).fetchall()
    tables = [name for name, rls, _, scoped in found if rls and scoped]
    companies = [r[0] for r in cursor.execute("SELECT id FROM core_company ORDER BY id").fetchall()]
    with _connect(_app_db(), database) as connection:
        for table in tables:
            query = sql.SQL("SELECT company_id, count(*) FROM {} GROUP BY 1").format(
                sql.Identifier(table)
            )
            expected = dict(cursor.execute(query).fetchall())
            for company in (None, *companies):
                context = "" if company is None else str(company)
                connection.execute("SELECT set_config('app.company_id', %s, false)", [context])
                visible = dict(connection.execute(query).fetchall())
                own = {company: expected[company]} if company in expected else {}
                if visible != own:
                    problems.append(
                        f"Aislamiento: la empresa {company} ve filas de más o de menos en {table}."
                    )
    return problems
