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

import bot_encuestas as general
import ysense_bot as principal
import ysense_bot_mx as mx
from encuestasbot import persona


class PerfilCompartidoTest(unittest.TestCase):
    def test_age_birthday_leap_and_invalid(self):
        self.assertEqual(persona.edad("2000-02-29", date(2025, 2, 28)), 24)
        self.assertEqual(persona.edad("2000-02-29", date(2025, 3, 1)), 25)
        self.assertIsNone(persona.edad("2099-01-01", date(2025, 1, 1)))
        self.assertIsNone(persona.edad("fecha inválida"))

    def test_one_source_persisted_for_three_variants(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(persona, "ruta", return_value=Path(tmp) / "persona.json"):
            origen = copy.deepcopy(principal.DEFAULT_CONFIG["profile"])
            origen.update(nombre="Alex", ciudad="Puebla", estado="Puebla", edad=27,
                          fecha_nacimiento="2000-01-15", educacion="Preparatoria")
            persona.guardar(persona.de_principal(origen))
            p = persona.leer()
            main = persona.aplicar(principal.DEFAULT_CONFIG["profile"], p, "principal")
            other = persona.aplicar(mx.DEFAULT_CONFIG["perfil"], p, "mx")
            generic = persona.aplicar(vars(general.Persona()), p, "general")
            self.assertEqual([main["ciudad"], other["ciudad"], generic["ciudad"]], ["Puebla"] * 3)
            self.assertEqual(generic["estudios"], "Preparatoria")
            self.assertEqual(generic["anio_nac"], 2000)
            self.assertEqual(main["edad"], persona.edad("2000-01-15"))
            other["ciudad"] = "Toluca"
            persona.actualizar(other, "mx")
            self.assertEqual(persona.leer()["ciudad"], "Toluca")

    def test_age_only_never_invents_birth_date(self):
        shared = {"nombre": "Alex", "edad": 27, "ciudad": "Puebla"}
        mx_profile = persona.aplicar(mx.DEFAULT_CONFIG["perfil"], shared, "mx")
        self.assertEqual(mx_profile["fecha_nacimiento"], "")
        cfg = copy.deepcopy(mx.DEFAULT_CONFIG)
        cfg["perfil"] = mx_profile
        self.assertEqual(mx.Motor(cfg, None)._edad(), 27)
        with tempfile.TemporaryDirectory() as tmp, patch.object(persona, "ruta", return_value=Path(tmp) / "persona.json"), \
             patch.object(general, "PERSONA_FILE", Path(tmp) / "old.json"):
            persona.guardar(shared)
            p = general.cargar_persona()
            self.assertEqual(p.edad, 27)
            self.assertEqual(p.nacimiento_iso(), "")
            persona.actualizar(vars(p), "general")
            self.assertNotIn("fecha_nacimiento", persona.leer())

    def test_each_script_reads_the_same_profile_without_legacy_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shared = root / "shared.json"
            source = {"nombre": "Alex", "ciudad": "Toluca", "edad": 27}
            main_file = root / "principal.json"
            main_file.write_text(json.dumps({"profile": {"ciudad": "Puebla"}}), encoding="utf-8")
            mx_file = root / "mx.json"
            mx_file.write_text(json.dumps({"perfil": {"ciudad": "Mérida"}, "ui": {"token": "fixture"}}), encoding="utf-8")
            old = root / "general.json"
            old.write_text(json.dumps({"ciudad": "Guadalajara"}), encoding="utf-8")
            with patch.object(persona, "ruta", return_value=shared), patch.object(principal, "CONFIG_PATH", main_file), \
                 patch.object(mx, "CONFIG_PATH", mx_file), patch.object(mx, "ensure_dirs"), \
                 patch.object(general, "PERSONA_FILE", old):
                persona.guardar(source)
                p1, corrupted = principal.load_config()
                p2 = mx.load_config()
                p3 = general.cargar_persona()
                self.assertFalse(corrupted)
                self.assertEqual([p1["profile"]["ciudad"], p2["perfil"]["ciudad"], p3.ciudad], ["Toluca"] * 3)
                self.assertEqual([p1["profile"]["edad"], mx.Motor(p2, None)._edad(), p3.edad], [27] * 3)
                self.assertEqual(p2["perfil"]["mascotas"], "")
                self.assertEqual(p3.apellido, "")
                self.assertEqual(json.loads(old.read_text())["ciudad"], "Guadalajara")

    def test_no_shared_file_is_created_on_read(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(persona, "ruta", return_value=Path(tmp) / "persona.json"):
            self.assertIsNone(persona.leer())
            persona.actualizar({"ciudad": "Puebla"}, "principal")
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


class OtherFixesTest(unittest.TestCase):
    def test_generic_completion_requires_specific_text(self):
        page = SimpleNamespace(url="https://example.test/gracias")
        self.assertEqual(general.estado_pagina(page, "this item was credited"), "curso")
        self.assertEqual(general.estado_pagina(page, "encuesta completada"), "completada")
        self.assertEqual(general.estado_pagina(page, "no calificas, gracias por participar"), "descartada")

    def test_database_stats_and_recent_index(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(mx, "ensure_dirs"):
            db = mx.DB(Path(tmp) / "state.db")
            try:
                sid = db.nueva_encuesta("https://example.test/survey")
                db.cerrar_encuesta(sid, "completada", 1, 2.5)
                db.guardar_respuesta("color", "azul")
                self.assertTrue(db.intentada_reciente("https://example.test/survey"))
                self.assertFalse(db.intentada_reciente("https://example.test/other"))
                self.assertEqual(db.stats(), {"iniciadas": 1, "completadas": 1, "descartadas": 0,
                                              "errores": 0, "ganado_mxn": 2.5, "respuestas_memoria": 1})
                plan = db.conn.execute("EXPLAIN QUERY PLAN SELECT 1 FROM surveys WHERE url=? AND inicio>?", ("x", "0")).fetchone()[3]
                self.assertIn("idx_surveys_url_inicio", plan)
            finally:
                db.close()

    def test_no_color_disables_ansi(self):
        with patch.dict("os.environ", {"NO_COLOR": "1"}), patch("builtins.print") as output:
            general.say("test", general.C.RED)
        self.assertEqual(output.call_args.args[0], "test")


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
