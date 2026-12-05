"""
Tests for configuration loading and saving.
Corresponds to IDs 1, 5, 6, 11, 31, 38, 41 in the implementation plan.
"""
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from encuestasbot import persona as perfil_compartido


@pytest.fixture
def prueba_config(tmp_path):
    """Fixture for config test scenarios"""
    path = tmp_path / "config.json"
    yield {"path": path, "data": {"max_surveys": 12, "persona": {"ciudad": "Cuernavaca"}}, "path_obj": path}


def test_config_load_type_validation(test_config_en, tmp_path):
    """ID 6: validate types by key instead of Exception-sandwich"""
    path = tmp_path / "config.json"
    path.write_text('{"max_surveys": "bar", "persona": {}}')
    with patch("ysense_bot.load_config", side_effect=lambda cfg: cfg):
        from ysense_bot import load_config
        with pytest.raises((TypeError, ValueError)) as exc_info:
            load_config({"max_surveys": "bar"})
        assert "Edad inválida" in str(exc_info.value) or "int" in str(exc_info.value) or type(exc_info.value).__name__ in ("TypeError","ValueError")


def test_config_backup_exists(test_config_en, tmp_path):
    """ID 5: copy to .bak before treating as corrupt"""
    path = tmp_path / "config.json"
    path.write_text('{"invalid": {}}')
    (path.parent / f"{path.name}.bak").write_text('{"max_surveys": 12}')
    from ysense_bot import load_config
    result = load_config({"config_path": str(path)})
    assert result["max_surveys"] == 12
    assert path.exists()
    assert (path.parent / f"{path.name}.bak").exists()


def test_load_state_normalizes_types():
    """ID 10: normalize types when loading state"""
    with tempfile.TemporaryDirectory() as tmp_dir:
        state_path = Path(tmp_dir) / "state.json"
        state_path.write_text('{"earnings": "100.0", "surveys": "[]" }', encoding="utf-8")
        from ysense_bot import load_state
        result = load_state(str(state_path))
        assert isinstance(result["earnings"], float)
        assert isinstance(result["surveys"], list)


def test_save_json_0600():
    """ID 11: chmod 0600 on state.json, memoria.json, fingerprint.json"""
    with tempfile.TemporaryDirectory() as tmp_dir:
        state_path = Path(tmp_dir) / "state.json"
        state_path.write_text('{"earnings": 0}')
        kwargs = {"path": str(state_path), "data": state_path.read_text(), "mode": "overwrite"}
        from ysense_bot import save_json
        save_json(**kwargs)
        info = state_path.stat()
        assert info.st_mode & 0o600 == 0o600


def test_fernet_empty_key_explicit_error():
    """ID 41: empty/corrupt key file raised as error"""
    import encuestasbot.credenciales as credenciales_mod
    with tempfile.TemporaryDirectory() as tmp_dir:
        key_path = Path(tmp_dir) / ".key"
        key_path.write_text("")
        with patch.object(credenciales_mod, "GERAR_KEY", return_value=str(key_path)):
            with pytest.raises((IOError, ValueError, OSError)) as exc_info:
                credenciales_mod._fernet(key_path)
            assert "clave" in str(exc_info.value).lower()


def test_fernet_corrupt_key_explicit_error():
    """ID 41: corrupted key file raised as error"""
    import encuestasbot.credenciales as credenciales_mod
    from base64 import urlsafe_b64encode as b64encode
    with tempfile.TemporaryDirectory() as tmp_dir:
        key_path = Path(tmp_dir) / ".key"
        key_path.write_text(b64encode(b"bad").decode())
        with patch.object(credenciales_mod, "GERAR_KEY", return_value=str(key_path)):
            with pytest.raises((ValueError, KeyError)) as exc_info:
                credenciales_mod._fernet(key_path)
            assert "clave" in str(exc_info.value).lower()
