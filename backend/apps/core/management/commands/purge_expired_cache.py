"""Borra lo que ha caducado en la base de datos:

1. Las entradas caducadas de la caché en Postgres, en lotes independientes.
   Django también puede depurar la tabla cuando supera MAX_ENTRIES.
2. Las claves de idempotencia caducadas (``IdempotencyKey``, 24 h), empresa a empresa
   (una transacción por lote: la RLS solo deja ver las de la empresa activa). Una
   clave caducada ya no se usa aunque siga en la tabla (la petición que la reutiliza la
   borra antes de reservarla de nuevo); la purga solo evita que la tabla crezca.

Programarlo cada pocos minutos (cron hasta que haya cola de tareas, función 9).
"""

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connections, router
from django.utils import timezone
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken

from apps.core import idempotency
from apps.core.models import Company, IdempotencyKey
from apps.core.tenancy import company_context

CACHE_BATCH_SIZE = 5000


class Command(BaseCommand):
    help = "Borra las entradas caducadas de la caché y las claves de idempotencia caducadas."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Solo cuenta las entradas, claves y tokens caducados. No borra datos.",
        )

    def handle(self, *args, **options):
        table = settings.CACHES["default"]["LOCATION"]
        from django.core.cache import cache

        db = router.db_for_write(cache.cache_model_class)
        connection = connections[db]
        if options["dry_run"]:
            now = timezone.now()
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT count(*) FROM {connection.ops.quote_name(table)} WHERE expires < %s",  # noqa: S608
                    [now],
                )
                entries = cursor.fetchone()[0]
            keys = 0
            for company_id in Company.all_objects.values_list("pk", flat=True):
                with company_context(company_id):
                    keys += IdempotencyKey.objects.filter(expires_at__lte=now).count()
            tokens = OutstandingToken.objects.filter(expires_at__lte=now).count()
            self.stdout.write(f"Sin cambios. Caché caducada: {entries}. Claves caducadas: {keys}.")
            self.stdout.write(f"Tokens caducados (comando separado flushexpiredtokens): {tokens}.")
            return
        # En autocommit cada sentencia libera sus bloqueos al terminar el lote.
        # Un corte fijo impide que el proceso persiga nuevas caducidades.
        cutoff = timezone.now()
        quoted = connection.ops.quote_name(table)
        deleted = 0
        with connection.cursor() as cursor:
            while True:
                # Fijar el lote una vez. Una subconsulta IN puede reevaluarse
                # durante el DELETE y acabar seleccionando más filas que el límite.
                cursor.execute(
                    "WITH expired_batch AS MATERIALIZED ("  # noqa: S608
                    f"SELECT cache_key FROM {quoted} WHERE expires < %s "
                    "ORDER BY expires, cache_key LIMIT %s FOR UPDATE SKIP LOCKED) "
                    f"DELETE FROM {quoted} AS target USING expired_batch "
                    "WHERE target.cache_key = expired_batch.cache_key",
                    [cutoff, CACHE_BATCH_SIZE],
                )
                deleted += cursor.rowcount
                if cursor.rowcount < CACHE_BATCH_SIZE:
                    break
        self.stdout.write(f"Entradas caducadas borradas: {deleted}.")
        keys = idempotency.purge_expired()
        self.stdout.write(f"Claves de idempotencia caducadas borradas: {keys}.")
