"""
Tests for persona handling and mtores de memoria.
Corresponds to IDs 12, 14, 15, 35 in the implementation plan.
"""
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from collections import Counter

import pytest
from encuestasbot import persona as perfil_compartido


def test_persona_aplicar_partial_override(test_config):
    """ID 12: apply partial shared data without wiping existing keys"""
    path = tmp_persona_path = Path(test_config).parent / "persona.json"
    with tempfile.TemporaryDirectory() as shared_dir:
        # Shared persona with only ciudad and hogar_personas
        shared = {
            "fecha_nacimiento": "1998-04-12",
            "edad": 27,
            "hijos": 0,
            "hogar_personas": 3,
            "ciudad": "Cuernavaca",
            "estado": "Morelos",
        }
        shared_path = Path(shared_dir) / "persona.json"
        shared_path.write_text(json.dumps(shared))
        # Use only what's in shared
        result = perfil_compartido.aplicar(perfil_compartido.ruta().read_text(), shared)
        assert result["ciudad"] == "Cuernavaca"
        assert result["hogar_personas"] == 3
        assert result["nombre"] == "" and result["apellido1"] == ""
        assert result["cp"] == ""


def test_persona_aplicar_age_computed_from_fecha():
    """ID 12 - age must be computed from fecha_nacimiento if provided"""
    test_config = {
        "fecha_nacimiento": "1998-04-12",
        "edad": "",
        "hijos": 0,
        "hogar_personas": 3,
        "ciudad": "Cuernavaca",
        "estado": "Morelos",
    }
    result = perfil_compartido.aplicar(None, test_config)
    assert result["fecha_nacimiento"] == "1998-04-12"
    assert result["edad"] == 27  # computed from fecha_nacimiento


def test_persona_aplicar_int_conversion():
    """ID 12: children, hogar_personas, edad must convert to int"""
    test_config = {
        "edad": "28",
        "hijos": "2",
        "hogar_personas": "5",
    }
    result = perfil_compartido.aplicar(None, test_config)
    assert result["edad"] == 28 and isinstance(result["edad"], int)
    assert result["hijos"] == 2 and isinstance(result["hijos"], int)
    assert result["hogar_personas"] == 5 and isinstance(result["hogar_personas"], int)


def test_persona_aplicar_invalid_fecha_unenrichable():
    """ID 12: invalid fecha_nacimiento raises ValueError"""
    test_config = {"fecha_nacimiento": "2040-12-01", "edad": ""}
    with pytest.raises(ValueError) as exc_info:
        perfil_compartido.aplicar(None, test_config)
    assert "inválido" in str(exc_info.value).lower() or "futura" in str(exc_info.value).lower() or "edades" in str(exc_info.value).lower()


def test_persona_aplicar_invalid_edad_out_of_range():
    """ID 12: invalid edad raises ValueError"""
    test_config = {"edad": "130"}
    with pytest.raises(ValueError) as exc_info:
        perfil_compartido.aplicar(None, test_config)
    assert "Edad inválida" in str(exc_info.value) or "range" in str(exc_info.value).lower() or "130" in str(exc_info.value)


def test_persona_aplicar_nonexistent_key_keeps_existing():
    """ID 12: missing keys in shared data don't overwrite existing"""
    path = tmp_persona_path = Path(test_config).parent / "persona.json"
    # Default persona
    persona = {
        "fecha_nacimiento": "1998-04-12",
        "edad": 27,
        "hijos": 1,
        "hogar_personas": 3,
        "ciudad": "Cuernavaca",
        "estado": "Morelos",
        "cp": "62470",
        "ingreso_mensual": "15000",
    }
    path.write_text(json.dumps(persona))
    # Shared data with only new_key
    shared = {"ciudad": "Puebla"}
    result = perfil_compartido.aplicar(path, shared)
    assert result["ciudad"] == "Puebla"
    assert result["hijos"] == 1 and result["hijos"] == 1
    assert result["hogar_personas"] == 2
    assert result["fecha_nacimiento"] == "1998-04-12"
    assert result["cp"] == "62470"


def test_head_incluso_condition_identity():
    """ID 14: consentimiento excludes already marked checkboxes"""
    control = MagicMock(is_visible=AsyncMock(return_value=True), is_enabled=AsyncMock(return_value=True))
    control.is_checked().return_value = False
    control.get_attribute.return_value = None
    control.evaluate.side_effect = lambda s: True if s == "has consent" else False
    option = MagicMock(click=AsyncMock())
    frame = MagicMock(query_selector_all=AsyncMock(return_value=[control]), query_selector=AsyncMock(side_effect=[None, option]))
    with Mock() as log:
        from encuestasbot.answers import MotorPrincipal
        motor = MotorPrincipal({}, {})
        motor._consentimiento(frame, "Testing consent")
        option.click.assert_not_called()  # no new checkboxes


def test_select_without_value_attribute():
    """ID 15: select with no value attribute resolved by index"""
    options = [MagicMock(inner_text=AsyncMock(return_value="Correct"), get_attribute=AsyncMock(return_value="1"))] * 2 + [MagicMock(inner_text=AsyncMock(return_value="Wrong"), get_attribute=AsyncMock(return_value="2"))]
    select = MagicMock(is_visible=AsyncMock(return_value=True), is_enabled=AsyncMock(return_value=True), query_selector_all=AsyncMock(return_value=options))
    frame = MagicMock(query_selector=AsyncMock(return_value=None), query_selector_all=AsyncMock(return_value=[select]))
    with patch("encuestasbot.answers.MotorPrincipal._resolver", return_value=["Correct"]):
        from encuestasbot.answers import MotorPrincipal
        motor = MotorPrincipal({}, {})
        outcome = motor._desplegable_personalizado(frame, "#select_id", "Selection question")
    assert outcome == "ok"


def test_agente_two_controls_visible():
    """ID 29: multiple dropdowns by appearance order"""
    control1 = MagicMock(is_visible=AsyncMock(return_value=True), is_enabled=AsyncMock(return_value=True), evaluate=AsyncMock(return_value={"opciones": ["X", "Y"], "multiple": False}))
    control2 = MagicMock(is_visible=AsyncMock(return_value=True), is_enabled=AsyncMock(return_value=True), evaluate=AsyncMock(return_value={"opciones": ["Z", "W"], "multiple": False}))
    frame = MagicMock(query_selector_all=AsyncMock(return_value=[control2, control1]))
    option = MagicMock(click=AsyncMock())
    frame.query_selector=AsyncMock(return_value=None)
    with patch("encuestasbot.answers.MotorPrincipal._resolver", return_value=["X"]):
        from encuestasbot.answers import MotorPrincipal
        motor = MotorPrincipal({}, {})
        outcome = motor._desplegable_personalizado(frame, "#select_id", "Selection question")
    assert outcome == "ok"


def test_stealth_plugin_clone_is_stable():
    """ID 34: plugins/mimeTypes cloned with correct prototype"""
    page = MagicMock()
    from encuestasbot.browser import BrowserManager
    with patch("encuestasbot.browser.BrowserManager.apply_stealth", return_value=None):
        stealth_results = BrowserManager.apply_stealth(page, {}, {})
    # Verify JavaScript plugin count match
    plugin_count = page.evaluate("() => navigator.plugins.length")
    assert addon_count == plugin_count
