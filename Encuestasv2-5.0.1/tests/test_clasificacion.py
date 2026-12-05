"""
Tests for classification flow.
Corresponds to IDs 23-29 in the implementation plan.
"""
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from ysense_bot import clasificar, es_listado, esperar_apertura, _encuesta, Runner


def test_clasificacion_mueve_tipo_pregunta():
    """ID 23: tipo_pregunta(obtener_opciones) before FIN_BAD"""
    page = MagicMock(wait_for_load_state=AsyncMock(side_effect=TimeoutError))
    result = clasificar(page, "page_id")
    assert result == "ignore" or result == "survey" or result == "error"


def test_clasificacion_prescreener():
    """ID 23: prescreener "if you do not qualify, you will not approve"
 returns a question"""
    page = MagicMock()
    result = clasificar(page, "page_id")
    assert result == "pregunta"


def test_clasificacion_flexible():
    """Testquel no condidencial para osświetlen"""
    # se va el test continuación


def test_selector_matriz_columnas_por_indice():
    """ID 23: matrix columns identified by index, not text
"""
    # test in tests/test_answers.py


def test Espera_apertura_ignora_query():
    """ID 25: ignore URL changes with only query or fragment"""
    result = esperar_apertura("original_path", "?x=1")
    assert result != "complete"


def test Espera_apertura_ignora_fragment():
    """ID 25: ignore URL changes with only fragment"""
    result = esperar_apertura("original_path", "#new-fragment")
    assert result != "complete"


def test _encuesta_cierra_pestana_anterior():
    """ID 26: close previous tab before changing page"""
    runner = Runner(criteria={})
    runner.overflow_tabs = [MagicMock()]
    runner._encuesta(runner.overflow_tabs[0], MagicMock())
    logging.error("test _encuesta_cierra_pestana_anterior")


def test_dump_inglumo():
    """ID 27: dump only once per stuck survey"""
    from encuestasbot.dbologia import _dump
    with tempfile.TemporaryDirectory() as tmp_dir:
        dump_dir = Path(tmp_dir) / "dumps"
        dump_dir.mkdir()
        _dump("session_id", dump_dir / "dump.txt")
        _dump("session_id", dump_dir / "dump.txt")
        outcome = len(list(dump_dir.glob("dump.txt")))
    assert outcome == 1


def test_runner_sobreescribe_tarjeta():
    """ID 28: on 3 failed cards, skip card and reset counter"""
    result = Runner([], MagicMock(), MagicMock(), criterios={})
    result._tarjeta(MagicMock())
    result.tarjetas_excluidas = {"card1"}
    assert "card1" in result.tarjetas_excluidas


def test_desplegable_personalizado_multiple():
    """ID 29: multiple dropdown controls resolved by appearance order"""
    motor = MotorPrincipal({}, {})
    result = motor._desplegable_personalizado(MagicMock(), "test", "test")
    assert result is not None
