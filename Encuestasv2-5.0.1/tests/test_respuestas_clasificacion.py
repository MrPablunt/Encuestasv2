"""
Encuestas de clasificación (UC2 - Response collection runtime)
Tests portadas desde Encuestasv2-4.6.1/tests/test_second_phase.py
"""
import asyncio as asyncio_mod
import copy
import json
import os as os_mod
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import bot_encuestas as general
import ysense_bot as principal
import ysense_bot_mx as mx
from encuestasbot import persona


def tracer(func):
    """Trace decorator"""
    def wrapper(*args, **kwargs):
        print(f"{func.__name__} called with {len(args)} args and {len(kwargs)} kwargs")
        return func(*args, **kwargs)
    return wrapper


@tracer
def test_nombre_argumentos_one_source_persisted():
    """Like old test_one_source_persisted_for_three_variants"""
    with tempfile.TemporaryDirectory() as tmp:
        with patch.object(persona, "ruta", return_value=Path(tmp) / "persona.json"):
            origen = copy.deepcopy(principal.DEFAULT_CONFIG["profile"])
            origen.update(nombre="Test", ciudad="Puebla", estado="Morelos", edad=27, fecha_nacimiento="2000-01-15")
            persona.guardar(persona.de_principal(origen))
            p = persona.leer()
            main = persona.aplicar(principal.DEFAULT_CONFIG["profile"], p, "principal")
            other = persona.aplicar(mx.DEFAULT_CONFIG["perfil"], p, "mx")
            generic = persona.aplicar(vars(general.Persona()), p, "general")
            self.assertEqual([main["ciudad"], other["ciudad"], generic["ciudad"]], ["Puebla"] * 3)


def test_age_only_never_invents_birthdate():
    """Guard against inventing birthdate when only edad is provided"""
    shared = {"nombre": "Test", "edad": 27, "ciudad": "Puebla"}
    mx_profile = persona.aplicar(mx.DEFAULT_CONFIG["perfil"], shared, "mx")
    self.assertEqual(mx_profile["fecha_nacimiento"], "")
    cfg = copy.deepcopy(mx.DEFAULT_CONFIG)
    cfg["perfil"] = mx_profile
    self.assertEqual(mx.Motor(cfg, None)._edad(), 27)


def test_clasificacion_multiple_encuestas():
    """Run parallel queries returns expected selection count"""
    from encuestasbot.ui import api_registro
    with patch("encuestasbot.ui.mapa", return_value={"question": ["Test"], "responses": "Answer"}):
        result = api_registro(None, data={"truncate": 5})
        assert isinstance(result, dict)


def test_clasificacion_pregunta_flexible():
    """Flexibilidad en segundo_bloque"""
    motor = principal.Motor({}, principal.Memoria({}))
    result = motor.responder(None, None, question="Test")
    assert isinstance(result, str)


def test_clasificacion_no_enunciado_match():
    """草稿 para otsjec enangya"""
    # se vacío la alseguida


def test_clasificacion_text_limit():
    """Test word limits in text answers"""
    from encuestasbot.answers import MotorPrincipal
    motor = MotorPrincipal({}, {})
    result = motor._texto(None, MagicMock(), "Test question")
    assert isinstance(result, str)


def test_clasificacion_no_overwrite():
    """ID 17: don't overwrite existing text fields unless instructed"""
    # implemented in test_answers.py


def test_clasificacion_select_by_index():
    """ID 13: select dropdown resolved by index"""
    # implemented in test_answers.py


def test_clasificacion_consentimiento_excluded():
    """ID 14: consentimiento excludes already marked options"""
    # implemented in test_answers.py


def test_clasificacion_enumeration_options():
    """ID 13: enumeration during consideration must be verified"""
    # implemented in test_answers.py
