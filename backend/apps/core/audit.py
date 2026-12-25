"""Servicio de auditoría (regla 6).

Formato único de ``changes`` (D-249):
- modificación, o versión nueva de un registro versionado: ``{"campo": [anterior, nuevo]}``,
  solo con los campos que cambian (``diff``);
- alta: ``{"campo": valor}`` (``snapshot``);
- borrado o anulación: copia completa.
Los textos libres (notas, motivos) no se guardan: solo se nombran en ``text_changed``
(D-064 para terceros, D-249 para nómina). Las claves de contexto (código, mes) se añaden
aparte y no llevan par.
"""

import datetime
from collections.abc import Iterable, Mapping
from decimal import Decimal

from django.db import models

from .models import AuditAction, AuditLog, User


def record(
    *,
    action: AuditAction | str,
    obj: models.Model,
    user: User | None,
    changes: dict | None = None,
) -> AuditLog:
    """Registra un cambio en la empresa activa. Debe llamarse en la misma transacción
    que el cambio, para que ambos se confirmen o se deshagan juntos."""
    return AuditLog.objects.create(
        user=user,
        action=action,
        object_type=obj._meta.label,
        object_id=str(obj.pk),
        changes=changes or {},
    )


def value(v):
    """Valor serializable en JSON: importes como texto, fechas ISO, modelos por id."""
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (datetime.date, datetime.datetime)):
        return v.isoformat()
    if isinstance(v, models.Model):
        return v.pk
    if isinstance(v, (list, tuple)):
        return [value(x) for x in v]
    return v


def _same(old, new) -> bool:
    return old == new or value(old) == value(new)


def snapshot(data: Mapping, *, text: Iterable[str] = ()) -> dict:
    """Alta: ``{campo: valor}``. Los textos libres no vacíos solo se nombran."""
    text = set(text)
    out = {k: value(v) for k, v in data.items() if k not in text}
    named = [k for k in data if k in text and data[k]]
    if named:
        out["text_changed"] = named
    return out


def diff(before: Mapping, after: Mapping, *, text: Iterable[str] = ()) -> dict:
    """Modificación: ``{campo: [anterior, nuevo]}`` de los campos de ``after`` que cambian.
    Los textos libres que cambian solo se nombran en ``text_changed``."""
    text = set(text)
    out, named = {}, []
    for key, new in after.items():
        old = before.get(key)
        if _same(old, new):
            continue
        if key in text:
            named.append(key)
        else:
            out[key] = [value(old), value(new)]
    if named:
        out["text_changed"] = named
    return out
