"""Copias de seguridad (apps.core.backups, D-264): copia real con pg_dump, restauración en una
base nueva y detección de daños. Necesita el rol erp_backup (BACKUP_DATABASE_URL)."""

import copy
import hashlib
import io
import os
import shutil
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from cryptography.fernet import Fernet
from django.apps import apps
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections, transaction
from django.db.backends.postgresql.base import DatabaseWrapper
from django.db.migrations.executor import MigrationExecutor
from psycopg import sql

from apps.core import backups
from apps.core.files import FILE_TABLES, path_for
from apps.core.models import Company, Role, User
from apps.core.tenancy import company_context
from apps.invoicing.models import PurchaseInvoiceAttachment

ALIAS = "backup_source"
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


# ------------------------------------------------------------------------ cifrado


@pytest.fixture
def key(settings):
    settings.BACKUP_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]


def encrypted(data: bytes, context="x") -> bytes:
    target = io.BytesIO()
    backups.encrypt(io.BytesIO(data), target, context)
    return target.getvalue()


def decrypted(data: bytes, context="x") -> bytes:
    return b"".join(backups.decrypt(io.BytesIO(data), context))


@pytest.mark.parametrize("size", [0, 1, backups.CHUNK - 1, backups.CHUNK, 2 * backups.CHUNK + 5])
def test_encryption_round_trip(key, size):
    data = os.urandom(size)
    assert decrypted(encrypted(data)) == data


def test_damaged_file_is_rejected(key):
    data = encrypted(b"a" * (2 * backups.CHUNK + 5))
    header, frame = 23, backups.CHUNK + backups.TAG
    flipped = bytearray(data)
    flipped[header + 10] ^= 1
    first, second, last = (
        data[header : header + frame],
        data[header + frame : header + 2 * frame],
        data[header + 2 * frame :],
    )
    for bad in (
        bytes(flipped),
        data[:-1],  # recortado
        data[: header + 2 * frame],  # sin el último trozo
        data[:header] + second + first + last,  # trozos cambiados de orden
        data + b"x",
        b"",
        b"otra cosa" * 10,
    ):
        with pytest.raises(backups.BackupError):
            decrypted(bad)
    with pytest.raises(backups.BackupError):
        decrypted(data, "otro archivo")


def test_key_rotation(settings):
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    settings.BACKUP_ENCRYPTION_KEYS = [old]
    data = encrypted(b"hola")
    settings.BACKUP_ENCRYPTION_KEYS = [new, old]
    assert decrypted(data) == b"hola"
    settings.BACKUP_ENCRYPTION_KEYS = [new]
    with pytest.raises(backups.BackupError, match="no está configurada"):
        decrypted(data)


# django_db: el conftest exige alguna prueba con la marca para crear la base de pruebas.
@pytest.mark.django_db
@pytest.mark.parametrize("keys", [[], ["corta"], ["ñ"]])
def test_no_backup_without_a_valid_key(settings, tmp_path, keys):
    settings.BACKUP_ENCRYPTION_KEYS = keys
    settings.BACKUP_DIR = str(tmp_path / "copias")
    with pytest.raises(CommandError, match="BACKUP_ENCRYPTION_KEYS"):
        call_command("backup_erp")
    assert not (tmp_path / "copias").exists()


# ------------------------------------------------------------------- conservación


def every_six_hours(days: int) -> list[str]:
    start = NOW - timedelta(days=days)
    return [
        (start + timedelta(hours=6 * i)).strftime(backups.STAMP_FORMAT) for i in range(days * 4 + 1)
    ]


def test_retention():
    names = every_six_hours(800)
    kept = sorted(set(names) - set(backups.to_delete(names, NOW)))
    moments = [datetime.strptime(n, backups.STAMP_FORMAT).replace(tzinfo=UTC) for n in kept]
    week = [m for m in moments if NOW - m <= timedelta(days=7)]
    month = [m for m in moments if timedelta(days=7) < NOW - m <= timedelta(days=30)]
    older = [m for m in moments if NOW - m > timedelta(days=30)]
    assert len(week) == 29  # 7 días x 4, más la de ahora
    assert len({m.date() for m in month}) == len(month) and len(month) in (23, 24)
    assert [(m.year, m.month) for m in older] == [(2025, 12)] + [(2026, m) for m in range(1, 11)]


def test_retention_is_stable_when_run_every_time():
    """Podar tras cada copia conserva lo mismo que podar una sola vez al final."""
    names = every_six_hours(500)
    alive: list[str] = []
    for name in names:
        alive.append(name)
        now = datetime.strptime(name, backups.STAMP_FORMAT).replace(tzinfo=UTC)
        alive = sorted(set(alive) - set(backups.to_delete(alive, now)))
    assert set(alive) == set(names) - set(backups.to_delete(names, NOW))


def test_latest_backup_is_never_deleted():
    """Ni con el reloj del equipo años por delante."""
    names = every_six_hours(20)
    late = NOW + timedelta(days=3000)
    assert backups.to_delete(names, late) == names[: -backups.KEEP_LAST]
    assert backups.to_delete([], NOW) == []


def test_prune_ignores_anything_that_is_not_a_backup(settings, tmp_path, monkeypatch):
    settings.BACKUP_DIR = str(tmp_path)
    monkeypatch.setattr(backups, "KEEP_LAST", 1)
    old, recent = ".partial-20200101T000000Z", ".partial-20200103T000000Z"
    for name in ("20200101T000000Z", "20200102T000000Z", "notas", old, recent):
        (tmp_path / "database" / name).mkdir(parents=True)
    now = datetime.now(UTC)
    os.utime(tmp_path / "database" / old, (now.timestamp() - 3 * 86400,) * 2)
    assert backups.prune(now) == ["20200101T000000Z"]
    assert {p.name for p in (tmp_path / "database").iterdir()} == {
        "20200102T000000Z",
        "notas",
        recent,
    }


# ----------------------------------------------------------- copia y restauración reales


def owner_sql(owner, name, *statements):
    with psycopg.connect(
        host=owner["HOST"],
        port=owner["PORT"] or None,
        user=owner["USER"],
        password=owner["PASSWORD"],
        dbname=name,
        autocommit=True,
    ) as conn:
        for statement in statements:
            conn.execute(statement)


@pytest.fixture(scope="module")
def world(django_db_setup, django_db_blocker, tmp_path_factory):
    """Base propia recién migrada, con datos confirmados de dos empresas y una copia hecha:
    pg_dump no ve lo que una prueba normal deja sin confirmar. No es un clon de la de pruebas,
    donde las de concurrencia dejan datos."""
    from django.conf import settings

    from tests.accounting.helpers import simple_entry
    from tests.invoicing.purchase_helpers import build_purchase_scene, pdraft, register

    if not settings.BACKUP_DATABASE:
        if os.environ.get("CI"):
            pytest.fail("El CI debe definir BACKUP_DATABASE_URL.")
        pytest.skip("Falta BACKUP_DATABASE_URL (rol erp_backup).")

    conn = connections["default"]
    test_name = conn.settings_dict["NAME"]
    assert test_name.startswith("test_")
    source = f"{test_name}_bak"
    owner = {
        **copy.deepcopy(conn.settings_dict),
        **settings.TEST_OWNER_DB_CREDENTIALS,
        "NAME": source,
    }
    root = tmp_path_factory.mktemp("copias")
    patch = pytest.MonkeyPatch()
    patch.setattr(settings, "BACKUP_DIR", str(root / "copias"))
    patch.setattr(settings, "BACKUP_ENCRYPTION_KEYS", [Fernet.generate_key().decode()])
    patch.setattr(settings, "BACKUP_DATABASE", {**settings.BACKUP_DATABASE, "NAME": source})
    patch.setattr(settings, "PURCHASE_ATTACHMENT_ROOT", root / "adjuntos")
    patch.setattr(backups, "_owner_db", lambda: owner)
    drop = sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(source))
    with django_db_blocker.unblock():
        conn.close()
        create = sql.SQL("CREATE DATABASE {}").format(sql.Identifier(source))
        owner_sql(owner, "postgres", drop, create)
        migrator = DatabaseWrapper(copy.deepcopy(owner), alias=ALIAS)
        connections[ALIAS] = migrator
        try:
            executor = MigrationExecutor(migrator)
            executor.migrate(executor.loader.graph.leaf_nodes())
            call_command("createcachetable", database=ALIAS, verbosity=0)
        finally:
            migrator.close()
            del connections[ALIAS]
        conn.settings_dict["NAME"] = source
        try:
            for n in (1, 2):
                user = User.objects.create_user(f"copia{n}@example.com", "x")
                company = Company.all_objects.create(name=f"Empresa {n}", subdomain=f"copia-{n}")
                company.memberships.create(user=user, role=Role.ADMIN)
                with transaction.atomic(), company_context(company):
                    scene = build_purchase_scene(company, user)
                    for amount in ("1000", "2500"):
                        simple_entry(user, scene.accounts["601"], scene.accounts["571"], amount)
                    invoice = pdraft(scene)
                    register(scene, invoice)
                    data = f"justificante {n}".encode()
                    item = PurchaseInvoiceAttachment.objects.create(
                        invoice=invoice,
                        original_invoice_id=invoice.pk,
                        slot=1,
                        created_by=user,
                        filename="a.pdf",
                        content_type="application/pdf",
                        size=len(data),
                        sha256=hashlib.sha256(data).hexdigest(),
                    )
                    path_for(item).parent.mkdir(parents=True)
                    path_for(item).write_bytes(data)
            conn.close()
            stamp, problems = backups.create(NOW)
            assert problems == []
            yield {"stamp": stamp, "root": root, "owner": owner, "source": source}
        finally:
            conn.close()
            conn.settings_dict["NAME"] = test_name
            patch.undo()
            owner_sql(owner, "postgres", drop)


@pytest.fixture
def target(world):
    """Nombre de una base restaurada, que se borra al terminar."""
    name = f"{world['source']}_{uuid.uuid4().hex[:8]}"
    yield name
    backups.drop_database(name)


@pytest.fixture
def own_backup(world, settings, tmp_path):
    """Carpeta de copias propia, para poder dañarla sin afectar a las demás pruebas."""
    folder = tmp_path / "copias"
    shutil.copytree(world["root"] / "copias", folder)
    settings.BACKUP_DIR = str(folder)
    return folder


def exists(world, name) -> bool:
    with backups._connect(world["owner"], "postgres") as conn:
        found = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", [name]).fetchone()
    return found is not None


def test_restored_copy_is_complete(world, target, tmp_path):
    folder = tmp_path / "adjuntos"
    assert backups.restore(world["stamp"], target, folder) == []
    files = {
        p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()
    }
    assert sorted(files.values()) == [b"justificante 1", b"justificante 2"]
    manifest = backups._load_manifest(world["stamp"])
    # Los recuentos no son ceros por la RLS: el rol de copias ve las dos empresas.
    assert manifest["tables"]["accounting_journalentry"]["rows"] == 6
    assert manifest["tables"]["accounting_journalentry"]["rls"] == [True, True]
    assert len(manifest["schema"]["triggers"]) > 50


def test_restored_entries_stay_immutable(world, target, tmp_path):
    backups.restore(world["stamp"], target, tmp_path / "adjuntos")
    with (
        backups._connect(backups._app_db(), target) as conn,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        conn.execute("DELETE FROM accounting_journalentry")


def test_nothing_readable_on_disk(world):
    files = [p for p in (world["root"] / "copias").rglob("*") if p.is_file()]
    assert len(files) == 4  # base, manifiesto y dos adjuntos
    for path in files:
        data = path.read_bytes()
        assert data.startswith(backups.MAGIC)
        assert b"justificante" not in data and b"Empresa" not in data and b"PGDMP" not in data


def test_check_command_leaves_nothing_behind(world, capsys):
    call_command("restore_backup", check=True)
    assert "restaurada y comprobada" in capsys.readouterr().out
    assert not exists(world, f"erp_check_{world['stamp'].lower()}")


def test_restore_never_touches_an_existing_database(world, tmp_path):
    with pytest.raises(backups.BackupError, match="ya existe"):
        backups.restore(world["stamp"], world["source"], tmp_path / "adjuntos")
    assert exists(world, world["source"])


def test_restore_refuses_a_folder_with_files(world, target, tmp_path):
    (tmp_path / "algo").write_text("x")
    with pytest.raises(backups.BackupError, match="no está vacía"):
        backups.restore(world["stamp"], target, tmp_path)
    assert not exists(world, target)


@pytest.mark.parametrize("name", ['x"; DROP DATABASE erp; --', "Mayus", "", "a b"])
def test_restore_rejects_odd_names(world, tmp_path, name):
    with pytest.raises(backups.BackupError, match="no válido"):
        backups.restore(world["stamp"], name, tmp_path / "adjuntos")


def test_damaged_dump_is_detected_and_leaves_no_database(world, own_backup, target, tmp_path):
    path = own_backup / "database" / world["stamp"] / "database.enc"
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 1
    path.write_bytes(data)
    with pytest.raises(backups.BackupError, match="dañado"):
        backups.restore(world["stamp"], target, tmp_path / "adjuntos")
    assert not exists(world, target)


def test_every_table_with_files_is_copied():
    """Un modelo nuevo con archivos: añadirlo a FILE_TABLES o se quedaría sin copia."""
    with_files = {
        model._meta.db_table
        for model in apps.get_models()
        if any(field.name == "storage_key" for field in model._meta.get_fields())
    }
    assert with_files == set(FILE_TABLES)


def test_missing_and_damaged_attachments_are_reported(world, own_backup, target, tmp_path):
    first, second = sorted((own_backup / "attachments").rglob("*.enc"))
    first.unlink()
    second.write_bytes(second.read_bytes()[:-1])
    problems = backups.restore(world["stamp"], target, tmp_path / "adjuntos")
    assert len(problems) == 2
    assert "no está en la copia" in problems[0] and "dañado" in problems[1]


def test_verification_detects_what_is_wrong(world, target, tmp_path):
    """Cada daño hecho a propósito en la base restaurada produce su aviso."""
    backups.restore(world["stamp"], target, tmp_path / "adjuntos")
    entry = "accounting_journalentry"
    owner_sql(
        world["owner"],
        target,
        f"ALTER TABLE {entry} DISABLE TRIGGER USER",
        "ALTER TABLE accounting_journalentryline DISABLE TRIGGER USER",
        f"ALTER TABLE {entry} DISABLE ROW LEVEL SECURITY",
        "ALTER TABLE accounting_journalentryline DISABLE ROW LEVEL SECURITY",
        "UPDATE accounting_journalentryline SET debit = debit + 1 "
        "WHERE id = (SELECT min(id) FROM accounting_journalentryline WHERE debit > 0)",
        "UPDATE accounting_journalentry SET posting_number = 99 "
        "WHERE id = (SELECT max(id) FROM accounting_journalentry)",
        "ALTER TABLE core_auditlog DISABLE TRIGGER USER",
        "ALTER TABLE core_auditlog DISABLE ROW LEVEL SECURITY",
        "DELETE FROM core_auditlog WHERE id = (SELECT max(id) FROM core_auditlog)",
        "ALTER TABLE core_company DROP CONSTRAINT company_base_currency_valid",
        "ALTER POLICY parties_party_company_isolation ON parties_party USING (true)",
    )
    manifest = backups._load_manifest(world["stamp"])
    with backups._connect(backups._backup_db(), target) as conn, conn.cursor() as cursor:
        text = "\n".join(
            [*backups.verify(cursor, manifest), *backups._verify_isolation(cursor, target)]
        )
    for expected in (
        "Tabla core_auditlog",
        "Diferencias en triggers",
        "Diferencias en políticas: parties_party",
        "Diferencias en restricciones: core_company.company_base_currency_valid (1)",
        "Asientos descuadrados",
        "número general",
        "filas de más o de menos en parties_party",
    ):
        assert expected in text, text


def test_attachments_are_copied_once_and_missing_ones_do_not_stop_the_copy(
    world, own_backup, settings, tmp_path
):
    first, second = sorted((own_backup / "attachments").rglob("*.enc"))
    before = first.stat().st_mtime_ns
    second.unlink()
    settings.PURCHASE_ATTACHMENT_ROOT = tmp_path / "vacia"
    stamp, problems = backups.create(NOW + timedelta(hours=6))
    assert first.stat().st_mtime_ns == before
    assert len(problems) == 1 and "Falta el adjunto" in problems[0]
    assert stamp in backups.stamps()


def test_backup_role_must_see_every_company(world, own_backup, settings):
    """Con un rol sujeto a la RLS la copia saldría vacía: falla y no deja nada."""
    app = backups._app_db()
    settings.BACKUP_DATABASE = {
        **settings.BACKUP_DATABASE,
        **{k: app[k] for k in ("USER", "PASSWORD")},
    }
    with pytest.raises(backups.BackupError, match="BYPASSRLS"):
        backups.create(NOW + timedelta(hours=12))
    assert [p.name for p in (own_backup / "database").iterdir()] == [world["stamp"]]


def test_backup_role_cannot_write(world):
    with (
        backups._connect(backups._backup_db()) as conn,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        conn.execute("DELETE FROM core_auditlog")


def test_new_key_encrypts_the_attachments_again(world, own_backup, settings, target, tmp_path):
    """Al cambiar la clave, los adjuntos ya copiados también pasan a la nueva: si no, al
    retirar la antigua se perderían sin aviso."""
    new = Fernet.generate_key().decode()
    settings.BACKUP_ENCRYPTION_KEYS = [new, *settings.BACKUP_ENCRYPTION_KEYS]
    stamp, problems = backups.create(NOW + timedelta(hours=18))
    assert problems == []
    settings.BACKUP_ENCRYPTION_KEYS = [new]
    assert backups.restore(stamp, target, tmp_path / "adjuntos") == []


def test_lost_key_and_lost_original_are_reported(world, own_backup, settings, tmp_path):
    settings.BACKUP_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    settings.PURCHASE_ATTACHMENT_ROOT = tmp_path / "vacia"
    _, problems = backups.create(NOW + timedelta(hours=24))
    assert len(problems) == 2


def test_unreadable_attachment_does_not_stop_the_copy(world, own_backup, monkeypatch):
    shutil.rmtree(own_backup / "attachments")

    def denied(*args):
        raise PermissionError(13, "acceso denegado")

    monkeypatch.setattr(backups.hashlib, "file_digest", denied)
    stamp, problems = backups.create(NOW + timedelta(hours=30))
    assert stamp in backups.stamps()
    assert len(problems) == 2 and "acceso denegado" in problems[0]


def test_backup_and_application_must_use_the_same_database(world, own_backup, settings):
    settings.BACKUP_DATABASE = {**settings.BACKUP_DATABASE, "NAME": "erp_vieja"}
    with pytest.raises(backups.BackupError, match="misma base"):
        backups.create(NOW + timedelta(hours=36))


def test_check_drops_the_database_even_if_the_check_fails(world, monkeypatch):
    def broken(*args):
        raise psycopg.errors.UndefinedColumn("columna")

    monkeypatch.setattr(backups, "verify", broken)
    with pytest.raises(CommandError, match="No se ha podido comprobar"):
        call_command("restore_backup", check=True)
    assert not exists(world, f"erp_check_{world['stamp'].lower()}")


def test_failures_leave_a_note_until_a_copy_succeeds(world, own_backup, settings):
    note = own_backup / "ULTIMO-ERROR.txt"
    good = settings.BACKUP_DATABASE
    settings.BACKUP_DATABASE = {**good, "PASSWORD": "mala", "USER": "no_existe"}
    with pytest.raises(CommandError):
        call_command("backup_erp", verbosity=0)
    assert "no_existe" in note.read_text(encoding="utf-8")
    settings.BACKUP_DATABASE = good
    call_command("backup_erp", verbosity=0)
    assert not note.exists()
