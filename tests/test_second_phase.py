import asyncio
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import ysense_bot as principal
from encuestasbot import persona


class PerfilCompartidoTest(unittest.TestCase):
    def test_age_birthday_leap_and_invalid(self):
        self.assertEqual(persona.edad("2000-02-29", date(2025, 2, 28)), 24)
        self.assertEqual(persona.edad("2000-02-29", date(2025, 3, 1)), 25)
        self.assertIsNone(persona.edad("2099-01-01", date(2025, 1, 1)))
        self.assertIsNone(persona.edad("fecha inválida"))

    def test_no_shared_file_is_created_on_read(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(persona, "ruta", return_value=Path(tmp) / "persona.json"):
            self.assertIsNone(persona.leer())
            persona.actualizar({"ciudad": "Puebla"})
            self.assertFalse(persona.ruta().exists())

    def test_cli_migrates_existing_profile_without_changing_old_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_dir = root / ".ysense_bot"
            cfg_dir.mkdir()
            profile = {"profile": {"ciudad": "Toluca", "edad": 30}}
            path = cfg_dir / "config.json"
            raw = json.dumps(profile, ensure_ascii=False)
            path.write_text(raw, encoding="utf-8")
            env = dict(os.environ, HOME=tmp, USERPROFILE=tmp)
            result = subprocess.run([sys.executable, "ysense_bot.py", "--compartir-perfil"], env=env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(path.read_text(encoding="utf-8"), raw)
            self.assertEqual(json.loads((root / ".encuestasbot_compartido" / "persona.json").read_text(encoding="utf-8"))["perfil"]["ciudad"], "Toluca")
            self.assertNotIn("genero", json.loads((root / ".encuestasbot_compartido" / "persona.json").read_text(encoding="utf-8"))["perfil"])
            again = subprocess.run([sys.executable, "ysense_bot.py", "--compartir-perfil"], env=env, text=True, capture_output=True)
            self.assertNotEqual(again.returncode, 0)


class ModelPromptTest(unittest.IsolatedAsyncioTestCase):
    async def test_missing_captcha_does_not_prove_success(self):
        cfg = copy.deepcopy(principal.DEFAULT_CONFIG)
        with patch.object(principal, "hay_token", new_callable=AsyncMock, return_value=False), \
             patch.object(principal, "detect_captcha", new_callable=AsyncMock, return_value=(None, None)):
            self.assertFalse(await principal.esperar_captcha(None, cfg))

    async def test_login_without_header_uses_body(self):
        page = MagicMock(url="https://example.test/dashboard", query_selector=AsyncMock(return_value=None),
                         inner_text=AsyncMock(return_value="Bienvenido a tu cuenta"))
        self.assertTrue(await principal.esta_logueado(page))
        page.inner_text.return_value = "Iniciar sesión"
        self.assertFalse(await principal.esta_logueado(page))

    async def test_automatic_review_allows_inference_but_requires_consistency(self):
        cfg = copy.deepcopy(principal.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        reply = MagicMock(status_code=200)
        reply.json.return_value = {"choices": [{"message": {"content": '{"valida":true}'}}]}
        client = MagicMock(post=AsyncMock(return_value=reply))
        context = MagicMock(__aenter__=AsyncMock(return_value=client), __aexit__=AsyncMock(return_value=False))
        fake = SimpleNamespace(AsyncClient=MagicMock(return_value=context), HTTPStatusError=RuntimeError,
                               TimeoutException=TimeoutError, RequestError=ConnectionError)
        with patch.dict("sys.modules", {"httpx": fake}):
            await principal.consultar_chatgpt(cfg, "¿Tiene radio?", ["Sí", "No"], False, [], revisar=["Sí"])
        instruction = client.post.await_args.kwargs["json"]["messages"][0]["content"]
        self.assertIn("Una inferencia plausible puede ser válida", instruction)
        self.assertIn("no contradice datos relevantes", instruction)


class BrowserFixtureTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            self.skipTest("Playwright no está instalado")
        self.playwright = await async_playwright().start()
        try:
            self.browser = await self.playwright.chromium.launch()
        except Exception as exc:
            await self.playwright.stop()
            self.skipTest("Chromium no está disponible: " + str(exc).splitlines()[0])
        self.page = await self.browser.new_page()

    async def asyncTearDown(self):
        await self.browser.close()
        await self.playwright.stop()

    async def test_survey_dom_states(self):
        expected = [("opciones.html", "pregunta", "multiple"), ("matriz.html", "pregunta", "matriz"),
                    ("consentimiento.html", "pregunta", "unica"), ("completada.html", "fin_ok", None),
                    ("descartada.html", "fin_bad", None)]
        for name, estado, tipo in expected:
            with self.subTest(name=name):
                html = (Path(__file__).parent / "fixtures" / name).read_text(encoding="utf-8")
                await self.page.set_content(html)
                result, frame = await principal.clasificar(self.page, principal.DEFAULT_CONFIG)
                self.assertEqual(result, estado)
                if tipo:
                    self.assertEqual(await principal.tipo_pregunta(frame), tipo)
                if name == "opciones.html":
                    self.assertEqual(await principal.obtener_enunciado(frame), "¿Qué productos tienes?")
                    self.assertEqual(await principal.obtener_opciones(frame), ["Televisor", "Radio"])
                if name == "matriz.html":
                    self.assertEqual([x["fila"] for x in await principal.obtener_matriz(frame)], ["Café", "Té"])
