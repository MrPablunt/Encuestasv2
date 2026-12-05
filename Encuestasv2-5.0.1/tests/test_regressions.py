import asyncio
import copy
import hashlib
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import bot_encuestas as generic
import ysense_bot as ysense
import ysense_bot_mx as mx


class GenericSurveyTests(unittest.TestCase):
    def test_interrupt_before_lock_does_not_remove_another_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            lock = Path(directory) / "lock"
            lock.write_text("123")
            with patch.object(generic, "LOCK_FILE", lock), patch.object(generic, "python_ok", return_value=True), \
                 patch.object(generic, "relanzar_en_venv", side_effect=KeyboardInterrupt), \
                 patch.object(generic.sys, "argv", ["bot_encuestas.py"]), patch.object(generic, "warn"):
                generic.main()
            self.assertEqual(lock.read_text(), "123")

    def test_attention_first_option_is_not_overridden(self):
        radio = MagicMock()
        cont = MagicMock()
        cont.locator.return_value.nth.return_value = radio
        responder = MagicMock()
        group = {"tipo": "radio", "pregunta": "Seleccione opcion 1",
                 "opciones": [(0, "Primera"), (1, "Segunda")], "cont": cont}
        with patch.object(generic, "human_pause"):
            self.assertTrue(generic.responder_grupo(None, group, responder))
        cont.locator.return_value.nth.assert_called_once_with(0)
        responder.elegir_opcion.assert_not_called()

    def test_iframe_question_must_succeed_before_advancing(self):
        page, frame = MagicMock(), MagicMock()
        page.frames = [page.main_frame, frame]
        frame.frame_element.return_value.is_visible.return_value = True
        with patch.object(generic, "human_pause"), patch.object(generic, "hay_fallo_recaptcha", return_value=False), \
             patch.object(generic, "estado_pagina", return_value="curso"), \
             patch.object(generic, "texto_pagina", return_value="Ciudad"), \
             patch.object(generic, "leer_grupos", side_effect=lambda contexto: [{}] if contexto is frame else []), \
             patch.object(generic, "responder_grupo", return_value=False) as responder, \
             patch.object(generic, "boton_avance") as avanzar:
            self.assertEqual(generic.resolver_encuesta(page, None, None), "atorada")
        self.assertEqual(responder.call_count, 3)
        avanzar.assert_not_called()

    def test_stuck_page_without_button_stops(self):
        page = MagicMock()
        with patch.object(generic, "human_pause"), patch.object(generic, "hay_fallo_recaptcha", return_value=False), \
             patch.object(generic, "estado_pagina", return_value="pregunta"), \
             patch.object(generic, "texto_pagina", return_value="misma pagina"), \
             patch.object(generic, "leer_grupos", return_value=[]), \
             patch.object(generic, "boton_avance", return_value=None):
            self.assertEqual(generic.resolver_encuesta(page, None, None), "atorada")
        self.assertEqual(page.wait_for_load_state.call_count, 3)


class MexicoSurveyTests(unittest.TestCase):
    def test_select_uses_original_index_and_saved_answer(self):
        frame = MagicMock()
        frame.evaluate.return_value = [{"i": 0, "kind": "select", "q": "Ciudad",
            "opts": ["A", "B"], "indices": [1, 3], "marcado": False}]
        motor = MagicMock()
        motor.elegir.return_value = [1]
        with patch.object(mx, "pausa"):
            self.assertEqual(mx.responder_preguntas(frame, motor, {}, 9, "", set()), 1)
        frame.locator.return_value.select_option.assert_called_once_with(index=3, timeout=5000)
        motor.db.guardar_respuesta.assert_called_once_with("Ciudad", "B", 9)

    def test_failed_click_is_not_recorded(self):
        frame = MagicMock()
        frame.evaluate.return_value = [{"i": 0, "kind": "radio", "q": "Pregunta",
                                        "opts": ["A", "B"], "marcado": False}]
        motor = MagicMock()
        motor.elegir.return_value = [0]
        frame.locator.return_value.is_checked.return_value = False
        with patch.object(mx.time, "sleep"):
            self.assertEqual(mx.responder_preguntas(frame, motor, {}, 1, "", set()), 0)
        motor.db.guardar_respuesta.assert_not_called()

    def test_popup_kept_when_initial_load_times_out(self):
        page = MagicMock()
        popup = MagicMock()
        popup.wait_for_load_state.side_effect = TimeoutError
        page.context.expect_page.return_value.__enter__.return_value.value = popup
        with patch.object(mx, "clic_humano"), patch.object(mx, "log"):
            self.assertIs(mx.abrir_encuesta(page, 0), popup)

    def test_pending_question_does_not_advance(self):
        page = MagicMock(url="https://example.test/survey")
        frame = page.main_frame
        frame.evaluate.side_effect = lambda script: [
            {"i": 0, "kind": "radio", "q": "Ciudad", "opts": ["A", "B"]},
        ] if script == mx.JS_ESCANEAR else "Ciudad"
        page.frames = [frame]
        page.evaluate.return_value = "Ciudad"
        cfg = copy.deepcopy(mx.DEFAULT_CONFIG)
        motor = MagicMock()
        motor.elegir.return_value = [1]
        frame.locator.return_value.is_checked.return_value = False
        with patch.object(mx, "cerrar_banners"), patch.object(mx, "log"), \
             patch.object(mx.time, "sleep"), patch.object(mx, "avanzar") as avanzar:
            self.assertEqual(mx.ejecutar_encuesta(page, motor, cfg, motor.db, page.url),
                             "pregunta_pendiente")
        avanzar.assert_not_called()

    def test_runner_stops_at_configured_limit(self):
        runner = mx.Runner()
        runner.cfg = copy.deepcopy(mx.DEFAULT_CONFIG)
        runner.cfg["comportamiento"].update(max_encuestas=1, pausa_entre_encuestas=[0, 0])
        runner.db = MagicMock()
        runner.db.intentada_reciente.return_value = False
        page = MagicMock()
        page.eval_on_selector.return_value = "https://example.test/survey"
        ctx = MagicMock(pages=[page])
        manager = MagicMock()
        manager.__enter__.return_value = MagicMock()
        fake_sync = MagicMock(return_value=manager)
        import sys
        modules = {"playwright": MagicMock(), "playwright.sync_api": SimpleNamespace(sync_playwright=fake_sync)}
        with patch.dict(sys.modules, modules), patch.object(mx, "crear_contexto", return_value=ctx), \
             patch.object(mx, "sesion_activa", return_value=True), \
             patch.object(mx, "listar_encuestas", return_value=[{"i": 0, "texto": "Encuesta"}]), \
             patch.object(mx, "abrir_encuesta", return_value=page), \
             patch.object(mx, "ejecutar_encuesta", return_value="completada") as encuesta, \
             patch.object(mx, "log"):
            runner._run()
        self.assertEqual(encuesta.call_count, 1)
        self.assertEqual(runner.encuestas_hechas, 1)
        self.assertFalse(runner.activo)


class CoherenceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        self.cfg["_runtime"] = {"automatico": True}
        memory = MagicMock(data={}, obtener=MagicMock(return_value=None))
        self.motor = ysense.Motor(self.cfg, memory)

    async def test_off_topic_proposal_is_replaced_before_it_can_be_saved(self):
        question = "¿Cuáles son tres cosas que llevas al salir?"
        wrong, right = "Gatos y perros.", "Llaves, teléfono y cartera."
        ia = AsyncMock(side_effect=[{"texto": wrong}, {"valida": False},
                                    {"texto": right}, {"valida": True}])
        with patch.object(ysense, "consultar_chatgpt", ia):
            self.assertEqual(await self.motor._resolver(question), [right])
        self.assertEqual(ia.await_args_list[1].kwargs, {"revisar": [wrong]})
        self.assertEqual(ia.await_args_list[2].kwargs, {"rechazada": [[wrong]]})
        self.assertEqual(ia.await_args_list[3].kwargs, {"revisar": [right]})
        self.assertEqual([r[2:] for r in self.motor.pendientes], [([right], "inferida")])

    async def test_failed_review_does_not_fill_text_field(self):
        field = MagicMock(evaluate=AsyncMock(return_value={}), fill=AsyncMock(),
                          is_visible=AsyncMock(return_value=True), is_enabled=AsyncMock(return_value=True))
        frame = MagicMock(query_selector_all=AsyncMock(side_effect=lambda s: [field] if s == "textarea" else []))
        ia = AsyncMock(side_effect=[{"texto": "Gatos"}, {"valida": "true"},
                                    {"texto": "Perros"}, {}, {"texto": "Conejos"}, {"valida": False}])
        with patch.object(ysense, "consultar_chatgpt", ia):
            with self.assertRaisesRegex(ysense.RespuestaPendiente, "coherencia"):
                await self.motor._texto(None, frame, "¿Qué llevas al salir?")
        field.fill.assert_not_awaited()
        self.assertEqual(self.motor.pendientes, [])

    async def test_model_receives_separate_review_request_with_context(self):
        self.cfg["profile"]["ciudad"] = "Puebla"
        reply = MagicMock(status_code=200)
        reply.json.return_value = {"choices": [{"message": {"content": '{"valida": false}'}}]}
        client = MagicMock(post=AsyncMock(return_value=reply))
        context = MagicMock(__aenter__=AsyncMock(return_value=client), __aexit__=AsyncMock(return_value=False))
        httpx = SimpleNamespace(AsyncClient=MagicMock(return_value=context), HTTPStatusError=RuntimeError,
                               TimeoutException=TimeoutError, RequestError=ConnectionError)
        confirmed = {"pregunta": "¿Dónde vives?", "respuesta": ["Puebla"], "origen": "confirmada"}
        inferred = {"pregunta": "¿Dónde vives?", "respuesta": ["Mérida"], "origen": "inferida"}
        with patch.dict(sys.modules, {"httpx": httpx}), \
             patch.dict("os.environ", {"OPENAI_API_KEY": "fixture"}):
            self.assertFalse(await ysense.verificar_coherencia(self.cfg, "¿Dónde vives?",
                                                               ["Puebla", "Mérida"], False,
                                                               [confirmed, inferred], ["Mérida"]))
        system, user = client.post.await_args.kwargs["json"]["messages"]
        self.assertIn("Evalúa la respuesta", system["content"])
        payload = json.loads(user["content"])
        self.assertEqual(payload["perfil"]["ciudad"], "Puebla")
        self.assertEqual(payload["opciones"], ["Puebla", "Mérida"])
        self.assertEqual(payload["respuestas_confirmadas"], [confirmed])
        self.assertEqual(payload["respuestas_inferidas"], [inferred])
        self.assertEqual(payload["respuesta_a_revisar"], ["Mérida"])

    def test_local_ollama_schema_constrains_choices_and_review(self):
        endpoint = "http://127.0.0.1:11434/v1"
        for multi, maximum in [(False, 1), (True, 3)]:
            with self.subTest(multi=multi):
                fmt = ysense.formato_ia(endpoint, ["A", "B", "C"], multi, False)
                self.assertEqual(fmt["type"], "json_schema")
                schema = fmt["json_schema"]["schema"]
                indices = schema["properties"]["indices"]
                self.assertEqual(indices["items"], {"type": "integer", "enum": [0, 1, 2]})
                self.assertEqual((indices["minItems"], indices["maxItems"]), (1, maximum))
        fmt = ysense.formato_ia(endpoint, ["A"], False, True)
        schema = fmt["json_schema"]["schema"]
        self.assertEqual(schema["required"], ["valida"])
        self.assertEqual(schema["properties"], {"valida": {"type": "boolean"}})
        self.assertEqual(ysense.formato_ia("https://api.openai.com/v1", ["A"], False, True),
                         {"type": "json_object"})

    async def test_residence_variant_uses_profile_without_asking_ia(self):
        self.cfg["profile"]["ciudad"] = "Cuernavaca"
        with patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock) as ia:
            self.assertEqual(await self.motor._resolver("¿En cuál de estas ciudades resides?",
                                                       ["Guadalajara", "Cuernavaca"]), ["Cuernavaca"])
        ia.assert_not_awaited()

    async def test_previous_inference_is_rejected_when_confirmation_conflicts(self):
        question, options = "¿Qué bebida prefieres tomar?", ["Café", "Té"]
        profile_hash = hashlib.sha256(json.dumps(self.cfg["profile"], sort_keys=True,
                                                ensure_ascii=False).encode()).hexdigest()
        sig = ysense.Memoria.firma(question, options) + ":" + profile_hash
        stale = {"p": question, "r": ["Café"], "origen": "inferida", "perfil_hash": profile_hash}
        self.motor.mem.obtener.side_effect = {sig: stale}.get
        self.motor.mem.data = {sig: stale, "otra": {"p": "¿Qué bebida prefieres?", "r": ["Té"],
                                                  "confirmada": True, "perfil_hash": profile_hash}}
        ia = AsyncMock(side_effect=[{"valida": False}, {"indices": [1]}, {"valida": True}])
        with patch.object(ysense, "consultar_chatgpt", ia):
            self.assertEqual(await self.motor._resolver(question, options), ["Té"])
        revision = ia.await_args_list[0]
        self.assertEqual(revision.kwargs, {"revisar": ["Café"]})
        self.assertEqual([entry["respuesta"] for entry in revision.args[4]], [["Té"]])
        self.assertEqual(ia.await_args_list[1].kwargs, {"rechazada": [["Café"]]})


class YSenseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # These tests isolate DOM, memory, and the other existing resolver rules.
        self.start_verifier = patch.object(ysense, "verificar_coherencia", new_callable=AsyncMock,
                                           return_value=True)
        self.start_verifier.start()
        self.addCleanup(self.start_verifier.stop)

    async def test_custom_dropdown_resolves_only_the_displayed_options(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(ysense, "MEM_PATH", Path(directory) / "memoria.json"):
            memory = ysense.Memoria(cfg)
            motor = ysense.Motor(cfg, memory)
            control = MagicMock(is_visible=AsyncMock(return_value=True), is_enabled=AsyncMock(return_value=True),
                                click=AsyncMock(), get_attribute=AsyncMock(return_value="false"), evaluate=AsyncMock(side_effect=[
                                    {"opciones": [], "multiple": False},
                                    {"opciones": ["Ninguna", "Perros", "Gatos"], "multiple": False}, True]))
            option = MagicMock(click=AsyncMock())
            frame = MagicMock(query_selector_all=AsyncMock(return_value=[control]),
                              query_selector=AsyncMock(side_effect=[None, option]))
            with patch.object(ysense, "tipo_pregunta", new_callable=AsyncMock, return_value="desplegable_personalizado"), \
                 patch.object(ysense, "obtener_enunciado", new_callable=AsyncMock, return_value="¿Qué mascotas tienes?"), \
                 patch.object(motor, "_consentimiento", new_callable=AsyncMock), \
                 patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock,
                              return_value={"indices": [1], "confirmar": True}) as ai:
                self.assertEqual(await motor.responder(None, frame), "ok")
            self.assertEqual(ai.await_args.args[2], ["Ninguna", "Perros", "Gatos"])
            option.click.assert_awaited_once()
            self.assertEqual(next(iter(memory.data.values()))["r"], ["Perros"])

    async def test_custom_multiselect_waits_for_each_option_to_be_applied(self):
        options = ["Gatos", "Perros"]
        def menu(selected):
            return {"opciones": options, "multiple": True, "seleccionadas": selected}

        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        motor = ysense.Motor(cfg, ysense.Memoria(cfg))
        control = MagicMock(is_visible=AsyncMock(return_value=True),
                            is_enabled=AsyncMock(return_value=True),
                            evaluate=AsyncMock(side_effect=[menu([]), menu([]), menu(["Gatos"]),
                                                            menu(["Gatos"]), menu(options)]),
                            query_selector=AsyncMock(return_value=None), press=AsyncMock())
        cat, dog = MagicMock(click=AsyncMock()), MagicMock(click=AsyncMock())
        frame = MagicMock(query_selector_all=AsyncMock(return_value=[control]),
                          query_selector=AsyncMock(side_effect=[None, cat, dog]))
        with patch.object(motor, "_resolver", new_callable=AsyncMock, return_value=options) as resolve:
            self.assertEqual(await motor._desplegable_personalizado(None, frame, "¿Qué mascotas tienes?"), "ok")
        resolve.assert_awaited_once_with("¿Qué mascotas tienes?", options, multi=True)
        cat.click.assert_awaited_once()
        dog.click.assert_awaited_once()

    async def test_custom_dropdown_does_not_save_unverified_selection(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        memory = MagicMock(data={})
        motor = ysense.Motor(cfg, memory)
        control = MagicMock(is_visible=AsyncMock(return_value=True), is_enabled=AsyncMock(return_value=True),
                            evaluate=AsyncMock(side_effect=[{"opciones": ["Perros", "Gatos"], "multiple": False}, False]))
        option = MagicMock(click=AsyncMock(), evaluate=AsyncMock(return_value=False))
        frame = MagicMock(query_selector_all=AsyncMock(return_value=[control]),
                          query_selector=AsyncMock(side_effect=[None, option]))
        with patch.object(ysense, "tipo_pregunta", new_callable=AsyncMock, return_value="desplegable_personalizado"), \
             patch.object(ysense, "obtener_enunciado", new_callable=AsyncMock, return_value="¿Qué mascotas tienes?"), \
             patch.object(motor, "_consentimiento", new_callable=AsyncMock), \
             patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock,
                          return_value={"indices": [1], "confirmar": True}):
            self.assertEqual(await motor.responder(None, frame), "seleccion_no_confirmada")
        self.assertEqual(memory.data, {})

    def test_text_limits_from_instructions_and_attributes(self):
        for text in ("Escribe al menos 5 palabras", "Un mínimo de 5 palabras", "Al menos cinco palabras",
                     "Mínimo de palabras: 5", "Please use at least 5 words", "at least five words",
                     "5 words minimum", "5 or more words", "5+ words"):
            with self.subTest(text=text):
                limits = ysense.requisitos_texto(text, {"minimo": 12, "maximo": 40})
                self.assertEqual(limits, {"palabras": 5, "caracteres": 12, "maximo": 40})
                self.assertTrue(ysense.texto_cumple("una dos tres cuatro cinco", limits))
                self.assertFalse(ysense.texto_cumple("una dos tres", limits))
        self.assertEqual(ysense.requisitos_texto("Máximo 20 palabras", {})["palabras"], 0)
        self.assertEqual(ysense.requisitos_texto("", {"palabras": 7})["palabras"], 7)
        self.assertEqual(ysense.requisitos_texto("más de cinco palabras", {})["palabras"], 6)
        self.assertEqual(ysense.requisitos_texto("more than 10 characters", {})["caracteres"], 11)

    async def test_automatic_text_retries_short_answer_and_saves_only_valid(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        question = "¿Qué te gusta de la música?"
        answer = "Me gusta escuchar música con mi familia."
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(ysense, "MEM_PATH", Path(directory) / "memoria.json"):
            memory = ysense.Memoria(cfg)
            motor = ysense.Motor(cfg, memory)
            field = MagicMock(evaluate=AsyncMock(return_value={"texto": "Mínimo 5 palabras", "minimo": 12, "maximo": 80}),
                              fill=AsyncMock(), input_value=AsyncMock(return_value=answer),
                              is_visible=AsyncMock(return_value=True), is_enabled=AsyncMock(return_value=True))
            frame = MagicMock(query_selector=AsyncMock(return_value=None),
                              query_selector_all=AsyncMock(side_effect=lambda s: [field] if s == "textarea" else []))
            ai = AsyncMock(side_effect=[{"texto": "Muy buena", "confirmar": True},
                                        {"texto": answer, "confirmar": True}])
            with patch.object(ysense, "tipo_pregunta", new_callable=AsyncMock, return_value="texto"), \
                 patch.object(ysense, "obtener_enunciado", new_callable=AsyncMock, return_value=question), \
                 patch.object(motor, "_consentimiento", new_callable=AsyncMock), \
                 patch.object(ysense, "consultar_chatgpt", ai):
                self.assertEqual(await motor.responder(None, frame), "ok")
            self.assertEqual(ai.await_count, 2)
            self.assertIn("al menos 5 palabras", ai.await_args.args[1])
            field.fill.assert_awaited_once_with(answer)
            self.assertEqual([v["r"] for v in memory.data.values()], [[answer]])

    async def test_automatic_text_never_submits_below_minimum(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        memory = ysense.Memoria(cfg)
        motor = ysense.Motor(cfg, memory)
        field = MagicMock(evaluate=AsyncMock(return_value={"texto": "Al menos 8 palabras", "minimo": None, "maximo": None}),
                          fill=AsyncMock(), is_visible=AsyncMock(return_value=True), is_enabled=AsyncMock(return_value=True))
        frame = MagicMock(query_selector=AsyncMock(return_value=None),
                          query_selector_all=AsyncMock(side_effect=lambda s: [field] if s == "textarea" else []))
        with patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock,
                          return_value={"texto": "Muy buena", "confirmar": True}) as ai:
            with self.assertRaisesRegex(ysense.RespuestaPendiente, "longitud"):
                await motor._texto(None, frame, "Explica tu opinión")
        self.assertEqual(ai.await_count, 3)
        field.fill.assert_not_awaited()
        self.assertEqual(motor.pendientes, [])

    async def test_text_uses_visible_enabled_field(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        motor = ysense.Motor(cfg, ysense.Memoria(cfg))
        hidden = MagicMock(is_visible=AsyncMock(return_value=False), fill=AsyncMock())
        disabled = MagicMock(is_visible=AsyncMock(return_value=True), is_enabled=AsyncMock(return_value=False), fill=AsyncMock())
        visible = MagicMock(is_visible=AsyncMock(return_value=True), is_enabled=AsyncMock(return_value=True),
                            evaluate=AsyncMock(return_value={}), fill=AsyncMock(), input_value=AsyncMock(return_value="Una respuesta"))
        frame = MagicMock(query_selector=AsyncMock(return_value=None),
                          query_selector_all=AsyncMock(return_value=[hidden, disabled, visible]))
        with patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock,
                          return_value={"texto": "Una respuesta", "confirmar": False}):
            self.assertEqual(await motor._texto(None, frame, "Explica tu opinión"), "ok")
        hidden.fill.assert_not_awaited()
        disabled.fill.assert_not_awaited()
        visible.fill.assert_awaited_once_with("Una respuesta")

    async def test_short_confirmed_memory_is_not_reused_for_higher_minimum(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        memory = ysense.Memoria(cfg)
        question = "¿Qué te gusta de la música?"
        with patch.object(memory, "flush"):
            memory.guardar(memory.firma(question, []), question, ["La música"], confirmada=True)
        motor = ysense.Motor(cfg, memory)
        limits = {"palabras": 4, "caracteres": 0, "maximo": None}
        with patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock,
                          return_value={"texto": "Me gusta escuchar música tranquila.", "confirmar": True}) as ai:
            self.assertEqual(await motor._resolver(question, requisitos=limits), ["Me gusta escuchar música tranquila."])
        ai.assert_awaited_once()

    async def test_manual_short_confirmation_is_not_saved(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"confirmar_todas": True}
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(ysense, "MEM_PATH", Path(directory) / "memoria.json"):
            memory = ysense.Memoria(cfg)
            motor = ysense.Motor(cfg, memory)
            limits = {"palabras": 5, "caracteres": 0, "maximo": None}
            with patch.object(ysense.sys.stdin, "isatty", return_value=True), \
                 patch.object(ysense, "ask_user", new_callable=AsyncMock, return_value="Muy corta"), \
                 patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock,
                              return_value={"texto": "Una propuesta suficientemente larga para cumplir", "confirmar": True}):
                with self.assertRaisesRegex(ysense.RespuestaPendiente, "longitud"):
                    await motor._resolver("Explica tu opinión", requisitos=limits)
            self.assertEqual(memory.data, {})

    async def test_automatic_inference_persists_only_after_verified_selection(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        question, options = "¿Qué bebida prefieres?", ["Té", "Café"]
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(ysense, "MEM_PATH", Path(directory) / "memoria.json"):
            memory = ysense.Memoria(cfg)
            motor = ysense.Motor(cfg, memory)
            ai = AsyncMock(return_value={"indices": [1], "confirmar": True})
            with patch.object(ysense, "tipo_pregunta", new_callable=AsyncMock, return_value="unica"), \
                 patch.object(ysense, "obtener_enunciado", new_callable=AsyncMock, return_value=question), \
                 patch.object(ysense, "obtener_opciones", new_callable=AsyncMock, return_value=options), \
                 patch.object(motor, "_consentimiento", new_callable=AsyncMock), \
                 patch.object(motor, "_marcar_una", new_callable=AsyncMock, side_effect=[False, True]), \
                 patch.object(ysense, "consultar_chatgpt", ai), \
                 patch.object(ysense, "ask_user", new_callable=AsyncMock) as ask:
                self.assertEqual(await motor.responder(None, None), "seleccion_no_confirmada")
                self.assertEqual(memory.data, {})
                self.assertEqual(await motor.responder(None, None), "ok")
                ask.assert_not_awaited()
            record = next(iter(memory.data.values()))
            self.assertEqual((record["r"], record["origen"], record["confirmada"]), (["Café"], "inferida", False))
            reloaded = ysense.Motor(cfg, ysense.Memoria(cfg))
            with patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock) as unused:
                self.assertEqual(await reloaded._resolver(question, options), ["Café"])
                unused.assert_not_awaited()

    async def test_automatic_profile_precedes_confirmed_and_preserves_history(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        cfg["profile"]["ciudad"] = "Puebla"
        memory = ysense.Memoria(cfg)
        question, options = "¿Cuál es tu ciudad?", ["Mérida", "Puebla"]
        signature = memory.firma(question, options)
        with patch.object(memory, "flush"):
            memory.guardar(signature, question, ["Mérida"], confirmada=True)
        motor = ysense.Motor(cfg, memory)
        with patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock) as ai:
            self.assertEqual(await motor._resolver(question, options), ["Puebla"])
        ai.assert_not_awaited()
        self.assertTrue(memory.data[signature]["confirmada"])
        self.assertEqual(memory.data[signature]["r"], ["Mérida"])

    async def test_automatic_relevant_inferences_are_provided_as_context(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        memory = ysense.Memoria(cfg)
        with patch.object(memory, "flush"):
            memory.guardar("bebida", "¿Qué bebida te gusta?", ["Té"], origen="inferida")
        motor = ysense.Motor(cfg, memory)
        with patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock,
                          return_value={"indices": [0], "confirmar": True}) as ai:
            self.assertEqual(await motor._resolver("¿Cuál bebida prefieres tomar?", ["Té", "Agua"]), ["Té"])
        self.assertEqual(ai.await_args.args[4][0]["respuesta"], ["Té"])
        self.assertEqual(ai.await_args.args[4][0]["origen"], "inferida")

    async def test_automatic_free_text_asks_ai_without_unrelated_or_stale_inferences(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(ysense, "MEM_PATH", Path(directory) / "memoria.json"):
            memory = ysense.Memoria(cfg)
            motor = ysense.Motor(cfg, memory)
            question = "¿Cuáles son 3 cosas sin las que nunca sale de casa?"
            with patch.object(memory, "flush"):
                memory.guardar("mascotas", "¿Cuáles son las mascotas de su casa?", ["Gatos y Perros"], origen="inferida")
            ai = AsyncMock(side_effect=[{"texto": "Gatos y Perros", "confirmar": True},
                                        {"texto": "Llaves, teléfono y cartera.", "confirmar": True}])
            with patch.object(ysense, "consultar_chatgpt", ai):
                await motor._resolver(question)
                self.assertEqual(ai.await_args.args[4], [])
                motor._guardar_pendientes()
                self.assertEqual(await motor._resolver(question), ["Llaves, teléfono y cartera."])
            self.assertEqual(ai.await_count, 2)
            self.assertEqual(ai.await_args.args[4], [])

    async def test_automatic_prescreener_does_not_guess_profile_answers(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        cfg["profile"].update(ciudad="Cuernavaca", estado="Morelos")
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(ysense, "MEM_PATH", Path(directory) / "memoria.json"):
            memory = ysense.Memoria(cfg)
            motor = ysense.Motor(cfg, memory)
            city = "¿En cuál de las siguientes ciudades vives?"
            grade = "¿A qué clase socioeconómica pertenece?"
            with patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock) as ai:
                self.assertEqual(await motor._resolver(city, ["Guadalajara", "Cuernavaca"]), ["Cuernavaca"])
                self.assertEqual(await motor._resolver(city, ["Guadalajara", "Ninguna de las anteriores"]),
                                 ["Ninguna de las anteriores"])
                with self.assertRaisesRegex(ysense.RespuestaPendiente, "residencia"):
                    await motor._resolver(city, ["Guadalajara"])
                self.assertEqual(await motor._resolver("¿En qué estado o provincia vive?", ["Morelos", "Jalisco"]),
                                 ["Morelos"])
                with self.assertRaisesRegex(ysense.RespuestaPendiente, "confirmada"):
                    await motor._resolver(grade, ["C", "D"])
                memory.guardar(memory.firma(grade, ["C", "D"]), grade, ["D"], confirmada=True)
                self.assertEqual(await motor._resolver(grade, ["C", "D"]), ["D"])
                ai.assert_not_awaited()

    async def test_automatic_does_not_confuse_city_preference_with_home(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        cfg["profile"]["ciudad"] = "Puebla"
        motor = ysense.Motor(cfg, ysense.Memoria(cfg))
        with patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock,
                          return_value={"indices": [1], "confirmar": True}) as ai:
            self.assertEqual(await motor._resolver("¿Cuál es tu ciudad favorita?", ["Puebla", "Mérida"]), ["Mérida"])
        ai.assert_awaited_once()

    def test_memory_does_not_delete_old_entries_at_previous_limit(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        memory = ysense.Memoria(cfg)
        memory.data = {str(i): {"p": "Pregunta", "r": ["A"]} for i in range(ysense.MAX_MEMORIA)}
        with patch.object(memory, "flush"):
            memory.guardar("nueva", "Pregunta nueva", ["B"], origen="inferida")
        self.assertEqual(len(memory.data), ysense.MAX_MEMORIA + 1)
        self.assertIn("0", memory.data)

    async def test_automatic_unreadable_code_never_asks_or_guesses(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        motor = ysense.Motor(cfg, ysense.Memoria(cfg))
        field = MagicMock(evaluate=AsyncMock(return_value=None), fill=AsyncMock(),
                          is_visible=AsyncMock(return_value=True), is_enabled=AsyncMock(return_value=True))
        frame = MagicMock(query_selector=AsyncMock(return_value=None),
                          query_selector_all=AsyncMock(return_value=[field]))
        with patch.object(ysense, "ask_user", new_callable=AsyncMock) as ask, \
             patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock) as ai:
            with self.assertRaises(ysense.RespuestaPendiente):
                await motor._texto(None, frame, "Escribe el siguiente código")
        ask.assert_not_awaited()
        ai.assert_not_awaited()
        field.fill.assert_not_awaited()

    async def test_automatic_select_must_reflect_selected_value(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        motor = ysense.Motor(cfg, ysense.Memoria(cfg))
        option = MagicMock(inner_text=AsyncMock(return_value="Café"), is_enabled=AsyncMock(return_value=True),
                           get_attribute=AsyncMock(return_value="c"), evaluate=AsyncMock(return_value="c"))
        select = MagicMock(is_visible=AsyncMock(return_value=True), is_enabled=AsyncMock(return_value=True),
                           query_selector_all=AsyncMock(return_value=[option]), select_option=AsyncMock(),
                           get_attribute=AsyncMock(return_value=None),
                           input_value=AsyncMock(return_value="distinto"))
        frame = MagicMock(query_selector=AsyncMock(return_value=None),
                          query_selector_all=AsyncMock(return_value=[select]))
        with patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock,
                          return_value={"indices": [0], "confirmar": True}):
            self.assertEqual(await motor._desplegable(None, frame, "¿Qué bebida prefieres?"),
                             "seleccion_no_confirmada")

    async def test_multiple_select_uses_only_listed_options_and_checks_selection(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        motor = ysense.Motor(cfg, MagicMock(data={}))
        options = [MagicMock(inner_text=AsyncMock(return_value=text), is_enabled=AsyncMock(return_value=True),
                             get_attribute=AsyncMock(return_value=text)) for text in ("Té", "Agua", "Café")]
        select = MagicMock(is_visible=AsyncMock(return_value=True), is_enabled=AsyncMock(return_value=True),
                           get_attribute=AsyncMock(return_value=""), query_selector_all=AsyncMock(return_value=options),
                           select_option=AsyncMock(), evaluate=AsyncMock(side_effect=[[0, 2], [0]]))
        frame = MagicMock(query_selector=AsyncMock(return_value=None), query_selector_all=AsyncMock(return_value=[select]))
        with patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock,
                          return_value={"indices": [0, 2], "confirmar": True}) as ai:
            self.assertEqual(await motor._desplegable(None, frame, "¿Qué bebidas tomas?"), "ok")
            self.assertTrue(ai.await_args.args[3])
            select.select_option.assert_awaited_with(index=[0, 2])
            self.assertEqual(await motor._desplegable(None, frame, "¿Qué bebidas tomas?"), "seleccion_no_confirmada")

    async def test_automatic_mode_skips_pending_survey_and_continues(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        cfg["behavior"].update(max_surveys=2, calentamiento=False, descanso_prob=0)
        page = MagicMock(bring_to_front=AsyncMock(), goto=AsyncMock())
        page.is_closed.return_value = False
        cards = [MagicMock(inner_text=AsyncMock(return_value=x)) for x in ("Una", "Otra")]
        runner = ysense.Runner(SimpleNamespace(pages=[page]), cfg, {}, MagicMock())
        with patch.object(ysense, "close_consent", new_callable=AsyncMock), \
             patch.object(ysense, "esta_logueado", new_callable=AsyncMock, return_value=True), \
             patch.object(runner, "_tarjetas", new_callable=AsyncMock,
                          return_value=[(cards[0], "survey", 1, "una"), (cards[1], "survey", 1, "otra")]), \
             patch.object(runner, "_encuesta", new_callable=AsyncMock,
                          side_effect=["pregunta_pendiente", "completed"]) as attempt, \
             patch.object(runner, "_record"):
            self.assertEqual(await runner.run(), 2)
        self.assertEqual(attempt.await_args_list[1].args[1], cards[1])
        self.assertEqual(runner.omitidas, {"una"})

    async def test_automatic_login_failure_never_requests_input(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        cfg["login"].update(email="test@example.test", password_enc="fixture")
        page = MagicMock(goto=AsyncMock(), wait_for_load_state=AsyncMock())
        field = MagicMock(press=AsyncMock())
        with patch.object(ysense, "dec", return_value="fixture"), \
             patch.object(ysense, "close_consent", new_callable=AsyncMock), \
             patch.object(ysense, "first", new_callable=AsyncMock, return_value=field), \
             patch.object(ysense, "hclick", new_callable=AsyncMock), \
             patch.object(ysense, "htype", new_callable=AsyncMock), \
             patch.object(ysense, "hpause", new_callable=AsyncMock), \
             patch.object(ysense, "detect_captcha", new_callable=AsyncMock, return_value=(None, None)), \
             patch.object(ysense, "esta_logueado", new_callable=AsyncMock, return_value=False), \
             patch.object(ysense.asyncio, "sleep", new_callable=AsyncMock), \
             patch.object(ysense, "ask_user", new_callable=AsyncMock) as ask:
            self.assertFalse(await ysense.login(page, cfg))
        ask.assert_not_awaited()

    async def test_automatic_captcha_without_provider_is_skipped(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        cfg["captcha"]["api_key"] = ""
        with patch.object(ysense, "detect_captcha", new_callable=AsyncMock, return_value=("recaptcha", None)), \
             patch.object(ysense, "beep"), patch.object(ysense, "ask_user", new_callable=AsyncMock) as ask:
            self.assertFalse(await ysense.handle_captcha(None, cfg))
        ask.assert_not_awaited()

    async def test_automatic_retries_transient_provider_failure(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        failed = MagicMock(status_code=500)
        good = MagicMock(status_code=200)
        good.json.return_value = {"choices": [{"message": {"content": '{"indices":[0],"confirmar":false}'}}]}
        client = MagicMock(post=AsyncMock(side_effect=[failed, good]))
        context = MagicMock(__aenter__=AsyncMock(return_value=client), __aexit__=AsyncMock(return_value=False))
        httpx = SimpleNamespace(AsyncClient=MagicMock(return_value=context), HTTPStatusError=RuntimeError,
                               TimeoutException=TimeoutError, RequestError=ConnectionError)
        with patch.dict(sys.modules, {"httpx": httpx}), \
             patch.dict("os.environ", {"OPENAI_API_KEY": "fixture"}), \
             patch.object(ysense.asyncio, "sleep", new_callable=AsyncMock):
            self.assertEqual((await ysense.consultar_chatgpt(cfg, "Pregunta", ["A"], False, []))["indices"], [0])
        self.assertEqual(client.post.await_count, 2)

    async def test_automatic_does_not_advance_if_memory_cannot_be_saved(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"automatico": True}
        memory = ysense.Memoria(cfg)
        motor = ysense.Motor(cfg, memory)
        with patch.object(ysense, "tipo_pregunta", new_callable=AsyncMock, return_value="unica"), \
             patch.object(ysense, "obtener_enunciado", new_callable=AsyncMock, return_value="¿Qué bebida prefieres?"), \
             patch.object(ysense, "obtener_opciones", new_callable=AsyncMock, return_value=["Té", "Café"]), \
             patch.object(motor, "_consentimiento", new_callable=AsyncMock), \
             patch.object(motor, "_marcar_una", new_callable=AsyncMock, return_value=True), \
             patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock,
                          return_value={"indices": [0], "confirmar": True}), \
             patch.object(memory, "flush"):
            with self.assertRaisesRegex(ysense.RespuestaPendiente, "guardar la memoria"):
                await motor.responder(None, None)

    def test_corrupt_memory_is_detected_without_replacing_file(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(ysense, "MEM_PATH", Path(directory) / "memoria.json"):
            ysense.MEM_PATH.write_text("{invalid", encoding="utf-8")
            memory = ysense.Memoria(cfg)
            self.assertTrue(memory.error_carga)
            self.assertEqual(ysense.MEM_PATH.read_text(encoding="utf-8"), "{invalid")

    def test_wizard_keeps_encrypted_password_when_left_blank(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["login"]["password_enc"] = "contraseña cifrada anterior"
        def answer(label, default="", validate=None, secret=False):
            return default
        with patch.object(ysense, "_ask", side_effect=answer), \
             patch("builtins.input", return_value=""), patch.object(ysense, "save_config"), \
             patch.object(ysense, "cargar_fingerprint"), patch.object(ysense, "_prueba_login", new=MagicMock(return_value=None)), \
             patch.object(ysense.asyncio, "run", return_value=True), patch.object(ysense, "enc") as encrypt:
            ysense.wizard(cfg)
        self.assertEqual(cfg["login"]["password_enc"], "contraseña cifrada anterior")
        encrypt.assert_not_called()

    async def test_profile_answers_single_and_multiple_questions(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["profile"]["ciudad"] = "Puebla"
        cfg["behavior"]["ask_when_unsure"] = False
        for tipo, metodo in (("unica", "_marcar_una"), ("multiple", "_marcar_varias")):
            with self.subTest(tipo=tipo):
                memoria = MagicMock()
                memoria.obtener.return_value = None
                motor = ysense.Motor(cfg, memoria)
                opciones = ["Mérida", "Puebla"]
                with patch.object(ysense, "tipo_pregunta", new_callable=AsyncMock, return_value=tipo), \
                     patch.object(ysense, "obtener_enunciado", new_callable=AsyncMock, return_value="¿Cuál es tu ciudad?"), \
                     patch.object(ysense, "obtener_opciones", new_callable=AsyncMock, return_value=opciones), \
                     patch.object(motor, "_consentimiento", new_callable=AsyncMock), \
                     patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock,
                                  return_value={"indices": [1], "confirmar": False}), \
                     patch.object(motor, metodo, new_callable=AsyncMock, return_value=1):
                    self.assertEqual(await motor.responder(None, None), "ok")
                memoria.guardar.assert_not_called()

    async def test_new_survey_tab_is_closed(self):
        original = MagicMock()
        original.url = "https://www.ysense.com/surveys"
        popup = MagicMock()
        popup.is_closed.return_value = False
        popup.bring_to_front = AsyncMock()
        popup.wait_for_load_state = AsyncMock()
        popup.inner_text = AsyncMock(return_value="Gracias")
        popup.close = AsyncMock()
        ctx = SimpleNamespace(pages=[original])
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        runner = ysense.Runner(ctx, cfg, {}, MagicMock())
        card = MagicMock()
        card.evaluate = AsyncMock(return_value=True)
        async def click(*args, **kwargs):
            ctx.pages.append(popup)
            original.on.call_args.args[1](popup)
            return True
        card.click = AsyncMock(side_effect=click)
        with patch.object(ysense.asyncio, "sleep", new_callable=AsyncMock), \
             patch.object(ysense, "close_consent", new_callable=AsyncMock), \
             patch.object(ysense, "clasificar", new_callable=AsyncMock, return_value=("fin_ok", popup)):
            self.assertEqual(await runner._encuesta(original, card), "completed")
        popup.close.assert_awaited_once()

    async def test_popup_after_click_timeout_is_processed(self):
        original = MagicMock(url="https://www.ysense.com/surveys")
        original.is_closed.return_value = False
        popup = MagicMock()
        popup.is_closed.return_value = False
        popup.bring_to_front = AsyncMock()
        popup.wait_for_load_state = AsyncMock()
        popup.inner_text = AsyncMock(return_value="Gracias")
        popup.close = AsyncMock()
        ctx = SimpleNamespace(pages=[original])
        card = MagicMock()
        card.evaluate = AsyncMock(return_value=True)
        async def click(**kwargs):
            def abrir():
                ctx.pages.append(popup)
                original.on.call_args.args[1](popup)
            asyncio.get_running_loop().call_soon(abrir)
            raise TimeoutError("navegación aún pendiente")
        card.click = AsyncMock(side_effect=click)
        runner = ysense.Runner(ctx, copy.deepcopy(ysense.DEFAULT_CONFIG), {}, MagicMock())
        with patch.object(ysense, "frame_activo", new_callable=AsyncMock, return_value=original), \
             patch.object(ysense, "close_consent", new_callable=AsyncMock), \
             patch.object(ysense, "clasificar", new_callable=AsyncMock, return_value=("fin_ok", popup)):
            self.assertEqual(await runner._encuesta(original, card), "completed")
        popup.close.assert_awaited_once()

    async def test_featured_selector_on_listing_is_not_a_question(self):
        page = MagicMock(url="https://www.ysense.com/surveys?sort=featured")
        page.inner_text = AsyncMock(return_value="Complete Surveys and Earn Cash")
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        with patch.object(ysense, "detect_captcha", new_callable=AsyncMock, return_value=(None, None)), \
             patch.object(ysense, "frame_activo", new_callable=AsyncMock, return_value=page), \
             patch.object(ysense, "tipo_pregunta", new_callable=AsyncMock) as tipo:
            self.assertEqual((await ysense.clasificar(page, cfg))[0], "listado")
        tipo.assert_not_awaited()

    async def test_informational_text_is_not_a_question(self):
        page = MagicMock(url="https://example.test/info")
        page.query_selector = AsyncMock(return_value=None)
        page.inner_text = AsyncMock(return_value="Información para el participante. " * 20)
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        with patch.object(ysense, "detect_captcha", new_callable=AsyncMock, return_value=(None, None)), \
             patch.object(ysense, "frame_activo", new_callable=AsyncMock, return_value=page), \
             patch.object(ysense, "tipo_pregunta", new_callable=AsyncMock, return_value="desconocido"), \
             patch.object(ysense, "obtener_opciones", new_callable=AsyncMock, return_value=[]), \
             patch.object(ysense, "hay_inicio", new_callable=AsyncMock, return_value=False):
            self.assertEqual((await ysense.clasificar(page, cfg))[0], "desconocido")

    def test_click_reason_does_not_echo_page_content(self):
        error = TimeoutError('a <div data-secret="fixture"> intercepts pointer events')
        self.assertEqual(ysense.motivo_clic(error), "otro elemento intercepta el clic")

    async def test_failed_click_does_not_process_listing(self):
        page = MagicMock(url="https://www.ysense.com/surveys")
        ctx = SimpleNamespace(pages=[page])
        card = MagicMock()
        card.evaluate = AsyncMock(return_value=True)
        runner = ysense.Runner(ctx, copy.deepcopy(ysense.DEFAULT_CONFIG), {}, MagicMock())
        page.is_closed.return_value = False
        card.click = AsyncMock(side_effect=RuntimeError("clic fallido"))
        with patch.object(ysense, "clasificar", new_callable=AsyncMock) as clasificar:
            self.assertEqual(await runner._encuesta(page, card), "no_abierta")
        clasificar.assert_not_awaited()

    async def test_intercepted_card_retries_only_at_an_exposed_point(self):
        page = MagicMock(url="https://example.test/surveys")
        page.is_closed.return_value = False
        page.evaluate = AsyncMock(return_value={})
        page.inner_text = AsyncMock(return_value="Encuesta completada")
        page.wait_for_load_state = AsyncMock()
        card = MagicMock()
        point = {"x": 25, "y": 30}
        card.evaluate = AsyncMock(side_effect=[True, {"position": point}])

        async def click(**kwargs):
            if "position" not in kwargs:
                raise TimeoutError("another element intercepts pointer events")
            page.url = "https://example.test/fin"

        card.click = AsyncMock(side_effect=click)
        runner = ysense.Runner(SimpleNamespace(pages=[page]), copy.deepcopy(ysense.DEFAULT_CONFIG), {}, MagicMock())
        clock = SimpleNamespace(time=ysense.time.time, monotonic=MagicMock(side_effect=[0, 4, 5]))
        with patch.object(ysense, "time", clock), \
             patch.object(ysense, "frame_activo", new_callable=AsyncMock, return_value=page), \
             patch.object(ysense, "close_consent", new_callable=AsyncMock), \
             patch.object(ysense, "clasificar", new_callable=AsyncMock, return_value=("fin_ok", page)):
            self.assertEqual(await runner._encuesta(page, card), "completed")
        self.assertEqual(card.click.await_count, 2)
        card.click.assert_awaited_with(position=point, timeout=3000)

    async def test_manual_open_uses_existing_browser_without_clicking_card(self):
        page = MagicMock(url="https://example.test/surveys")
        page.is_closed.return_value = False
        page.evaluate = AsyncMock(return_value={})
        page.inner_text = AsyncMock(return_value="Encuesta completada")
        page.wait_for_load_state = AsyncMock()

        async def manual_open():
            page.url = "https://example.test/fin"

        page.bring_to_front = AsyncMock(side_effect=manual_open)
        card = MagicMock(click=AsyncMock())
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["behavior"]["apertura_manual"] = True
        runner = ysense.Runner(SimpleNamespace(pages=[page]), cfg, {}, MagicMock())
        with patch.object(ysense, "frame_activo", new_callable=AsyncMock, return_value=page), \
             patch.object(ysense, "close_consent", new_callable=AsyncMock), \
             patch.object(ysense, "clasificar", new_callable=AsyncMock, return_value=("fin_ok", page)):
            self.assertEqual(await runner._encuesta(page, card, diagnostico=True), "fin_ok")
        card.click.assert_not_awaited()

    async def test_open_survey_details_are_diagnosed_without_clicking(self):
        page = MagicMock(url="https://www.ysense.com/surveys")
        page.is_closed.return_value = False
        page.evaluate = AsyncMock(return_value={"firmas": []})
        page.wait_for_load_state = AsyncMock()
        page.inner_text = AsyncMock(return_value="Detalles de la encuesta")
        card = MagicMock(click=AsyncMock())
        runner = ysense.Runner(SimpleNamespace(pages=[page]), copy.deepcopy(ysense.DEFAULT_CONFIG), {}, MagicMock())
        with patch.object(ysense, "frame_activo", new_callable=AsyncMock, return_value=page), \
             patch.object(ysense, "detectar_ficha_ysense", new_callable=AsyncMock, return_value=True), \
             patch.object(ysense, "close_consent", new_callable=AsyncMock), \
             patch.object(ysense, "clasificar", new_callable=AsyncMock, return_value=("ficha", page)), \
             patch.object(ysense, "clicar_boton", new_callable=AsyncMock) as aceptar:
            self.assertEqual(await runner._encuesta(page, card, diagnostico=True), "ficha")
        self.assertTrue(runner.ficha_preexistente)
        card.click.assert_not_awaited()
        aceptar.assert_not_awaited()

    async def test_existing_details_do_not_credit_unrelated_card(self):
        page = MagicMock()
        page.bring_to_front = AsyncMock()
        page.goto = AsyncMock()
        page.is_closed.return_value = False
        card = MagicMock(inner_text=AsyncMock(return_value="Encuesta distinta"))
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["behavior"].update({"calentamiento": False, "max_surveys": 1, "descanso_prob": 0})
        runner = ysense.Runner(SimpleNamespace(pages=[page]), cfg, {}, MagicMock())
        async def procesar(*args):
            runner.ficha_preexistente = True
            return "completed"
        with patch.object(ysense, "close_consent", new_callable=AsyncMock), \
             patch.object(ysense, "esta_logueado", new_callable=AsyncMock, return_value=True), \
             patch.object(runner, "_tarjetas", new_callable=AsyncMock, return_value=[(card, "survey", 4.0, "123")]), \
             patch.object(runner, "_encuesta", new_callable=AsyncMock, side_effect=procesar), \
             patch.object(runner, "_record") as record:
            self.assertEqual(await runner.run(), 1)
        record.assert_called_once_with("Encuesta ya abierta", "completed")

    async def test_same_tab_navigation_is_processed(self):
        page = MagicMock(url="https://www.ysense.com/surveys")
        page.is_closed.return_value = False
        page.wait_for_load_state = AsyncMock()
        page.inner_text = AsyncMock(return_value="Encuesta completada")
        card = MagicMock()
        card.evaluate = AsyncMock(return_value=True)
        runner = ysense.Runner(SimpleNamespace(pages=[page]), copy.deepcopy(ysense.DEFAULT_CONFIG), {}, MagicMock())
        async def click(*args, **kwargs):
            page.url = "https://example.test/survey"
            return True
        card.click = AsyncMock(side_effect=click)
        with patch.object(ysense, "close_consent", new_callable=AsyncMock), \
             patch.object(ysense, "clasificar", new_callable=AsyncMock, return_value=("fin_ok", page)):
            self.assertEqual(await runner._encuesta(page, card), "completed")

    async def test_new_form_on_same_url_is_processed(self):
        page = MagicMock(url="https://www.ysense.com/surveys")
        page.is_closed.return_value = False
        def evaluar(js, anterior=None):
            if js == ysense.JS_FICHA_YSENSE:
                return False
            if js == ysense.JS_FORMULARIOS_EN_LINEA:
                return {"firmas": []} if anterior is None else {"nueva": True}
            return None
        page.evaluate = AsyncMock(side_effect=evaluar)
        page.wait_for_load_state = AsyncMock()
        page.inner_text = AsyncMock(return_value="Encuesta completada")
        card = MagicMock()
        card.evaluate = AsyncMock(return_value=True)
        card.click = AsyncMock()
        runner = ysense.Runner(SimpleNamespace(pages=[page]), copy.deepcopy(ysense.DEFAULT_CONFIG), {}, MagicMock())
        with patch.object(ysense, "frame_activo", new_callable=AsyncMock, return_value=page), \
             patch.object(ysense, "close_consent", new_callable=AsyncMock), \
             patch.object(ysense, "clasificar", new_callable=AsyncMock, return_value=("fin_ok", page)):
            self.assertEqual(await runner._encuesta(page, card), "completed")

    async def test_opening_another_tab_from_a_survey_is_followed(self):
        original, popup, second = MagicMock(), MagicMock(), MagicMock()
        original.url = "https://www.ysense.com/surveys"
        for p in (popup, second):
            p.is_closed.return_value = False
            p.bring_to_front = AsyncMock()
            p.wait_for_load_state = AsyncMock()
            p.inner_text = AsyncMock(return_value="Encuesta")
            p.close = AsyncMock()
        ctx = SimpleNamespace(pages=[original])
        runner = ysense.Runner(ctx, copy.deepcopy(ysense.DEFAULT_CONFIG), {}, MagicMock())
        card = MagicMock()
        card.evaluate = AsyncMock(return_value=True)
        async def click(*args, **kwargs):
            ctx.pages.append(popup)
            original.on.call_args.args[1](popup)
            return True
        async def next_tab(*args):
            ctx.pages.append(second)
            popup.on.call_args.args[1](second)
            return True
        card.click = AsyncMock(side_effect=click)
        with patch.object(ysense.asyncio, "sleep", new_callable=AsyncMock), \
             patch.object(ysense, "close_consent", new_callable=AsyncMock), \
             patch.object(ysense, "hleer", new_callable=AsyncMock), \
             patch.object(ysense, "clicar_boton", side_effect=next_tab), \
             patch.object(ysense, "clasificar", new_callable=AsyncMock,
                          side_effect=[("ficha", popup), ("fin_ok", second)]):
            self.assertEqual(await runner._encuesta(original, card), "completed")
        popup.close.assert_awaited_once()
        second.close.assert_awaited_once()

    async def test_frame_is_preferred_over_parent_filter(self):
        page = MagicMock()
        frame = MagicMock()
        element = MagicMock()
        element.is_visible = AsyncMock(return_value=True)
        frame.frame_element = AsyncMock(return_value=element)
        page.frames = [page.main_frame, frame]
        with patch.object(ysense, "tipo_pregunta", new_callable=AsyncMock, return_value="unica"):
            self.assertIs(await ysense.frame_activo(page), frame)

    async def test_select_uses_visible_control_and_original_option_index(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["profile"]["genero"] = "Mujer"
        motor = ysense.Motor(cfg, MagicMock())
        hidden, select = MagicMock(), MagicMock()
        hidden.is_visible = AsyncMock(return_value=False)
        select.is_visible = AsyncMock(return_value=True)
        select.is_enabled = AsyncMock(return_value=True)
        select.get_attribute = AsyncMock(return_value=None)
        select.select_option = AsyncMock()
        options = []
        for text, value, enabled in [("Selecciona", "", True), ("Hombre", "h", True),
                                     ("Otra opción", "x", False), ("Mujer", "m", True)]:
            option = MagicMock()
            option.inner_text = AsyncMock(return_value=text)
            option.is_enabled = AsyncMock(return_value=enabled)
            option.get_attribute = AsyncMock(return_value=value)
            options.append(option)
        select.query_selector_all = AsyncMock(return_value=options)
        frame = MagicMock()
        frame.query_selector_all = AsyncMock(return_value=[hidden, select])
        with patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock,
                          return_value={"indices": [1], "confirmar": False}):
            self.assertEqual(await motor._desplegable(None, frame, "¿Cuál es tu género?"), "ok")
        select.select_option.assert_awaited_once_with(index=3)

    async def test_education_confirmed_once_and_passed_to_ai(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["profile"]["educacion"] = "Licenciatura"
        memory = ysense.Memoria(cfg)
        motor = ysense.Motor(cfg, memory)
        options = ["Secundaria", "Universidad"]
        ai = AsyncMock(return_value={"indices": [0], "confirmar": False})
        with patch.object(ysense.sys.stdin, "isatty", return_value=True), \
             patch.object(ysense, "ask_user", new_callable=AsyncMock, return_value="Secundaria") as ask, \
             patch.object(ysense, "save_config") as save, \
             patch.object(ysense, "consultar_chatgpt", ai):
            self.assertEqual(await motor._resolver("Nivel de estudios", options), ["Secundaria"])
            self.assertEqual(await motor._resolver("Nivel de estudios", options), ["Secundaria"])
        ask.assert_awaited_once()
        save.assert_called_once()
        self.assertEqual(cfg["profile"]["educacion"], "Secundaria")

    async def test_confirmed_inference_reused_after_reload(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(ysense, "MEM_PATH", Path(directory) / "memoria.json"):
            memory = ysense.Memoria(cfg)
            motor = ysense.Motor(cfg, memory)
            ai = AsyncMock(return_value={"indices": [1], "confirmar": True})
            with patch.object(ysense.sys.stdin, "isatty", return_value=True), \
                 patch.object(ysense, "ask_user", new_callable=AsyncMock, return_value="2"), \
                 patch.object(ysense, "consultar_chatgpt", ai):
                self.assertEqual(await motor._resolver("¿Qué producto prefiere?", ["A", "B"]), ["B"])
            reloaded = ysense.Motor(cfg, ysense.Memoria(cfg))
            with patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock) as unused:
                self.assertEqual(await reloaded._resolver("¿Qué producto prefiere?", ["A", "B"]), ["B"])
                unused.assert_not_awaited()

    async def test_confirm_all_rejects_unconfirmed_guess_and_reuses_correction(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"confirmar_todas": True}
        cfg["behavior"]["ask_when_unsure"] = False
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(ysense, "MEM_PATH", Path(directory) / "memoria.json"):
            motor = ysense.Motor(cfg, ysense.Memoria(cfg))
            answer = {"indices": [0], "confirmar": False}
            with patch.object(ysense.sys.stdin, "isatty", return_value=True), \
                 patch.object(ysense, "ask_user", new_callable=AsyncMock, return_value="2") as ask, \
                 patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock, return_value=answer):
                self.assertEqual(await motor._resolver("¿Compraste una bicicleta?", ["Sí", "No"]), ["No"])
            ask.assert_awaited_once()
            reloaded = ysense.Motor(cfg, ysense.Memoria(cfg))
            with patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock) as unused:
                self.assertEqual(await reloaded._resolver("¿Compraste una bicicleta?", ["Sí", "No"]), ["No"])
            unused.assert_not_awaited()

    async def test_confirm_all_without_console_does_not_use_guess(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"confirmar_todas": True}
        motor = ysense.Motor(cfg, ysense.Memoria(cfg))
        with patch.object(ysense.sys.stdin, "isatty", return_value=False), \
             patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock,
                          return_value={"indices": [0], "confirmar": False}):
            with self.assertRaises(ysense.RespuestaPendiente):
                await motor._resolver("¿Compraste una bicicleta?", ["Sí", "No"])

    async def test_confirm_all_handles_missing_ai_confirmation_flag(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"confirmar_todas": True}
        cfg["memoria"]["activa"] = False
        motor = ysense.Motor(cfg, ysense.Memoria(cfg))
        with patch.object(ysense.sys.stdin, "isatty", return_value=True), \
             patch.object(ysense, "ask_user", new_callable=AsyncMock, return_value="Su música") as ask, \
             patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock,
                          return_value={"texto": "No conozco sus gustos"}):
            self.assertEqual(await motor._resolver("¿Qué te gusta de tu cantante favorito?"), ["Su música"])
        ask.assert_awaited_once()

    def test_transient_code_detection_does_not_match_postal_code(self):
        for question in ("Por favor, escribe el siguiente código en el cuadro de texto:",
                         "Enter the code shown in the image", "Write the following code"):
            with self.subTest(question=question):
                self.assertTrue(ysense.es_codigo_transitorio(question))
        for question in ("Introduce tu código postal", "Escribe el siguiente código postal",
                         "¿Sabes escribir código de programación?"):
            with self.subTest(question=question):
                self.assertFalse(ysense.es_codigo_transitorio(question))

    async def test_changing_code_is_asked_each_time_and_never_reused(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        memory = ysense.Memoria(cfg)
        question = "Por favor, escribe el siguiente código en el cuadro de texto:"
        signature = memory.firma(question, [])
        memory.guardar(signature, question, ["antiguo"], confirmada=True)
        motor = ysense.Motor(cfg, memory)
        with patch.object(ysense.sys.stdin, "isatty", return_value=True), \
             patch.object(ysense, "ask_user", new_callable=AsyncMock, side_effect=["A12", "B34"]) as ask, \
             patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock) as ai, \
             patch.object(memory, "guardar") as save:
            self.assertEqual(await motor._resolver(question), ["A12"])
            self.assertEqual(await motor._resolver(question), ["B34"])
        self.assertEqual(ask.await_count, 2)
        ai.assert_not_awaited()
        save.assert_not_called()

    async def test_code_requires_interactive_nonempty_answer(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        motor = ysense.Motor(cfg, ysense.Memoria(cfg))
        question = "Escribe el código mostrado en la imagen"
        with patch.object(ysense.sys.stdin, "isatty", return_value=False), \
             patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock) as ai:
            with self.assertRaises(ysense.RespuestaPendiente):
                await motor._resolver(question)
        ai.assert_not_awaited()
        with patch.object(ysense.sys.stdin, "isatty", return_value=True), \
             patch.object(ysense, "ask_user", new_callable=AsyncMock, return_value=""):
            with self.assertRaises(ysense.RespuestaPendiente):
                await motor._resolver(question)
        cfg["behavior"]["ask_when_unsure"] = False
        with patch.object(ysense.sys.stdin, "isatty", return_value=True), \
             patch.object(ysense, "ask_user", new_callable=AsyncMock) as ask:
            with self.assertRaises(ysense.RespuestaPendiente):
                await motor._resolver(question)
        ask.assert_not_awaited()

    async def test_previous_code_is_not_sent_in_ai_history(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        memory = ysense.Memoria(cfg)
        code_question = "Escribe el código mostrado en la imagen"
        memory.guardar(memory.firma(code_question, []), code_question, ["anterior"], confirmada=True)
        motor = ysense.Motor(cfg, memory)
        with patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock,
                          return_value={"indices": [0], "confirmar": False}) as ai:
            self.assertEqual(await motor._resolver("¿En qué ciudad vives?", ["Puebla", "Mérida"]), ["Puebla"])
        self.assertEqual(ai.await_args.args[4], [])

    def test_runtime_options_are_not_saved_in_config(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["_runtime"] = {"confirmar_todas": True}
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(ysense, "CONFIG_PATH", Path(directory) / "config.json"):
            ysense.save_config(cfg)
            loaded, _ = ysense.load_config()
        self.assertNotIn("_runtime", loaded)

    async def test_invalid_or_unconfirmed_ai_response_stops(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["behavior"]["ask_when_unsure"] = False
        motor = ysense.Motor(cfg, ysense.Memoria(cfg))
        for answer in ({"indices": [4], "confirmar": False},
                       {"indices": [0], "confirmar": "false"},
                       {"indices": [0], "confirmar": True}):
            with self.subTest(answer=answer), \
                 patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock, return_value=answer):
                with self.assertRaises(ysense.RespuestaPendiente):
                    await motor._resolver("¿Qué producto prefiere?", ["A", "B"])

    def test_short_question_has_memory_signature(self):
        self.assertTrue(ysense.Memoria.firma("Edad", ["18", "25"]))
        self.assertEqual(ysense.Memoria.firma("", ["18", "25"]), "")

    async def test_legacy_answer_and_changed_profile_do_not_override_ai(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        memory = ysense.Memoria(cfg)
        question = "¿Cuál es tu ciudad?"
        options = ["Mérida", "Puebla"]
        signature = memory.firma(question, options)
        memory.data[signature] = {"p": question, "r": ["Mérida"]}
        motor = ysense.Motor(cfg, memory)
        ai = AsyncMock(return_value={"indices": [1], "confirmar": False})
        with patch.object(ysense, "consultar_chatgpt", ai), patch.object(memory, "flush"):
            self.assertEqual(await motor._resolver(question, options), ["Puebla"])
            memory.guardar(signature, question, ["Mérida"], confirmada=True)
            cfg["profile"]["ciudad"] = "Puebla"
            self.assertEqual(await motor._resolver(question, options), ["Puebla"])
        self.assertEqual(ai.await_count, 2)

    async def test_pending_response_stops_session_loop(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        with patch.object(ysense, "session", new_callable=AsyncMock,
                          side_effect=ysense.RespuestaPendiente("pendiente")) as session, \
             patch.object(ysense.asyncio, "sleep", new_callable=AsyncMock) as sleep:
            await ysense.main_loop(cfg)
        session.assert_awaited_once()
        sleep.assert_not_awaited()

    async def test_missing_key_stops_without_guessing(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        with patch.dict("os.environ", {"OPENAI_API_KEY": "", "OPENAI_BASE_URL": "https://api.openai.com/v1"}):
            with self.assertRaises(ysense.RespuestaPendiente):
                await ysense.consultar_chatgpt(cfg, "Pregunta", ["A", "B"], False, [])

    def test_ia_connection_defaults_and_explicit_overrides(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        for env, expected in (
            ({}, ("http://127.0.0.1:11434/v1", "qwen2.5:3b", "ollama", True)),
            ({"OPENAI_BASE_URL": "http://localhost:11434/v1"}, ("http://localhost:11434/v1", "qwen2.5:3b", "ollama", True)),
            ({"OPENAI_MODEL": "modelo-local"}, ("http://127.0.0.1:11434/v1", "modelo-local", "ollama", True)),
            ({"OPENAI_API_KEY": "clave-prueba"}, ("https://api.openai.com/v1", cfg["ia"]["modelo"], "clave-prueba", False)),
            ({"OPENAI_API_KEY": "clave-prueba", "OPENAI_BASE_URL": "https://example.test/v1",
              "OPENAI_MODEL": "otro-modelo"}, ("https://example.test/v1", "otro-modelo", "clave-prueba", False)),
        ):
            with self.subTest(env=env), patch.dict("os.environ", env, clear=True):
                self.assertEqual(ysense.conexion_ia(cfg), expected)

    async def test_default_local_provider_failure_is_actionable(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        client = MagicMock(post=AsyncMock(side_effect=ConnectionError("no local server")))
        context = MagicMock(__aenter__=AsyncMock(return_value=client), __aexit__=AsyncMock(return_value=False))
        httpx = SimpleNamespace(AsyncClient=MagicMock(return_value=context), HTTPStatusError=RuntimeError,
                               TimeoutException=TimeoutError, RequestError=ConnectionError)
        with patch.dict(sys.modules, {"httpx": httpx}), patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(ysense.RespuestaPendiente, "Ollama"):
                await ysense.consultar_chatgpt(cfg, "Pregunta", ["A"], False, [])
        self.assertEqual(client.post.await_args.args[0], "http://127.0.0.1:11434/v1/chat/completions")
        self.assertEqual(client.post.await_args.kwargs["json"]["model"], "qwen2.5:3b")

    def test_api_error_messages_identify_status_without_provider_text(self):
        self.assertIn("HTTP 401", ysense.describir_error_ia(401))
        self.assertIn("clave", ysense.describir_error_ia(401))
        self.assertIn("facturación", ysense.describir_error_ia(429, "insufficient_quota"))
        self.assertIn("modelo", ysense.describir_error_ia(404, "model_not_found"))
        self.assertIn("HTTP 500", ysense.describir_error_ia(500))

    async def test_api_check_uses_only_synthetic_profile(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["profile"]["nombre"] = "nombre privado"
        with patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock,
                          return_value={"indices": [0], "confirmar": False}) as consultar:
            self.assertEqual(await ysense.do_check_ia(cfg), 0)
        self.assertEqual(consultar.await_args.args[0]["profile"], {})

    async def test_api_check_reports_failure(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        with patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock,
                          side_effect=ysense.RespuestaPendiente("HTTP 401")):
            self.assertEqual(await ysense.do_check_ia(cfg), 1)

    async def test_ai_audit_exercises_generation_and_both_review_outcomes(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["profile"]["nombre"] = "nombre privado"
        for verdicts, code, diagnostic in (
            ([{"valida": True}, {"valida": False}], 0, "contradictoria: OK"),
            ([{"valida": False}, {"valida": False}], 1, "rechazó una respuesta respaldada"),
            ([{"valida": True}, {"valida": True}], 1, "aceptó una respuesta contradictoria"),
            ([{"valida": "true"}, {"valida": False}], 1, "veredicto inválido"),
        ):
            with self.subTest(verdicts=verdicts), patch.object(ysense, "consultar_chatgpt",
                new_callable=AsyncMock,
                side_effect=[{"indices": [1, 0], "confirmar": False}, *verdicts]
            ) as consultar, patch("builtins.print") as output:
                self.assertEqual(await ysense.do_auditar_ia(cfg), code)
                self.assertTrue(any(diagnostic in call.args[0] for call in output.call_args_list))
                self.assertEqual(consultar.await_count, 3)
                for call in consultar.await_args_list:
                    self.assertEqual(call.args[0]["profile"], {})
                    self.assertTrue(call.args[3])
                self.assertEqual(consultar.await_args_list[1].kwargs["revisar"], ["Televisión", "Consola"])
                self.assertEqual(consultar.await_args_list[2].kwargs["revisar"], ["Cámara"])

    async def test_login_awaits_captcha_detection(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["login"].update(email="fixture@example.test", password_enc="fixture")
        page = MagicMock()
        page.goto = AsyncMock()
        page.wait_for_load_state = AsyncMock()
        field = MagicMock()
        with patch.object(ysense, "dec", return_value="fixture"), \
             patch.object(ysense, "close_consent", new_callable=AsyncMock), \
             patch.object(ysense, "first", new_callable=AsyncMock, return_value=field), \
             patch.object(ysense, "hclick", new_callable=AsyncMock, return_value=True), \
             patch.object(ysense, "htype", new_callable=AsyncMock), \
             patch.object(ysense, "hpause", new_callable=AsyncMock), \
             patch.object(ysense, "detect_captcha", new_callable=AsyncMock, return_value=("captcha", None)) as detect, \
             patch.object(ysense, "handle_captcha", new_callable=AsyncMock) as solve, \
             patch.object(ysense, "esta_logueado", new_callable=AsyncMock, return_value=True):
            self.assertTrue(await ysense.login(page, cfg))
        detect.assert_awaited_once()
        solve.assert_awaited_once()

    async def test_login_test_accepts_existing_session(self):
        import sys
        page = MagicMock()
        page.goto = AsyncMock()
        ctx = SimpleNamespace(pages=[page], close=AsyncMock())
        pw = SimpleNamespace(stop=AsyncMock())
        provider = MagicMock()
        provider.start = AsyncMock(return_value=pw)
        modules = {"playwright": MagicMock(),
                   "playwright.async_api": SimpleNamespace(async_playwright=lambda: provider)}
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        with patch.dict(sys.modules, modules), patch.object(ysense, "cargar_fingerprint"), \
             patch.object(ysense, "launch", new_callable=AsyncMock, return_value=ctx), \
             patch.object(ysense, "close_consent", new_callable=AsyncMock), \
             patch.object(ysense, "esta_logueado", new_callable=AsyncMock, return_value=True), \
             patch.object(ysense, "login", new_callable=AsyncMock) as login, \
             patch.object(ysense.asyncio, "sleep", new_callable=AsyncMock):
            self.assertTrue(await ysense._prueba_login(cfg))
        login.assert_not_awaited()

    async def test_open_text_uses_ai_and_never_random_fallback(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        motor = ysense.Motor(cfg, ysense.Memoria(cfg))
        field = MagicMock()
        field.fill = AsyncMock()
        field.input_value = AsyncMock(return_value="Texto del perfil")
        field.is_visible = AsyncMock(return_value=True)
        field.is_enabled = AsyncMock(return_value=True)
        frame = MagicMock()
        frame.query_selector = AsyncMock(return_value=None)
        frame.query_selector_all = AsyncMock(side_effect=lambda sel: [field] if sel == "textarea" else [])
        with patch.object(ysense, "consultar_chatgpt", new_callable=AsyncMock,
                          return_value={"texto": "Texto del perfil", "confirmar": False}):
            self.assertEqual(await motor._texto(None, frame, "¿Qué prefieres?"), "ok")
        field.fill.assert_awaited_once_with("Texto del perfil")

    async def test_failed_open_does_not_trigger_long_break(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["behavior"].update(max_surveys=1, calentamiento=False, descanso_prob=1)
        page = MagicMock()
        page.bring_to_front = AsyncMock()
        page.goto = AsyncMock()
        page.is_closed.return_value = False
        card = MagicMock()
        card.inner_text = AsyncMock(return_value="Encuesta")
        runner = ysense.Runner(SimpleNamespace(pages=[page]), cfg, {}, MagicMock())
        with patch.object(ysense, "close_consent", new_callable=AsyncMock), \
             patch.object(ysense, "esta_logueado", new_callable=AsyncMock, return_value=True), \
             patch.object(runner, "_tarjetas", new_callable=AsyncMock, return_value=[(card, "survey", 1, "test")]), \
             patch.object(runner, "_encuesta", new_callable=AsyncMock, return_value="no_abierta"), \
             patch.object(runner, "_record"), patch.object(ysense.asyncio, "sleep", new_callable=AsyncMock) as sleep:
            self.assertEqual(await runner.run(), 1)
        sleep.assert_not_awaited()

    async def test_session_stops_after_three_unopened_surveys(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["behavior"].update(max_surveys=20, calentamiento=False, descanso_prob=1)
        page = MagicMock()
        page.bring_to_front = AsyncMock()
        page.goto = AsyncMock()
        page.is_closed.return_value = False
        card = MagicMock()
        card.inner_text = AsyncMock(return_value="Encuesta")
        runner = ysense.Runner(SimpleNamespace(pages=[page]), cfg, {}, MagicMock())
        with patch.object(ysense, "close_consent", new_callable=AsyncMock), \
             patch.object(ysense, "esta_logueado", new_callable=AsyncMock, return_value=True), \
             patch.object(runner, "_tarjetas", new_callable=AsyncMock, return_value=[(card, "survey", 1, "test")]), \
             patch.object(runner, "_encuesta", new_callable=AsyncMock, return_value="no_abierta") as attempt, \
             patch.object(runner, "_record"), patch.object(ysense.asyncio, "sleep", new_callable=AsyncMock):
            with self.assertRaisesRegex(ysense.RespuestaPendiente, "tres encuestas"):
                await runner.run()
        self.assertEqual(attempt.await_count, 3)

    async def test_empty_list_does_not_extend_session(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["behavior"].update(max_minutes=1, calentamiento=False)
        page = MagicMock()
        page.bring_to_front = AsyncMock()
        page.goto = AsyncMock()
        page.is_closed.return_value = False
        runner = ysense.Runner(SimpleNamespace(pages=[page]), cfg, {}, MagicMock())
        clock = [runner.deadline - 10]
        async def sleep(seconds):
            clock[0] += seconds
        with patch.object(ysense.time, "time", side_effect=lambda: clock[0]), \
             patch.object(ysense.asyncio, "sleep", side_effect=sleep), \
             patch.object(ysense, "close_consent", new_callable=AsyncMock), \
             patch.object(ysense, "esta_logueado", new_callable=AsyncMock, return_value=True), \
             patch.object(runner, "_tarjetas", new_callable=AsyncMock, return_value=[]):
            self.assertEqual(await runner.run(), 0)
        self.assertEqual(clock[0], runner.deadline)

    async def test_memory_remains_dirty_after_failed_write(self):
        memory = ysense.Memoria(copy.deepcopy(ysense.DEFAULT_CONFIG))
        memory._sucio = True
        with patch.object(ysense, "save_json", side_effect=OSError("fallo")):
            memory.flush()
        self.assertTrue(memory._sucio)
        with patch.object(ysense, "save_json") as save:
            memory.flush()
        save.assert_called_once()
        self.assertFalse(memory._sucio)


if __name__ == "__main__":
    unittest.main()
