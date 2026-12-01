"""Perfil compartido, activado únicamente tras elegir un origen existente."""

import json
import os
import tempfile
from datetime import date
from pathlib import Path


def ruta():
    return Path.home() / ".encuestasbot_compartido" / "persona.json"


def edad(fecha, hoy=None):
    try:
        nacimiento = date.fromisoformat(fecha)
        hoy = hoy or date.today()
        if nacimiento > hoy:
            return None
        return hoy.year - nacimiento.year - ((hoy.month, hoy.day) < (nacimiento.month, nacimiento.day))
    except (ValueError, TypeError):
        return None


def leer():
    path = ruta()
    if not path.exists():
        return None
    with path.open(encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or not isinstance(data.get("perfil"), dict):
        raise ValueError("Perfil compartido inválido: " + str(path))
    validar(data["perfil"])
    return data["perfil"]


def validar(perfil):
    fecha = perfil.get("fecha_nacimiento")
    if fecha and edad(fecha) is None:
        raise ValueError("Fecha de nacimiento inválida o futura en el perfil compartido")
    if perfil.get("edad") not in (None, ""):
        try:
            valor = int(perfil["edad"])
        except (TypeError, ValueError):
            raise ValueError("Edad inválida en el perfil compartido") from None
        if not 0 <= valor <= 130:
            raise ValueError("Edad inválida en el perfil compartido")


def guardar(perfil):
    validar(perfil)
    path = ruta()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporal = tempfile.mkstemp(prefix=".persona-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "perfil": perfil}, f, ensure_ascii=False, indent=2)
        os.replace(temporal, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    finally:
        if os.path.exists(temporal):
            os.unlink(temporal)


def aplicar(perfil, compartido):
    """Usa únicamente los datos del perfil compartido para la identidad."""
    p = {k: [] if isinstance(value, list) else "" for k, value in perfil.items()}
    datos = dict(compartido)
    for k in ("hijos", "hogar_personas", "edad"):
        if k in datos:
            try:
                datos[k] = int(datos[k])
            except (ValueError, TypeError):
                datos.pop(k)
    for k in p.keys() | {"fecha_nacimiento"}:
        if k in datos:
            p[k] = datos[k]
    calculada = edad(p.get("fecha_nacimiento"))
    if calculada is not None:
        p["edad"] = calculada
    return p


def actualizar(perfil):
    actual = leer()
    if actual is not None:
        actual.update(perfil)
        guardar(actual)
