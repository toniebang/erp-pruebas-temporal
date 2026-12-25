"""Archivos privados (justificantes de compra, documentos de empleados): validación,
almacenamiento y descarga. Los nombres originales nunca forman rutas.

Los modelos que los usan tienen ``company_id``, ``storage_key``, ``filename``,
``content_type``, ``size``, ``sha256``, ``created_at``, ``deleted_at`` y ``deleted_by``,
y deben estar en ``FILE_TABLES`` para entrar en las copias de seguridad."""

import hashlib
import os
from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.http import Http404, HttpResponse
from django.utils.http import content_disposition_header
from PIL import Image
from pypdf import PdfReader
from rest_framework.exceptions import ValidationError

from .text import has_control_chars, is_visually_blank

MAX_FILE_BYTES = 10 * 1024 * 1024
# Tablas con archivos: las lee ``backups`` para copiarlos.
FILE_TABLES = ("invoicing_purchaseinvoiceattachment", "payroll_employeedocument")
TYPES = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}


def validate_file(upload):
    if not upload or not 0 < upload.size <= MAX_FILE_BYTES:
        raise ValidationError({"attachment": "size"})
    name = upload.name
    mime = TYPES.get(Path(name).suffix.lower())
    if (
        not mime
        or len(name) > 180
        or has_control_chars(name)
        or is_visually_blank(Path(name).stem)
        or any(c in name for c in '/\\:*?"<>|')
    ):
        raise ValidationError({"attachment": "name"})
    data = upload.read(MAX_FILE_BYTES + 1)
    if len(data) != upload.size:
        raise ValidationError({"attachment": "size"})
    # Leer la estructura del documento, sin confiar en Content-Type ni en la extensión.
    try:
        if mime == "application/pdf":
            if not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
                raise ValueError
            reader = PdfReader(BytesIO(data), strict=True)
            if reader.is_encrypted or not reader.pages or reader.pages[0]["/Type"] != "/Page":
                raise ValueError
        else:
            fmt = "PNG" if mime == "image/png" else "JPEG"
            with Image.open(BytesIO(data), formats=[fmt]) as image:
                if image.width * image.height > 40_000_000 or getattr(image, "is_animated", False):
                    raise ValueError
                image.verify()
            with Image.open(BytesIO(data), formats=[fmt]) as image:
                image.load()
    except Exception as exc:
        # Los lectores pueden lanzar excepciones de bajo nivel con datos truncados.
        raise ValidationError({"attachment": "invalid"}) from exc
    return name, mime, data


def path_for(item):
    return Path(settings.PURCHASE_ATTACHMENT_ROOT) / str(item.company_id) / item.storage_key.hex


def metadata(item):
    return {
        "id": str(item.pk),
        "filename": item.filename,
        "size": item.size,
        "content_type": item.content_type,
        "created_at": item.created_at.isoformat(),
    }


def uploaded_file(request, extra=()):
    """El único archivo de una subida multipart, con el tamaño acotado antes de leerla."""
    # Límite previo a la lectura, con margen para la envoltura multipart.
    length = request.META.get("CONTENT_LENGTH", "")
    if not length.isdigit() or not 0 < int(length) <= MAX_FILE_BYTES + 65536:
        raise ValidationError({"attachment": "size"})
    if (
        set(request.data) != {"file", *extra}
        or any(len(request.data.getlist(key)) != 1 for key in request.data)
        or set(request.FILES) != {"file"}
    ):
        raise ValidationError({"attachment": "invalid"})
    return request.FILES["file"]


def stored_fields(name, mime, data):
    return dict(
        filename=name, content_type=mime, size=len(data), sha256=hashlib.sha256(data).hexdigest()
    )


def store(item, data):
    """Escribe el archivo de una fila recién creada, dentro de su transacción."""
    path = path_for(item)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    stream = path.open("xb")
    try:
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        path.unlink(missing_ok=True)
        raise


def download_response(item):
    try:
        data = path_for(item).read_bytes()
    except FileNotFoundError as exc:
        raise Http404 from exc
    if hashlib.sha256(data).hexdigest() != item.sha256:
        raise OSError("El contenido del adjunto no coincide con su huella.")
    response = HttpResponse(data, content_type=item.content_type)
    response["Content-Disposition"] = content_disposition_header(True, item.filename)
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox"
    return response
