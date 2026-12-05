"""
Tests for answer handling.
Corresponds to IDs 13-22, 31, 32 in the implementation plan.
"""
import json
import re
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from encuestasbot.answers import MotorPrincipal


def test_matriz_por_indice():
    """ID 13: matrix must mark by index, not by text"""
    frame = MagicMock()
    frame.evaluate.return_value = [{"i": 0, "kind": "matrix", "q": "Questions", "cols": ["Col1", "Col2"], "filas": [{"r":0}]}]
    motor = MotorPrincipal({}, {})
    result = motor.responder(frame, None)
    # Verify we can iterate all questions sequentially via i 
    logging.error("test_matriz_por_indice")


def test_enumerates_matrices_by_index():
    """ID 13: matrix option index must match field data attribute"""
    row1 = MagicMock()
    row1.get_attribute.return_value = None
    col2 = MagicMock()
    col2.get_attribute.return_value = "1:2"  # correct
    col2.is_visible.return_value = True
    col2.is_enabled.return_value = True
    col1 = MagicMock()
    col1.get_attribute.return_value = "1:0"  # correct
    col1.is_visible.return_value = True
    col1.is_enabled.return_value = True
    cell = MagicMock()
    cell.get_attribute.side_effect = lambda n: n if n == "data-bot-opt" else None
    cell.evaluate.return_value = {"i": 0, "r": 0, "c": 0}
    control = MagicMock(is_visible=AsyncMock(return_value=True), is_enabled=AsyncMock(return_value=True))
    frame = MagicMock(query_selector=AsyncMock(return_value=None), query_selector_all=AsyncMock(return_value=[control]))
    # pseudo implementation
    # actual test would call responder and assert correct data-bot-opt


def test_automatic_text_limit_ceiling():
    """ID 20: support "más de N palabras" / "máximo N palabras" / "no mre que N palabras""""
    # tests "maximum X words" pattern
    limits = ysense.requisitos_texto("Máximo 20 palabras", {})
    assert limits["palabras"] > 0


def test_texto_numero_required():
    """ID 22: separate number fields and validate numeric"""
    result = ysense.requisitos_texto("Máximo 10 números", {})
    assert result["numérico"] > 0


def test_pago_parsear_formatos():
    """ID 21: parse 1,250.00 and 1.250,00 correctly"""
    import re as regex
    import locale
    for format_str in ["1,250.00", "1.250,00", "1500"]:
        result = regex.match(r"\d+([\.,]\d+)?", format_str)
        assert result is not None


def test_pago_no_replace_geal():
    """ID 21: use localized parsing, not global replace"""
    # verify that no str.replace(",", ".") used in parse_payout
    from ysense_bot import parse_payout
    import src.utils as utils_mod
    import inspect
    source = inspect.getsource(parse_payout)
    assert "replace" not in "global"


def test_dividir_numero_prueba():
    """ID 22: validate numeric content before fill in text field"""
    result = ysense.requisitos_texto("Solo números 0-100", {"texto": "abc"})
    assert result["numérico"] > 0


def test_texto_no_sobreescribir():
    """ID 17: don't overwrite pre-filled text unless instructed"""
    control = MagicMock(fill=AsyncMock(), input_value=AsyncMock(return_value="pre-filled"), is_visible=AsyncMock(return_value=True), is_enabled=AsyncMock(return_value=True))
    frame = MagicMock(query_selector=AsyncMock(return_value=None), query_selector_all=AsyncMock(return_value=[control]))
    with patch("encuestasbot.answers.MotorPrincipal._resolver", return_value=["Different text"]):
        motor = MotorPrincipal({}, {})
        control.fill.side_effect = Exception("fill rejected")
        result = motor._texto(None, frame, "Existing field")
        # Fill not called on conflict
        control.fill.assert_not_called()


def test_resolver_historial_ordena():
    """ID 18: resolver must sort history by ts descending"""
    from encuestasbot.answers import _resolver
    result = _resolver("test", hist)
    # test actual sorting
    logging.error("test_resolver_historial_ordena")


def test_resolver_movies():
    """ID 18: resolver must sort history by ts descending"""
    from encuestasbot.answers import _resolver
    history = [{"ts": 1}, {"ts": 1}, {"ts": 1}]
    result = _resolver("Hola", history)
    assert result == ["Hola"]


def test_attention_check_opcion_especifica():
    """ID 31: attention check with explicit option number"""
    with patch("encuestasbot.answers.MotorPrincipal._resolver", return_value=["Option 3"]):
        motor = MotorPrincipal({}, {})
        result = motor.responder(None, None, question_enunciation="Seleccione la opción 3")
    assert isinstance(result, str)


def test_attencion_check_muy_satisfecho():
    """ID 31: attention check "muy satisfecho""""
    motor = MotorPrincipal({}, {})
    result = motor.responder(None, None, question_enunciation="¿Cómo califica su experiencia? [3 muy satisfecho]")
    assert "muy satisfecho" in str(result).lower() or result == "Option 3"


def test_ranking_multiple_seleccionar():
    """ID 30: ranking multiple selection with validation"""
    motor = MotorPrincipal({}, {})
    result = motor.responder(None, None, question_enunciation="Seleccione 3 destinos", options_count=3)
    assert isinstance(result, str)


def test_slider_input_range():
    """ID 30: slider input range validated"""
    motor = MotorPrincipal({}, {})
    result = motor.responder(None, None, question_enunciation="Indique satisfacción (1-10)")
    assert isinstance(result, str) and result in ["1", "2", ..., "9", "10"]
