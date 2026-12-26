# Backend

Django 5.2 LTS + Django REST Framework + PostgreSQL 17. Python 3.11.

## Puesta en marcha local

1. Crear los dos roles de Postgres (como superusuario `postgres`):
   ```sql
   CREATE ROLE erp_owner LOGIN PASSWORD '...' CREATEDB NOSUPERUSER NOBYPASSRLS;
   CREATE ROLE erp_app   LOGIN PASSWORD '...' NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
   CREATE DATABASE erp OWNER erp_owner;
   REVOKE TEMPORARY ON DATABASE erp FROM PUBLIC;
   \c erp
   REVOKE CREATE ON SCHEMA public FROM PUBLIC;   -- ya es así por defecto desde Postgres 15
   ```
   - `erp_owner` es dueño de las tablas y solo se usa para migrar. `CREATEDB` lo necesita pytest.
   - `erp_app` es el rol de la aplicación: no es dueño de nada, así que no puede desactivar la RLS ni los triggers.
   - Sin `TEMPORARY`: una tabla temporal con el nombre de una real podría engañar a las funciones de Postgres. La migración `core 0004` lo revoca también en cada base que migra (incluida la de pruebas).
   - Sin `CREATE` en el esquema `public` (migración `core 0005`): la aplicación no puede crear funciones ni tablas.
2. Entorno e instalación:
   ```bash
   python -m venv .venv
   .venv/Scripts/pip install -r requirements-dev.txt   # en Linux/macOS: .venv/bin/pip
   cp .env.example .env                                 # y rellenar las contraseñas
   ```
3. Migrar **con el rol dueño** y crear la tabla de caché:
   ```bash
   python manage.py migrate --database owner
   python manage.py createcachetable --database owner
   ```
   `python manage.py migrate` sin `--database owner` falla a propósito.
4. Crear un usuario y una empresa:
   ```bash
   python manage.py createsuperuser
   python manage.py create_company "Mi Empresa SA" --admin-email yo@example.com --subdomain mi-empresa
   ```
   Cada empresa tiene un **subdominio fijo** (D-111): se entra por `http://mi-empresa.localhost:8000` (en desarrollo `TENANT_BASE_DOMAIN=localhost`; los navegadores resuelven `*.localhost` sin tocar el archivo hosts). El subdominio tiene de 3 a 40 caracteres (minúsculas sin acentos, dígitos y guiones, sin guion al principio ni al final ni `--`) y no puede ser un nombre reservado (`apps/core/subdomains.py`). No se cambia por la API; solo con el comando interno (rol dueño, con auditoría):
   ```bash
   python manage.py change_company_subdomain --company <id> --subdomain nuevo-nombre --operator soporte@proveedor.example [--database owner]
   ```
   Al cambiarlo, la dirección antigua deja de funcionar al momento; los usuarios entran por la nueva e inician sesión de nuevo.
   - **Solo desde un equipo de administración**: el comando necesita la conexión del rol dueño (`DATABASE_OWNER_URL`), porque el rol de la aplicación no puede cambiar el subdominio. **`DATABASE_OWNER_URL` nunca va en el entorno de la aplicación en producción** (servidor de la app, gunicorn, tareas): solo en el equipo de administración, al migrar o al ejecutar este comando.
   - `--operator` es obligatorio: email del personal del proveedor que hace el cambio. La auditoría (visible para el administrador de la empresa) guarda el subdominio anterior y el nuevo, `"source": "command"`, el operador y el rol de Postgres; no guarda el usuario del sistema operativo.
   - La auditoría la escribe la base de datos (trigger `core_company_subdomain_audit`, core `0011`): un cambio hecho por otra vía con el rol dueño (p. ej. psql) también queda registrado, con `"source": "sql"` y sin operador.
   - Una función con `SECURITY DEFINER` y un rol de operaciones propio (sin la credencial del dueño) queda para P1.
   Opcional: cargar el plan de cuentas base SYSCOHADA (borrador POR VERIFICAR: clases 1 a 8 y sus cuentas de 2 dígitos, sin la clase 9 hasta cotejar el PDF oficial; nombres en español por defecto) en la empresa recién creada, sin cuentas, en nombre de un administrador. También desde la API: `POST /api/accounting/accounts/load-template/` (solo admin).
   ```bash
   python manage.py load_chart_template --company <id> --user yo@example.com [--language es|fr|en]
   ```
   El comando actúa en nombre del administrador indicado sin pedir su contraseña: **solo debe ejecutarlo personal autorizado con acceso al servidor**. La auditoría guarda `"source": "command"` y el usuario del sistema operativo que lo ejecutó (la carga por API guarda `"source": "api"`). Las cuentas de la plantilla con subcuentas solo agrupan; las demás admiten movimientos. Para añadir las oficiales que falten a una empresa que ya tiene cuentas: «Añadir cuentas oficiales» en Plan de cuentas (administrador).
5. Arrancar el servidor: `python manage.py runserver`

## Pruebas y calidad

```bash
pytest                       # crea la base de pruebas con erp_owner y ejecuta con erp_app
ruff check . && ruff format --check .
python manage.py makemigrations --check --dry-run
pip-audit -r requirements.txt
```

Las pruebas no pueden usar `transaction=True`: el vaciado entre pruebas usa `TRUNCATE`, que `erp_app` no tiene permitido.

### Pruebas en paralelo, lentas y reutilización de la base

`pytest` se ejecuta **en paralelo** con `pytest-xdist` (`-n auto --dist worksteal` en `pyproject.toml`): un proceso por núcleo, cada uno con su propia base de pruebas (`test_erp_gw0`, `test_erp_gw1`…), creada y migrada por `erp_owner` y borrada al terminar. Las bases desechables de las pruebas de migraciones llevan también el sufijo del proceso (`test_erp_gw0_migr`…), así que no chocan entre sí.

```bash
pytest                         # todo, en paralelo (lo que ejecuta la CI y lo que hay que pasar antes de cada commit)
pytest -n 4                    # número fijo de procesos (la CI, ubuntu-latest, tiene 4 núcleos)
pytest -n 0                    # en serie, en un solo proceso (más rápido para un solo archivo o una sola prueba)
pytest -n 0 tests/test_rls.py  # un archivo, en serie
pytest -m "not slow"           # sin las pruebas lentas: solo para iterar en local
pytest -m slow                 # solo las lentas
pytest --durations=40          # las 40 pruebas más lentas
```

- En serie hay que usar `-n 0`: `-p no:xdist` no sirve, porque `-n` va en `addopts`.
- **Marca `slow`**: pruebas de propiedades (hypothesis), de migraciones con base desechable, de rendimiento (informes con ~6.000 líneas) y las que pasan de unos 5 s. Las dos primeras se marcan solas (`tests/conftest.py`); las demás llevan `@pytest.mark.slow`. `pytest` sin `-m` las ejecuta **siempre**; saltarlas es solo para iterar en local, nunca para dar una función por terminada.
- **Marca `exclusive`**: en paralelo, la ejecución de esa prueba espera a que no haya ninguna otra en marcha (su preparación sí va en paralelo). En paralelo se ejecutan seguidas en un mismo proceso al empezar la sesión, para que los demás procesos solo tengan que pararse una vez. Es para las que dependen del tiempo y fallarían por la carga y no por el código: la de rendimiento de los informes y los módulos de concurrencia en los que varias transacciones esperan a la vez dentro de `DB_LOCK_TIMEOUT` (`test_fiscal_adversarial_concurrency`, `test_idempotency_concurrency_adversarial`, `test_parties_adversarial_concurrency`). Se coordina con un cerrojo consultivo de Postgres en la base de mantenimiento `postgres` (`tests/conftest.py`); en serie no se usa.
- **Reutilizar la base** entre ejecuciones (solo en local, no es el valor por defecto): `pytest --reuse-db -m "not slow"` no borra las bases al terminar y no las vuelve a crear ni migrar la vez siguiente. Ahorra poco (crear y migrar cada base tarda unos segundos y va en paralelo). Tras cambiar o añadir migraciones hay que recrearlas con `pytest --create-db`. Las pruebas de concurrencia confirman datos (con nombres únicos) que con `--reuse-db` se acumulan de una ejecución a otra; ante cualquier resultado raro, `--create-db`. La CI y la comprobación antes de cada commit van siempre sin `--reuse-db`. Si una ejecución se interrumpe, puede quedar alguna base `test_erp_*`: la siguiente ejecución sin `--reuse-db` la borra y la vuelve a crear (o se borra con `DROP DATABASE` como `erp_owner`).
- Si la conexión no apunta a la base de pruebas de su proceso, la sesión se detiene antes de tocar nada (`check_test_database` en `tests/conftest.py`). En paralelo el proceso afectado termina con un error interno de xdist y el motivo se imprime con el prefijo `[gwN]`.

## API (función 1)

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/api/health/` | Estado del servicio (público) |
| POST | `/api/auth/login/` | `{email, password}` → `{access}`; el refresh va solo en la cookie httpOnly `JWT_REFRESH_COOKIE_NAME` (`__Host-erp_refresh` en producción, `Path=/`, sin `Domain`, `SameSite=Strict`). La sesión es de la empresa del Host: sin empresa en el Host, empresa inactiva o sin membresía activa, la misma respuesta que una contraseña errónea (401), que cuenta para los límites. Si llega `Origin`, debe ser el origen propio (si no, 403) |
| POST | `/api/auth/refresh/` | Sin cuerpo; lee la cookie, la rota y devuelve `{access}`. Exige `Origin` permitido y `X-Requested-With: XMLHttpRequest`. Cookie repetida en la cabecera → 401 y la borra |
| POST | `/api/auth/logout/` | Sin cuerpo; revoca la sesión de la cookie (también un refresh recién rotado por otra pestaña) y la borra. Siempre 204 |
| POST | `/api/auth/logout-all/` | Revoca todas las sesiones del usuario, en todas sus empresas |
| POST | `/api/auth/login/verify/` | Segundo paso, si el login responde `{two_factor: {challenge}}`: `{challenge, code, remember}` → como el login. 401 con `code`: `invalid_code` o `challenge_expired`; 429 si los códigos están bloqueados |
| POST | `/api/auth/password/forgot/` | `{email, language?}` → 202 siempre, exista o no la cuenta. Envía el enlace (1 hora, un uso) si tiene acceso a la empresa del Host. 30/hora por IP y 5/hora por cuenta y empresa |
| POST | `/api/auth/password/reset/` | `{token, password, language?}` → 204; no inicia sesión. 400 `invalid_reset_link` o `{password: [...]}`. 10/min por IP |
| POST | `/api/auth/password/change/` | Con sesión: `{current_password, password, language?}` → `{access}` y cookie nuevos; cierra las demás sesiones. 400 `invalid_password` o `same_password`. `PASSWORD_CHANGE_THROTTLE_RATE` (10/hora) |
| GET, POST | `/api/auth/2fa/…` | Verificación en dos pasos propia: estado, `setup/`, `confirm/`, `recovery-codes/`, `disable/`, `forget-devices/` (ver «Verificación en dos pasos») |
| GET | `/api/me/` | `{id, email, full_name, company: {id, name, subdomain, base_currency}, role}`: la empresa del Host y el rol en ella (no lista otras empresas). Sin membresía activa → 403 |
| GET | `/api/audit-log/` | Auditoría de la empresa del Host (solo `admin`, D-269). Filtros: `area` (`users`, `company`, `accounting`, `parties`, `sales`, `purchases`, `payroll`), `user` (id) o `system=true`, `date_from`, `date_to` (días de Malabo) y `page`. Cada registro lleva `reference` y `names` (nombres de los ids de `changes`); el email, solo de miembros activos |
| GET | `/api/audit-log/people/` | Personas con algún registro, para el filtro (solo `admin`) |
| GET | `/api/memberships/?page=1` | Miembros activos de esta empresa, ordenados por correo. Cada fila incluye `id` de membresía, `email`, `full_name`, `role` y `last_login_at` |
| PATCH | `/api/memberships/{id}/` | Recibe solo `{"role":"accountant"}`. Admite `admin`, `accountant` y `viewer`. Devuelve la fila actualizada |
| POST | `/api/memberships/{id}/reset-two-factor/` | Reinicia la verificación en dos pasos de otro miembro y cierra sus sesiones en esta empresa. 204 |
| DELETE | `/api/memberships/{id}/` | Desactiva la membresía y responde 204. Conserva la cuenta, el historial y los accesos a otras empresas |

Las tres rutas de membresías requieren el rol `admin`. El identificador corresponde a la membresía.
Una membresía ajena, inactiva o inexistente devuelve 404. La API devuelve 400 con código
`last_admin` si el cambio dejaría a la empresa sin administrador activo. Las operaciones
PATCH y DELETE comparten un límite de 30 peticiones por minuto por usuario.

La migración `core.0013` agrega `last_login_at` por empresa. El valor permanece en
`null` hasta el siguiente inicio de sesión correcto en esa empresa. La renovación de
sesión no lo cambia. Las invitaciones por correo se describen a continuación.

### Verificación en dos pasos

Códigos de 6 cifras de una app (TOTP), **por empresa**: quien trabaja en dos tiene dos entradas. Obligatoria para administradores, contables, RR. HH. y delegados de nóminas, con 7 días desde su primer inicio de sesión sin tenerla; vencidos, toda la API de la empresa responde 403 `two_factor_setup_required` salvo `/api/me/` y `/api/auth/2fa/`. Diseño en `apps/core/two_factor.py`.

- **Aprobación de nóminas** (D-299): `POST /api/payroll/monthly/approve/` exige `code`. 400 con `invalid_code` o `two_factor_not_enabled`; 429 si los códigos están bloqueados. Los fallos cuentan junto con los del inicio de sesión. Pagar y revertir no piden código.
- **Pagar a todos**: `GET /api/payroll/monthly/pending/?month=AAAA-MM-01` devuelve `{count, total, fingerprint, results}` con los saldos pendientes de un mes aprobado, sin páginas. `POST /api/payroll/monthly/pay-all/` recibe `{month, date, references: {cash?, transfer?}, request_key, count, total, fingerprint}` y los paga en una sola transacción; 409 si ya no coincide lo revisado (personas, saldos o avisos de cuenta). Solo administradores.
- **Despliegue**: definir `TWO_FACTOR_ENCRYPTION_KEYS` (obligatoria en producción: sin ella la aplicación no arranca) y aplicar la migración core `0022`. Se genera con `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
- **Custodia**: guardar la clave en el gestor de secretos, con copia aparte de las copias de la base de datos. Si se pierde, nadie con 2FA puede entrar con la app: hay que reiniciársela a todos. Quien tenga la clave y la base puede generar los códigos.
- **Rotación**: poner la clave nueva la primera (`nueva,antigua`), desplegar, ejecutar `python manage.py rotate_two_factor_keys` y quitar la antigua.
- **Fallos**: 5 códigos de la app erróneos seguidos los bloquean 15 minutos; luego 1 hora y 24 horas si se repite sin ningún acierto. Queda en la auditoría (`locked`): alguien tiene la contraseña o una sesión de esa persona. Los códigos de recuperación siguen valiendo durante el bloqueo.
- **Soporte**: el administrador único que pierde el móvil y los códigos necesita `python manage.py reset_two_factor --company <subdominio> --email <email> --operator <email del proveedor>`, tras comprobar su identidad por otra vía. Para los demás lo hace otro administrador desde Usuarios.
- **Límites**: las sesiones abiertas antes de activarla siguen hasta caducar (24 horas como máximo) y el admin de Django, en su host aparte, no la pide.

### Invitaciones por correo (D-152)

El alta y el reenvío confirman la creación o renovación del enlace. El correo se procesa después de confirmar la transacción. En cada reenvío se limpia `last_sent_at`. Hay que volver a consultar la lista para conocer el estado del enlace vigente. Una fecha nula indica que el envío aún no está confirmado. Una fecha registrada acredita que el backend de correo aceptó el mensaje, sin garantizar la entrega en el buzón.

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/api/invitations/?page=1` | Invitaciones pendientes y vigentes de la empresa del Host: `id`, `email`, `role`, `language`, `created_at`, `expires_at`, `last_sent_at` (null si el correo aún no ha salido o falló), `invited_by` |
| POST | `/api/invitations/` | `{"email", "role": "accountant"\|"viewer", "language"?: "es"\|"fr"\|"en"}` → 201. Envía el correo después de confirmar |
| POST | `/api/invitations/{id}/resend/` | Cuerpo `{}`. Token y caducidad nuevos (el enlace anterior deja de valer) y nuevo correo |
| DELETE | `/api/invitations/{id}/` | Revoca (204). Una invitación aceptada, revocada, ajena o inexistente → 404 |
| POST | `/api/invitations/lookup/` | Público (sin sesión), en el subdominio de la empresa. `{"token"}` → `{company_name, email, role, expires_at, account_exists}` |
| POST | `/api/invitations/accept/` | Público. `{"token", "password", "full_name"?}` → `{company_name, email, role}`. No inicia sesión: el frontend lleva al login |

- Las cuatro primeras exigen el rol `admin`. Solo se invita como `accountant` o `viewer`; un administrador se nombra después con `PATCH /api/memberships/{id}/`.
- Códigos de error (400, campo `code`): `already_member` (ya tiene acceso activo), `invitation_pending` (ya hay una pendiente para ese email; reenviarla), `invitation_limit` (50 pendientes por empresa, `INVITATION_MAX_PENDING`), `role_not_invitable`, `invalid_invitation` (token desconocido, de otra empresa u otro Host, caducado, revocado o usado: siempre el mismo mensaje), `invalid_credentials` (la cuenta existe y la contraseña no es correcta o la cuenta está inactiva), `invitation_retry` (la cuenta se creó mientras se aceptaba; repetir), `invitation_resend_too_soon` (menos de un minuto desde el último intento), `invitation_send_limit` (5 intentos por invitación), `company_send_limit` (100 intentos por empresa en 24 horas).
- Aceptar: si el email ya tiene cuenta (identidad global), la contraseña de esa cuenta prueba la identidad y el acceso solo se activa en ese momento. Si no, se crea la cuenta con `full_name` y la contraseña (validadores de Django). Se crea la membresía o se reactiva una inactiva con el rol de la invitación; si ya estaba activa, conserva su rol. Un solo uso, caducidad de 72 horas (`INVITATION_TTL`).
- Enlace: `<INVITATION_LINK_SCHEME>://<subdominio>.<TENANT_BASE_DOMAIN>[:<INVITATION_LINK_PORT>]/invitacion#token=<token>`. El token va en el fragmento (no llega al servidor ni a `Referer`). En la base solo se guarda su SHA-256; nunca aparece en la auditoría ni en los logs.
- Límites: escrituras del admin `INVITATION_WRITE_THROTTLE_RATE` (30/min por usuario y empresa); `lookup` 20/min por IP (`invitation_lookup`); `accept` comparte el límite por IP del login y, si la cuenta existe, el de la cuenta. Las vistas públicas van fuera de `ATOMIC_REQUESTS` para que un intento fallido siga contando.
- Topes de envío, contados en la base con la empresa bloqueada (también con peticiones simultáneas): 5 intentos por invitación (alta + reenvíos, CHECK en la base), un reenvío por minuto (`INVITATION_RESEND_INTERVAL`) y `INVITATION_DAILY_SEND_LIMIT` (100) por empresa en 24 horas, que cuenta también los de invitaciones revocadas o sustituidas. No hay tope global de la plataforma: la RLS impide contar entre empresas sin una función privilegiada (pendiente si hiciera falta).
- Los intentos cuentan aunque falle SMTP. Al renovar un enlace se borra la fecha del envío anterior. `last_sent_at` solo se actualiza cuando el sistema de correo acepta el nuevo mensaje. La aceptación no garantiza la entrega.
- Una invitación solo vale mientras quien la creó sea administrador activo de la empresa con usuario activo. Al quitarle el rol de administrador o el acceso por `/api/memberships/`, se revocan (auditadas, `reason=creator_lost_admin`) sus invitaciones abiertas; al retirar el acceso a un miembro, también las dirigidas a su email (`reason=invitee_access_removed`).
- Token y contraseña marcados con `sensitive_variables` y `sensitive_post_parameters` (no salen en los informes de error).
- Migración `core.0015_invitation_send_limits`: `send_count` (solo sube de uno en uno, trigger) y tabla `core_invitationsend` (RLS, solo inserción, `created_at` lo fija la base). Las invitaciones existentes quedan con `send_count = 1`. Reversible: se pierden solo los contadores de envío.
- Migración `core.0014_invitation`: tabla con RLS, una sola invitación abierta por (empresa, email), sin DELETE para `erp_app`, UPDATE solo de las columnas del ciclo de vida y trigger que impide cambiar una invitación cerrada. Reversible solo si la tabla está vacía.
- Conservación de las invitaciones y de su auditoría (emails de personas que no llegan a ser usuarios): POR VERIFICAR.

### Emails de las cuentas

Hay una sola forma canónica del email, en `apps/core/emails.py` (`canonical_email`):
- NFC.
- Sin caracteres de control ni de formato.
- Dominio en minúsculas y en punycode (`exämple.com` → `xn--exmple-cua.com`).
- Todo en minúsculas.

Se aplica en estos puntos:
- `UserManager.create_user`/`create_superuser`, que guardan la forma canónica.
- El login, mediante `get_by_natural_key`. La forma Unicode y la punycode del mismo dominio entran en la misma cuenta.
- El límite de intentos por cuenta del login (`login_email`), que comparte contador entre las dos formas.
- Las invitaciones.
- Los comandos que buscan usuarios por email (`create_company`, `create_fiscal_year`, `load_chart_template`).

En el login, un email con caracteres de formato no encuentra ninguna cuenta. Responde exactamente igual que un login fallido y cuenta para los límites.

Por compatibilidad, si no hay ninguna cuenta con la forma canónica, se busca también el texto exacto. Una cuenta antigua guardada sin normalizar solo entra escribiendo su email exacto, y una invitación puede no reconocerla.

**Antes de desplegar con usuarios reales**, compruebe que no hay emails sin normalizar. Por ejemplo, en `manage.py shell`, esto debe devolver una lista vacía:

```python
from apps.core.emails import canonical_email_or_none
from apps.core.models import User

[e for e in User.objects.values_list("email", flat=True) if canonical_email_or_none(e) != e]
```

Si aparece alguno, corríjalo a mano antes de abrir el acceso. No hay migración de datos; en la base local de desarrollo el único usuario ya está normalizado.

### Correo saliente

SMTP genérico de Django configurado por variables de entorno. Para las pruebas locales con Brevo, verifica primero un remitente y genera una clave SMTP en la cuenta de Brevo. En `backend/.env`, configura `EMAIL_HOST=smtp-relay.brevo.com`, puerto 587 y TLS. Copia el login SMTP en `EMAIL_HOST_USER`, la clave SMTP en `EMAIL_HOST_PASSWORD` y el correo verificado en `DEFAULT_FROM_EMAIL`. Nunca guardes credenciales en `.env.example`.

Para activar el envío real en desarrollo, añade `EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend` y reinicia Django. Para volver a la consola, comenta esa línea y reinicia. Los enlaces de `*.localhost` solo funcionan en el ordenador que ejecuta el ERP. El envío por SMTP y el acceso externo a la aplicación se configuran por separado.

| Variable | Por defecto | Notas |
|---|---|---|
| `EMAIL_HOST` | vacío | Obligatoria en producción |
| `EMAIL_PORT` | `587` | |
| `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | vacío | Credenciales del servidor SMTP (secreto: nunca en el repositorio) |
| `EMAIL_USE_TLS` / `EMAIL_USE_SSL` | `true` / `false` | No las dos a la vez; en producción una de ellas es obligatoria |
| `EMAIL_TIMEOUT` | `10` | Segundos. El envío se hace en la petición, tras confirmar, hasta la cola de tareas (función 9) |
| `DEFAULT_FROM_EMAIL` | vacío | Obligatoria en producción (p. ej. `no-reply@<dominio>`) |
| `INVITATION_LINK_SCHEME`, `INVITATION_LINK_PORT` | `https`, vacío | En desarrollo `http` y `5173` (Vite); en producción solo `https` |

Desarrollo (`dev.py`): backend de consola; el correo, con el enlace, sale en la terminal de `runserver`. Pruebas: `locmem`. Producción (`prod.py`): sin `EMAIL_HOST`, `DEFAULT_FROM_EMAIL` o cifrado la aplicación no arranca (tampoco `check --deploy`). Si el envío falla, se registra en el log `apps.core.invitations` (solo id de invitación, empresa y tipo de error) y la invitación queda con `last_sent_at` nulo para reenviarla.

**Empresa activa = empresa del Host** (D-111): cada cliente entra por `<subdominio>.<TENANT_BASE_DOMAIN>`. No hay cabecera `X-Company`. Los tokens llevan el claim `cid` (empresa del Host del login): un access o refresh usado en el Host de otra empresa o en el dominio raíz → 401 (un refresh en otro Host no se trata como reutilización: no revoca nada). Host de una empresa sin membresía activa, o empresa inactiva → 403 "No tienes acceso a esta empresa.".

## API de contabilidad (función 2b-1)

Todas requieren `Authorization: Bearer <access>` emitido en el Host de la empresa (`<subdominio>.<TENANT_BASE_DOMAIN>`). Importes como texto decimal (`"1000.50"`); un número JSON se rechaza.

| Método | Ruta | Roles |
|---|---|---|
| GET | `/api/accounting/accounts/` (`?code_prefix=`, `?is_active=`) | admin, accountant, viewer |
| GET | `/api/accounting/accounts/{id}/` | admin, accountant, viewer |
| POST | `/api/accounting/accounts/` `{code, name}` | admin, accountant |
| POST | `/api/accounting/accounts/{id}/rename/` `{name}` | admin; accountant solo si la cuenta no tiene movimientos |
| POST | `/api/accounting/accounts/{id}/deactivate/` (solo con saldo cero) | admin |
| POST | `/api/accounting/accounts/{id}/activate/` | admin |
| GET | `/api/accounting/journals/` y `/api/accounting/journals/{id}/` | admin, accountant, viewer |
| POST | `/api/accounting/journals/` `{code, name}`; `{id}/rename/` `{name}`; `{id}/activate/`; `{id}/deactivate/` | admin |
| GET | `/api/accounting/entries/` (`?journal=`, `?date_from=`, `?date_to=`) | admin, accountant, viewer |
| GET | `/api/accounting/entries/{id}/` (con líneas) | admin, accountant, viewer |
| POST | `/api/accounting/entries/` `{journal, date, description, document_reference, document_date?, lines[2..500]}` | admin, accountant |
| POST | `/api/accounting/entries/{id}/reverse/` `{date, document_reference, document_date?, description?}` (fecha y justificante obligatorios; va al diario del original; se rechaza si dejaría saldo en una cuenta desactivada). Desde accounting `0021` crea un **storno**: las mismas líneas, en la misma columna, con los importes en negativo | admin, accountant |
| GET | `/api/accounting/fiscal-years/` y `/api/accounting/fiscal-years/{id}/` (con sus periodos) | admin, accountant, viewer |
| POST | `/api/accounting/fiscal-years/` `{start_date, end_date?}` (`end_date` solo para el primer ejercicio largo) | admin |
| GET | `/api/accounting/periods/` (`?fiscal_year=`, `?status=open\|locked\|closed`) y `/api/accounting/periods/{id}/` | admin, accountant, viewer |
| POST | `/api/accounting/periods/{id}/lock/`; `{id}/unlock/`; `{id}/close/` (cuerpo vacío; el cierre es definitivo y en orden cronológico) | admin |

Ninguna fecha (asiento, reversión, justificante) puede ser posterior a hoy en Africa/Malabo. Desde la función 4a, además, la fecha de un asiento o de una reversión debe caer en un periodo abierto (`open`) de un ejercicio de la empresa: **una empresa sin ejercicios no puede contabilizar** hasta que un administrador cree el primero. Cada asiento tiene `number` (`{diario}-{año}-{número}`, serie por diario y año), `registration_number` (correlativo por empresa y **ejercicio**, común a todos los diarios; vuelve a 1 en cada ejercicio desde accounting `0021`) y `fiscal_year` (id del ejercicio). El orden «por registro» (`order=registration`) es ejercicio y número.

Importes negativos (accounting `0021`): solo los llevan las líneas de una corrección (storno), todas ellas. Un asiento manual con un importe negativo se rechaza (400) con un mensaje que remite a «Revertir». Los informes suman los negativos en su columna, así que los movimientos son netos de correcciones; los saldos no cambian respecto a la inversión de columnas anterior. Las reversiones registradas antes de la `0021` (columnas intercambiadas, importes positivos) siguen como están. Los informes devuelven `last_posting_number` (foto fija: número de contabilización, serie global de la empresa sin reinicio) y, con el mismo valor, `last_registration_number` (alias por compatibilidad con la interfaz).

Sin PUT, PATCH ni DELETE (se deniegan por defecto). Errores: reglas de negocio 400 con mensaje legible; errores de base de datos con mensaje genérico (409 conflicto, 503 bloqueo o tiempo agotado); el detalle va al log `apps.api`.

Límites:
- Cuerpo de la petición: `API_MAX_BODY_BYTES` (1 MiB; un asiento de 500 líneas en el peor caso ocupa unos 0,85 MB). Más → 413. Solo JSON salvo la subida de adjuntos de compra (ver al final). Poner el mismo límite en el proxy inverso, que corta antes de Django: en nginx, `client_max_body_size 1m;`.
- Escrituras de contabilidad (crear, renombrar, activar/desactivar, contabilizar, revertir): `ACCOUNTING_WRITE_THROTTLE_RATE` (60/min) por usuario y empresa → 429. La lectura no tiene límite propio. El contador va en la caché de Postgres dentro de la transacción de la petición: solo cuentan las escrituras confirmadas.
- Formato de `ACCOUNTING_WRITE_THROTTLE_RATE`: `60/min`, `1000/day`… (otro formato impide arrancar).
- El diagnóstico `python manage.py purge_expired_cache --dry-run` cuenta las entradas de caché, claves de idempotencia y tokens de sesión caducados sin borrarlos.
- En Windows local, ejecutar una vez `.\register-local-maintenance.ps1` desde `backend` con el entorno virtual en `.venv`. La tarea `OhadaERP-LimpiezaLocal` ejecuta `maintain_local_erp` cada cinco minutos con la sesión iniciada, incluso con batería. Requiere PostgreSQL disponible y admite únicamente `config.settings.dev` con la base local `erp` y el usuario `erp_app`. Puede funcionar con el servidor web apagado.
- Consultar la última ejecución con `Get-ScheduledTaskInfo -TaskName OhadaERP-LimpiezaLocal`. El resultado 0 indica éxito. Para pausar o reanudar, usar `Disable-ScheduledTask -TaskName OhadaERP-LimpiezaLocal` o `Enable-ScheduledTask -TaskName OhadaERP-LimpiezaLocal`.
- En AWS, configurar un único programador para el despliegue con el entorno del backend y `DJANGO_SETTINGS_MODULE=config.settings.prod`. Si se usa una instancia Linux con cron, ejecutar la purga de caché cada cinco minutos y la de tokens una vez al día desde `backend` con el Python del entorno virtual. Comprobar los códigos de salida y el diagnóstico después de cada primera ejecución. La tarea de Windows solo cubre desarrollo.
- La purga elimina hasta 5.000 entradas de caché por sentencia y omite las filas bloqueadas hasta una ejecución posterior. Django también puede depurar entradas si supera el límite de 1.000.000. Programar `python manage.py purge_expired_cache` cada pocos minutos en producción para limpiar la caché y las claves de idempotencia caducadas (24 h). Los tokens caducados se eliminan por separado con `python manage.py flushexpiredtokens`. Verificar los recuentos después con `--dry-run`.
- `Idempotency-Key` (opcional) en `POST /api/accounting/entries/` y `POST /api/accounting/entries/{id}/reverse/`: misma clave y mismo cuerpo → se repite la respuesta guardada con `Idempotent-Replayed: true`; otro cuerpo → 422; petición con la misma clave en curso → espera hasta `DB_LOCK_TIMEOUT` y, si no termina, 409. Clave: 1 a 255 caracteres ASCII visibles, sin espacios (si no, 400). Detalles en `apps/core/idempotency.py`.

Tiempos máximos de la conexión de la aplicación (no de la del dueño), con formato `500ms`, `5s` o `1min` (otro formato impide arrancar): `DB_LOCK_TIMEOUT` (5s), `DB_STATEMENT_TIMEOUT` (30s) y `DB_IDLE_IN_TRANSACTION_TIMEOUT` (60s). Se pasan como opciones de arranque de la conexión. **Con un pooler en modo transacción (PgBouncer)** esas opciones no llegan al servidor: al aprovisionar, un superusuario debe fijarlas en el rol:

```sql
ALTER ROLE erp_app SET lock_timeout = '5s';
ALTER ROLE erp_app SET statement_timeout = '30s';
ALTER ROLE erp_app SET idle_in_transaction_session_timeout = '60s';
```

Todas las respuestas de `/api/` llevan `Cache-Control: no-store, private` (`apps.core.middleware.ApiNoStoreMiddleware`), también los errores.

## Edición compartida de facturas

Los listados de ventas y compras muestran la hora de Malabo. En borradores se usa la creación. Al emitir una venta o registrar una compra se usa el instante de esa operación, que puede diferir de la fecha del documento. `recorded_by` contiene el nombre de quien hizo esa operación o su correo si no tiene nombre. Solo se entrega a los roles con acceso a la identidad de usuarios internos.

Abrir el detalle permite consultar la factura sin reservarla. Al editar, cada formulario genera un UUID y envía `POST edit-lock/` bajo la URL de detalle, con `token` y `operation` (`acquire`, `renew` o `release`). El servidor serializa las solicitudes bloqueando la fila dentro de una transacción breve. La reserva se guarda en la caché compartida de PostgreSQL durante 120 segundos y el formulario la renueva aproximadamente cada 40. Al salir se intenta liberar inmediatamente. Si se interrumpe la conexión, la reserva caduca sola.

Mientras la reserva sigue activa, `edit/` exige el mismo usuario y la cabecera `X-Edit-Lock` con el UUID del formulario. El guardado libera la reserva al completarse. Otro editor, una segunda pestaña, el borrado, la emisión y el registro reciben un 409 con `invoice_locked`. Una clave vencida recibe `edit_lock_expired`. El control `expected_version` se sigue aplicando. Los clientes anteriores pueden guardar sin clave únicamente si no hay una reserva activa.

## Impresión de facturas de venta en PDF

`GET /api/invoicing/invoices/{id}/pdf/` (todos los roles; límite `ACCOUNTING_REPORT_THROTTLE_RATE`, contador propio `invoice_pdf`). `attachment` por defecto, `?inline=1` para verlo en el navegador. Nombre `FV-AAAA-NNNNNN.pdf` o `borrador-<id>.pdf`. Otros métodos en `pdf/` dan 405. Si faltan datos del emisor, la respuesta lleva la cabecera `X-Issuer-Data-Missing` (códigos separados por comas) y, solo en el borrador, el PDF un aviso visible (`printing.missing_issuer_data`: no se pide capital a formas que no son sociedad, como «Empresario individual» o «GIE»). El PDF del lector (viewer) no lleva la calle del cliente y sí la marca «Copia de consulta — no válida para el cliente» en cada página.

- Código: `apps/invoicing/printing.py` (datos, textos por idioma, formato numérico, marca sin IVA) y `apps/invoicing/pdf_layout.py` (dibujo con ReportLab).
- Determinista: mismos datos, mismos bytes (fecha de los metadatos = fecha de la factura). El PDF no se guarda: se genera en cada petición.
- Marca «sin validez fiscal: no incluye IVA» y etiqueta «Total sin IVA»: `VAT_NOT_INCLUDED_NOTICE` en `printing.py`, el único punto que hay que quitar en la función 7 (es global: las facturas ya emitidas también saldrían sin marca al reimprimirse; decidirlo en la 7).
- Los números nunca se parten: si no caben, letra más pequeña y columnas numéricas más anchas. Una cabecera enorme continúa en la página siguiente.
- Idiomas (P33 del contador local, 15-12-2026: factura fiscal en español; bilingüe en operaciones internacionales). El campo `language` de la factura sigue admitiendo `es`, `fr` y `en` (sin cambio de contrato en la API), pero en el PDF significan: `es` = solo español; `fr` = español/francés; `en` = español/inglés (`printing.DOCUMENT_LANGUAGES`). Cada etiqueta sale en los dos idiomas, el español primero («Factura / Facture»); números, fechas y países con el formato español. Los textos fijos están en los catálogos `printing.LANGUAGES` (uno por idioma). Para añadir otro idioma: su valor en `InvoiceLanguage`, su catálogo en `printing.LANGUAGES` y en `VAT_NOT_INCLUDED_NOTICE`, su entrada en `DOCUMENT_LANGUAGES` y la migración que genere `makemigrations` (sustituye el CHECK `invoice_language_valid`). Unas pruebas exigen que todo idioma tenga todos sus textos y empiece por el español.
- Datos obligatorios (P20, P21, P23): título, serie (derivada del número, `FV-2026`) y número, fecha de expedición, emisor (nombre, domicilio, NIF, RCCM, capital), comprador (nombre, dirección, NIF), detalle, precio unitario y total en FCFA (XAF se imprime como FCFA). Un particular sin NIF sale como «Consumidor final»; con identificación, «NIF o documento de identidad». Si a una persona jurídica le falta el NIF o la dirección, la respuesta lleva `X-Customer-Data-Missing` (`tax_id`, `address`) y, solo en el borrador, un aviso visible. Tipo y cuota de IVA: función 7.
- Huecos preparados: fecha de entrega (P30; se imprime si la factura llega a tener `delivery_date`), equivalente en FCFA y tipo de cambio (P32; `printing.conversion_lines`, vacío mientras solo haya XAF) y menciones legales de exención o IVA al 0 % (P38; `printing.legal_mentions`, vacío: el artículo está POR VERIFICAR).
- Fuente: DejaVu Sans 2.37 (`apps/invoicing/fonts/`, licencia libre en `DejaVu-LICENSE.txt`), embebida como subconjunto. Los caracteres que no tiene (p. ej. CJK) salen como `?`.
- Dependencias: `reportlab` (Python puro) y sus dependencias `pillow` y `charset-normalizer`, todas con versión fija; `pypdf` solo en `requirements-dev.txt`, para leer el texto en las pruebas.
- Coste: el PDF se genera dentro de la petición (y de su transacción). Caso máximo medido en local: 200 líneas de 255 caracteres sin espacios, ~0,5 s; 200 líneas normales, ~0,1 s. En producción, el `--timeout` del worker (p. ej. gunicorn) debe dejar margen holgado sobre eso (no bajarlo de 30 s) y el límite de frecuencia (`ACCOUNTING_REPORT_THROTTLE_RATE`) acota el abuso.

## Proxy inverso (producción)

Django **nunca** debe ser accesible sin pasar por el proxy: escuchar solo en `127.0.0.1`, en un socket Unix o en una red privada con cortafuegos. Si alguien llega directamente a gunicorn, puede falsear `X-Forwarded-For` (saltarse los límites por IP y la huella del periodo de gracia del refresh) y `X-Forwarded-Proto`.

`DJANGO_NUM_PROXIES` es **obligatorio** con `config.settings.prod` (sin valor por defecto: si falta, la aplicación no arranca): el número de proxies de confianza delante de Django. Con nginx como único proxy, `1`. Con un balanceador o CDN delante de nginx, `2` (y usar `$proxy_add_x_forwarded_for`). `0` solo si no hay proxy (entonces se usa `REMOTE_ADDR` y se ignora `X-Forwarded-For`). Debe ir entre 0 y 5. DRF toma como IP del cliente la entrada `NUM_PROXIES`-ésima empezando por el final de `X-Forwarded-For`.

**Guía de nginx de referencia: [`frontend/deploy/subdominios.md`](../frontend/deploy/subdominios.md)** (qué sirve cada host, bloques `server`, certificado y HSTS). En resumen: en los hosts de empresa nginx sirve el frontend y **solo `/api/`** va a Django; el dominio raíz no pasa nada a Django; el admin va en su host dedicado. No reenviar `location /` a Django en los hosts de empresa. Lo propio del backend que debe cumplir cualquier bloque que llegue a Django:

- `proxy_pass` a gunicorn escuchando solo en `127.0.0.1` (o socket Unix / red privada).
- `proxy_set_header Host $host;`: Django lo valida contra `ALLOWED_HOSTS` y de él salen la empresa activa y el origen propio que comprueban login, refresh y logout. No usar `$http_host` ni `X-Forwarded-Host` (Django no lo usa: `USE_X_FORWARDED_HOST` está desactivado; no lo actives).
- `proxy_set_header X-Forwarded-For $remote_addr;`: se SOBRESCRIBE con la IP que ve nginx (nunca se encadena la del cliente). Con `DJANGO_NUM_PROXIES=1` es la IP del cliente.
- `proxy_set_header X-Forwarded-Proto $scheme;`: se SOBRESCRIBE siempre; Django confía en ella (`SECURE_PROXY_SSL_HEADER`) para saber que la petición es HTTPS.
- `client_max_body_size 1m;` (= `API_MAX_BODY_BYTES`). Excepción de 11 MiB para subir adjuntos en `frontend/deploy/subdominios.md`.

Otras reglas:

- **Admin de Django** (`DJANGO_ADMIN_ENABLED`, desactivado por defecto): solo responde en `DJANGO_ADMIN_HOST` (`apps.core.middleware.AdminHostMiddleware`); en cualquier otro Host (subdominios de empresa, dominio raíz) `/admin/` da 404 como una ruta inexistente. Con el admin activo en producción, `DJANGO_ADMIN_HOST` es obligatorio y se valida al arrancar: un nombre de host en minúsculas, sin puerto ni punto final, que **no** sea el dominio base ni termine en `.<TENANT_BASE_DOMAIN>` (p. ej. `admin.<dominio interno>`) y que esté en `DJANGO_ALLOWED_HOSTS`. Ese host debe estar restringido por red (VPN o lista de IP) en nginx. En producción sus cookies son `__Host-sessionid` y `__Host-csrftoken` (`Secure`, `Path=/`, sin `Domain`) y `DJANGO_CSRF_TRUSTED_ORIGINS` no admite el dominio base, sus subdominios ni comodines (si no, la aplicación no arranca). En desarrollo el admin está activo y su host es `127.0.0.1`: se entra por `http://127.0.0.1:8000/admin/` (Django directo, no por Vite); `localhost` y `*.localhost` son el dominio de las empresas y ahí da 404.
- `Host`: nunca pasar un valor fijo distinto del dominio público ni `$http_host` sin el `server_name` restringido (el bloque por defecto corta el resto). La empresa activa sale del Host: un proxy que lo reescriba mezclaría empresas.
- **Subdominio por cliente (D-111)**. Variables obligatorias en producción (si faltan o no casan, la aplicación no arranca):
  - `TENANT_BASE_DOMAIN`: dominio base, p. ej. `ohadaerp.com` (minúsculas, sin puerto ni punto final).
  - `DJANGO_ALLOWED_HOSTS` debe incluir `.<TENANT_BASE_DOMAIN>` (p. ej. `.ohadaerp.com`, que admite el dominio raíz y sus subdominios). Django rechaza (400) cualquier otro Host. Solo resuelven empresa los Host `<subdominio>.<TENANT_BASE_DOMAIN>` con una única etiqueta; el dominio raíz (página «Tu empresa» del frontend) no resuelve ninguna.
  - `JWT_REFRESH_COOKIE_NAME`: con el prefijo `__Host-` (por defecto `__Host-erp_refresh`). El navegador solo acepta una cookie `__Host-` con `Secure`, `Path=/` y sin `Domain`: ningún otro subdominio (otro cliente) puede plantarla en este Host. En desarrollo (HTTP) el nombre va sin prefijo (`erp_refresh`).
  - `AUTH_TRUSTED_ORIGINS`: en producción, **vacío** (en desarrollo también por defecto: el frontend se abre en `<subdominio>.localhost:5173` y, con el proxy de Vite, el origen ya es el del propio Host; sin punto final: `https://a.com.` no se admite). El origen permitido para login, refresh y logout es el del propio Host (cada empresa el suyo). Se rechaza al arrancar, en todos los entornos, cualquier origen del dominio base o de sus subdominios (también `http://localhost:5173` en desarrollo): `SameSite=Strict` no separa subdominios del mismo sitio, así que la barrera entre clientes es la comprobación de `Origin`.
  - Certificado comodín `*.<TENANT_BASE_DOMAIN>` (más el dominio raíz).
  - HSTS: Django lo envía con `includeSubDomains` en cada host de empresa, pero eso solo protege cada subdominio **a partir de su primera visita** por HTTPS. Cubrir todos los subdominios desde el principio exige `includeSubDomains` en el dominio raíz, **pendiente de decidir** (ver [`frontend/deploy/subdominios.md`](../frontend/deploy/subdominios.md), «HSTS»).
  - `SECURE_HSTS_PRELOAD` es `False` por defecto (variable `DJANGO_SECURE_HSTS_PRELOAD`): no se pide la inscripción en la lista de precarga de los navegadores, que es difícil de deshacer y exige la decisión anterior. No activarla sin esa decisión.
- `X-Forwarded-Proto` debe ser `https` en todo el tráfico real; el puerto 80 solo redirige a 443.
- La cookie del refresh usa `Path=/` (viaja en todas las peticiones al Host, pero solo la leen `/api/auth/refresh/` y `/api/auth/logout/`; ningún otro endpoint autentica con ella): el proxy no debe reescribir rutas ni cookies.
- **Los subdominios del dominio de clientes (`*.<TENANT_BASE_DOMAIN>`) solo sirven código propio** (frontend y API). La web comercial, la página de estado, el correo web y cualquier servicio de terceros van en **otro dominio registrable** (no un subdominio de este): comparten «sitio» con los clientes y podrían plantar cookies o actuar como origen del mismo sitio. Un subdominio con código ajeno no podría plantar la cookie del refresh (`__Host-`), pero sí otras cookies; el backend sigue rechazando la cookie repetida.

### Cambios de clave de las huellas (HMAC)

La huella del periodo de gracia del refresh y la clave del límite de login por cuenta son HMAC con la `SECRET_KEY`. Cambiar su forma (como en el despliegue que las introdujo) o rotar la `SECRET_KEY` deja huérfanos los contadores en curso: durante como mucho un minuto (la ventana del límite) una cuenta admite otros 5 intentos; con un despliegue escalonado, mientras convivan instancias antiguas y nuevas. El límite por IP no cambia. Un refresh concurrente justo durante el cambio puede perder la gracia y revocar las sesiones del usuario (volver a iniciar sesión).

## Despliegue de migraciones

Las migraciones se aplican con el rol dueño: `python manage.py migrate --database owner`.

Antes de abrir el tráfico, `python manage.py check --database default` comprueba que `DATABASE_URL` usa el rol de la aplicación: la comprobación `core.E001` falla si ese rol es superusuario, tiene BYPASSRLS o CREATEROLE, o es dueño de alguna tabla (directamente o como miembro del rol dueño). Debe ser un paso obligatorio del despliegue: las comprobaciones de base de datos no se ejecutan al arrancar la aplicación. Con cualquiera de las tres podría saltarse la separación entre empresas o la inmutabilidad de los asientos y la auditoría. El CI la ejecuta en cada cambio.

**Diarios (accounting `0010`-`0012`, función 2b-2): desplegar con la aplicación PARADA.** Entre la `0010` y la `0012` los asientos nuevos no tendrían diario ni número de registro y los triggers de numeración aún son los antiguos. Pasos: parar la aplicación (y las tareas), copia de seguridad, `migrate --database owner`, arrancar. La `0011` falla sin tocar nada si alguna empresa tiene huecos en la numeración o secuencias que no cuadran: investigarlo antes de reintentar. No ejecutar su SQL a mano.

**Ejercicios y periodos (accounting `0017`, función 4a).** Las empresas existentes no reciben ejercicios: tras migrar, ninguna puede contabilizar hasta que un administrador cree su primer ejercicio. Pasos:

1. Parar el tráfico (o aceptar que los asientos fallen hasta el paso 3).
2. `python manage.py migrate --database owner`.
3. Crear los ejercicios de cada empresa, en nombre de un administrador de ella (con el rol de la aplicación, como cualquier comando):
   ```bash
   python manage.py create_fiscal_year --company <id> --user admin@example.com --start-date 2026-01-01 [--end-date 2027-12-31]
   ```
   Si la empresa ya tiene asientos, el primer ejercicio debe empezar como tarde en la fecha del más antiguo. Los siguientes se crean uno a uno (`--start-date` = 1 de enero del año siguiente). La auditoría guarda `"source": "command"` y el usuario del sistema operativo; solo personal autorizado con acceso al servidor.
4. Abrir el tráfico.

La reversión de la migración se niega si alguna empresa tiene ejercicios.

**Storno y número de registro por ejercicio (accounting `0021`, función 4a-bis).** Requisito: todo asiento existente debe caer en un ejercicio de su empresa. Si alguno no, la migración falla sin tocar nada con «Empresa N: X asientos no caen en ningún ejercicio»: crear antes los ejercicios con `create_fiscal_year` (ver la `0017`) y volver a migrar. También falla, sin tocar nada, si la numeración de registro de una empresa tiene huecos o su secuencia no cuadra (investigar antes de reintentar). Desplegar con la aplicación parada, como la `0011`: desactiva dentro de su transacción los triggers que impiden modificar asientos y secuencias para rellenar las columnas nuevas. No renumera nada: cada asiento conserva su `registration_number`; `posting_number` recibe el mismo valor y `fiscal_year` el ejercicio de su fecha; la serie de cada ejercicio con asientos sigue desde su máximo (la regla «vuelve a 1» se aplica a los ejercicios sin asientos al migrar). Deja un registro de auditoría por empresa. La reversión se niega si ya hay correcciones en negativo o números de registro reiniciados.

**Subdominio por empresa (core `0010` y `0011`, D-111).** La `0011` amplía los nombres reservados y falla, sin cambiar nada, si alguna empresa ya tiene uno que pasa a estar reservado (lista id y subdominio): asígnale otro con `change_company_subdomain` y vuelve a migrar. Las empresas existentes reciben el subdominio `empresa-<id>`; después el proveedor asigna el definitivo con `change_company_subdomain`. Los tokens anteriores (sin claim `cid`) dejan de valer: todos los usuarios vuelven a iniciar sesión, por la dirección de su empresa. Pasos: configurar `TENANT_BASE_DOMAIN`, `DJANGO_ALLOWED_HOSTS`, `JWT_REFRESH_COOKIE_NAME` (`__Host-`), DNS y certificado comodín; `migrate --database owner`; asignar los subdominios; arrancar. La reversión se niega si alguna empresa tiene un subdominio distinto del derivado `empresa-<id>` (se perdería).

**Facturas de compra (core `0012`, invoicing `0003`-`0004`, accounting `0020`, función 6b).** Sin pasos manuales: no hay diario de compras por defecto, así que cada empresa configura el diario, la cuenta de proveedores (40) y la cuenta de gasto por defecto en `/api/invoicing/purchase-settings/` antes de registrar. accounting `0020` depende de invoicing `0004`: para deshacer, en orden inverso. La reversión de invoicing `0004` se niega si alguna empresa tiene facturas de compra, series o configuración de compras. Si se niega, accounting `0020` ya se habrá deshecho, sin pérdida de datos; volver a migrar la restaura.

**Correcciones de la 6b (invoicing `0005`, parties `0003`).** Sin pasos manuales. Requisito: PostgreSQL con ICU (la colación `und-x-icu`; la traen las imágenes oficiales y el instalador de Windows): la función `invoicing_supplier_number_key` calcula en la base el número del proveedor normalizado. La `0005` rellena `supplier_total` (base sin IVA de la factura del proveedor) con el total de cada factura existente y recalcula los normalizados; la configuración de compras ya guardada no se revalida (solo al cambiar la cuenta o el diario). Reversión: la `0005` se niega si algún borrador tiene una base según el proveedor distinta de su total; la parties `0003` (plazo de pago como proveedor) se niega si algún tercero lo tiene.

**Pendientes de la 6b para la función 7 (IVA).**
- `supplier_total` es hoy la **base sin IVA** de la factura del proveedor (se compara con la suma de las líneas, que no llevan IVA). En la función 7 pasará a ser el **total con IVA** de la factura (se mantiene el nombre de la columna); habrá que migrar los datos y cambiar la comparación (base + cuotas).
- Redondeo: si la base de la factura del proveedor difiere por redondeo de la suma de las líneas, hoy no se registra (no hay línea de ajuste). Se decide en la función 7.

**Fecha de registro anterior a otra ya registrada (6b).** Se admite (cualquier periodo abierto), pero el registro devuelve un aviso: el número FC queda fuera del orden de fechas y el libro de facturas recibidas de ese periodo cambia. El libro marca esas filas (`out_of_date_order`) y da recuento y aviso (`out_of_date_order`). Conviene cerrar los periodos en cuanto estén revisados. POR VERIFICAR con un contador local (FA10/FA16) si la numeración debe seguir el orden de fechas.

### Actualización de PostgreSQL o ICU

La función `invoicing_supplier_number_key` (invoicing `0005`) normaliza el número de factura del proveedor con la colación ICU `und-x-icu`. Está declarada `IMMUTABLE`, pero su resultado depende de la versión de ICU y de Unicode: **no se pueden crear índices de expresión, columnas generadas ni CHECK sobre ella** (el normalizado se guarda en la columna `supplier_invoice_number_normalized`, con índice normal). La comprobación del sistema `invoicing.E001` (la ejecutan `migrate` y `manage.py check --database default`) falla si `pg_collation.collversion` de `und-x-icu` no coincide con `pg_collation_actual_version()`, es decir, tras actualizar PostgreSQL o ICU. Pasos, con la aplicación PARADA y una copia de seguridad:
1. Recalcular los normalizados como el `BACKFILL` de la `0005`, con el rol dueño: `ALTER TABLE invoicing_purchaseinvoice DISABLE TRIGGER invoicing_purchase_invoice_guard;`, y por cada empresa (`set_config('app.company_id', ...)`), `UPDATE invoicing_purchaseinvoice SET supplier_invoice_number_normalized = invoicing_supplier_number_key(supplier_invoice_number) WHERE company_id = ... AND supplier_invoice_number_normalized IS DISTINCT FROM invoicing_supplier_number_key(supplier_invoice_number);` y `ENABLE TRIGGER`. Si el UPDATE falla por el índice único `purchase_invoice_unique_supplier_number`, hay dos facturas REGISTRADAS que ahora son el mismo número: el paso 2 las localiza.
2. Buscar duplicados entre registradas: `SELECT company_id, supplier_id, invoicing_supplier_number_key(supplier_invoice_number) AS k, array_agg(number) FROM invoicing_purchaseinvoice WHERE status = 'registered' GROUP BY 1, 2, 3 HAVING count(*) > 1;` (por empresa, con RLS). Cada caso lo revisa el contador (puede ser una factura registrada dos veces: se revierte su asiento según el procedimiento habitual).
3. `ALTER COLLATION "und-x-icu" REFRESH VERSION;` y comprobar que `python manage.py check --database default` ya no da `invoicing.E001`.

**Límites del control de cuadre del libro de facturas recibidas** (ver `apps/invoicing/purchase_reports.py`). No ve los pagos ni otros movimientos manuales a cuentas 40 contabilizados en diarios que no son el de compras (banco, caja...): la conciliación completa de proveedores se hace con el mayor de la 40 o el auxiliar por tercero. Facturas no recibidas al cierre (cuenta 408): la 6b no las gestiona; el procedimiento habitual (POR VERIFICAR con un contador local) es un asiento manual al cierre (cargo al gasto, abono a la 408) que se revierte al abrir el ejercicio siguiente, y registrar después la factura contra la cuenta de proveedores. La 408 no se puede configurar como cuenta de proveedores; si ese asiento se hace en el diario de compras, el libro lo muestra como movimiento manual a revisar.

## Nuevos modelos de empresa

1. Heredar de `apps.core.models.TenantModel`.
2. En la migración, añadir `enable_company_rls("<tabla>")`; si la tabla es inmutable, añadir también `*make_append_only("<tabla>")`. Ambas están en `apps/core/rls.py`.
   - Toda función de Postgres (`CREATE FUNCTION` y cada `CREATE OR REPLACE`) lleva `SET search_path = pg_catalog, public, pg_temp` (constante `FUNCTION_SEARCH_PATH`). `tests/test_database_setup.py` lo comprueba.
3. Las vistas heredan de `CompanyScopedMixin`, que debe ir primero en la herencia, y declaran `action_roles` (acción → roles; lo no mapeado se deniega). Los servicios llaman a `apps.core.permissions.require_company_role` con la misma tabla de roles.
4. `Company.objects` solo ve la empresa activa (sin ella, falla); para los usos legítimos sin empresa activa (autenticación, admin, `create_company`) usar `Company.all_objects` de forma explícita. `core_company` tiene RLS: solo se modifica (UPDATE) dentro del `company_context` de esa empresa; fuera, el UPDATE afecta a 0 filas (y `Model.save()` intentaría un INSERT).
5. `tests/test_database_setup.py` comprueba automáticamente la RLS de todo `TenantModel`.


## Copias de seguridad

Guía de uso y recuperación en [docs/copias-de-seguridad.md](../docs/copias-de-seguridad.md). Código en `apps/core/backups.py`; comandos `backup_erp` y `restore_backup` (`--check` para el simulacro).

Rol propio, porque las tablas llevan `FORCE ROW LEVEL SECURITY` y `pg_dump` falla con `erp_owner`:
```sql
CREATE ROLE erp_backup LOGIN PASSWORD '...' NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE;
GRANT pg_read_all_data TO erp_backup;
```
Este rol lee los datos de todas las empresas: su contraseña no debe estar en el proceso web, solo en la tarea de copias. Variables: `BACKUP_DATABASE_URL`, `BACKUP_DIR`, `BACKUP_ENCRYPTION_KEYS` y `BACKUP_PG_BIN` (ver `.env.example`). Las pruebas de `tests/test_backups.py` que copian de verdad se saltan en local sin `BACKUP_DATABASE_URL`; en el CI son obligatorias.

## Adjuntos de compras

La migración `invoicing 0008` crea los metadatos. Instalar `requirements.txt` (incluye Pillow y pypdf). Configurar `PURCHASE_ATTACHMENT_ROOT` como directorio privado persistente accesible solo por el proceso del ERP, fuera de rutas públicas y estáticas. En desarrollo se usa `backend/private-purchases/`. Incluir tanto los ficheros como PostgreSQL en las copias de seguridad. En nginx aplicar la excepción de tamaño de `frontend/deploy/subdominios.md` solo en la ruta de subida.

Administradores y contadores pueden operar sobre borradores y registradas en `/api/invoicing/purchase-invoices/{id}/attachments/`. GET devuelve la lista. POST recibe un solo `file` multipart de hasta 10 MiB y admite hasta 64 KiB adicionales de envoltura. GET y DELETE en `{attachment_id}/` descargan y retiran el documento, respectivamente. Hay cinco plazas activas por factura. Los errores previstos usan `attachment` con valores `size`, `name`, `invalid` o `limit`.

Se valida la estructura de PDF sin cifrar y de imágenes JPEG o PNG estáticas de hasta 40 megapíxeles. La validación de formato no es un análisis antivirus. Se conserva el original y se verifica su SHA-256 al descargar. El borrado lógico impide descargarlo por la API. No hay purga automática. La duración de conservación sigue POR VERIFICAR. Si se interrumpe el proceso después de escribir el archivo y antes de confirmar la transacción, puede quedar un archivo privado sin fila. Revisar cualquier discrepancia con la copia de la base antes de intervenir.

### Ampliaciones de la API de facturación y contabilidad (2026-12-15)

La migración `invoicing.0009_issuer_type` agrega `issuer_type` a los datos fiscales y a la copia fija de las facturas de venta. En `/api/invoicing/company-profile/` se aceptan `company` (sociedad), `individual` (persona física), `other` (otra entidad) o la cadena vacía (sin clasificar). No se reclasifican los datos existentes. La reversión se bloquea si se perdería algún tipo guardado. El aviso del PDF sobre el capital continúa POR VERIFICAR y no impide emitir.

Los identificadores del cuerpo JSON `customer` en ventas, `journal` y `lines[].account` y `lines[].party` en asientos deben ser enteros positivos. Se mantiene la posibilidad de omitir el tercero o enviar `null` cuando proceda. Los parámetros de URL mantienen su formato habitual.

Las respuestas de reglas de negocio conservan `detail` y añaden `code` y, cuando procede, `field` (p. ej. `lines.0.quantity`, índice desde cero). Las validaciones de campos de DRF conservan los mensajes y añaden `error_codes` con la misma estructura. Las integraciones deben tolerar códigos nuevos y conservar el mensaje original como alternativa.

En `/api/invoicing/` se amplía la API de compras.

- `GET purchase-invoices/?search=texto` busca por número interno, número de proveedor o nombre del proveedor. Las registradas usan el nombre histórico. Se combina con los filtros anteriores.
- El detalle de un borrador vuelve a calcular los avisos. Las respuestas que incluyen `warnings` llevan `warning_codes` en el mismo orden. Los códigos son `duplicate_draft`, `duplicate_registered`, `supplier_total_mismatch`, `vat_not_registered`, `out_of_date_order` y `missing_supplier_tax_id`.
- `GET purchase-settings/` añade `max_amount` como texto decimal y `expense_rule_data` con prefijos admitidos, prefijos excluidos y patrones excluidos. Las exclusiones prevalecen. Cada `x` representa un dígito y el patrón también excluye las subcuentas.
- `POST purchase-invoices/preview/` recibe, por ejemplo, `{"lines":[{"quantity":"1","unit_price":"999","discount_percent":"50"}]}` y devuelve `{"currency":"XAF","amounts":["500"],"total":"500"}`. Solo calcula, sin guardar ni validar la cuenta. Los importes se redondean por línea. Usa los mismos permisos que el alta de compras.
- `POST purchase-invoices/{id}/register/` admite `{"expected_total":"500"}` además de `{}`. Con la factura bloqueada se compara el total antes de numerar y contabilizar. Si ha cambiado, se devuelve HTTP 400 con `code=stale_total`. No detecta cambios que mantengan el mismo total.

## Exportación CSV de informes contables

`GET /api/accounting/reports/<informe>/export/` (todos los roles; detalles en `apps/accounting/exports.py` y la cabecera de `report_views.py`):

| Ruta | Parámetros |
|---|---|
| `general-journal/export/` | `date_from`, `date_to`, `order` (date \| registration), `language` |
| `ledger/export/` | `account` o `account_code`, `date_from`, `date_to`, `language` |
| `trial-balance/export/` | `date_from`, `date_to`, `include_zero`, `max_level`, `language` |

- `language`: `es` (por defecto), `fr` o `en`: traduce encabezados y metadatos; los datos van tal cual. Francés e inglés: POR VERIFICAR.
- Todo el periodo sin paginar, misma foto fija, permisos y empresa activa que el JSON. Tope de 50 000 líneas (`exports.EXPORT_MAX_LINES`): si se supera, 400 con `code: "export_too_large"`.
- Formato: UTF-8 con BOM, `;`, `\r\n`, comillas RFC 4180, coma decimal sin miles (decimales de la moneda base), fechas `DD/MM/AAAA` y stornos en negativo. Los textos que empiezan por `= + - @`, tabulador o retorno de carro llevan un apóstrofo delante.
- Respuesta `text/csv; charset=utf-8`, `Content-Disposition: attachment; filename="<subdominio>_<informe>_<desde>_<hasta>.csv"` y `Cache-Control: no-store`. Los errores salen en JSON.
- Límite propio por usuario y empresa: `ACCOUNTING_REPORT_EXPORT_THROTTLE_RATE` (10/min por defecto). Cada exportación deja auditoría con la acción `export` (migración `core.0016`, solo cambia las opciones).
