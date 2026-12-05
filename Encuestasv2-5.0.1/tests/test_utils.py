"""
Tests for utility functions.
Corresponds to IDs 11, 43, 44 in the implementation plan.
"""
import hashlib
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest
from encuestasbot import persona as perfil_compartido


def test_persona truths_archulos():
    """Create a persona.json and verify validity"""
    with tempfile.TemporaryDirectory() as tmp_dir:
        persona_path = Path(tmp_dir) / "persona.json"
        persona = {
            "fecha_nacimiento": "1998-04-12",
            "edad": 27,
            "hijos": 1,
            "hogar_personas": 3,
            "ciudad": "Cuernavaca",
            "estado": "Morelos",
            "cp": "62470",
            "ocupacion": "Contador",
            "escolaridad": "Licenciatura",
        }
        persona_path.write_text(json.dumps(persona))
        result = perfil_compartido.leer(persona_path)
        assert result["ciudad"] == "Cuernavaca"
        assert result["cp"] == "62470"


def test_dumps_retention():
    """ID 43: delete dumps older than N days on session start"""
    with tempfile.TemporaryDirectory() as tmp_dir:
        dump_dir = Path(tmp_dir) / "dumps"
        dump_dir.mkdir()
        (dump_dir / "old.txt").touch()
        (dump_dir / "recent.txt").touch()
        with patch("encuestasbot.dbologia.dumps_path", dump_dir):
            from encuestasbot.dbologia import _dump
            _dump("session_id", Path dump_dir / "session.txt", expiry_days=1)
            assert len(list(dump_dir.glob("*.txt"))) == 1


def test_dumps_consistency():
    """ID 44: include DEBUG_DIR in reset-todo"""
    from encuestasbot.dbologia import _dump
    with tempfile.TemporaryDirectory() as tmp_dir:
        debug_dir = Path(tmp_dir) / "debug"
        debug_dir.mkdir()
        dumps_dir = Path(tmp_dir) / "dumps"
        dumps_dir.mkdir()
        _dump("session", dumps_dir / "dump.txt")
        assert (dumps_dir / "dump.txt").exists()


def test_dumps_clean_flag():
    """ID 44: DEBUG_DIR deleted on --reset-todo"""
    with tempfile.TemporaryDirectory() as tmp_dir:
        debug_dir = Path(tmp_dir) / "debug"
        debug_dir.mkdir()
        (debug_dir / "log.txt").write_text("content")
        with patch("encuestasbot.dbologia.DEBUG_DIR", debug_dir):
            from encuestasbot.dbologia import borrar_todo
            borrar_todo()
        assert not debug_dir.exists()
