from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.hashers import check_password
from django.contrib.auth.models import PermissionsMixin
from django.db import models
from django.db.models.functions import Lower, Now
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .access_log import access_change
from .emails import canonical_email, email_lookup_values
from .subdomains import (
    RESERVED_SUBDOMAINS,
    SUBDOMAIN_DB_REGEX,
    SUBDOMAIN_MAX_LENGTH,
    SUBDOMAIN_UNIQUE_CONSTRAINT,
    validate_subdomain,
)
from .tenancy import require_current_company_id


class OctetLength(models.Func):
    """``octet_length(texto)``: bytes, no caracteres (Length de Django cuenta caracteres)."""

    function = "OCTET_LENGTH"
    output_field = models.IntegerField()


class Currency(models.TextChoices):
    XAF = "XAF", "Franco CFA (XAF)"
    EUR = "EUR", "Euro"
    USD = "USD", "Dólar estadounidense"


class ActiveCompanyManager(models.Manager):
    """``Company.objects``: solo la empresa activa; sin empresa activa, falla.

    Evita listar o modificar empresas en bloque por descuido (p. ej. un serializer o
    una vista que haga ``Company.objects.all()``). Los usos legítimos sin empresa activa
    (autenticación, admin, comando create_company) usan ``Company.all_objects`` de forma
    explícita. Postgres además solo deja modificar la empresa activa (RLS, core 0006).
    """

    def get_queryset(self):
        return super().get_queryset().filter(pk=require_current_company_id())


class Company(models.Model):
    """Empresa cliente. Toda la información de negocio cuelga de una empresa."""

    name = models.CharField(_("nombre"), max_length=200)
    # Dirección de la empresa: <subdomain>.<TENANT_BASE_DOMAIN> (D-111). Lo asigna el
    # proveedor al dar de alta la empresa y es fijo: el rol de la aplicación no puede
    # cambiarlo (trigger core_company_subdomain_guard, core 0010); solo el comando
    # change_company_subdomain, con el rol dueño y auditoría. Formato y reservados en
    # apps.core.subdomains (único sitio), exigidos también por los CHECK de abajo.
    subdomain = models.CharField(
        _("subdominio"),
        max_length=SUBDOMAIN_MAX_LENGTH,
        validators=[validate_subdomain],
    )
    # Formato del identificador fiscal de Guinea Ecuatorial: POR VERIFICAR. Sin validación aún.
    tax_id = models.CharField(_("identificación fiscal"), max_length=50, blank=True)
    base_currency = models.CharField(
        _("moneda base"), max_length=3, choices=Currency.choices, default=Currency.XAF
    )
    is_active = models.BooleanField(_("activa"), default=True)
    created_at = models.DateTimeField(_("creada"), auto_now_add=True)

    # Acceso explícito a todas las empresas: solo autenticación, admin y create_company.
    all_objects = models.Manager()
    objects = ActiveCompanyManager()

    class Meta:
        verbose_name = _("empresa")
        verbose_name_plural = _("empresas")
        # El admin, los formularios y las relaciones usan el manager sin filtro.
        default_manager_name = "all_objects"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(base_currency__in=Currency.values),
                name="company_base_currency_valid",
            ),
            # Único con nombre fijo (core 0011): los comandos traducen su violación (dos
            # altas o cambios simultáneos con el mismo subdominio) a "ya está en uso".
            models.UniqueConstraint(fields=["subdomain"], name=SUBDOMAIN_UNIQUE_CONSTRAINT),
            models.CheckConstraint(
                condition=models.Q(subdomain__regex=SUBDOMAIN_DB_REGEX)
                & ~models.Q(subdomain__contains="--"),
                name="company_subdomain_format",
            ),
            models.CheckConstraint(
                condition=~models.Q(subdomain__in=RESERVED_SUBDOMAINS),
                name="company_subdomain_not_reserved",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra):
        if not email:
            raise ValueError("El email es obligatorio.")
        # Misma forma canónica que el login y las invitaciones (apps.core.emails); un
        # email no canonizable lanza EmailNormalizationError (subclase de ValueError).
        user = self.model(email=canonical_email(email), **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra):
        extra.setdefault("is_staff", False)
        extra.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra)

    def create_superuser(self, email, password=None, **extra):
        extra["is_staff"] = True
        extra["is_superuser"] = True
        return self._create_user(email, password, **extra)

    def filter_by_email(self, email):
        """Cuentas con ese email, en su forma canónica (o tal cual, para cuentas antiguas
        sin normalizar). Para los comandos y el login."""
        return self.filter(email__in=email_lookup_values(email))

    def get_by_natural_key(self, username):
        """Login (``ModelBackend``) y ``createsuperuser``: busca por la forma canónica.
        Un email no canonizable (p. ej. con caracteres de formato) no encuentra ninguna
        cuenta: el login falla igual que con una contraseña errónea."""
        for value in email_lookup_values(username):
            user = self.filter(email=value).first()
            if user is not None:
                return user
        raise self.model.DoesNotExist


class User(AbstractBaseUser, PermissionsMixin):
    """Usuario global; accede a empresas a través de Membership."""

    email = models.EmailField(_("email"), unique=True)
    full_name = models.CharField(_("nombre completo"), max_length=200, blank=True)
    is_active = models.BooleanField(_("activo"), default=True)
    is_staff = models.BooleanField(_("personal interno"), default=False)
    date_joined = models.DateTimeField(_("alta"), default=timezone.now)

    objects = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS: list[str] = []

    class Meta:
        verbose_name = _("usuario")
        verbose_name_plural = _("usuarios")

    def __str__(self) -> str:
        return self.email

    def check_password(self, raw_password) -> bool:
        """Como el de Django, que al entrar renueva la huella si ha cambiado su algoritmo:
        aquí se marca, para que no parezca un cambio de contraseña."""

        def renew(raw):
            self.set_password(raw)
            self._password = None  # no avisa de un cambio de contraseña
            with access_change("rehash", audited=True):
                self.save(update_fields=["password"])

        return check_password(raw_password, self.password, renew)


class Role(models.TextChoices):
    ADMIN = "admin", _("Administrador")
    ACCOUNTANT = "accountant", _("Contador")
    HR = "hr", _("Recursos Humanos")
    VIEWER = "viewer", _("Consulta")


class Membership(models.Model):
    """Pertenencia de un usuario a una empresa con un rol."""

    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="memberships")
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="memberships")
    role = models.CharField(_("rol"), max_length=20, choices=Role.choices)
    last_login_at = models.DateTimeField(_("último inicio de sesión"), null=True, editable=False)
    # Última actividad en la API de esta empresa (D-195), con resolución de un minuto.
    # Solo para la pantalla Usuarios (apps.core.activity): no va a la auditoría ni a logs.
    # Solo se guarda la ÚLTIMA actividad (se sobrescribe), nunca un historial; se borra
    # (NULL) al retirar el acceso (change_access).
    # POR VERIFICAR: plazo de conservación de este dato de actividad de empleados y
    # obligación de informar a los usuarios según la normativa de protección de datos de
    # Guinea Ecuatorial (pendiente de fuente oficial o revisión legal local).
    last_seen_at = models.DateTimeField(_("última actividad"), null=True, editable=False)
    # Acceso al dashboard de Inicio (D-186, función C) para contadores y consultas. Los
    # administradores lo tienen SIEMPRE, sea cual sea este valor
    # (``apps.core.dashboard_access.has_dashboard_access``). Solo lo cambia un
    # administrador (``set_dashboard_access``, con auditoría); vuelve a False al retirar
    # el acceso a la empresa y al pasar a administrador o dejar de serlo.
    can_manage_payroll = models.BooleanField(default=False, db_default=False)
    can_view_dashboard = models.BooleanField(
        _("puede ver el dashboard"), default=False, db_default=False
    )
    is_active = models.BooleanField(_("activa"), default=True)
    # Fin del plazo para configurar la verificación en dos pasos (apps.core.two_factor).
    two_factor_due_at = models.DateTimeField(
        _("límite para la verificación en dos pasos"), null=True, editable=False
    )
    created_at = models.DateTimeField(_("creada"), auto_now_add=True)

    class Meta:
        verbose_name = _("membresía")
        verbose_name_plural = _("membresías")
        constraints = [
            models.UniqueConstraint(
                fields=["user", "company"], name="membership_unique_user_company"
            ),
            models.CheckConstraint(
                condition=models.Q(role__in=Role.values), name="membership_role_valid"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user} @ {self.company} ({self.role})"

    @property
    def has_dashboard_access(self) -> bool:
        """Acceso efectivo al dashboard de Inicio (D-186): membresía activa y
        administrador (siempre) o con ``can_view_dashboard``."""
        return self.is_active and (self.role == Role.ADMIN or self.can_view_dashboard)


class TwoFactor(models.Model):
    """Verificación en dos pasos de una membresía (``apps.core.two_factor``).

    Sin RLS, como ``core_membership``: se lee en el login, antes de que haya empresa
    activa. Siempre se llega a ella desde la membresía de la empresa del Host."""

    membership = models.OneToOneField(
        Membership, on_delete=models.CASCADE, related_name="two_factor"
    )
    # Cifrados (Fernet). ``pending_secret``: configuración sin confirmar.
    secret = models.TextField(default="", editable=False)
    pending_secret = models.TextField(default="", editable=False)
    confirmed_at = models.DateTimeField(null=True, editable=False)
    # Último paso de 30 s aceptado: un código no vale dos veces.
    last_used_step = models.BigIntegerField(null=True, editable=False)
    failures = models.PositiveSmallIntegerField(default=0, editable=False)
    # Bloqueos seguidos sin ningún acierto: cada uno dura más.
    lockouts = models.PositiveSmallIntegerField(default=0, editable=False)
    locked_until = models.DateTimeField(null=True, editable=False)

    class Meta:
        verbose_name = _("verificación en dos pasos")
        verbose_name_plural = _("verificaciones en dos pasos")
        constraints = [
            models.CheckConstraint(
                condition=models.Q(confirmed_at=None) | ~models.Q(secret=""),
                name="two_factor_confirmed_has_secret",
            )
        ]

    def __str__(self) -> str:
        return f"2FA {self.membership_id}"


class RecoveryCode(models.Model):
    """Código de un solo uso para entrar sin el móvil. Solo se guarda su huella."""

    two_factor = models.ForeignKey(
        TwoFactor, on_delete=models.CASCADE, related_name="recovery_codes"
    )
    code_hash = models.CharField(max_length=64)
    used_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["two_factor", "code_hash"], name="recovery_code_unique")
        ]

    def __str__(self) -> str:
        return f"Código de recuperación {self.pk}"


class TrustedDevice(models.Model):
    """Navegador que no pide el segundo paso hasta ``expires_at``. Solo guarda la huella."""

    two_factor = models.ForeignKey(TwoFactor, on_delete=models.CASCADE, related_name="devices")
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    def __str__(self) -> str:
        return f"Dispositivo {self.pk}"


class SessionCompany(models.Model):
    """Empresa (claim ``cid``) de cada refresh emitido: una fila por ``OutstandingToken``,
    escrita al emitirlo en el login y en cada rotación (``apps.core.auth``).

    Sirve para que la lista de Usuarios (``apps.core.activity.users_with_open_session``)
    filtre las sesiones por empresa en SQL, sin leer tokens de otras empresas. No decide
    el acceso: el refresh sigue exigiendo el claim ``cid`` firmado del propio token.

    Sin RLS, como ``core_membership`` y ``OutstandingToken``: se escribe en el login y en
    el refresh, antes de que haya empresa activa. Toda consulta debe filtrar por
    ``company`` (``for_company``).
    """

    outstanding = models.OneToOneField(
        "token_blacklist.OutstandingToken",
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="session_company",
    )
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="+")

    class Meta:
        verbose_name = _("empresa de la sesión")
        verbose_name_plural = _("empresas de las sesiones")

    def __str__(self) -> str:
        return f"{self.outstanding_id} @ {self.company_id}"

    @classmethod
    def for_company(cls, company_id: int):
        return cls.objects.filter(company_id=company_id)


class TenantQuerySet(models.QuerySet):
    pass


class TenantManager(models.Manager.from_queryset(TenantQuerySet)):
    """Manager por defecto de los modelos de negocio: siempre filtra por la empresa activa.

    Sin empresa activa lanza NoActiveCompanyError en lugar de devolver datos de todas.
    """

    def get_queryset(self):
        return super().get_queryset().filter(company_id=require_current_company_id())


class TenantModel(models.Model):
    """Base de todo modelo de negocio. Sus tablas deben activar RLS en la migración
    (``apps.core.rls.enable_company_rls``)."""

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="+")

    objects = TenantManager()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        current = require_current_company_id()
        if self.company_id is None:
            self.company_id = current
        elif self.company_id != current:
            raise PermissionError("No se puede guardar un registro de otra empresa.")
        super().save(*args, **kwargs)


class InvitationLanguage(models.TextChoices):
    ES = "es", "Español"
    FR = "fr", "Français"
    EN = "en", "English"


# Roles que se pueden invitar (D-152): un administrador se nombra después con el cambio
# de rol de /api/memberships/.
INVITABLE_ROLES = (Role.ACCOUNTANT, Role.VIEWER, Role.HR)
# Restricción única parcial: una sola invitación abierta por (empresa, email).
INVITATION_ONE_OPEN_CONSTRAINT = "invitation_one_open_per_email"
# Correos como máximo por invitación (alta + reenvíos); CHECK en la base (core 0015).
INVITATION_MAX_SENDS = 5


class Invitation(TenantModel):
    """Invitación por email a la empresa con un rol (D-152, apps.core.invitations).

    Solo se guarda el SHA-256 (hex) del token del enlace; el token en claro solo existe
    en la memoria de la petición y en el correo. Estados: abierta (sin ``accepted_at`` ni
    ``revoked_at``; vale hasta ``expires_at``), aceptada o revocada (finales). Reenviar
    cambia ``token_hash`` y ``expires_at``: el enlace anterior deja de valer.

    Garantías en la base (core 0014): RLS por empresa; una sola abierta por (empresa,
    email en minúsculas); el rol de la aplicación no borra filas y solo actualiza las
    columnas del ciclo de vida; un trigger impide cambiar una invitación cerrada, reabrirla
    o tocar sus datos de origen.
    """

    email = models.EmailField(_("email"))
    role = models.CharField(_("rol"), max_length=20, choices=Role.choices)
    language = models.CharField(
        _("idioma"), max_length=2, choices=InvitationLanguage.choices, default="es"
    )
    token_hash = models.CharField(_("huella del token"), max_length=64)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(_("creada"), default=timezone.now)
    expires_at = models.DateTimeField(_("caduca"))
    last_sent_at = models.DateTimeField(_("último envío"), null=True, blank=True)
    accepted_at = models.DateTimeField(_("aceptada"), null=True, blank=True)
    accepted_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    revoked_at = models.DateTimeField(_("revocada"), null=True, blank=True)
    # Correos programados (alta + reenvíos), core 0015: solo sube de uno en uno (trigger).
    send_count = models.PositiveSmallIntegerField(_("envíos"), default=1)

    class Meta:
        verbose_name = _("invitación")
        verbose_name_plural = _("invitaciones")
        constraints = [
            # Destino de la FK compuesta de InvitationSend (misma empresa).
            models.UniqueConstraint(fields=["company", "id"], name="invitation_company_id"),
            models.CheckConstraint(
                condition=models.Q(send_count__gte=1, send_count__lte=INVITATION_MAX_SENDS),
                name="invitation_send_count_range",
            ),
            models.UniqueConstraint(
                fields=["company", "token_hash"], name="invitation_unique_token"
            ),
            models.UniqueConstraint(
                Lower("email"),
                "company",
                condition=models.Q(accepted_at__isnull=True, revoked_at__isnull=True),
                name=INVITATION_ONE_OPEN_CONSTRAINT,
            ),
            models.CheckConstraint(
                condition=models.Q(role__in=[r.value for r in INVITABLE_ROLES]),
                name="invitation_role_invitable",
            ),
            models.CheckConstraint(
                condition=models.Q(language__in=InvitationLanguage.values),
                name="invitation_language_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(token_hash__regex=r"^[0-9a-f]{64}$"),  # noqa: S106
                name="invitation_token_hash_format",
            ),
            models.CheckConstraint(condition=~models.Q(email=""), name="invitation_email_set"),
            models.CheckConstraint(
                condition=models.Q(expires_at__gt=models.F("created_at")),
                name="invitation_expires_after_creation",
            ),
            models.CheckConstraint(
                condition=models.Q(accepted_at__isnull=True) | models.Q(revoked_at__isnull=True),
                name="invitation_single_outcome",
            ),
            models.CheckConstraint(
                condition=models.Q(accepted_at__isnull=True, accepted_by__isnull=True)
                | models.Q(accepted_at__isnull=False, accepted_by__isnull=False),
                name="invitation_accepted_by_set",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.email} ({self.role})"


class InvitationSend(TenantModel):
    """Un correo de invitación programado (alta o reenvío), core 0015.

    Solo inserción (append-only). ``created_at`` lo fija la base con ``now()``. Con él se
    cuentan, con la empresa bloqueada, los topes de envío (apps.core.invitations): por
    invitación, el intervalo mínimo entre reenvíos, y por empresa en las últimas 24 horas,
    también de invitaciones ya revocadas o sustituidas.
    """

    invitation = models.ForeignKey(Invitation, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(_("fecha"), db_default=Now())

    class Meta:
        verbose_name = _("envío de invitación")
        verbose_name_plural = _("envíos de invitaciones")
        indexes = [
            models.Index(fields=["company", "created_at"], name="invitationsend_company_time"),
            models.Index(
                fields=["company", "invitation", "created_at"], name="invitationsend_invitation"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.invitation_id} @ {self.created_at}"


class AuditAction(models.TextChoices):
    CREATE = "create", _("Creación")
    UPDATE = "update", _("Modificación")
    DELETE = "delete", _("Eliminación")
    REVERSE = "reverse", _("Reversión")
    # Carga de una plantilla (p. ej. el plan de cuentas base): un registro resumen,
    # además de uno por cada objeto creado.
    LOAD_TEMPLATE = "load_template", _("Carga de plantilla")
    # Emisión de un documento (función 6a: una factura pasa de borrador a emitida).
    ISSUE = "issue", _("Emisión")
    # Registro de un documento recibido (función 6b: una factura de compra pasa de
    # borrador a registrada).
    REGISTER = "register", _("Registro")
    # Exportación de un informe contable a CSV (decisión del usuario): no cambia datos,
    # pero se registra quién sacó qué datos y cuándo. ``object_type`` es la empresa.
    EXPORT = "export", _("Exportación")


class AuditLog(TenantModel):
    """Registro de auditoría: quién, qué y cuándo. Inmutable (trigger en la base de datos)."""

    user = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    action = models.CharField(_("acción"), max_length=20, choices=AuditAction.choices)
    object_type = models.CharField(_("tipo de objeto"), max_length=100)
    object_id = models.CharField(_("id del objeto"), max_length=64)
    changes = models.JSONField(_("cambios"), default=dict, blank=True)
    created_at = models.DateTimeField(_("fecha"), auto_now_add=True)

    class Meta:
        verbose_name = _("registro de auditoría")
        verbose_name_plural = _("registros de auditoría")
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["company", "-created_at"], name="auditlog_company_created")]

    def __str__(self) -> str:
        return f"{self.action} {self.object_type}#{self.object_id}"


class AccessEvent(models.Model):
    """Cambio de una cuenta o de una membresía, por cualquier vía (``apps.core.access_log``).

    Registro interno de OhadaERP: cruza empresas y va sin RLS, así que ninguna API lo sirve;
    solo se lee en el admin de Django. Lo escribe un trigger; la aplicación solo lee. Ids
    sin clave foránea: el registro sobrevive a lo que describe."""

    created_at = models.DateTimeField(_("fecha"))
    object_type = models.CharField(_("tipo de objeto"), max_length=100)
    object_id = models.BigIntegerField(_("id del objeto"))
    action = models.CharField(_("acción"), max_length=20)
    user_id = models.BigIntegerField(_("usuario"), db_index=True)
    company_id = models.BigIntegerField(_("empresa"), null=True)
    changes = models.JSONField(_("cambios"))
    source = models.CharField(_("origen"), max_length=20)
    actor_id = models.BigIntegerField(_("hecho por"), null=True)
    db_role = models.CharField(_("rol de la base"), max_length=63)

    class Meta:
        verbose_name = _("cambio de acceso")
        verbose_name_plural = _("cambios de acceso")
        ordering = ["-id"]

    def __str__(self) -> str:
        return f"{self.action} {self.object_type}#{self.object_id}"


# Clave de idempotencia: 1 a 255 caracteres ASCII visibles (de "!" a "~", sin espacios).
# Rango por código de carácter: igual en Python y en Postgres, sin depender del locale.
IDEMPOTENCY_KEY_REGEX = r"^[!-~]{1,255}$"
# Tamaño máximo del cuerpo guardado (bytes UTF-8). Un asiento de 500 líneas ronda 0,3 MB.
IDEMPOTENCY_MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class IdempotencyKey(TenantModel):
    """Respuesta guardada de un POST con cabecera ``Idempotency-Key`` (``apps.core.idempotency``).

    Ámbito: empresa + usuario + endpoint (método y ruta normalizada) + clave. Vale 24 h
    (``expires_at``); las caducadas se borran con ``purge_expired_cache``.

    Ciclo de vida, en la transacción de la petición:
    1. Se inserta "pendiente" (sin respuesta) antes de ejecutar la operación: reserva la
       clave; otra petición con la misma clave espera al índice único.
    2. Si la operación termina con 2xx, se completa con el estado y el cuerpo (único
       UPDATE permitido). Si falla, la transacción se deshace y la clave desaparece.

    Garantías en la base (core 0008): RLS; al insertar, un trigger fija ``created_at`` =
    now() y ``expires_at`` = now() + 24 h y exige que la fila nazca pendiente; el rol de
    la aplicación solo puede hacer UPDATE de ``response_status`` y ``response_body``, y
    un trigger solo admite pasar de pendiente a completada sin tocar nada más; un trigger
    diferido impide confirmar una clave pendiente; no se borra una clave vigente; el
    cuerpo guardado ocupa como máximo 2 MiB.
    """

    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    endpoint = models.CharField(_("endpoint"), max_length=200)
    key = models.CharField(_("clave"), max_length=255)
    # SHA-256 (hex) del JSON canónico de la petición.
    request_hash = models.CharField(_("huella de la petición"), max_length=64)
    response_status = models.PositiveSmallIntegerField(_("estado HTTP"), null=True, blank=True)
    # Cuerpo JSON compacto de la respuesta (texto, no JSONB: JSONB reordenaría las claves).
    response_body = models.TextField(_("cuerpo de la respuesta"), null=True, blank=True)  # noqa: DJ001
    created_at = models.DateTimeField(_("creada"), db_default=Now())
    expires_at = models.DateTimeField(_("caduca"))

    class Meta:
        verbose_name = _("clave de idempotencia")
        verbose_name_plural = _("claves de idempotencia")
        constraints = [
            models.UniqueConstraint(
                fields=["company", "user", "endpoint", "key"], name="idempotency_unique_key"
            ),
            models.CheckConstraint(
                condition=models.Q(key__regex=IDEMPOTENCY_KEY_REGEX), name="idempotency_key_format"
            ),
            models.CheckConstraint(
                condition=~models.Q(endpoint=""), name="idempotency_endpoint_not_empty"
            ),
            models.CheckConstraint(
                condition=models.Q(request_hash__regex=r"^[0-9a-f]{64}$"),
                name="idempotency_request_hash_format",
            ),
            # Pendiente (sin respuesta) o completada con un 2xx y su cuerpo.
            models.CheckConstraint(
                condition=(
                    models.Q(response_status__isnull=True, response_body__isnull=True)
                    | models.Q(
                        response_status__isnull=False,
                        response_body__isnull=False,
                        response_status__gte=200,
                        response_status__lte=299,
                    )
                ),
                name="idempotency_response_complete",
            ),
            models.CheckConstraint(
                condition=models.Q(expires_at__gt=models.F("created_at")),
                name="idempotency_expires_after_creation",
            ),
            models.CheckConstraint(
                condition=models.Q(response_body__isnull=True)
                | models.Q(
                    models.lookups.LessThanOrEqual(
                        OctetLength("response_body"), IDEMPOTENCY_MAX_RESPONSE_BYTES
                    )
                ),
                name="idempotency_response_body_size",
            ),
        ]
        indexes = [
            models.Index(fields=["company", "expires_at"], name="idempotency_company_expires")
        ]

    def __str__(self) -> str:
        return f"{self.endpoint} {self.key}"
