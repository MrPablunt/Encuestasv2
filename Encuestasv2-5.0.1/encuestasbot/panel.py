"""Panel local para el mismo motor que usa la consola."""

import asyncio
import csv
import hmac
import io
import json
import math
import secrets
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


def resumen(state):
    return {
        "completadas": state.get("completed", 0),
        "descartadas": state.get("disqualified", 0),
        "ganado_usd": state.get("earnings", 0),
        "resultados_recientes": len(state.get("surveys", [])),
    }


def exportar(state):
    def celda(value):
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        return value

    campos = ("ts", "title", "result", "amount", "motivo")
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(("fecha", "título", "resultado", "importe_usd", "motivo"))
    for row in state.get("surveys", []):
        writer.writerow(celda(row.get(k)) for k in campos)
    return "\ufeff" + output.getvalue()


AJUSTES = {
    "max_surveys": (int, 1, 200),
    "max_minutes": (int, 5, 600),
    "min_payout": (float, 0, 20),
    "headless": (bool, None, None),
    "priorizar_offerwalls": (bool, None, None),
}


def validar_ajustes(payload):
    if not isinstance(payload, dict) or not payload or payload.keys() - AJUSTES.keys():
        raise ValueError("Ajustes no admitidos.")
    for key, value in payload.items():
        kind, low, high = AJUSTES[key]
        if kind is bool:
            valid = type(value) is bool
        elif kind is int:
            valid = type(value) is int and low <= value <= high
        else:
            valid = type(value) in (int, float) and low <= value <= high and math.isfinite(value)
        if not valid:
            raise ValueError("Valor fuera de rango: " + key)
    return payload


class Control:
    def __init__(self, bot):
        self.bot = bot
        self.guard = threading.Lock()
        self.worker = None
        self.loop = None
        self.task = None
        self.cancelar = False
        self.accion = None
        self.mensaje = ""
        self.cerrado = False

    def estado(self):
        with self.guard:
            return {"activo": self.worker is not None, "accion": self.accion,
                    "mensaje": self.mensaje, "deteniendo": self.cancelar}

    def iniciar(self, accion):
        with self.guard:
            if self.cerrado or self.worker is not None:
                raise ValueError("El panel está ocupado.")
            # Usar también el bloqueo de consola: ambos abren el mismo perfil.
            if not self.bot.adquirir_lock():
                raise ValueError("El bot ya está en uso desde otra ventana.")
            try:
                cfg, corrupto = self.bot.load_config()
                if corrupto:
                    raise ValueError("Revisa la configuración con --wizard.")
                if accion == "sesion":
                    if not self.bot.CONFIG_PATH.exists():
                        raise ValueError("Configura primero el bot con --wizard.")
                    memoria = cfg["memoria"]
                    if not memoria["activa"] or not memoria["reusar"]:
                        raise ValueError("La sesión automática requiere memoria activa y reutilizable.")
                    self.bot.ensure_dependencies()
                    cfg["_runtime"] = {"automatico": True}
                worker = threading.Thread(target=self._ejecutar, args=(accion, cfg))
                self.accion, self.mensaje, self.worker = accion, "", worker
                worker.start()
            except BaseException:
                self.worker, self.accion = None, None
                self.bot.liberar_lock()
                raise

    async def _tarea(self, accion, cfg):
        with self.guard:
            self.loop = asyncio.get_running_loop()
            self.task = asyncio.current_task()
            if self.cancelar:
                raise asyncio.CancelledError
        if accion == "auditoria":
            codigo = await self.bot.do_auditar_ia(cfg, emitir=self.bot.log.info)
            return "Auditoría de IA correcta." if codigo == 0 else "La auditoría de IA encontró fallos. Revisa el registro."
        intentos = await self.bot.session(cfg)
        return f"Sesión terminada: {intentos} objetivos procesados."

    def _ejecutar(self, accion, cfg):
        mensaje = "Acción interrumpida."
        try:
            mensaje = asyncio.run(self._tarea(accion, cfg))
        except asyncio.CancelledError:
            mensaje = "Acción detenida."
        except self.bot.RespuestaPendiente as exc:
            mensaje = str(exc)
        except Exception:
            self.bot.log.exception("Error durante la ejecución desde el panel.")
            mensaje = "Error durante la ejecución. Revisa el registro."
        finally:
            with self.guard:
                self.loop = self.task = None
                try:
                    self.bot.liberar_lock()
                except OSError:
                    self.bot.log.exception("No se pudo limpiar el bloqueo de sesión.")
                finally:
                    self.worker = self.accion = None
                    self.cancelar = False
                    self.mensaje = mensaje

    def detener(self):
        with self.guard:
            self._detener()

    def _detener(self):
        if self.worker is None or self.cancelar:
            return
        self.cancelar = True
        if self.loop is not None and not self.loop.is_closed():
            try:
                self.loop.call_soon_threadsafe(self.task.cancel)
            except RuntimeError:
                pass  # La tarea terminó mientras se cerraba su loop.

    def cerrar(self):
        with self.guard:
            self.cerrado = True
            self._detener()
            worker = self.worker
        if worker is not None:
            worker.join()

    def guardar(self, payload):
        ajustes = validar_ajustes(payload)
        with self.guard:
            if self.cerrado or self.worker is not None or not self.bot.adquirir_lock():
                raise ValueError("Detén la sesión antes de guardar los ajustes.")
            try:
                _, corrupto = self.bot.load_config()
                if corrupto or not self.bot.CONFIG_PATH.exists():
                    raise ValueError("Configura primero el bot con --wizard.")
                self.bot.guardar_ajustes_panel(ajustes)
            finally:
                self.bot.liberar_lock()


def crear_servidor(bot, puerto=8765):
    from encuestasbot.panel_web import HTML

    token = secrets.token_urlsafe(32)
    control = Control(bot)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def setup(self):
            self.request.settimeout(10)
            super().setup()

        def responder(self, body, status=HTTPStatus.OK, content_type="application/json", download=False):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            if download:
                self.send_header("Content-Disposition", 'attachment; filename="ysense_historial.csv"')
            self.end_headers()
            self.wfile.write(data)

        def autorizada(self):
            auth = self.headers.get("Authorization", "")
            if hmac.compare_digest(auth.encode(), ("Bearer " + token).encode()):
                return True
            self.responder({"error": "Abre el enlace del panel que aparece en la consola."},
                           HTTPStatus.UNAUTHORIZED)
            return False

        def do_GET(self):
            ruta = urlsplit(self.path).path
            if ruta == "/":
                return self.responder(HTML.encode(), content_type="text/html")
            if not self.autorizada():
                return
            if ruta == "/api/estado":
                try:
                    cfg, corrupto = bot.load_config()
                except (ValueError, OSError):
                    cfg, corrupto = bot.DEFAULT_CONFIG, True
                behavior = cfg.get("behavior", {})
                ajustes = {k: behavior.get(k) for k in AJUSTES} if isinstance(behavior, dict) else {}
                return self.responder({
                    **control.estado(), "version": bot.VERSION,
                    "configurado": not corrupto and bot.CONFIG_PATH.exists(),
                    "ajustes": ajustes, "estadisticas": resumen(bot.load_state()),
                })
            if ruta == "/api/registro":
                try:
                    with (Path(bot.LOG_DIR) / "bot.log").open("rb") as f:
                        f.seek(0, 2)
                        offset = max(f.tell() - 16384, 0)
                        f.seek(offset)
                        data = f.read(16384).decode("utf-8", errors="replace")
                except OSError:
                    data = ""
                return self.responder({"texto": data})
            if ruta == "/api/historial":
                return self.responder(exportar(bot.load_state()).encode(),
                                      content_type="text/csv", download=True)
            self.responder({"error": "Ruta desconocida."}, HTTPStatus.NOT_FOUND)

        def do_POST(self):
            if not self.autorizada():
                return
            try:
                longitud = int(self.headers.get("Content-Length", "0"))
                if self.headers.get_content_type() != "application/json" or not 0 < longitud <= 2048:
                    raise ValueError("Solicitud inválida.")
                payload = json.loads(self.rfile.read(longitud))
                ruta = urlsplit(self.path).path
                if ruta == "/api/ajustes":
                    control.guardar(payload)
                elif ruta == "/api/iniciar":
                    control.iniciar("sesion")
                elif ruta == "/api/auditar":
                    control.iniciar("auditoria")
                elif ruta == "/api/detener":
                    control.detener()
                else:
                    return self.responder({"error": "Ruta desconocida."}, HTTPStatus.NOT_FOUND)
            except (ValueError, SystemExit) as exc:
                return self.responder({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except OSError:
                bot.log.exception("Error de archivos durante la acción del panel.")
                return self.responder({"error": "No se pudo acceder a los archivos del bot."},
                                      HTTPStatus.INTERNAL_SERVER_ERROR)
            self.responder({"ok": True})

    return ThreadingHTTPServer(("127.0.0.1", puerto), Handler), control, token


def servir(bot, puerto=8765):
    try:
        server, control, token = crear_servidor(bot, puerto)
    except OSError as exc:
        print(f"No se pudo abrir el panel en el puerto {puerto}: {exc}")
        return 1
    with server:
        print(f"Panel: http://127.0.0.1:{server.server_port}/#{token}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            control.cerrar()
    return 0
