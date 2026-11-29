#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ysense_bot_mx.py  -  v1.0
Bot de encuestas pagadas para ySense (México) con Playwright.

- Instalador guiado paso a paso
- Panel web local de configuración
- Anti-detección (perfil persistente, stealth, comportamiento humano)
- Resolución de reCAPTCHA (CapSolver / 2Captcha / humano)
- Razonamiento de respuestas con IA + reglas de respaldo
- Memoria persistente entre sesiones (SQLite)
- Recuperación automática ante fallos

Uso:  python ysense_bot_mx.py
"""

import base64
import csv
import difflib
import importlib.util
import io
import json
import os
import platform
import random
import re
import shutil
import sqlite3
import string
import subprocess
import sys
import threading
import time
import traceback
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP_NAME = "ysense_bot_mx"
VERSION = "1.0"

HOME = Path.home()
APP_DIR = HOME / (".%s" % APP_NAME)
CONFIG_PATH = APP_DIR / "config.json"
DB_PATH = APP_DIR / "state.db"
PROFILE_DIR = APP_DIR / "chrome-profile"
SHOTS_DIR = APP_DIR / "screenshots"
LOG_PATH = APP_DIR / "bot.log"

YSENSE = "https://www.ysense.com"
LOGIN_URL = YSENSE + "/login"
SURVEYS_URL = YSENSE + "/surveys"
DASH_URL = YSENSE + "/dashboard"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36")

# ----------------------------------------------------------------------------
# SECCIÓN 1 - UTILIDADES BÁSICAS
# ----------------------------------------------------------------------------

def now_iso():
    return datetime.now().isoformat(timespec="seconds")


def rand(minimo, maximo):
    return random.uniform(minimo, maximo)


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def strip_accents(s):
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c))


def norm(s):
    s = strip_accents(str(s or "")).lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def qhash(question):
    import hashlib
    return hashlib.sha1(norm(question).encode("utf-8")).hexdigest()[:20]


def ensure_dirs():
    for d in (APP_DIR, PROFILE_DIR, SHOTS_DIR):
        d.mkdir(parents=True, exist_ok=True)


# ----------------------------------------------------------------------------
# SECCIÓN 2 - LOG
# ----------------------------------------------------------------------------

class LogBus:
    def __init__(self):
        self.items = deque(maxlen=1500)
        self.seq = 0
        self.lock = threading.Lock()

    def add(self, level, msg):
        line = "[%s] %-5s %s" % (datetime.now().strftime("%H:%M:%S"), level, msg)
        with self.lock:
            self.seq += 1
            self.items.append((self.seq, line))
        try:
            print(line, flush=True)
        except Exception:
            pass
        try:
            if LOG_PATH.exists() and LOG_PATH.stat().st_size > 4_000_000:
                shutil.move(str(LOG_PATH), str(LOG_PATH) + ".1")
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass

    def since(self, seq):
        with self.lock:
            return [{"seq": s, "line": l} for s, l in self.items if s > seq]

    def tail(self, n=40):
        with self.lock:
            return [l for _, l in list(self.items)[-n:]]


LOG = LogBus()


def log(level, msg):
    LOG.add(level, msg)


# ----------------------------------------------------------------------------
# SECCIÓN 3 - CONFIGURACIÓN
# ----------------------------------------------------------------------------

DEFAULT_CONFIG = {
    "perfil": {
        "nombre": "", "apellido_paterno": "", "apellido_materno": "",
        "email": "", "telefono": "", "fecha_nacimiento": "1990-05-15",
        "genero": "Hombre", "estado_civil": "Casado(a)",
        "hijos": "1", "edades_hijos": "6",
        "ocupacion": "Empleado de oficina", "industria": "Comercio",
        "educacion": "Licenciatura", "ingreso_mensual": "12000",
        "cp": "06700", "estado": "Ciudad de México", "ciudad": "Ciudad de México",
        "colonia": "Roma Norte", "vivienda": "Rento", "auto": "Sí",
        "marcas": "Coca-Cola, Bimbo, Telcel, Amazon, Liverpool",
        "intereses": "tecnología, deportes, cocina, viajes",
        "fumador": "No", "alcohol": "Ocasionalmente", "mascotas": "Perro",
        "computadora": "Sí", "smartphone": "Android", "internet": "Sí",
        "trabaja_marketing": "No", "nivel_ingles": "Intermedio",
        "idioma": "es-MX",
    },
    "cuenta": {"email": "", "password": "", "usar_google": True},
    "ia": {
        "activa": True,
        "base_url": "https://api.venice.ai/api/v1",
        "api_key": "", "modelo": "venice-uncensored",
        "temperatura": 0.7, "timeout": 60,
    },
    "captcha": {"proveedor": "ninguno", "api_key": "", "espera_humano": 180},
    "comportamiento": {
        "headless": False, "max_encuestas": 12, "minutos_por_encuesta": 25,
        "max_pasos": 130, "pausa_entre_encuestas": [120, 420],
        "pausa_min": 6, "pausa_max": 22, "reinicios_max": 8,
        "hora_inicio": "", "hora_fin": "",
    },
    "ui": {"puerto": 8765, "token": ""},
    "stats": {"iniciadas": 0, "completadas": 0, "descartadas": 0, "errores": 0,
              "minutos": 0, "ganado_mxn": 0.0},
}


def deep_merge(base, extra):
    out = dict(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config():
    ensure_dirs()
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if CONFIG_PATH.exists():
        try:
            cfg = deep_merge(cfg, json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception:
            log("WARN", "config.json dañado, se usan valores por defecto.")
    if not cfg["ui"]["token"]:
        cfg["ui"]["token"] = "".join(random.choice(string.ascii_letters + string.digits) for _ in range(24))
        save_config(cfg)
    return cfg


def save_config(cfg):
    ensure_dirs()
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(str(tmp), str(CONFIG_PATH))
    try:
        os.chmod(str(CONFIG_PATH), 0o600)
    except Exception:
        pass


# ----------------------------------------------------------------------------
# SECCIÓN 4 - BASE DE DATOS
# ----------------------------------------------------------------------------

class DB:
    def __init__(self, path):
        ensure_dirs()
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS answers(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    qhash TEXT, question TEXT, answer TEXT, survey_id INTEGER,
                    created_at TEXT);
                CREATE INDEX IF NOT EXISTS idx_ans ON answers(qhash);
                CREATE TABLE IF NOT EXISTS surveys(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT, dominio TEXT, inicio TEXT, fin TEXT,
                    estado TEXT, pasos INTEGER DEFAULT 0,
                    recompensa REAL DEFAULT 0, notas TEXT);
                CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
                """
            )
            self.conn.commit()

    def q(self, sql, args=()):
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur

    def kv_get(self, k, default=None):
        with self.lock:
            row = self.conn.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return row["v"] if row else default

    def kv_set(self, k, v):
        self.q("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
               (k, str(v)))

    def guardar_respuesta(self, question, answer, survey_id=None):
        self.q("INSERT INTO answers(qhash,question,answer,survey_id,created_at) VALUES(?,?,?,?,?)",
               (qhash(question), question[:500], str(answer)[:300], survey_id, now_iso()))

    def respuesta_previa(self, question, opciones):
        h = qhash(question)
        with self.lock:
            rows = self.conn.execute(
                "SELECT answer FROM answers WHERE qhash=? ORDER BY id DESC LIMIT 6", (h,)).fetchall()
        if not rows:
            rows = []
        for r in rows:
            prev = norm(r["answer"])
            for i, o in enumerate(opciones):
                if norm(o) == prev:
                    return i
        # búsqueda difusa
        with self.lock:
            rows2 = self.conn.execute(
                "SELECT question, answer FROM answers ORDER BY id DESC LIMIT 400").fetchall()
        best, best_i = 0.0, None
        for r in rows2:
            ratio = difflib.SequenceMatcher(None, norm(question), norm(r["question"])).ratio()
            if ratio < 0.9:
                continue
            for i, o in enumerate(opciones):
                if norm(o) == norm(r["answer"]):
                    if ratio > best:
                        best, best_i = ratio, i
        return best_i

    def nueva_encuesta(self, url):
        dominio = urllib.parse.urlparse(url).netloc
        cur = self.q("INSERT INTO surveys(url,dominio,inicio,estado) VALUES(?,?,?,?)",
                     (url[:400], dominio, now_iso(), "en_curso"))
        return cur.lastrowid

    def cerrar_encuesta(self, sid, estado, pasos, recompensa=0.0, notas=""):
        self.q("UPDATE surveys SET fin=?, estado=?, pasos=?, recompensa=?, notas=? WHERE id=?",
               (now_iso(), estado, pasos, float(recompensa or 0), notas[:400], sid))

    def intentada_reciente(self, url, horas=20):
        desde = (datetime.now() - timedelta(hours=horas)).isoformat(timespec="seconds")
        with self.lock:
            row = self.conn.execute(
                "SELECT 1 FROM surveys WHERE url=? AND inicio>? LIMIT 1", (url[:400], desde)).fetchone()
        return bool(row)

    def stats(self):
        with self.lock:
            def one(sql, args=()):
                r = self.conn.execute(sql, args).fetchone()
                return r[0] if r else 0
            return {
                "iniciadas": one("SELECT COUNT(*) FROM surveys"),
                "completadas": one("SELECT COUNT(*) FROM surveys WHERE estado='completada'"),
                "descartadas": one("SELECT COUNT(*) FROM surveys WHERE estado LIKE '%descart%'"),
                "errores": one("SELECT COUNT(*) FROM surveys WHERE estado LIKE '%error%'"),
                "ganado_mxn": round(float(one("SELECT COALESCE(SUM(recompensa),0) FROM surveys")), 2),
                "respuestas_memoria": one("SELECT COUNT(*) FROM answers"),
            }

    def exportar_csv(self):
        with self.lock:
            rows = self.conn.execute(
                "SELECT id,url,dominio,inicio,fin,estado,pasos,recompensa FROM surveys ORDER BY id DESC"
            ).fetchall()
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["id", "url", "dominio", "inicio", "fin", "estado", "pasos", "recompensa"])
        for r in rows:
            w.writerow([r[k] for k in r.keys()])
        return buf.getvalue()


# ----------------------------------------------------------------------------
# SECCIÓN 5 - HTTP SIMPLE (IA y captcha)
# ----------------------------------------------------------------------------

def http_json(url, payload, headers=None, timeout=60):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def http_post_form(url, payload, timeout=60):
    data = urllib.parse.urlencode(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


# ----------------------------------------------------------------------------
# SECCIÓN 6 - CLIENTE IA
# ----------------------------------------------------------------------------

class IA:
    def __init__(self, cfg):
        self.cfg = cfg
        self.ok = bool(cfg["ia"]["activa"] and cfg["ia"]["api_key"])

    def chat(self, system, user, json_mode=True):
        if not self.ok:
            raise RuntimeError("IA desactivada")
        base = (self.cfg["ia"]["base_url"] or "").rstrip("/")
        url = base + "/chat/completions"
        headers = {"Authorization": "Bearer " + self.cfg["ia"]["api_key"]}
        payload = {
            "model": self.cfg["ia"]["modelo"],
            "temperature": float(self.cfg["ia"]["temperatura"]),
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            data = http_json(url, payload, headers, int(self.cfg["ia"]["timeout"]))
        except urllib.error.HTTPError as e:
            if json_mode and e.code in (400, 422):
                payload.pop("response_format", None)
                data = http_json(url, payload, headers, int(self.cfg["ia"]["timeout"]))
            else:
                raise
        texto = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
        if isinstance(texto, list):
            texto = "".join(p.get("text", "") for p in texto if isinstance(p, dict))
        return texto or ""

    def json_chat(self, system, user):
        raw = self.chat(system, user, json_mode=True)
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            raise ValueError("respuesta IA sin JSON")
        return json.loads(m.group(0))


# ----------------------------------------------------------------------------
# SECCIÓN 7 - MOTOR DE RESPUESTAS
# ----------------------------------------------------------------------------

SISTEMA_IA = (
    "Eres un panelista real de México que responde encuestas pagadas de forma natural y coherente. "
    "Respondes como la persona descrita en el PERFIL, sin inventar datos contradictorios. "
    "Reglas: 1) Si la pregunta es un filtro de industria, responde que NO trabaja en marketing, "
    "publicidad, investigación de mercados ni medios. 2) Si pregunta si participó en encuestas en los "
    "últimos 1-3 meses, responde que NO. 3) Si pregunta si trabaja o tiene familia en la categoría del "
    "producto, responde que NO salvo que el perfil lo indique. 4) En escalas Likert sé moderadamente "
    "positivo (4 de 5) con algo de variación. 5) En preguntas de conocimiento de marca responde según las "
    "marcas del perfil. 6) Mantén coherencia con las respuestas previas de la misma encuesta. "
    "7) Nunca elijas 'No sé' si hay una opción razonable. 8) Devuelve SOLO JSON válido."
)

PLANTILLAS_TEXTO = [
    "Me parece una opción interesante y práctica para el uso diario.",
    "Por lo general busco buena relación entre precio y calidad.",
    "Lo elegiría si está disponible cerca de mi casa.",
    "Considero importante que sea fácil de usar y confiable.",
    "Prefiero marcas que ya conozco y en las que confío.",
    "Depende del precio, pero en general sí lo consideraría.",
]


class Motor:
    def __init__(self, cfg, db):
        self.cfg = cfg
        self.db = db
        self.ia = IA(cfg)

    def perfil(self):
        p = {k: v for k, v in self.cfg["perfil"].items() if str(v).strip()}
        return p

    def _historico(self, question, opciones):
        try:
            idx = self.db.respuesta_previa(question, opciones)
        except Exception:
            return None
        return idx

    def _heuristica(self, question, opciones, multi=False):
        q = norm(question)
        ops = [norm(o) for o in opciones]
        p = self.cfg["perfil"]
        elegidos = []

        def buscar(*patrones):
            for i, o in enumerate(ops):
                for pat in patrones:
                    if re.search(pat, o):
                        return i
            return None

        # filtros críticos
        if re.search(r"marketing|publicidad|investigacion de mercados|medios", q) and \
                re.search(r"trabaja|empleado|labora", q):
            i = buscar(r"^no$", r"no trabajo", r"^no\b")
            if i is not None:
                return [i], 0.95
        if re.search(r"ultimos? (1|2|3|uno|dos|tres|6|seis) meses", q) and "encuesta" in q:
            i = buscar(r"^no$", r"^no\b")
            if i is not None:
                return [i], 0.9
        if re.search(r"trabaja|familiar|allegad", q) and re.search(r"categoria|producto|empresa", q):
            i = buscar(r"^no$", r"^no\b")
            if i is not None:
                return [i], 0.8

        # género
        if re.search(r"\b(genero|sexo)\b", q):
            i = buscar(norm(p["genero"]))
            if i is not None:
                return [i], 0.99
        # edad por rango
        if "edad" in q:
            try:
                edad = self._edad()
                for i, o in enumerate(ops):
                    nums = [int(n) for n in re.findall(r"\d+", o)]
                    if len(nums) >= 2 and nums[0] <= edad <= nums[1]:
                        return [i], 0.95
            except Exception:
                pass
        # ingreso
        if re.search(r"ingreso|salario|percibe", q):
            try:
                ing = float(p["ingreso_mensual"] or 0)
                for i, o in enumerate(ops):
                    nums = [int(n.replace(",", "").replace(".", ""))
                            for n in re.findall(r"\d[\d.,]{2,}", o)]
                    if nums and abs(nums[0] - ing) < ing * 0.6 + 2000:
                        return [i], 0.85
            except Exception:
                pass
        # sí / no
        i_si = buscar(r"^si$", r"^si\b", r"definitivamente si")
        i_no = buscar(r"^no$", r"^no\b", r"definitivamente no")
        if i_si is not None and i_no is not None and len(ops) <= 3:
            pref = 0.72
            if re.search(r"ha (comprado|usado|visto|probado)|actualmente (usa|tiene)|posee", q):
                pref = 0.6
            return ([i_si] if random.random() < pref else [i_no]), 0.55
        # marcas conocidas
        marcas = [norm(m) for m in (p["marcas"] or "").split(",") if m.strip()]
        for i, o in enumerate(ops):
            if any(m and m in o for m in marcas):
                return [i], 0.7
        # escalas
        escala = len(opciones)
        if escala >= 4 and all(len(o) < 40 for o in ops):
            objetivo = max(1, int(round(escala * 0.72))) - 1
            objetivo = clamp(objetivo + random.choice([-1, 0, 0, 1]), 0, escala - 1)
            return [objetivo], 0.5
        if multi:
            k = max(1, min(len(ops), random.choice([1, 2, 2, 3])))
            return sorted(random.sample(range(len(ops)), k)), 0.4
        return [random.randrange(len(opciones))], 0.3

    def _edad(self):
        p = self.cfg["perfil"]["fecha_nacimiento"]
        try:
            d = datetime.strptime(p, "%Y-%m-%d")
        except Exception:
            return 35
        return int((datetime.now() - d).days / 365.25)

    def elegir(self, pregunta, opciones, multi=False, contexto=""):
        if not opciones:
            return []
        hist = self._historico(pregunta, opciones)
        if hist is not None:
            log("INFO", "Memoria: reutilizo respuesta previa para '%s'" % pregunta[:60])
            return [hist]

        if self.ia.ok:
            try:
                lista = "\n".join("%d) %s" % (i, o) for i, o in enumerate(opciones))
                user = ("PERFIL: %s\nCONTEXTO DE LA ENCUESTA: %s\n\nPREGUNTA: %s\n\nOPCIONES:\n%s\n\n"
                        "Devuelve JSON: {\"choices\":[indices],\"confidence\":0.0-1.0,\"reason\":\"breve\"}"
                        % (json.dumps(self.perfil(), ensure_ascii=False), contexto[:600],
                           pregunta[:500], lista))
                if multi:
                    user += "\nPuedes elegir más de una opción."
                data = self.ia.json_chat(SISTEMA_IA, user)
                ch = data.get("choices") or []
                ch = [int(c) for c in ch if str(c).isdigit() or isinstance(c, int)]
                ch = [c for c in ch if 0 <= c < len(opciones)]
                if not multi:
                    ch = ch[:1]
                if ch:
                    log("INFO", "IA eligió %s (%s)" % (ch, str(data.get("reason", ""))[:60]))
                    return ch
            except Exception as e:
                log("WARN", "IA falló (%s), uso reglas." % str(e)[:70])

        idx, _ = self._heuristica(pregunta, opciones, multi)
        return idx

    def texto_libre(self, pregunta, contexto=""):
        if self.ia.ok:
            try:
                data = self.ia.json_chat(
                    SISTEMA_IA,
                    "PERFIL: %s\nPREGUNTA ABIERTA: %s\nResponde en 1 o 2 frases naturales en español "
                    "mexicano. JSON: {\"texto\":\"...\"}"
                    % (json.dumps(self.perfil(), ensure_ascii=False), pregunta[:400]))
                t = (data.get("texto") or "").strip()
                if t:
                    return t[:400]
            except Exception:
                pass
        return random.choice(PLANTILLAS_TEXTO)


# ----------------------------------------------------------------------------
# SECCIÓN 8 - CAPTCHA
# ----------------------------------------------------------------------------

class Captcha:
    def __init__(self, cfg):
        self.cfg = cfg

    @property
    def activo(self):
        return self.cfg["captcha"]["proveedor"] in ("capsolver", "2captcha") and \
            bool(self.cfg["captcha"]["api_key"])

    def resolver(self, sitekey, page_url):
        if not self.activo:
            raise RuntimeError("sin proveedor de captcha")
        if self.cfg["captcha"]["proveedor"] == "capsolver":
            return self._capsolver(sitekey, page_url)
        return self._2captcha(sitekey, page_url)

    def _capsolver(self, sitekey, page_url):
        key = self.cfg["captcha"]["api_key"]
        log("INFO", "Enviando captcha a CapSolver...")
        r = http_json("https://api.capsolver.com/createTask",
                      {"clientKey": key, "task": {
                          "type": "ReCaptchaV2TaskProxyLess",
                          "websiteURL": page_url, "websiteKey": sitekey}})
        if r.get("errorId"):
            raise RuntimeError(r.get("errorDescription", "error CapSolver"))
        tid = r["taskId"]
        fin = time.time() + 150
        while time.time() < fin:
            time.sleep(4)
            res = http_json("https://api.capsolver.com/getTaskResult",
                            {"clientKey": key, "taskId": tid})
            if res.get("status") == "ready":
                return res["solution"]["gRecaptchaResponse"]
            if res.get("errorId"):
                raise RuntimeError(res.get("errorDescription", "error CapSolver"))
        raise RuntimeError("CapSolver sin respuesta")

    def _2captcha(self, sitekey, page_url):
        key = self.cfg["captcha"]["api_key"]
        log("INFO", "Enviando captcha a 2Captcha...")
        txt = http_post_form("https://2captcha.com/in.php", {
            "key": key, "method": "userrecaptcha", "googlekey": sitekey,
            "pageurl": page_url, "json": 1})
        r = json.loads(txt)
        if r.get("status") != 1:
            raise RuntimeError(r.get("request", "error 2Captcha"))
        tid = r["request"]
        fin = time.time() + 150
        while time.time() < fin:
            time.sleep(5)
            txt = http_post_form("https://2captcha.com/res.php", {
                "key": key, "action": "get", "id": tid, "json": 1})
            r = json.loads(txt)
            if r.get("status") == 1:
                return r["request"]
            if r.get("request") not in ("CAPCHA_NOT_READY",):
                raise RuntimeError(str(r.get("request")))
        raise RuntimeError("2Captcha sin respuesta")


JS_INYECTAR_TOKEN = r"""
(tok) => {
  const areas = document.querySelectorAll('#g-recaptcha-response, textarea[name="g-recaptcha-response"]');
  areas.forEach(a => { a.style.display = 'block'; a.value = tok; a.innerHTML = tok; });
  try {
    const cfg = window.___grecaptcha_cfg;
    if (cfg && cfg.clients) {
      for (const k in cfg.clients) {
        const cli = cfg.clients[k];
        for (const p in cli) {
          const v = cli[p];
          if (v && typeof v.callback === 'function') { v.callback(tok); }
        }
      }
    }
  } catch (e) {}
  return areas.length;
}
"""


def resolver_captcha(page, cfg, captcha, url_actual):
    """Devuelve True si hay token/humano resuelto."""
    sitekey = None
    try:
        el = page.query_selector("div.g-recaptcha[data-sitekey], [data-sitekey]")
        if el:
            sitekey = el.get_attribute("data-sitekey")
    except Exception:
        pass
    if not sitekey:
        try:
            for fr in page.frames:
                if "recaptcha" in fr.url and "k=" in fr.url:
                    sitekey = urllib.parse.parse_qs(
                        urllib.parse.urlparse(fr.url).query).get("k", [None])[0]
                    if sitekey:
                        break
        except Exception:
            pass

    if captcha.activo and sitekey:
        try:
            tok = captcha.resolver(sitekey, url_actual)
            page.evaluate(JS_INYECTAR_TOKEN, tok)
            log("OK", "Captcha resuelto por servicio.")
            return True
        except Exception as e:
            log("WARN", "Servicio de captcha falló: %s" % str(e)[:90])

    log("AVISO", "Resuelve el captcha manualmente en la ventana del navegador...")
    limite = time.time() + int(cfg["captcha"]["espera_humano"])
    while time.time() < limite:
        try:
            val = page.evaluate(
                "() => { const a = document.querySelector('#g-recaptcha-response'); "
                "return a ? a.value : ''; }")
            if val:
                log("OK", "Captcha resuelto manualmente.")
                return True
        except Exception:
            pass
        time.sleep(2)
    log("WARN", "Captcha sin resolver tras la espera.")
    return False


# ----------------------------------------------------------------------------
# SECCIÓN 9 - ANTI-DETECCIÓN Y COMPORTAMIENTO HUMANO
# ----------------------------------------------------------------------------

STEALTH_JS = r"""
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
Object.defineProperty(navigator, 'languages', { get: () => ['es-MX', 'es', 'en-US', 'en'] });
Object.defineProperty(navigator, 'hardwareConcurrency', { get: () => 8 });
Object.defineProperty(navigator, 'deviceMemory', { get: () => 8 });
Object.defineProperty(navigator, 'plugins', {
  get: () => [1, 2, 3, 4, 5].map(() => ({ name: 'Chrome PDF Plugin' }))
});
window.chrome = window.chrome || {};
window.chrome.runtime = window.chrome.runtime || {};
try {
  const q = navigator.permissions.query.bind(navigator.permissions);
  navigator.permissions.query = (p) => (
    p && p.name === 'notifications'
      ? Promise.resolve({ state: Notification.permission })
      : q(p)
  );
} catch (e) {}
try {
  const gp = WebGLRenderingContext.prototype.getParameter;
  WebGLRenderingContext.prototype.getParameter = function (p) {
    if (p === 37445) return 'Intel Inc.';
    if (p === 37446) return 'Intel Iris OpenGL Engine';
    return gp.call(this, p);
  };
} catch (e) {}
"""

ARGS_NAVEGADOR = [
    "--disable-blink-features=AutomationControlled",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-infobars",
    "--disable-dev-shm-usage",
    "--disable-features=IsolateOrigins,site-per-process",
    "--lang=es-MX",
]


def pausa(cfg, minimo=None, maximo=None):
    a = minimo if minimo is not None else float(cfg["comportamiento"]["pausa_min"])
    b = maximo if maximo is not None else float(cfg["comportamiento"]["pausa_max"])
    time.sleep(rand(a, b) / 10.0)


def mover_raton(page):
    try:
        vp = page.viewport_size or {"width": 1366, "height": 768}
        for _ in range(random.randint(1, 3)):
            page.mouse.move(rand(80, vp["width"] - 80), rand(90, vp["height"] - 90),
                            steps=random.randint(6, 16))
            time.sleep(rand(0.08, 0.3))
    except Exception:
        pass


def escribir(loc, texto):
    try:
        loc.click()
        time.sleep(rand(0.15, 0.4))
        loc.press_sequentially(texto, delay=random.randint(55, 155))
    except Exception:
        loc.fill(texto)


def scroll_suave(page):
    try:
        for _ in range(random.randint(1, 3)):
            page.mouse.wheel(0, rand(120, 420))
            time.sleep(rand(0.3, 0.9))
    except Exception:
        pass


def clic_humano(page, selector, timeout=8000):
    loc = page.locator(selector).first
    loc.wait_for(state="visible", timeout=timeout)
    try:
        box = loc.bounding_box()
        if box:
            page.mouse.move(box["x"] + box["width"] / 2 + rand(-4, 4),
                            box["y"] + box["height"] / 2 + rand(-3, 3),
                            steps=random.randint(5, 12))
            time.sleep(rand(0.08, 0.25))
    except Exception:
        pass
    loc.click(timeout=timeout)


def crear_contexto(pw, cfg):
    return pw.chromium.launch_persistent_context(
        user_data_dir=str(PROFILE_DIR),
        headless=bool(cfg["comportamiento"]["headless"]),
        locale="es-MX",
        timezone_id="America/Mexico_City",
        viewport={"width": random.choice([1366, 1440, 1536]),
                  "height": random.choice([768, 820, 864])},
        user_agent=UA,
        args=ARGS_NAVEGADOR,
        ignore_default_args=["--enable-automation"],
        accept_downloads=True,
    )


# ----------------------------------------------------------------------------
# SECCIÓN 10 - MOTOR DE PÁGINAS DE ENCUESTA
# ----------------------------------------------------------------------------

JS_ESCANEAR = r"""
() => {
  const MAXQ = 45;
  const out = [];
  const vis = (el) => {
    try {
      const r = el.getBoundingClientRect();
      const s = getComputedStyle(el);
      return r.width > 2 && r.height > 2 && s.visibility !== 'hidden' &&
             s.display !== 'none' && s.opacity !== '0';
    } catch (e) { return false; }
  };
  const txt = (el) => el ? (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim() : '';
  const labelDe = (inp) => {
    if (inp.id) {
      const l = document.querySelector('label[for="' + inp.id.replace(/"/g, '') + '"]');
      if (l) return l;
    }
    return inp.closest('label') || null;
  };
  const contenedor = (inp) => inp.closest('fieldset') || inp.closest('tr') ||
      inp.closest('[class*="question"]') || inp.closest('[class*="Question"]') ||
      inp.closest('li') || inp.parentElement?.parentElement?.parentElement || inp.parentElement;

  const usados = new Set();

  const registrar = (inputs, kind) => {
    const validos = inputs.filter(vis);
    if (!validos.length) return;
    const clave = validos.map(i => i.name || i.id || '').join('|') || 'x' + out.length;
    if (usados.has(clave) && clave !== '') return;
    usados.add(clave);
    const cont = contenedor(validos[0]);
    if (!cont || usados.has(cont)) return;
    usados.add(cont);

    const labels = validos.map(labelDe);
    let pregunta = '';
    const lg = cont.querySelector('legend, [class*="questionText"], [class*="question-text"], [class*="title"], [class*="heading"], th');
    if (lg && txt(lg)) pregunta = txt(lg);
    if (!pregunta) {
      let base = txt(cont);
      labels.forEach(l => { const t = txt(l); if (t) base = base.split(t).join(' '); });
      pregunta = base;
    }
    pregunta = pregunta.replace(/\s+/g, ' ').trim().slice(0, 480);
    if (!pregunta) return;

    const idx = out.length;
    if (idx >= MAXQ) return;
    cont.setAttribute('data-ysb-q', String(idx));
    const opciones = [];
    validos.forEach((inp, j) => {
      const l = labels[j] || inp;
      const t = txt(l) || inp.value || inp.getAttribute('aria-label') || '';
      inp.setAttribute('data-ysb-o', idx + '_' + j);
      l.setAttribute('data-ysb-o', idx + '_' + j);
      opciones.push(t.trim().slice(0, 160));
    });
    out.push({ i: idx, kind: kind, q: pregunta, opts: opciones,
               marcado: validos.some(v => v.checked) });
  };

  const porNombre = new Map();
  document.querySelectorAll('input[type=radio], input[type=checkbox]').forEach(inp => {
    if (!vis(inp) || inp.disabled) return;
    const k = (inp.type) + ':' + (inp.name || inp.id || '');
    if (!porNombre.has(k)) porNombre.set(k, []);
    porNombre.get(k).push(inp);
  });
  porNombre.forEach((lista, k) => {
    const tipo = k.startsWith('radio') ? 'radio' : 'check';
    registrar(lista, tipo);
  });

  document.querySelectorAll('select').forEach(sel => {
    if (!vis(sel) || sel.disabled) return;
    const cont = contenedor(sel);
    if (!cont || usados.has(cont)) return;
    let pregunta = txt(cont.closest('tr') || cont);
    const idx = out.length;
    if (idx >= MAXQ) return;
    usados.add(cont);
    cont.setAttribute('data-ysb-q', String(idx));
    sel.setAttribute('data-ysb-o', String(idx));
    const ops = Array.from(sel.options).map(o => txt(o) || o.value);
    out.push({ i: idx, kind: 'select', q: pregunta.slice(0, 400), opts: ops,
               marcado: sel.selectedIndex > 0, vacio: sel.selectedIndex <= 0 });
  });

  document.querySelectorAll('input[type=text], input[type=number], input[type=email], textarea')
    .forEach(inp => {
      if (!vis(inp) || inp.disabled || inp.readOnly) return;
      if (inp.value && inp.value.trim()) return;
      const cont = contenedor(inp);
      if (!cont || usados.has(cont)) return;
      usados.add(cont);
      const idx = out.length;
      if (idx >= MAXQ) return;
      cont.setAttribute('data-ysb-q', String(idx));
      inp.setAttribute('data-ysb-o', String(idx));
      const pregunta = txt(cont).slice(0, 400);
      if (!pregunta) return;
      out.push({ i: idx, kind: inp.type === 'number' ? 'number' : 'text',
                 q: pregunta, opts: [], marcado: false });
    });

  document.querySelectorAll('input[type=range]').forEach(r => {
    if (!vis(r)) return;
    const cont = contenedor(r);
    const idx = out.length;
    if (idx >= MAXQ) return;
    r.setAttribute('data-ysb-o', String(idx));
    out.push({ i: idx, kind: 'range', q: txt(cont).slice(0, 300), opts: [],
               min: r.min || '0', max: r.max || '100', marcado: false });
  });

  return out;
}
"""

JS_MARCAR_SIGUIENTE = r"""
() => {
  const re = /^(next|siguiente|continuar|continue|submit|enviar|finalizar|terminar|finish|done|ok|aceptar|guardar|>>|»|→)/i;
  let n = 0;
  document.querySelectorAll('button, input[type=submit], input[type=button], a[role=button], a.button, a.btn')
    .forEach(el => {
      const t = (el.innerText || el.value || '').replace(/\s+/g, ' ').trim();
      const r = el.getBoundingClientRect();
      const s = getComputedStyle(el);
      if (!t || t.length > 32) return;
      if (!re.test(t)) return;
      if (r.width < 2 || r.height < 2 || s.visibility === 'hidden' || s.display === 'none') return;
      if (el.disabled) return;
      el.setAttribute('data-ysb-next', String(n++));
    });
  return n;
}
"""

RE_DESCALIFICADO = re.compile(
    r"no calific|descalific|screened out|not eligible|no eres elegible|"
    r"por desgracia|lo sentimos|sorry,? you (did )?not|no cumples", re.I)
RE_TERMINADO = re.compile(
    r"gracias por (tu|su) participaci|thank you for (your )?particip|"
    r"encuesta completada|survey (is )?complete|has completado|completed successfully|"
    r"tus respuestas (han sido|fueron) (guardadas|enviadas)", re.I)
RE_ENCUESTA_CERRADA = re.compile(
    r"encuesta (ya )?(no esta|cerrada|llena)|survey (is )?(closed|full|quota)", re.I)


def texto_pagina(page):
    try:
        return page.evaluate("() => document.body ? document.body.innerText : ''")[:6000]
    except Exception:
        return ""


def elegir_frame(page):
    mejor, peso = None, -1
    for fr in page.frames:
        try:
            if fr == page.main_frame:
                continue
            n = fr.evaluate(
                "() => document.querySelectorAll('input,select,textarea,button').length")
            if n > peso:
                mejor, peso = fr, n
        except Exception:
            continue
    if mejor and peso > 2:
        return mejor
    return page.main_frame


def cerrar_banners(page):
    patrones = ["Aceptar todo", "Aceptar", "Accept all", "Accept", "OK", "Entendido",
                "Guardar y cerrar", "Save and close", "Acepto", "Got it", "Cerrar"]
    for p in patrones:
        try:
            loc = page.get_by_role("button", name=re.compile("^" + re.escape(p) + "$", re.I)).first
            if loc.count() and loc.is_visible():
                loc.click(timeout=2500)
                time.sleep(rand(0.4, 1.0))
                return True
        except Exception:
            continue
    return False


def responder_preguntas(frame, motor, cfg, sid, contexto, respondidas):
    try:
        descs = frame.evaluate(JS_ESCANEAR)
    except Exception:
        return 0
    total = 0
    for d in descs:
        idx, kind, pregunta, opciones = d["i"], d["kind"], d["q"], d.get("opts") or []
        if idx in respondidas or d.get("marcado"):
            continue
        if kind in ("radio", "check") and len(opciones) < 2:
            if kind == "radio" and len(opciones) == 1:
                try:
                    clic_humano(frame, '[data-ysb-o="%d_0"]' % idx, 4000)
                    respondidas.add(idx)
                    total += 1
                except Exception:
                    pass
            continue
        try:
            if kind in ("radio", "check"):
                elegidos = motor.elegir(pregunta, opciones, multi=(kind == "check"),
                                        contexto=contexto)
                if not elegidos:
                    continue
                for j in elegidos:
                    try:
                        clic_humano(frame, '[data-ysb-o="%d_%d"]' % (idx, j), 5000)
                    except Exception:
                        continue
                    time.sleep(rand(0.12, 0.45))
                motor.db.guardar_respuesta(pregunta, " | ".join(opciones[j] for j in elegidos), sid)
            elif kind == "select":
                opciones_sel = [o for o in opciones if o.strip()]
                if len(opciones_sel) < 2:
                    continue
                elegidos = motor.elegir(pregunta, opciones_sel, contexto=contexto)
                if not elegidos:
                    continue
                frame.evaluate(
                    "(a) => { const s = document.querySelector('[data-ysb-o=\"' + a[0] + '\"]'); "
                    "if (s) { s.selectedIndex = a[1]; "
                    "s.dispatchEvent(new Event('change', {bubbles:true})); } }",
                    [str(idx), elegidos[0] + 1])
                motor.db.guardar_respuesta(pregunta, opciones_sel[elegidos[0]], sid)
            elif kind in ("text", "number"):
                if kind == "number":
                    val = str(random.randint(1, 5))
                else:
                    val = motor.texto_libre(pregunta, contexto)
                escribir(frame.locator('[data-ysb-o="%d"]' % idx).first, val)
                motor.db.guardar_respuesta(pregunta, val, sid)
            elif kind == "range":
                lo, hi = d.get("min", "0"), d.get("max", "100")
                try:
                    valor = int(float(lo) + (float(hi) - float(lo)) * random.uniform(0.55, 0.85))
                except Exception:
                    valor = 70
                frame.evaluate(
                    "(a) => { const r = document.querySelector('[data-ysb-o=\"' + a[0] + '\"]'); "
                    "if (r) { r.value = a[1]; r.dispatchEvent(new Event('input', {bubbles:true})); "
                    "r.dispatchEvent(new Event('change', {bubbles:true})); } }",
                    [str(idx), str(valor)])
            respondidas.add(idx)
            total += 1
            pausa(cfg)
        except Exception as e:
            log("WARN", "No pude responder '%s': %s" % (pregunta[:50], str(e)[:60]))
    return total


def avanzar(frame):
    try:
        n = frame.evaluate(JS_MARCAR_SIGUIENTE)
    except Exception:
        return False
    if not n:
        return False
    for i in range(n):
        sel = '[data-ysb-next="%d"]' % i
        try:
            loc = frame.locator(sel).first
            if loc.is_visible():
                box = loc.bounding_box()
                if box:
                    frame.page.mouse.move(box["x"] + box["width"] / 2,
                                          box["y"] + box["height"] / 2, steps=8)
                    time.sleep(rand(0.1, 0.3))
                loc.click(timeout=6000)
                return True
        except Exception:
            continue
    return False


def ejecutar_encuesta(page, motor, cfg, db, url):
    sid = db.nueva_encuesta(url)
    inicio = time.time()
    limite = inicio + int(cfg["comportamiento"]["minutos_por_encuesta"]) * 60
    pasos = 0
    firmas = deque(maxlen=4)
    respondidas = set()
    contexto = ""
    estado = "abandonada"

    try:
        while pasos < int(cfg["comportamiento"]["max_pasos"]):
            if RUNNER.detener.is_set():
                estado = "detenida"
                break
            if time.time() > limite:
                log("WARN", "Tiempo máximo de encuesta alcanzado.")
                estado = "abandonada"
                break
            pasos += 1

            if "ysense.com" in page.url and pasos > 3 and "surveys" not in page.url:
                txt = texto_pagina(page)
                if RE_TERMINADO.search(txt):
                    estado = "completada"
                    break
                if RE_DESCALIFICADO.search(txt):
                    estado = "descartada"
                    break
                estado = "finalizada"
                break

            txt = texto_pagina(page)
            if RE_TERMINADO.search(txt) and pasos > 2:
                estado = "completada"
                break
            if RE_DESCALIFICADO.search(txt):
                estado = "descartada"
                break
            if RE_ENCUESTA_CERRADA.search(txt):
                estado = "descartada"
                break

            if pasos == 1:
                cerrar_banners(page)
                if not contexto:
                    contexto = (page.title() or "")[:200]

            frame = elegir_frame(page)
            if frame != page.main_frame:
                try:
                    frame.wait_for_selector("input,select,textarea,button", timeout=12000)
                except Exception:
                    pass

            respondidas.clear()
            n = responder_preguntas(frame, motor, cfg, sid, contexto, respondidas)
            scroll_suave(page)
            pausa(cfg, 4, 12)
            clic = avanzar(frame)

            firma = "%s|%d" % (page.url, len(texto_pagina(page)))
            firmas.append(firma)

            if not clic and n == 0:
                log("INFO", "Sin preguntas ni botón, revisando estado...")
                time.sleep(3)
                if len(set(firmas)) == 1 and len(firmas) >= 3:
                    try:
                        page.go_back(timeout=15000)
                    except Exception:
                        pass
                continue

            if len(firmas) >= 3 and len(set(firmas)) == 1 and n == 0:
                log("WARN", "Página atascada, forzando avance alternativo.")
                try:
                    page.keyboard.press("Enter")
                except Exception:
                    pass
                time.sleep(2)
                if len(firmas) == 4 and len(set(firmas)) == 1:
                    break

            time.sleep(rand(0.6, 1.6))

    except Exception as e:
        estado = "error: " + str(e)[:80]
        log("ERROR", "Fallo en encuesta: %s" % str(e)[:120])
        try:
            page.screenshot(path=str(SHOTS_DIR / ("error_%s.png" % int(time.time()))))
        except Exception:
            pass
    finally:
        recompensa = 0.0
        if estado == "completada":
            try:
                m = re.findall(r"\$\s?([\d]+[.,]?\d*)", texto_pagina(page))
                if m:
                    recompensa = float(m[0].replace(",", ""))
            except Exception:
                pass
        db.cerrar_encuesta(sid, estado, pasos, recompensa, page.url)
    return estado


# ----------------------------------------------------------------------------
# SECCIÓN 11 - SESIÓN YSENSE
# ----------------------------------------------------------------------------

def sesion_activa(page):
    try:
        page.goto(YSENSE, wait_until="domcontentloaded", timeout=45000)
        time.sleep(rand(1.5, 3))
        txt = texto_pagina(page)
        return ("sign in" not in txt.lower() and "join now" not in txt.lower()) or \
            bool(page.query_selector('a[href*="logout"], a[href*="signOut"]'))
    except Exception:
        return False


def intentar_google(page):
    candidatos = [
        "#google-login", '[data-provider="google"]', 'button:has-text("Google")',
        'a:has-text("Google")', 'div[role="button"]:has-text("Google")',
        'iframe[src*="accounts.google.com"]',
    ]
    for sel in candidatos:
        try:
            loc = page.locator(sel).first
            if not loc.count():
                continue
            log("INFO", "Botón de Google detectado (%s)" % sel)
            antes = page.url
            try:
                with page.context.expect_page(timeout=8000) as info:
                    loc.click(timeout=6000)
                nueva = info.value
            except Exception:
                nueva = page
            time.sleep(rand(2, 3.5))
            if nueva is not page:
                nueva.wait_for_load_state("domcontentloaded", timeout=30000)
            completar_google(nueva)
            time.sleep(rand(2, 4))
            return page.url != antes or True
        except Exception:
            continue
    return False


def completar_google(page):
    try:
        campo = page.locator('input[type="email"]').first
        if not campo.count():
            return
        correo = RUNNER.cfg["cuenta"]["email"]
        if not correo:
            log("AVISO", "Escribe el correo de Google en la ventana abierta.")
            return
        escribir(campo, correo)
        for sel in ['#identifierNext button', 'button:has-text("Next")', 'button:has-text("Siguiente")']:
            try:
                if page.locator(sel).first.count():
                    page.locator(sel).first.click(timeout=6000)
                    break
            except Exception:
                continue
        time.sleep(rand(2.5, 4))
        clave = page.locator('input[type="password"]').first
        if clave.count() and RUNNER.cfg["cuenta"]["password"]:
            escribir(clave, RUNNER.cfg["cuenta"]["password"])
            for sel in ['#passwordNext button', 'button:has-text("Next")', 'button:has-text("Siguiente")']:
                try:
                    if page.locator(sel).first.count():
                        page.locator(sel).first.click(timeout=6000)
                        break
                except Exception:
                    continue
            time.sleep(rand(4, 6))
        try:
            for txt in ["Continuar", "Continue", "Permitir", "Allow"]:
                b = page.get_by_role("button", name=re.compile(txt, re.I)).first
                if b.count() and b.is_visible():
                    b.click(timeout=4000)
                    time.sleep(1.5)
                    break
        except Exception:
            pass
        log("AVISO", "Si Google pide verificación en 2 pasos, complétala en la ventana.")
    except Exception as e:
        log("WARN", "Flujo Google incompleto: %s" % str(e)[:80])


def login(page, cfg, captcha):
    log("INFO", "Iniciando sesión...")
    page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
    time.sleep(rand(2, 3.5))
    cerrar_banners(page)

    if cfg["cuenta"]["usar_google"] and intentar_google(page):
        for _ in range(30):
            if sesion_activa(page):
                log("OK", "Sesión iniciada con Google.")
                return True
            time.sleep(2)
        page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
        time.sleep(2)

    correo = cfg["cuenta"]["email"] or cfg["perfil"]["email"]
    clave = cfg["cuenta"]["password"]
    if not correo or not clave:
        log("AVISO", "Faltan credenciales. Inicia sesión a mano en la ventana abierta.")
        for _ in range(150):
            if sesion_activa(page):
                log("OK", "Sesión manual detectada.")
                return True
            time.sleep(2)
        return False

    try:
        escribir(page.locator("#username").first, correo)
        pausa(cfg, 4, 9)
        escribir(page.locator("#password").first, clave)
        pausa(cfg, 3, 8)

        if page.query_selector("#recaptcha-login iframe, .g-recaptcha, [data-sitekey]"):
            resolver_captcha(page, cfg, captcha, page.url)

        mover_raton(page)
        clic_humano(page, "#loginform button.sbutton")
        log("INFO", "Credenciales enviadas, esperando sesión...")
    except Exception as e:
        log("ERROR", "No pude enviar el formulario: %s" % str(e)[:100])
        return False

    for _ in range(45):
        time.sleep(2)
        try:
            err = page.query_selector("#errors")
            if err and err.inner_text().strip():
                log("WARN", "ySense: %s" % err.inner_text().strip()[:120])
        except Exception:
            pass
        if sesion_activa(page):
            log("OK", "Sesión iniciada.")
            return True
    log("ERROR", "Login no confirmado.")
    return False


RE_RECOMPENSA = re.compile(r"\$\s?[\d]+[.,]?\d*|MXN|pts?|puntos?", re.I)


def listar_encuestas(page):
    page.goto(SURVEYS_URL, wait_until="domcontentloaded", timeout=60000)
    time.sleep(rand(2.5, 4))
    cerrar_banners(page)
    try:
        page.mouse.wheel(0, 600)
        time.sleep(1.2)
    except Exception:
        pass
    try:
        datos = page.evaluate(
            """() => {
              const re = /(comenzar|start|iniciar|tomar|take|participar|begin)/i;
              const out = [];
              let n = 0;
              document.querySelectorAll('a,button,div[role=button]').forEach(el => {
                const t = (el.innerText || '').replace(/\\s+/g,' ').trim();
                const r = el.getBoundingClientRect();
                if (!t || t.length > 40 || !re.test(t)) return;
                if (r.width < 20 || r.height < 8) return;
                el.setAttribute('data-ysb-survey', String(n++));
                const card = el.closest('[class*="card"],[class*="survey"],[class*="Survey"],li,tr') || el;
                out.push({ i: n - 1, texto: t.slice(0, 60),
                           extra: (card.innerText || '').replace(/\\s+/g,' ').slice(0, 160) });
              });
              return out;
            }""")
    except Exception:
        datos = []
    log("INFO", "%d encuestas visibles." % len(datos))
    return datos


def abrir_encuesta(page, indice):
    antes = page.url
    sel = '[data-ysb-survey="%d"]' % indice
    try:
        with page.context.expect_page(timeout=6000) as info:
            clic_humano(page, sel, 8000)
        nueva = info.value
        nueva.wait_for_load_state("domcontentloaded", timeout=45000)
        return nueva
    except Exception:
        pass
    time.sleep(rand(2.5, 4))
    if page.url != antes:
        return page
    return page


# ----------------------------------------------------------------------------
# SECCIÓN 12 - ORQUESTADOR
# ----------------------------------------------------------------------------

class Runner:
    def __init__(self):
        self.cfg = None
        self.db = None
        self.thread = None
        self.detener = threading.Event()
        self.activo = False
        self.ultimo_error = ""
        self.inicio = None
        self.encuestas_hechas = 0

    def estado(self):
        return {
            "activo": self.activo,
            "desde": self.inicio,
            "encuestas": self.encuestas_hechas,
            "ultimo_error": self.ultimo_error,
        }

    def iniciar(self):
        if self.activo:
            return False
        self.cfg = load_config()
        self.db = DB(DB_PATH)
        self.detener.clear()
        self.activo = True
        self.inicio = now_iso()
        self.encuestas_hechas = 0
        self.thread = threading.Thread(target=self._run, name="runner", daemon=True)
        self.thread.start()
        return True

    def detener_ahora(self):
        self.detener.set()
        log("AVISO", "Detención solicitada (termina el paso actual).")

    def _run(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            log("ERROR", "Playwright no instalado. Ejecuta el instalador.")
            self.activo = False
            return

        intentos = 0
        max_reinicios = int(self.cfg["comportamiento"]["reinicios_max"])
        motor = Motor(self.cfg, self.db)
        captcha = Captcha(self.cfg)

        while not self.detener.is_set() and intentos <= max_reinicios:
            intentos += 1
            try:
                with sync_playwright() as pw:
                    ctx = crear_contexto(pw, self.cfg)
                    ctx.add_init_script(STEALTH_JS)
                    ctx.set_default_timeout(30000)
                    page = ctx.pages[0] if ctx.pages else ctx.new_page()

                    if not sesion_activa(page):
                        if not login(page, self.cfg, captcha):
                            raise RuntimeError("login fallido")

                    self.encuestas_hechas = 0
                    while not self.detener.is_set() and \
                            self.encuestas_hechas < int(self.cfg["comportamiento"]["max_encuestas"]):
                        if self.detener.is_set():
                            break
                        lista = listar_encuestas(page)
                        elegida = None
                        for d in lista:
                            try:
                                url_sel = page.eval_on_selector(
                                    '[data-ysb-survey="%d"]' % d["i"],
                                    "e => (e.tagName === 'A' && e.href) ? e.href : ''")
                            except Exception:
                                url_sel = ""
                            if url_sel and self.db.intentada_reciente(url_sel):
                                continue
                            elegida = d
                            break
                        if not elegida:
                            log("INFO", "Sin encuestas nuevas. Reintento en 5 min.")
                            for _ in range(30):
                                if self.detener.is_set():
                                    break
                                time.sleep(10)
                            continue

                        log("INFO", "Abriendo encuesta: %s" % elegida["texto"])
                        try:
                            url_real = page.eval_on_selector(
                                '[data-ysb-survey="%d"]' % elegida["i"],
                                "e => (e.tagName === 'A' && e.href) ? e.href : location.href")
                        except Exception:
                            url_real = page.url
                        self.db.kv_set("ultima_url", url_real)

                        pagina = abrir_encuesta(page, elegida["i"])
                        estado = ejecutar_encuesta(pagina, motor, self.cfg, self.db, url_real)
                        self.encuestas_hechas += 1
                        log("INFO", "Resultado: %s" % estado)

                        if pagina is not page:
                            try:
                                pagina.close()
                            except Exception:
                                pass
                        try:
                            page.goto(SURVEYS_URL, wait_until="domcontentloaded", timeout=45000)
                        except Exception:
                            pass

                        a, b = self.cfg["comportamiento"]["pausa_entre_encuestas"]
                        espera = rand(a, b)
                        log("INFO", "Pausa de %d s" % int(espera))
                        fin = time.time() + espera
                        while time.time() < fin and not self.detener.is_set():
                            time.sleep(1)

                    try:
                        ctx.close()
                    except Exception:
                        pass
                if self.detener.is_set():
                    break
                log("INFO", "Ciclo terminado, reiniciando navegador.")
            except Exception as e:
                self.ultimo_error = str(e)[:160]
                log("ERROR", "Fallo de sesión: %s" % self.ultimo_error)
                espera = min(60 * intentos, 300)
                fin = time.time() + espera
                while time.time() < fin and not self.detener.is_set():
                    time.sleep(2)
        self.activo = False
        log("INFO", "Bot detenido.")


RUNNER = Runner()


# ----------------------------------------------------------------------------
# SECCIÓN 13 - PANEL WEB
# ----------------------------------------------------------------------------

HTML_PANEL = """<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ySense Bot MX - Panel</title>
<style>
:root{--bg:#0f1115;--card:#171a21;--line:#262b36;--tx:#e6e8ee;--mut:#8f96a6;--ok:#2ecc71;--bad:#e74c3c;--acc:#4c8dff}
*{box-sizing:border-box}
body{margin:0;font:14px/1.5 system-ui,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--tx)}
header{display:flex;gap:14px;align-items:center;padding:14px 20px;border-bottom:1px solid var(--line);position:sticky;top:0;background:var(--bg);z-index:5}
h1{font-size:16px;margin:0;font-weight:600}
.tag{font-size:11px;padding:2px 8px;border-radius:99px;background:#222835;color:var(--mut)}
.dot{width:9px;height:9px;border-radius:99px;background:var(--bad)}
.dot.on{background:var(--ok);box-shadow:0 0 8px var(--ok)}
.wrap{max-width:1080px;margin:0 auto;padding:18px}
.tabs{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:16px}
.tab{padding:7px 14px;border:1px solid var(--line);border-radius:8px;background:var(--card);cursor:pointer;font-size:13px}
.tab.on{border-color:var(--acc);color:var(--acc)}
section{display:none;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px}
section.on{display:block}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px}
label{display:block;font-size:12px;color:var(--mut);margin-bottom:4px}
input,select,textarea{width:100%;padding:8px 10px;border-radius:8px;border:1px solid var(--line);background:#0d1017;color:var(--tx);font:inherit}
textarea{min-height:64px;resize:vertical}
.btns{display:flex;gap:10px;flex-wrap:wrap;margin-top:16px}
button{padding:9px 18px;border-radius:8px;border:1px solid var(--line);background:#202634;color:var(--tx);cursor:pointer;font-weight:600}
button.prim{background:var(--acc);border-color:var(--acc);color:#fff}
button.stop{background:var(--bad);border-color:var(--bad);color:#fff}
.kpi{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;margin-top:8px}
.kpi div{background:#0d1017;border:1px solid var(--line);border-radius:10px;padding:12px}
.kpi b{display:block;font-size:20px}
.kpi span{font-size:11px;color:var(--mut)}
#log{height:340px;overflow:auto;background:#080a0e;border:1px solid var(--line);border-radius:10px;padding:10px;font:12px/1.5 ui-monospace,Consolas,monospace;white-space:pre-wrap}
.hint{font-size:12px;color:var(--mut);margin:6px 0 0}
</style></head><body>
<header><div class="dot" id="dot"></div><h1>ySense Bot MX</h1>
<span class="tag" id="ver">v1.0</span><span class="tag" id="st">detenido</span></header>
<div class="wrap">
<div class="tabs">
  <div class="tab on" data-t="run">Ejecución</div>
  <div class="tab" data-t="perfil">Perfil</div>
  <div class="tab" data-t="cuenta">Cuenta</div>
  <div class="tab" data-t="ia">IA</div>
  <div class="tab" data-t="cap">Captcha</div>
  <div class="tab" data-t="comp">Comportamiento</div>
  <div class="tab" data-t="logs">Registro</div>
</div>

<section class="on" id="s-run">
  <h3 style="margin:0 0 8px">Control</h3>
  <div class="btns">
    <button class="prim" id="bstart">Iniciar bot</button>
    <button class="stop" id="bstop">Detener</button>
    <button id="bcsv">Exportar CSV</button>
    <button id="bdiag">Diagnóstico</button>
  </div>
  <p class="hint">El navegador se abre visible: si aparece un captcha o un 2FA, resuélvelo ahí.</p>
  <div class="kpi" id="kpis"></div>
</section>

<section id="s-perfil"><div class="grid" id="f-perfil"></div>
  <div class="btns"><button class="prim" data-save>Guardar perfil</button></div></section>

<section id="s-cuenta">
  <div class="grid">
    <div><label>Correo ySense</label><input id="c_email"></div>
    <div><label>Contraseña ySense</label><input id="c_pass" type="password"></div>
    <div><label>Intentar con Google primero</label>
      <select id="c_google"><option value="1">Sí</option><option value="0">No</option></select></div>
  </div>
  <div class="btns"><button class="prim" data-save>Guardar cuenta</button></div></section>

<section id="s-ia">
  <div class="grid">
    <div><label>Activar IA</label><select id="ia_on"><option value="1">Sí</option><option value="0">No</option></select></div>
    <div><label>Endpoint compatible OpenAI</label><input id="ia_url"></div>
    <div><label>API Key</label><input id="ia_key" type="password"></div>
    <div><label>Modelo</label><input id="ia_model"></div>
    <div><label>Temperatura</label><input id="ia_temp" type="number" step="0.1" min="0" max="1.5"></div>
  </div>
  <p class="hint">Sin IA el bot usa reglas heurísticas: funciona, pero razona menos.</p>
  <div class="btns"><button class="prim" data-save>Guardar IA</button>
    <button id="btestia">Probar conexión</button></div></section>

<section id="s-cap">
  <div class="grid">
    <div><label>Proveedor</label><select id="cap_prov">
      <option value="ninguno">Solo humano</option><option value="capsolver">CapSolver</option>
      <option value="2captcha">2Captcha</option></select></div>
    <div><label>API Key</label><input id="cap_key" type="password"></div>
    <div><label>Espera manual (segundos)</label><input id="cap_esp" type="number"></div>
  </div>
  <div class="btns"><button class="prim" data-save>Guardar captcha</button></div></section>

<section id="s-comp"><div class="grid">
  <div><label>Navegador visible</label><select id="co_head"><option value="0">Sí (recomendado)</option><option value="1">No</option></select></div>
  <div><label>Máx. encuestas por corrida</label><input id="co_max" type="number"></div>
  <div><label>Máx. pasos por encuesta</label><input id="co_pasos" type="number"></div>
  <div><label>Minutos por encuesta</label><input id="co_min" type="number"></div>
  <div><label>Pausa mínima (ms x10)</label><input id="co_pmin" type="number"></div>
  <div><label>Pausa máxima (ms x10)</label><input id="co_pmax" type="number"></div>
  <div><label>Pausa entre encuestas mín (s)</label><input id="co_e1" type="number"></div>
  <div><label>Pausa entre encuestas máx (s)</label><input id="co_e2" type="number"></div>
</div><div class="btns"><button class="prim" data-save>Guardar comportamiento</button></div></section>

<section id="s-logs">
  <div class="btns"><button id="bclear">Limpiar vista</button>
  <button id="bcopy">Copiar todo</button></div>
  <div id="log"></div></section>
</div>

<script>
const T = new URLSearchParams(location.search).get('t') || '';
const api = (p, m, b) => fetch(p + '?t=' + T, {method: m || 'GET',
  headers: {'Content-Type': 'application/json'}, body: b ? JSON.stringify(b) : null})
  .then(r => r.json());

const PERFIL_CAMPOS = [
 ['nombre','Nombre'],['apellido_paterno','Apellido paterno'],['apellido_materno','Apellido materno'],
 ['email','Correo'],['telefono','Teléfono'],['fecha_nacimiento','Fecha de nacimiento (AAAA-MM-DD)'],
 ['genero','Género'],['estado_civil','Estado civil'],['hijos','Número de hijos'],['edades_hijos','Edades de hijos'],
 ['ocupacion','Ocupación'],['industria','Industria'],['educacion','Educación'],['ingreso_mensual','Ingreso mensual MXN'],
 ['cp','Código postal'],['estado','Estado'],['ciudad','Ciudad'],['colonia','Colonia'],['vivienda','Vivienda'],
 ['auto','Auto'],['marcas','Marcas que conoce (coma)'],['intereses','Intereses (coma)'],['fumador','Fumador'],
 ['alcohol','Alcohol'],['mascotas','Mascotas'],['computadora','Computadora'],['smartphone','Smartphone'],
 ['internet','Internet'],['trabaja_marketing','Trabaja en marketing'],['nivel_ingles','Nivel de inglés']];

const G = id => document.getElementById(id);
function tab(t){
  document.querySelectorAll('.tab').forEach(x => x.classList.toggle('on', x.dataset.t === t));
  document.querySelectorAll('section').forEach(s => s.classList.remove('on'));
  G('s-' + t).classList.add('on');
}
document.querySelectorAll('.tab').forEach(x => x.onclick = () => tab(x.dataset.t));

function renderPerfil(p){
  const host = G('f-perfil'); host.innerHTML = '';
  PERFIL_CAMPOS.forEach(([k, lbl]) => {
    const d = document.createElement('div');
    d.innerHTML = '<label>' + lbl + '</label>';
    const i = document.createElement('input'); i.id = 'p_' + k; i.value = p[k] || '';
    d.appendChild(i); host.appendChild(d);
  });
}

let cfgCache = {};
async function cargar(){
  const r = await api('/api/state');
  cfgCache = r.config;
  renderPerfil(r.config.perfil);
  G('c_email').value = r.config.cuenta.email;
  G('c_pass').value = r.config.cuenta.password;
  G('c_google').value = r.config.cuenta.usar_google ? '1' : '0';
  G('ia_on').value = r.config.ia.activa ? '1' : '0';
  G('ia_url').value = r.config.ia.base_url;
  G('ia_key').value = r.config.ia.api_key;
  G('ia_model').value = r.config.ia.modelo;
  G('ia_temp').value = r.config.ia.temperatura;
  G('cap_prov').value = r.config.captcha.proveedor;
  G('cap_key').value = r.config.captcha.api_key;
  G('cap_esp').value = r.config.captcha.espera_humano;
  G('co_head').value = r.config.comportamiento.headless ? '1' : '0';
  G('co_max').value = r.config.comportamiento.max_encuestas;
  G('co_pasos').value = r.config.comportamiento.max_pasos;
  G('co_min').value = r.config.comportamiento.minutos_por_encuesta;
  G('co_pmin').value = r.config.comportamiento.pausa_min;
  G('co_pmax').value = r.config.comportamiento.pausa_max;
  G('co_e1').value = r.config.comportamiento.pausa_entre_encuestas[0];
  G('co_e2').value = r.config.comportamiento.pausa_entre_encuestas[1];
}

function recolectar(){
  const c = JSON.parse(JSON.stringify(cfgCache));
  PERFIL_CAMPOS.forEach(([k]) => { if (G('p_' + k)) c.perfil[k] = G('p_' + k).value; });
  c.cuenta.email = G('c_email').value; c.cuenta.password = G('c_pass').value;
  c.cuenta.usar_google = G('c_google').value === '1';
  c.ia.activa = G('ia_on').value === '1'; c.ia.base_url = G('ia_url').value;
  c.ia.api_key = G('ia_key').value; c.ia.modelo = G('ia_model').value;
  c.ia.temperatura = parseFloat(G('ia_temp').value) || 0.7;
  c.captcha.proveedor = G('cap_prov').value; c.captcha.api_key = G('cap_key').value;
  c.captcha.espera_humano = parseInt(G('cap_esp').value) || 180;
  c.comportamiento.headless = G('co_head').value === '1';
  c.comportamiento.max_encuestas = parseInt(G('co_max').value) || 12;
  c.comportamiento.max_pasos = parseInt(G('co_pasos').value) || 130;
  c.comportamiento.minutos_por_encuesta = parseInt(G('co_min').value) || 25;
  c.comportamiento.pausa_min = parseInt(G('co_pmin').value) || 6;
  c.comportamiento.pausa_max = parseInt(G('co_pmax').value) || 22;
  c.comportamiento.pausa_entre_encuestas = [parseInt(G('co_e1').value) || 120,
                                            parseInt(G('co_e2').value) || 420];
  return c;
}

document.querySelectorAll('[data-save]').forEach(b => b.onclick = async () => {
  const r = await api('/api/config', 'POST', recolectar());
  alert(r.ok ? 'Guardado' : 'Error: ' + r.error);
});

G('bstart').onclick = async () => {
  const r = await api('/api/start', 'POST', recolectar());
  if (!r.ok) alert(r.error || 'No se pudo iniciar');
};
G('bstop').onclick = () => api('/api/stop', 'POST', {});
G('bcsv').onclick = () => location.href = '/api/csv?t=' + T;
G('bdiag').onclick = async () => { const r = await api('/api/diag'); alert(r.texto); };
G('btestia').onclick = async () => {
  const r = await api('/api/test_ia', 'POST', recolectar());
  alert(r.texto);
};
G('bclear').onclick = () => { G('log').textContent = ''; };
G('bcopy').onclick = () => navigator.clipboard.writeText(G('log').textContent);

let seq = 0;
async function poll(){
  try {
    const st = await api('/api/status');
    G('dot').classList.toggle('on', st.activo);
    G('st').textContent = st.activo ? 'activo' : 'detenido';
    G('kpis').innerHTML = Object.entries(st.stats).map(([k, v]) =>
      '<div><b>' + v + '</b><span>' + k + '</span></div>').join('');
    const r = await api('/api/logs?since=' + seq);
    r.lineas.forEach(l => { seq = l.seq; });
    if (r.lineas.length){
      G('log').textContent += r.lineas.map(l => l.line).join('\\n') + '\\n';
      G('log').scrollTop = G('log').scrollHeight;
    }
  } catch(e){}
}
cargar().then(poll);
setInterval(poll, 2000);
</script></body></html>
"""


class Panel(BaseHTTPRequestHandler):
    token = ""

    def log_message(self, *a):
        pass

    def _ok(self, obj, ctype="application/json"):
        data = obj if isinstance(obj, bytes) else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _auth(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        return (q.get("t", [""])[0] == self.token)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        return json.loads(self.rfile.read(n).decode("utf-8"))

    def do_GET(self):
        ruta = urllib.parse.urlparse(self.path).path
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if ruta == "/":
            return self._ok(HTML_PANEL.encode(), "text/html")
        if not self._auth():
            return self._ok({"ok": False, "error": "token"})
        if ruta == "/api/state":
            return self._ok({"config": load_config(), "runner": RUNNER.estado()})
        if ruta == "/api/status":
            return self._ok({"activo": RUNNER.activo, "stats": RUNNER.db.stats()
                             if RUNNER.db else DB(DB_PATH).stats()})
        if ruta == "/api/logs":
            seq = int(q.get("since", ["0"])[0] or 0)
            return self._ok({"lineas": LOG.since(seq)})
        if ruta == "/api/csv":
            datos = RUNNER.db.exportar_csv() if RUNNER.db else DB(DB_PATH).exportar_csv()
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", "attachment; filename=ysense_historial.csv")
            self.end_headers()
            self.wfile.write(datos.encode("utf-8"))
            return
        if ruta == "/api/diag":
            from playwright.sync_api import sync_playwright  # noqa
            texto = ("Python %s | Playwright OK | Chromium: %s | IA: %s | Captcha: %s"
                     % (platform.python_version(),
                        "instalado" if (Path.home() / ".cache/ms-playwright").exists() else "verificar",
                        "activa" if load_config()["ia"]["api_key"] else "sin key",
                        load_config()["captcha"]["proveedor"]))
            return self._ok({"texto": texto})
        return self._ok({"ok": False, "error": "ruta"})

    def do_POST(self):
        ruta = urllib.parse.urlparse(self.path).path
        if not self._auth():
            return self._ok({"ok": False, "error": "token"})
        try:
            body = self._body()
        except Exception as e:
            return self._ok({"ok": False, "error": str(e)})
        if ruta == "/api/config":
            save_config(deep_merge(load_config(), body))
            return self._ok({"ok": True})
        if ruta == "/api/start":
            cfg = deep_merge(load_config(), body)
            save_config(cfg)
            if not (cfg["cuenta"]["email"] or cfg["perfil"]["email"]) and not cfg["cuenta"]["usar_google"]:
                return self._ok({"ok": False, "error": "Configura tu cuenta primero"})
            ok = RUNNER.iniciar()
            return self._ok({"ok": ok, "error": "" if ok else "Ya está activo"})
        if ruta == "/api/stop":
            RUNNER.detener_ahora()
            return self._ok({"ok": True})
        if ruta == "/api/test_ia":
            try:
                ia = IA(deep_merge(load_config(), body))
                t = ia.chat("Responde solo JSON.", 'Devuelve {"ok":true}', json_mode=True)
                return self._ok({"texto": "Conexión correcta: " + t[:120]})
            except Exception as e:
                return self._ok({"texto": "Error: " + str(e)[:200]})
        return self._ok({"ok": False, "error": "ruta"})


def servir_panel(cfg):
    Panel.token = cfg["ui"]["token"]
    puerto = int(cfg["ui"]["puerto"])
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", puerto), Panel)
    except OSError:
        srv = ThreadingHTTPServer(("127.0.0.1", puerto + 1), Panel)
        puerto += 1
    hilo = threading.Thread(target=srv.serve_forever, daemon=True)
    hilo.start()
    return "http://127.0.0.1:%d/?t=%s" % (puerto, cfg["ui"]["token"])


# ----------------------------------------------------------------------------
# SECCIÓN 14 - INSTALADOR
# ----------------------------------------------------------------------------

def ejecutar(cmd, mostrar=True):
    try:
        if mostrar:
            log("INFO", "$ " + " ".join(cmd[:4]) + (" ..." if len(cmd) > 4 else ""))
        return subprocess.call(cmd, stdout=None if mostrar else subprocess.DEVNULL,
                               stderr=subprocess.STDOUT if mostrar else subprocess.DEVNULL)
    except Exception as e:
        log("ERROR", "Comando falló: %s" % str(e)[:100])
        return 1


def dependencias_ok():
    return importlib.util.find_spec("playwright") is not None


def instalar_dependencias(forzar=False):
    if sys.version_info < (3, 9):
        log("ERROR", "Necesitas Python 3.9 o superior.")
        return False
    marca = APP_DIR / ".instalado"
    if marca.exists() and dependencias_ok() and not forzar:
        return True

    log("INFO", "Paso 1/3 - Actualizando pip")
    ejecutar([sys.executable, "-m", "pip", "install", "--upgrade", "pip"])

    log("INFO", "Paso 2/3 - Instalando Playwright")
    if not dependencias_ok():
        if ejecutar([sys.executable, "-m", "pip", "install", "playwright"]) != 0:
            log("ERROR", "Instalación de Playwright fallida. Prueba: pip install playwright")
            return False

    log("INFO", "Paso 3/3 - Descargando Chromium")
    if ejecutar([sys.executable, "-m", "playwright", "install", "chromium"]) != 0:
        if sys.platform.startswith("linux"):
            ejecutar([sys.executable, "-m", "playwright", "install", "--with-deps", "chromium"])
        else:
            log("WARN", "Si falla el navegador, ejecuta: playwright install chromium")

    importlib.invalidate_caches()
    marca.write_text(now_iso(), encoding="utf-8")
    return dependencias_ok()


def preguntar(txt, defecto=""):
    try:
        r = input("%s%s: " % (txt, (" [%s]" % defecto) if defecto else "")).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return defecto
    return r or defecto


def asistente(cfg):
    print()
    print("=" * 66)
    print("  ASISTENTE DE INSTALACIÓN - ySense Bot MX")
    print("=" * 66)
    print("Te guío paso a paso. Puedes pulsar Enter para aceptar el valor sugerido.")
    print()

    print("[1/6] Verificando entorno")
    log("INFO", "Python %s en %s" % (platform.python_version(), platform.system()))
    if not instalar_dependencias():
        print("\nNo se pudieron instalar las dependencias. Revisa tu conexión.")
        return False

    print("\n[2/6] Cuenta de ySense")
    print("Crea la cuenta en https://www.ysense.com/ (país: México).")
    cfg["cuenta"]["email"] = preguntar("Correo de la cuenta", cfg["cuenta"]["email"])
    cfg["cuenta"]["password"] = preguntar("Contraseña (no se muestra cifrada, sí local)",
                                          cfg["cuenta"]["password"])
    cfg["perfil"]["email"] = cfg["perfil"]["email"] or cfg["cuenta"]["email"]
    usar = preguntar("¿Intentar login con Google cuando esté disponible? (s/n)", "s").lower()
    cfg["cuenta"]["usar_google"] = usar.startswith("s")

    print("\n[3/6] Datos del perfil (México)")
    print("Se usan para responder con coherencia. Enter = valor sugerido.")
    cfg["perfil"]["nombre"] = preguntar("Nombre", cfg["perfil"]["nombre"] or "Juan")
    cfg["perfil"]["apellido_paterno"] = preguntar("Apellido paterno",
                                                  cfg["perfil"]["apellido_paterno"] or "Pérez")
    cfg["perfil"]["cp"] = preguntar("Código postal", cfg["perfil"]["cp"])
    cfg["perfil"]["estado"] = preguntar("Estado", cfg["perfil"]["estado"])
    cfg["perfil"]["ciudad"] = preguntar("Ciudad", cfg["perfil"]["ciudad"])
    cfg["perfil"]["ingreso_mensual"] = preguntar("Ingreso mensual MXN",
                                                 cfg["perfil"]["ingreso_mensual"])

    print("\n[4/6] Inteligencia artificial (opcional pero recomendada)")
    print("Usa cualquier endpoint compatible con OpenAI (por ejemplo Venice.ai).")
    key = preguntar("API Key de IA (Enter para omitir)", cfg["ia"]["api_key"])
    cfg["ia"]["api_key"] = key
    cfg["ia"]["activa"] = bool(key)
    if key:
        cfg["ia"]["base_url"] = preguntar("Endpoint", cfg["ia"]["base_url"])
        cfg["ia"]["modelo"] = preguntar("Modelo", cfg["ia"]["modelo"])

    print("\n[5/6] Captcha (opcional)")
    print("1) Solo humano  2) CapSolver  3) 2Captcha")
    op = preguntar("Opción", "1")
    mapa = {"1": "ninguno", "2": "capsolver", "3": "2captcha"}
    cfg["captcha"]["proveedor"] = mapa.get(op, "ninguno")
    if cfg["captcha"]["proveedor"] != "ninguno":
        cfg["captcha"]["api_key"] = preguntar("API Key del servicio", cfg["captcha"]["api_key"])

    print("\n[6/6] Guardando")
    save_config(cfg)
    print("\nListo. Se abrirá el panel de control en tu navegador.")
    return True


# ----------------------------------------------------------------------------
# SECCIÓN 15 - MAIN
# ----------------------------------------------------------------------------

def abrir_navegador(url):
    try:
        if sys.platform.startswith("win"):
            os.startfile(url)  # noqa
        elif sys.platform == "darwin":
            subprocess.Popen(["open", url])
        else:
            subprocess.Popen(["xdg-open", url],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        log("AVISO", "Abre manualmente: " + url)


def main():
    ensure_dirs()
    args = set(sys.argv[1:])

    print()
    print("  ySense Bot MX v%s" % VERSION)
    print("  -----------------------------------------")

    if not dependencias_ok() or not (APP_DIR / ".instalado").exists() or "--setup" in args:
        cfg = load_config()
        if not asistente(cfg):
            sys.exit(1)
    else:
        cfg = load_config()

    url = servir_panel(cfg)
    log("OK", "Panel disponible en " + url)
    print("\n  Panel: " + url)
    print("  (deja esta ventana abierta; Ctrl+C para salir)\n")
    abrir_navegador(url)

    if "--auto" in args:
        RUNNER.iniciar()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nCerrando...")
        RUNNER.detener_ahora()
        time.sleep(1)


if __name__ == "__main__":
    main()