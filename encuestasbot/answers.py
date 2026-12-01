"""Motor de respuestas de ySense."""
from __future__ import annotations

import asyncio
import hashlib
import json
import random
import re
import sys

from encuestasbot import persona as perfil_compartido


# Solo equivalencias explícitas. Una similitud de palabras no autoriza reutilizar un dato.
_PREGUNTAS_LABORALES = {
    "sector": {
        "cual de las siguientes categorias describe mejor la actividad principal de su empresa",
        "cual es la actividad principal de su empresa",
        "en que sector trabaja su empresa",
    },
    "puesto": {
        "cual es su puesto de trabajo nivel de responsabilidad",
        "cual es su nivel de responsabilidad en su puesto de trabajo",
        "cual es su nivel de responsabilidad laboral",
    },
    "personal": {
        "aproximadamente cuantos trabajadores tiene su organizacion todos los lugares",
        "aproximadamente cuantos trabajadores tiene su organizacion en todos sus centros",
        "cuantos empleados tiene su organizacion en total",
        "cuantas personas trabajan en su organizacion en total",
    },
}


class MotorPrincipal:
    def __init__(self, cfg: dict, memoria):
        self.cfg = cfg
        self.p = cfg["profile"]
        self.mem = memoria
        self.pendientes = []

    def _automatico(self):
        return bool(self.cfg.get("_runtime", {}).get("automatico"))

    def _dato_laboral(self, pregunta):
        texto = " ".join(self.entorno.norm(pregunta).split())
        return next((clave for clave, variantes in _PREGUNTAS_LABORALES.items() if texto in variantes), None)

    def _respuesta_aprendida(self, pregunta, opciones, perfil_hash):
        clave = self._dato_laboral(pregunta)
        if not clave or not self.cfg["memoria"]["activa"] or not self.cfg["memoria"]["reusar"]:
            return None
        def normalizar(valor):
            return " ".join(valor.casefold().split())

        aprendidas = set()
        for registro in self.mem.data.values():
            if (not isinstance(registro, dict) or registro.get("confirmada") is not True
                    or registro.get("perfil_hash") != perfil_hash or not isinstance(registro.get("p"), str)
                    or self._dato_laboral(registro["p"]) != clave):
                continue
            valores = registro.get("r")
            if isinstance(valores, list) and len(valores) == 1 and isinstance(valores[0], str):
                aprendidas.add(normalizar(valores[0]))
        if len(aprendidas) == 1:
            coincidencias = [o for o in opciones if normalizar(o) in aprendidas]
            if len(coincidencias) == 1:
                return coincidencias
        return None

    def _historial_automatico(self, pregunta, perfil_hash):
        def terminos(valor):
            comunes = {"cual", "cuales", "tienes", "tiene", "cosas", "casa", "hogar",
                       "what", "which", "your", "have", "things", "home"}
            return {x for x in re.findall(r"[^\W\d_]+", self.entorno.norm(valor)) if len(x) > 3} - comunes

        actuales = terminos(pregunta)
        encontrados = []
        for v in self.mem.data.values():
            if not isinstance(v, dict) or not isinstance(v.get("p"), str):
                continue
            if self.entorno.es_codigo_transitorio(v["p"]) or not isinstance(v.get("r"), list):
                continue
            if v.get("perfil_hash") and v["perfil_hash"] != perfil_hash:
                continue
            if not all(isinstance(x, str) for x in v["r"]):
                continue
            origen = "confirmada" if v.get("confirmada") is True or v.get("origen") == "perfil" else "inferida"
            similitud = len(actuales & terminos(v["p"]))
            if not similitud or (origen == "inferida" and self.entorno.norm(v["p"]) == self.entorno.norm(pregunta)):
                continue
            encontrados.append((similitud, origen == "confirmada", str(v.get("ts") or ""),
                                {"pregunta": v["p"], "respuesta": v["r"], "origen": origen}))
        encontrados.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
        return [x[3] for x in encontrados[:30]]

    def _guardar_pendientes(self):
        for firma, pregunta, valores, origen in self.pendientes:
            self.mem.guardar(firma, pregunta, valores, origen=origen)
        if self.pendientes:
            self.mem.flush()
            if self.mem._sucio:
                raise self.entorno.RespuestaPendiente("No se pudo guardar la memoria de respuestas.")
        self.pendientes = []

    def _opcion_neutra(self, opciones: list) -> int:
        for i, o in enumerate(opciones):
            if self.entorno.norm(o) in self.entorno.NEUTRAS:
                return i
        return 0

    async def _consentimiento(self, page, frame) -> int:
        """Marca checkboxes de aceptación si los hay. Devuelve cuántos marcó."""
        try:
            sels = ["input[type=checkbox]", "[role=checkbox]"]
            marcados = 0
            alcance = await self.entorno.alcance_encuesta(frame)
            for s in sels:
                for el in await alcance.query_selector_all(s):
                    if not await el.is_visible():
                        continue
                    txt = await el.evaluate("""(e) => {
                      const lab = e.id ? document.querySelector('label[for="' + e.id + '"]') : null;
                      if (lab) return lab.innerText;
                      if (e.closest('label')) return e.closest('label').innerText;
                      return (e.parentElement ? e.parentElement.innerText : '') || '';
                    }""")
                    if not re.search(r"(acepto|aceptar|t[eé]rminos|terminos|"
                                     r"condiciones|consentimiento|pol[ií]tica|"
                                     r"terms|agree|privacy)", self.entorno.norm(txt)):
                        continue
                    if await el.evaluate("(e) => e.checked"):
                        continue
                    if await self.entorno.hclick(page, el, self.cfg):
                        marcados += 1
                        await asyncio.sleep(random.uniform(0.1, 0.3))
            return marcados
        except Exception as e:
            self.entorno.log.debug("consentimiento: %s", e)
            return 0

    async def _confirmar_educacion(self, pregunta):
        if self.entorno.match_key(pregunta) != "educacion":
            return
        actual = str(self.p.get("educacion") or "")
        if actual and self.cfg["ia"].get("educacion_confirmada") == actual:
            return
        if ((not self.cfg["behavior"]["ask_when_unsure"] and
             not self.cfg.get("_runtime", {}).get("confirmar_todas")) or
                not sys.stdin or not sys.stdin.isatty()):
            raise self.entorno.RespuestaPendiente("Confirma tu nivel educativo en una consola interactiva.")
        valor = (await self.entorno.ask_user("  Escribe tu nivel educativo real: ")).strip()
        if not valor:
            raise self.entorno.RespuestaPendiente("Falta confirmar tu nivel educativo.")
        self.p["educacion"] = valor
        self.cfg["ia"]["educacion_confirmada"] = valor
        self.entorno.save_config(self.cfg)
        if perfil_compartido:
            perfil_compartido.actualizar(self.p)

    async def _resolver(self, pregunta, opciones=None, multi=False, requisitos=None, ignorar_memoria=False):
        opciones = opciones or []
        automatico = self._automatico()
        if not opciones and self.entorno.es_codigo_transitorio(pregunta):
            if automatico:
                raise self.entorno.RespuestaPendiente("No se pudo leer el código visible.")
            confirmar_todas = self.cfg.get("_runtime", {}).get("confirmar_todas", False)
            if ((not self.cfg["behavior"]["ask_when_unsure"] and not confirmar_todas) or
                    not sys.stdin or not sys.stdin.isatty()):
                raise self.entorno.RespuestaPendiente("El código visible necesita introducirse en una consola interactiva.")
            print("\n  Pregunta: " + pregunta)
            valor = (await self.entorno.ask_user("  Escribe el código que ves en el navegador: ")).strip()
            if not valor:
                raise self.entorno.RespuestaPendiente("Falta el código visible en el navegador.")
            return [valor[:1000]]
        if not automatico:
            await self._confirmar_educacion(pregunta)
        firma = self.entorno.Memoria.firma(pregunta, opciones)
        anterior = self.mem.obtener(firma)
        perfil_hash = hashlib.sha256(json.dumps(self.p, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        firma_automatica = firma + ":" + perfil_hash if automatico and firma else firma
        anterior_automatico = self.mem.obtener(firma_automatica) if automatico else None
        clave_perfil = self.entorno.perfil_directo(pregunta) if automatico and opciones and not multi else None
        if clave_perfil and (clave_perfil != "educacion" or
                             self.cfg["ia"].get("educacion_confirmada") == self.p.get("educacion")):
            valor_perfil = self.entorno.norm(str(self.p.get(clave_perfil) or ""))
            coincidencias = [o for o in opciones if valor_perfil and self.entorno.norm(o) == valor_perfil]
            if len(coincidencias) == 1:
                if not isinstance(anterior, dict) or anterior.get("confirmada") is not True:
                    self.pendientes.append((firma_automatica, pregunta, coincidencias, "perfil"))
                return coincidencias
        if clave_perfil in {"ciudad", "estado"}:
            descartes = {"ninguna de las anteriores", "ninguno de los anteriores",
                         "none of the above"}
            alternativas = [o for o in opciones if " ".join(self.entorno.norm(o).split()) in descartes]
            if valor_perfil and not coincidencias and len(alternativas) == 1:
                return alternativas
            raise self.entorno.RespuestaPendiente("La residencia del perfil no tiene una opción inequívoca.")
        if (not ignorar_memoria and isinstance(anterior, dict) and anterior.get("confirmada") is True and
                anterior.get("perfil_hash") == perfil_hash):
            valores = anterior.get("r")
            if isinstance(valores, list) and valores and all(isinstance(x, str) for x in valores):
                if (opciones and all(x in opciones for x in valores) and (multi or len(valores) == 1)) or (not opciones and len(valores) == 1 and (not requisitos or self.entorno.texto_cumple(valores[0], requisitos))):
                    self.entorno.log.info("    Usando una respuesta confirmada en la memoria.")
                    return valores

        if opciones and not ignorar_memoria:
            aprendida = self._respuesta_aprendida(pregunta, opciones, perfil_hash)
            if aprendida:
                self.entorno.log.info("    Usando una respuesta confirmada en la memoria.")
                return aprendida

        if clave_perfil == "clase_socioeconomica":
            raise self.entorno.RespuestaPendiente("Falta una respuesta confirmada para la clase socioeconómica.")

        candidata = None
        if (opciones and not ignorar_memoria and isinstance(anterior_automatico, dict)
                and anterior_automatico.get("origen") == "inferida"
                and anterior_automatico.get("perfil_hash") == perfil_hash):
            valores = anterior_automatico.get("r")
            if (isinstance(valores, list) and valores and all(isinstance(x, str) and x in opciones for x in valores)
                    and len(set(valores)) == len(valores) and (multi or len(valores) == 1)):
                candidata = valores

        historial = [{"pregunta": v.get("p"), "respuesta": v.get("r")}
                     for v in self.mem.data.values()
                     if isinstance(v, dict) and v.get("confirmada") is True
                     and v.get("perfil_hash") == perfil_hash
                     and not self.entorno.es_codigo_transitorio(v.get("p") or "")][-30:]
        if automatico:
            historial = self._historial_automatico(pregunta, perfil_hash)
        pregunta_ia = pregunta
        if requisitos and not opciones:
            limites = []
            if requisitos["palabras"]:
                limites.append("al menos %d palabras" % requisitos["palabras"])
            if requisitos["caracteres"]:
                limites.append("al menos %d caracteres" % requisitos["caracteres"])
            if requisitos["maximo"] is not None:
                limites.append("como máximo %d caracteres" % requisitos["maximo"])
            if requisitos.get("frases"):
                modo = "exactamente" if requisitos["frases_exactas"] else "al menos"
                limites.append(f"{modo} {requisitos['frases']} frases con puntuación final")
            if limites:
                pregunta_ia += "\nLa respuesta debe tener " + ", ".join(limites) + "."
        if automatico:
            rechazadas = []
            if candidata is not None:
                if await self.entorno.verificar_coherencia(self.cfg, pregunta_ia, opciones, multi, historial, candidata):
                    return candidata
                rechazadas.append(candidata)
            for intento in range(3):
                self.entorno.log.info("    Consultando IA (%s).", "selección" if opciones else "texto libre")
                contexto = {"rechazada": rechazadas} if rechazadas else {}
                data = await self.entorno.consultar_chatgpt(self.cfg, pregunta_ia, opciones, multi, historial, **contexto)
                try:
                    valores = self.entorno.interpretar_respuesta_ia(data, opciones, multi, requisitos, False)
                except self.entorno.RespuestaPendiente as exc:
                    motivo = str(exc)
                else:
                    error = self.entorno.error_texto(valores[0], requisitos) if not opciones and requisitos else None
                    if error:
                        motivo = error
                    elif valores in rechazadas:
                        motivo = "La IA repitió una propuesta que no superó la revisión de coherencia."
                    elif await self.entorno.verificar_coherencia(self.cfg, pregunta_ia, opciones, multi, historial, valores):
                        self.pendientes.append((firma_automatica, pregunta, valores, "inferida"))
                        return valores
                    else:
                        motivo = "No se pudo verificar la coherencia de la respuesta."
                    rechazadas.append(valores)
                self.entorno.log.warning("    %s (intento %d)", motivo, intento + 1)
            raise self.entorno.RespuestaPendiente(motivo)

        self.entorno.log.info("    Consultando IA (%s).", "selección" if opciones else "texto libre")
        data = await self.entorno.consultar_chatgpt(self.cfg, pregunta_ia, opciones, multi, historial)
        confirmar_todas = self.cfg.get("_runtime", {}).get("confirmar_todas", False)
        valores = self.entorno.interpretar_respuesta_ia(data, opciones, multi, requisitos, not confirmar_todas)
        contar_frases = not opciones and requisitos and requisitos.get("frases")
        error = None
        if contar_frases:
            for _ in range(2):
                if self.entorno.texto_cumple(valores[0], requisitos):
                    break
                data = await self.entorno.consultar_chatgpt(
                    self.cfg, pregunta_ia, opciones, multi, historial, rechazada=[valores])
                valores = self.entorno.interpretar_respuesta_ia(
                    data, opciones, multi, requisitos, not confirmar_todas)
            error = self.entorno.error_texto(valores[0], requisitos)
        if confirmar_todas or data["confirmar"] or error:
            if ((not self.cfg["behavior"]["ask_when_unsure"] and not confirmar_todas) or
                    not sys.stdin or not sys.stdin.isatty()):
                raise self.entorno.RespuestaPendiente(
                    error or "La respuesta necesita confirmación en una consola interactiva.")
            print("\n  Pregunta: " + pregunta)
            if opciones:
                for i, opcion in enumerate(opciones, 1):
                    print("   %d. %s" % (i, opcion))
                print("  Propuesta: " + ", ".join(valores))
                respuesta = (await self.entorno.ask_user("  Confirma con números separados por coma: ")).strip()
                if not re.fullmatch(r"\d+(?:\s*,\s*\d+)*", respuesta):
                    raise self.entorno.RespuestaPendiente("Respuesta no confirmada.")
                elegidas = [int(x.strip()) - 1 for x in respuesta.split(",")]
                if (any(i < 0 or i >= len(opciones) for i in elegidas) or
                    len(set(elegidas)) != len(elegidas) or (not multi and len(elegidas) != 1)):
                    raise self.entorno.RespuestaPendiente("Respuesta no confirmada.")
                valores = [opciones[i] for i in elegidas]
            else:
                if error:
                    print("  La IA no generó una propuesta válida. " + error)
                else:
                    print("  Propuesta: " + valores[0])
                for intento in range(3 if contar_frases else 1):
                    confirmado = (await self.entorno.ask_user(
                        "  Escribe tu respuesta completa (Enter en blanco la deja pendiente): ")).strip()
                    if not confirmado:
                        raise self.entorno.RespuestaPendiente("No se recibió una respuesta escrita.")
                    valores = [confirmado[:5000 if requisitos else 1000]]
                    error = self.entorno.error_texto(valores[0], requisitos) if requisitos else None
                    if not error:
                        break
                    if contar_frases and intento < 2:
                        print("  " + error)
                else:
                    raise self.entorno.RespuestaPendiente(error)
            self.mem.guardar(firma, pregunta, valores, confirmada=True)
            self.mem.flush()
            if self.cfg["memoria"]["activa"] and self.mem._sucio:
                raise self.entorno.RespuestaPendiente("No se pudo guardar la respuesta confirmada.")
        return valores

    async def responder(self, page, frame) -> str:
        self.pendientes = []
        tipo = await self.entorno.tipo_pregunta(frame)
        enunciado = await self.entorno.obtener_enunciado(frame)
        if not enunciado:
            raise self.entorno.RespuestaPendiente("No se pudo leer la pregunta.")
        if tipo == "matriz":
            resultado = await self._matriz(page, frame, enunciado)
            if resultado == "ok" and self._automatico():
                self._guardar_pendientes()
            return resultado
        await self._consentimiento(page, frame)
        if tipo == "texto":
            resultado = await self._texto(page, frame, enunciado)
            if resultado == "ok" and self._automatico():
                self._guardar_pendientes()
            return resultado
        if tipo == "desplegable":
            resultado = await self._desplegable(page, frame, enunciado)
            if resultado == "ok" and self._automatico():
                self._guardar_pendientes()
            return resultado
        if tipo == "desplegable_personalizado":
            resultado = await self._desplegable_personalizado(page, frame, enunciado)
            if resultado == "ok" and self._automatico():
                self._guardar_pendientes()
            return resultado
        opciones = await self.entorno.obtener_opciones(frame)
        respaldo = []
        if not opciones:
            respaldo = await self.entorno.opciones_respaldo(frame)
            opciones = [t for _, t in respaldo]
        if not opciones:
            return "sin_opciones"
        elegidas = await self._resolver(enunciado, opciones, multi=tipo == "multiple")
        if tipo == "multiple":
            if await self._marcar_varias(page, frame, opciones, elegidas, respaldo) != len(elegidas):
                return "seleccion_no_confirmada"
        elif not await self._marcar_una(page, frame, opciones.index(elegidas[0]), respaldo):
            return "seleccion_no_confirmada"
        if self._automatico():
            self._guardar_pendientes()
        self.entorno.log.info("  [%s] %s -> %s", tipo, enunciado[:50], elegidas)
        return "ok"

    async def _verificar(self, el) -> bool:
        return bool(await el.evaluate(self.entorno.JS_ESTADO_SELECCION))

    async def _seleccionar(self, el) -> bool:
        if el is None:
            return False
        try:
            if await self._verificar(el):
                return True
            handle = await el.evaluate_handle("""e => Array.from(e.labels || []).find(l =>
                l.getClientRects().length && getComputedStyle(l).visibility === 'visible'
            ) || null""")
            try:
                destino = handle.as_element() or el
                await destino.click(timeout=3000)
            finally:
                await handle.dispose()
            return await self._verificar(el)
        except Exception as e:
            self.entorno.log.debug("selección no confirmada: %s", e)
            return False

    async def _marcar_una(self, page, frame, idx: int, respaldo: list) -> bool:
        if respaldo:
            el = respaldo[idx][0]
        else:
            el = await frame.query_selector("[data-bot-opt='%d']" % idx)
        return await self._seleccionar(el)

    async def _marcar_varias(self, page, frame, opciones, elegidas,
                             respaldo) -> int:
        if self._automatico():
            for i, opcion in enumerate(opciones):
                if opcion in elegidas:
                    continue
                el = respaldo[i][0] if respaldo else await frame.query_selector("[data-bot-opt='%d']" % i)
                if not el:
                    return 0
                try:
                    if await self._verificar(el):
                        handle = await el.evaluate_handle("""e => Array.from(e.labels || []).find(l =>
                            l.getClientRects().length && getComputedStyle(l).visibility === 'visible'
                        ) || null""")
                        try:
                            await (handle.as_element() or el).click(timeout=3000)
                        finally:
                            await handle.dispose()
                        if await self._verificar(el):
                            return 0
                except Exception:
                    return 0
        marcadas = 0
        for o in elegidas:
            if o in opciones and await self._marcar_una(page, frame, opciones.index(o), respaldo):
                marcadas += 1
        return marcadas

    async def _matriz(self, page, frame, enunciado: str) -> str:
        filas = await self.entorno.obtener_matriz(frame)
        if not filas:
            return "sin_opciones"
        for i, fila in enumerate(filas):
            celdas = fila.get("celdas") or []
            if not celdas:
                return "sin_opciones"
            pregunta = enunciado + " — " + fila.get("fila", "")
            respuesta = (await self._resolver(pregunta, celdas))[0]
            el = await frame.query_selector("[data-bot-mopt='%d:%d']" % (i, celdas.index(respuesta)))
            if not await self._seleccionar(el):
                return "seleccion_no_confirmada"
        return "ok"

    async def _desplegable(self, page, frame, enunciado: str) -> str:
        try:
            sel = None
            alcance = await self.entorno.alcance_encuesta(frame)
            for candidato in await alcance.query_selector_all("select"):
                if await candidato.is_visible() and await candidato.is_enabled():
                    sel = candidato
                    break
            if not sel:
                return "sin_opciones"
            opciones = await sel.query_selector_all("option")
            textos, indices = [], []
            for i, o in enumerate(opciones):
                t = (await o.inner_text() or "").strip()
                if (not t or not await o.is_enabled() or
                    await o.get_attribute("value") == "" or
                    re.match(r"^(selecciona|select|--|elegir|choose)", self.entorno.norm(t))):
                    continue
                textos.append(t)
                indices.append(i)
            if not textos:
                return "sin_opciones"
            if len(set(textos)) != len(textos):
                return "sin_opciones"
            multiple = await sel.get_attribute("multiple") is not None
            if multiple:
                elegidas = await self._resolver(enunciado, textos, multi=True)
                elegidos = [indices[textos.index(respuesta)] for respuesta in elegidas]
                await sel.select_option(index=elegidos)
                aplicados = await sel.evaluate("el => Array.from(el.options, (o, i) => o.selected ? i : -1).filter(i => i >= 0)")
                if set(aplicados) != set(elegidos):
                    return "seleccion_no_confirmada"
                self.entorno.log.info("  [select multiple] %s -> %s", enunciado[:40], elegidas)
                return "ok"
            respuesta = (await self._resolver(enunciado, textos))[0]
            idx = textos.index(respuesta)
            await sel.select_option(index=indices[idx])
            if self._automatico():
                esperado = await opciones[indices[idx]].evaluate("e => e.value")
                if await sel.input_value() != esperado:
                    return "seleccion_no_confirmada"
            self.entorno.log.info("  [select] %s -> %s", enunciado[:40], textos[idx][:40])
            return "ok"
        except self.entorno.RespuestaPendiente:
            raise
        except Exception as e:
            self.entorno.log.debug("select: %s", e)
            return "sin_opciones"

    async def _desplegable_personalizado(self, page, frame, enunciado: str) -> str:
        try:
            alcance = await self.entorno.alcance_encuesta(frame)
            controles = await alcance.query_selector_all(self.entorno.SELECTOR_COMBO)
            disponibles = [el for el in controles if await el.is_visible() and await el.is_enabled()]
            if len(disponibles) != 1:
                return "sin_opciones"
            control = disponibles[0]
            async def leer_menu():
                datos = await control.evaluate(self.entorno.JS_OPCIONES_COMBO)
                if not datos.get("opciones"):
                    if await control.get_attribute("aria-expanded") != "true":
                        await control.click(timeout=3000)
                    for _ in range(12):
                        await asyncio.sleep(0.2)
                        datos = await control.evaluate(self.entorno.JS_OPCIONES_COMBO)
                        if datos.get("opciones"):
                            break
                return datos

            datos = await leer_menu()
            opciones = datos.get("opciones") or []
            if not opciones:
                return "sin_opciones"
            if datos.get("multiple"):
                elegidas = set(await self._resolver(enunciado, opciones, multi=True))
                for texto in opciones:
                    actuales = datos.get("opciones") or []
                    if set(actuales) != set(opciones):
                        return "seleccion_no_confirmada"
                    seleccionadas = set(datos.get("seleccionadas") or [])
                    if (texto in seleccionadas) == (texto in elegidas):
                        continue
                    opcion = await frame.query_selector("[data-bot-combo-opt='%d']" % actuales.index(texto))
                    if not opcion:
                        return "seleccion_no_confirmada"
                    await opcion.click(timeout=3000)
                    datos = await leer_menu()
                    for _ in range(8):
                        if (texto in (datos.get("seleccionadas") or [])) == (texto in elegidas):
                            break
                        await asyncio.sleep(0.15)
                        datos = await control.evaluate(self.entorno.JS_OPCIONES_COMBO)
                    else:
                        return "seleccion_no_confirmada"
                if (set(datos.get("opciones") or []) != set(opciones)
                        or set(datos.get("seleccionadas") or []) != elegidas):
                    return "seleccion_no_confirmada"
                # El control de búsqueda recibe el teclado en el menú de SurveyJS.
                filtro = await control.query_selector("input")
                await (filtro or control).press("Escape", timeout=3000)
                self.entorno.log.info("  [desplegable múltiple] %s -> %s", enunciado[:40],
                         [texto for texto in opciones if texto in elegidas])
                return "ok"
            respuesta = (await self._resolver(enunciado, opciones))[0]
            opcion = await frame.query_selector("[data-bot-combo-opt='%d']" % opciones.index(respuesta))
            if not opcion:
                return "sin_opciones"
            await opcion.click(timeout=3000)
            await asyncio.sleep(0.2)
            aplicado = await control.evaluate("""(el, respuesta) => {
              const texto = s => (s || '').replace(/\\s+/g, ' ').trim();
              return texto(el.value) === respuesta || texto(el.innerText) === respuesta;
            }""", respuesta)
            if not aplicado:
                try:
                    aplicado = await opcion.evaluate("""el => el.isConnected &&
                        (el.getAttribute('aria-selected') === 'true' || el.getAttribute('aria-checked') === 'true')""")
                except Exception:
                    aplicado = False
            if not aplicado:
                return "seleccion_no_confirmada"
            self.entorno.log.info("  [desplegable] %s -> %s", enunciado[:40], respuesta[:40])
            return "ok"
        except self.entorno.RespuestaPendiente:
            raise
        except Exception as e:
            self.entorno.log.debug("desplegable personalizado: %s", type(e).__name__)
            return "sin_opciones"

    async def _texto(self, page, frame, enunciado: str) -> str:
        alcance = await self.entorno.alcance_encuesta(frame)
        campo = None
        for selector in ("textarea", "input[type=number], input[type=email], input:not([type]):not([name*=search]):not([id*=search]), input[type=text]:not([name*=search]):not([id*=search])"):
            for candidato in await alcance.query_selector_all(selector):
                if await candidato.is_visible() and await candidato.is_enabled():
                    campo = candidato
                    break
            if campo:
                break
        if not campo:
            return "sin_opciones"
        if self._automatico() and self.entorno.es_codigo_transitorio(enunciado):
            try:
                valor = await campo.evaluate(self.entorno.JS_CODIGO_VISIBLE)
            except Exception:
                valor = None
            if not isinstance(valor, str) or not valor:
                raise self.entorno.RespuestaPendiente("Código no legible; se omite la encuesta.")
        else:
            try:
                datos = await campo.evaluate(self.entorno.JS_REQUISITOS_TEXTO)
                if not isinstance(datos, dict):
                    datos = {}
            except Exception:
                datos = {}
            requisitos = self.entorno.requisitos_texto(enunciado + " " + str(datos.get("texto") or ""), datos)
            tiene_limites = (requisitos.get("frases") or requisitos["palabras"] or requisitos["caracteres"] or
                             requisitos["maximo"] is not None)
            if not tiene_limites or self._automatico() or requisitos.get("frases"):
                valor = (await self._resolver(enunciado, requisitos=requisitos if tiene_limites else None))[0]
            else:
                inicio_pendientes = len(self.pendientes)
                for intento in range(3):
                    valor = (await self._resolver(enunciado, requisitos=requisitos,
                                                  ignorar_memoria=intento > 0))[0]
                    if self.entorno.texto_cumple(valor, requisitos):
                        break
                    del self.pendientes[inicio_pendientes:]
                    self.entorno.log.warning("    respuesta de texto fuera de los límites (intento %d)", intento + 1)
                else:
                    raise self.entorno.RespuestaPendiente("No se obtuvo una respuesta con la longitud solicitada.")
        try:
            await campo.fill(valor)
            if await campo.input_value() != valor:
                return "seleccion_no_confirmada"
            return "ok"
        except Exception as e:
            self.entorno.log.debug("texto: %s", e)
            return "seleccion_no_confirmada"
