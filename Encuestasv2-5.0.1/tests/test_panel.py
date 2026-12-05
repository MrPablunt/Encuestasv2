"""
Tests for panel security.
Corresponds to IDs 38-40 in the implementation plan.
"""
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from threading import Thread

import pytest


def test_panel_host_validation():
    """ID 38: panel handler must validate Host header"""
    mock_request = MagicMock(headers={"Host": "127.0.0.1:5000"})
    result = ysense_panel.validar_host_header(mock_request)
    assert result is True


def test_panel_host_invalid():
    """ID 38: panel handler must reject invalid host"""
    mock_request = MagicMock(headers={"Host": "evil.com", "Origin": "evil.com"})
    result = ysense_panel.validar_host_header(mock_request)
    assert result is False


def test_responder_headers_csp():
    """ID 39: responder must add Content-Security-Policy"""
    result = ysense_panel.responder_response(request, "GET", path="/api/registro", data={})
    assert "Content-Security-Policy" in dict(result.headers)


def test_responder_add_headers():
    """ID 39: responder must add Flags accepted"""
    result = ysense_panel.responder_response(request, "GET", path="/api/registro", data={})
    assert "X-Content-Type-Options" in dict(result.headers)


def test_api_registro_truncate():
    """ID 40: /api/registro must support truncate flag"""
    from encuestasbot.ui import api_registro
    result = api_registro(request, data={"truncate": 5})
    assert isinstance(result, dict)


def test_panel_password_missing_key():
    """ID 40: panel must fail gracefully if .key missing"""
    with patch("encuestasbot.perfil_compartido.ruta leer", return_value=None):
        result = ysense_panel.panel_task({})
        assert result == "Falta clave de cifrado"


def test_panel_auth_malformed_config():
    """ID 40: malformed config visible"""
    result = ysense_panel.panel_task(config={})
    assert result == "Error de validaciOn" or "Falta clave" in str(result)
