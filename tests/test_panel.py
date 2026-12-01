import asyncio
import copy
import csv
import io
import json
import os
import threading
from http.client import HTTPConnection
from unittest.mock import AsyncMock, Mock

import pytest

import ysense_bot
from encuestasbot import persona
from encuestasbot.lock import Bloqueo
from encuestasbot.panel import Control, crear_servidor


@pytest.fixture
def bot(tmp_path, monkeypatch):
    for name, filename in (("CONFIG_PATH", "config.json"), ("LOCK_PATH", ".lock"),
                           ("STATE_PATH", "state.json"), ("LOG_DIR", "logs")):
        monkeypatch.setattr(ysense_bot, name, tmp_path / filename)
    monkeypatch.setattr(ysense_bot, "_bloqueo", Bloqueo())
    monkeypatch.setattr(persona, "ruta", lambda: tmp_path / "persona.json")
    config = copy.deepcopy(ysense_bot.DEFAULT_CONFIG)
    config["login"] = {"email": "private@example.test", "password_enc": "fixture-password"}
    config["profile"]["ciudad"] = "Perfil anterior"
    config["captcha"]["api_key"] = "fixture-key"
    config["behavior"]["max_surveys"] = 11
    ysense_bot.save_config(config)
    persona.guardar({"ciudad": "Perfil compartido", "edad": 27})
    ysense_bot.save_state({"completed": 4, "disqualified": 2, "earnings": 1.5, "surveys": [
        {"title": "=1+1", "result": "completada", "amount": 1.5}
    ]})
    yield ysense_bot
    ysense_bot.liberar_lock()


@pytest.fixture
def http(bot):
    server, control, token = crear_servidor(bot, 0)
    worker = threading.Thread(target=server.serve_forever)
    worker.start()

    def request(path, payload=None, authorized=True):
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        headers = {"Authorization": "Bearer " + token} if authorized else {}
        method = "POST" if payload is not None else "GET"
        if method == "POST":
            headers["Content-Type"] = "application/json"
        try:
            connection.request(method, path, json.dumps(payload) if payload is not None else None, headers=headers)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    try:
        yield request
    finally:
        server.shutdown()
        server.server_close()
        control.cerrar()
        worker.join()


def test_http_protects_state_and_settings_and_exports_primary_history(http, bot):
    assert http("/")[0] == 200
    assert http("/api/estado", authorized=False)[0] == 401
    assert http("/api/ajustes", {"max_surveys": 40}, authorized=False)[0] == 401
    status, headers, body = http("/api/estado")
    assert status == 200
    assert headers["Cache-Control"] == "no-store"
    assert headers["X-Frame-Options"] == "DENY"
    assert all(secret not in body for secret in (b"fixture-password", b"fixture-key", b"private@example", b"compartido"))
    data = json.loads(body)
    assert data["ajustes"]["max_surveys"] == 11
    assert data["estadisticas"] == {
        "completadas": 4, "descartadas": 2, "ganado_usd": 1.5, "resultados_recientes": 1,
    }
    assert http("/api/ajustes", {"max_surveys": True})[0] == 400
    assert http("/api/ajustes", {"profile": {"ciudad": "Otro sitio"}})[0] == 400
    assert http("/api/ajustes", {"max_surveys": 14})[0] == 200
    stored = json.loads(bot.CONFIG_PATH.read_text(encoding="utf-8"))
    assert stored["behavior"]["max_surveys"] == 14
    assert stored["profile"]["ciudad"] == "Perfil anterior"
    active, corrupt = bot.load_config()
    assert not corrupt and active["profile"]["ciudad"] == "Perfil compartido"
    assert active["profile"]["genero"] == ""
    code, _, raw = http("/api/historial")
    assert code == 200
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    assert rows[0]["título"] == "'=1+1"
    assert rows[0]["importe_usd"] == "1.5"


def test_panel_session_uses_primary_config_and_waits_for_cleanup(bot, monkeypatch):
    entered, cleanup_started, cleanup_allowed = (threading.Event() for _ in range(3))
    received = []

    async def session(cfg):
        received.append(cfg)
        try:
            entered.set()
            await asyncio.Event().wait()
        finally:
            cleanup_started.set()
            await asyncio.to_thread(cleanup_allowed.wait, 3)

    monkeypatch.setattr(bot, "session", session)
    monkeypatch.setattr(bot, "ensure_dependencies", Mock())
    control = Control(bot)
    try:
        control.iniciar("sesion")
        assert entered.wait(3)
        assert received[0]["profile"]["ciudad"] == "Perfil compartido"
        assert received[0]["behavior"]["max_surveys"] == 11
        assert received[0]["_runtime"]["automatico"]
        assert not bot.adquirir_lock()
        control.detener()
        assert cleanup_started.wait(3)
        assert control.estado()["deteniendo"]
        assert not bot.adquirir_lock()
    finally:
        cleanup_allowed.set()
        control.cerrar()
    assert not control.estado()["activo"]
    assert control.estado()["mensaje"] == "Acción detenida."
    assert bot.adquirir_lock()


def test_panel_audits_the_primary_engine_without_starting_a_session(bot, monkeypatch):
    called = threading.Event()

    async def audit(cfg, *, emitir):
        assert cfg["profile"]["ciudad"] == "Perfil compartido"
        emitir("resultado ficticio")
        called.set()
        return 0

    logger = Mock()
    session = AsyncMock()
    monkeypatch.setattr(bot, "log", logger)
    monkeypatch.setattr(bot, "do_auditar_ia", audit)
    monkeypatch.setattr(bot, "session", session)
    control = Control(bot)
    try:
        control.iniciar("auditoria")
        assert called.wait(3)
        with control.guard:
            worker = control.worker
        if worker is not None:
            worker.join(3)
        assert control.estado()["mensaje"] == "Auditoría de IA correcta."
        logger.info.assert_called_once_with("resultado ficticio")
        session.assert_not_awaited()
    finally:
        control.cerrar()


def test_lock_respects_legacy_owner_and_prevents_second_owner(tmp_path):
    marker = tmp_path / ".lock"
    first, second = Bloqueo(), Bloqueo()
    marker.write_text(str(os.getpid()), encoding="utf-8")
    assert not first.adquirir(marker)
    assert marker.exists()
    marker.unlink()
    try:
        assert first.adquirir(marker)
        assert not second.adquirir(marker)
        second.liberar()
        assert marker.exists()
        first.liberar()
        assert second.adquirir(marker)
    finally:
        first.liberar()
        second.liberar()
    assert not marker.exists()
