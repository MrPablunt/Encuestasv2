#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ysense_bot.py v4.2 — ysense con navegación por estados y memoria
================================================================
Cambios frente a 4.1:
  - Detector de estancamiento reubicado (antes era código muerto).
  - esta_logueado() con heurísticas es-MX + validación real.
  - paga() entiende puntos además de USD.
  - Preguntas de matriz, consentimiento y verificación de selección.
  - Visibilidad con getClientRects (ya no rompe con position:fixed).
  - Captchas: sitekey extraída del widget, Turnstile soportado.
  - Firma de memoria sin colisiones cuando falta el enunciado.
  - Escrituras atómicas, lock de perfil, cierre de pestañas.
  - ask_user cancelable, usable en headless.
  - webdriver=false, UA fija en el fingerprint, client hints coherentes.

    python -m py_compile ysense_bot.py
    python ysense_bot.py --check
    python ysense_bot.py --wizard
    python ysense_bot.py --test
    python ysense_bot.py --diagnostico
    python ysense_bot.py --una-sesion
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import hashlib
import json
import logging
import math
import os
import random
import re
import stat
import subprocess
import sys
import time
import traceback
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

APP = "ysense_bot"
BASE = Path.home() / ("." + APP)
PROFILE = BASE / "profile"
CONFIG_PATH = BASE / "config.json"
STATE_PATH = BASE / "state.json"
FP_PATH = BASE / "fingerprint.json"
MEM_PATH = BASE / "memoria.json"
KEY_PATH = BASE / ".key"
LOCK_PATH = BASE / ".lock"
LOG_DIR = BASE / "logs"
DEBUG_DIR = BASE / "debug"

VERSION = "4.2"
SITEKEY = "6Ld48JYUAAAAAGBYDutKlRp2ggwiDzfl1iApfaxE"

MAX_SURVEYS_STATE = 500
MAX_MEMORIA = 3000

log = logging.getLogger(APP)


def setup_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    DEBUG_DIR.mkdir(parents=True, exist_ok=True)
    log.setLevel(logging.DEBUG)
    fh = RotatingFileHandler(LOG_DIR / "bot.log", maxBytes=2000000,
                             backupCount=3, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s"))
    sh = logging.StreamHandler(sys.stdout)
    sh.setLevel(logging.INFO)
    sh.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(fh)
    log.addHandler(sh)


def beep() -> None:
    sys.stdout.write("\a")
    sys.stdout.flush()


# ---------------------------------------------------------------- json atómico
def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------- lock
def adquirir_lock() -> bool:
    BASE.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(LOCK_PATH, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return True
    except FileExistsError:
        try:
            pid = int(LOCK_PATH.read_text(encoding="utf-8").strip() or "0")
            if pid:
                os.kill(pid, 0)
                return False
        except Exception:
            pass
        LOCK_PATH.unlink(missing_ok=True)
        return adquirir_lock()


def liberar_lock() -> None:
    LOCK_PATH.unlink(missing_ok=True)


# ---------------------------------------------------------------- cifrado
_FERNET = None


def _fernet():
    global _FERNET
    if _FERNET is not None:
        return _FERNET
    from cryptography.fernet import Fernet
    BASE.mkdir(parents=True, exist_ok=True)
    if not KEY_PATH.exists():
        KEY_PATH.write_bytes(Fernet.generate_key())
        try:
            os.chmod(KEY_PATH, stat.S_IRUSR | stat.S_IWUSR)
        except Exception:
            pass
    _FERNET = Fernet(KEY_PATH.read_bytes())
    return _FERNET


def enc(t: str) -> str:
    if not t:
        return ""
    return _fernet().encrypt(t.encode()).decode()


def dec(t: str) -> str:
    if not t:
        return ""
    try:
        return _fernet().decrypt(t.encode()).decode()
    except Exception:
        return ""


# ---------------------------------------------------------------- config
DEFAULT_CONFIG = {
    "version": 5,
    "url_login": "https://www.ysense.com/login",
    "url_home": "https://www.ysense.com/",
    "url_surveys": "https://www.ysense.com/surveys",
    "login": {"email": "", "password_enc": ""},
    "profile": {
        "nombre": "", "edad": 32, "genero": "Hombre",
        "estado": "Ciudad de México", "ciudad": "Ciudad de México", "cp": "06700",
        "ingreso_mensual": "10000-19999", "educacion": "Licenciatura",
        "empleo": "Empleado tiempo completo", "estado_civil": "Casado",
        "hijos": 1, "hogar_personas": 4, "vivienda": "Rentada",
        "auto": "Sí", "fuma": "No", "ocupacion": "Empleado",
        "industria": "Servicios", "idiomas": ["Español"],
    },
    "behavior": {
        "ask_when_unsure": True, "max_surveys": 20, "max_minutes": 120,
        "headless": False, "priorizar_offerwalls": True, "min_payout": 0.30,
        "calentamiento": True, "descanso_prob": 0.22,
        "puntos_por_dolar": 100,
    },
    "session": {"pausa_entre_sesiones_min": 25,
                "pausa_entre_sesiones_max": 95},
    "stealth": {"nivel": "alto", "bezier": True, "typos": True, "lectura": True,
                "idle": True, "webgl_spoof": True, "canvas_noise": True,
                "audio_noise": True, "channel": ""},
    "memoria": {"activa": True, "reusar": True},
    "proxy": {"activo": False, "server": "", "username": "", "password_enc": ""},
    "captcha": {"provider": "2captcha", "api_key": "", "sitekey": SITEKEY,
                "espera_seg": 240},
    "selectors": {
        "login_email": ["#username", "input[name='email']", "input[type='email']"],
        "login_pass": ["#password", "input[name='password']"],
        "login_submit": ["#loginform button.sbutton", "#loginform button[type='submit']"],
        "survey_card": ["[data-survey-id]", "a[href*='/survey/']",
                        ".survey-item", ".survey-card"],
        "offerwall_card": ["a[href*='offertoro' i]", "a[href*='adgate' i]",
                           "a[href*='adscend' i]", "a[href*='tapresearch' i]"],
    },
}

CIUDADES = {
    "Ciudad de México": (19.4326, -99.1332),
    "Guadalajara": (20.6597, -103.3496),
    "Monterrey": (25.6866, -100.3161),
    "Puebla": (19.0414, -98.2063),
    "Querétaro": (20.5888, -100.3899),
    "Mérida": (20.9674, -89.5926),
    "Tijuana": (32.5149, -117.0382),
}


def load_config() -> tuple:
    """Devuelve (config, corrupto)."""
    if not CONFIG_PATH.exists():
        return json.loads(json.dumps(DEFAULT_CONFIG)), False
    try:
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if not isinstance(cfg, dict):
            raise ValueError("raíz no es objeto")
        m = json.loads(json.dumps(DEFAULT_CONFIG))
        for k, v in cfg.items():
            if isinstance(v, dict) and isinstance(m.get(k), dict):
                m[k].update(v)
            else:
                m[k] = v
        return m, False
    except Exception as e:
        log.warning("config corrupto (%s): se pide reconfigurar.", e)
        return json.loads(json.dumps(DEFAULT_CONFIG)), True


def save_config(cfg: dict) -> None:
    save_json(CONFIG_PATH, cfg)
    try:
        os.chmod(CONFIG_PATH, stat.S_IRUSR | stat.S_IWUSR)
    except Exception:
        pass


def load_state() -> dict:
    if STATE_PATH.exists():
        try:
            s = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(s, dict):
                return s
        except Exception as e:
            log.warning("state.json corrupto: %s", e)
    return {"started": datetime.now().isoformat(), "surveys": [],
            "completed": 0, "disqualified": 0, "earnings": 0.0}


def save_state(s: dict) -> None:
    if len(s.get("surveys", [])) > MAX_SURVEYS_STATE:
        s["surveys"] = s["surveys"][-MAX_SURVEYS_STATE:]
    try:
        save_json(STATE_PATH, s)
    except Exception as e:
        log.debug("save_state: %s", e)


# ---------------------------------------------------------------- memoria
class Memoria:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.data = {}
        self._sucio = False
        self._ultimo = 0.0
        if cfg["memoria"]["activa"] and MEM_PATH.exists():
            try:
                self.data = json.loads(MEM_PATH.read_text(encoding="utf-8"))
            except Exception as e:
                log.debug("memoria ilegible: %s", e)
                self.data = {}

    @staticmethod
    def firma(pregunta: str, opciones: list) -> str:
        p = norm(pregunta)
        if len(p) < 6:
            return ""
        base = p[:220]
        base += "|" + "|".join(sorted(norm(o)[:40] for o in opciones[:14]))
        return hashlib.sha1(base.encode()).hexdigest()[:16]

    def obtener(self, firma: str):
        if not firma or not self.cfg["memoria"]["reusar"]:
            return None
        return self.data.get(firma)

    def guardar(self, firma: str, pregunta: str, elegidas: list) -> None:
        if not firma or not self.cfg["memoria"]["activa"]:
            return
        self.data[firma] = {"p": norm(pregunta)[:120], "r": elegidas,
                            "ts": datetime.now().isoformat()}
        if len(self.data) > MAX_MEMORIA:
            viejas = sorted(self.data.items(), key=lambda x: x[1].get("ts", ""))
            self.data = dict(viejas[-int(MAX_MEMORIA * 0.85):])
        self._sucio = True
        if time.time() - self._ultimo > 6:
            self.flush()

    def flush(self) -> None:
        if not self._sucio:
            return
        self._sucio = False
        self._ultimo = time.time()
        try:
            save_json(MEM_PATH, self.data)
        except Exception as e:
            log.debug("memoria: %s", e)


# ---------------------------------------------------------------- dependencias
def _browser_instalado() -> bool:
    if os.name == "nt":
        raiz = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "ms-playwright"
    else:
        raiz = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
                    or (Path.home() / ".cache" / "ms-playwright"))
    try:
        return raiz.exists() and any(p.name.startswith("chromium")
                                     for p in raiz.glob("*"))
    except Exception:
        return False


def ensure_dependencies() -> None:
    need = []
    pares = (("playwright", "playwright>=1.44.0"),
             ("httpx", "httpx>=0.27.0"),
             ("cryptography", "cryptography>=42.0.0"))
    for mod, pkg in pares:
        try:
            __import__(mod)
        except ImportError:
            need.append(pkg)
    if need:
        print("\n[instalando] " + ", ".join(need))
        subprocess.check_call([sys.executable, "-m", "pip", "install",
                               "--upgrade"] + need)
    try:
        import playwright_stealth  # noqa: F401
    except ImportError:
        print("[instalando] playwright-stealth")
        subprocess.call([sys.executable, "-m", "pip", "install",
                         "--upgrade", "playwright-stealth"])
    if not _browser_instalado():
        print("[instalando] Chromium")
        subprocess.check_call([sys.executable, "-m", "playwright", "install",
                               "chromium"])


# ---------------------------------------------------------------- fingerprint
GPU = [
    ("Intel Inc.", "Intel Iris OpenGL Engine", 8),
    ("Google Inc. (Intel)",
     "ANGLE (Intel, Intel(R) UHD Graphics 620 Direct3D11 vs_5_0 ps_5_0)", 8),
    ("Google Inc. (NVIDIA)",
     "ANGLE (NVIDIA, NVIDIA GeForce GTX 1650 Direct3D11 vs_5_0 ps_5_0)", 16),
    ("Google Inc. (AMD)",
     "ANGLE (AMD, AMD Radeon RX 5500 XT Direct3D11 vs_5_0 ps_5_0)", 12),
]
RES = [(1366, 768), (1440, 900), (1536, 864), (1600, 900), (1920, 1080)]
UA_VERS = ["131.0.6778.86", "130.0.6723.92", "129.0.6668.90"]


def firma_proxy(cfg: dict) -> str:
    p = cfg["proxy"]
    if not p.get("activo") or not p.get("server"):
        return "sin-proxy"
    return hashlib.sha1((p.get("server", "") + "|" +
                         p.get("username", "")).encode()).hexdigest()[:12]


def generar_fingerprint(cfg: dict) -> dict:
    ciudad = cfg["profile"].get("ciudad", "Ciudad de México")
    lat, lon = CIUDADES.get(ciudad, CIUDADES["Ciudad de México"])
    w, h = random.choice(RES)
    vendor, renderer, cores = random.choice(GPU)
    return {
        "seed": random.randint(1000, 999999),
        "screen_w": w, "screen_h": h,
        "viewport_w": w - random.randint(0, 20),
        "viewport_h": h - random.randint(80, 130),
        "cores": cores + random.choice([0, 0, 0, 4]),
        "memoria": random.choice([8, 8, 16]),
        "gpu_vendor": vendor, "gpu_renderer": renderer,
        "lat": lat + random.uniform(-0.03, 0.03),
        "lon": lon + random.uniform(-0.03, 0.03),
        "dpr": random.choice([1, 1, 1.25]),
        "max_touch": 0, "idioma": "es-MX",
        "ua_version": random.choice(UA_VERS),
        "proxy": firma_proxy(cfg),
    }


def cargar_fingerprint(cfg: dict, regen: bool = False) -> dict:
    if FP_PATH.exists() and not regen:
        try:
            fp = json.loads(FP_PATH.read_text(encoding="utf-8"))
            if fp.get("proxy") != firma_proxy(cfg):
                log.info("proxy cambiado: se regenera el fingerprint.")
                fp = generar_fingerprint(cfg)
                save_json(FP_PATH, fp)
            if not fp.get("ua_version"):
                fp["ua_version"] = random.choice(UA_VERS)
                save_json(FP_PATH, fp)
            return fp
        except Exception as e:
            log.debug("fingerprint ilegible: %s", e)
    fp = generar_fingerprint(cfg)
    save_json(FP_PATH, fp)
    log.info("fingerprint: %dx%d, %dn, %s, UA %s", fp["screen_w"],
             fp["screen_h"], fp["cores"], fp["gpu_vendor"], fp["ua_version"])
    return fp


STEALTH_TEMPLATE = r"""
(() => {
  const FP = window.__FP;
  let seed = FP.seed;
  const rnd = (n) => {
    seed = (seed * 9301 + 49297) % 233280;
    return Math.floor((seed / 233280) * n);
  };
  const def = (o, k, v) => Object.defineProperty(o, k, {get: () => v, configurable: true});
  try { delete Object.getPrototypeOf(navigator).webdriver; } catch (e) {}
  def(navigator, 'webdriver', false);
  def(navigator, 'languages', ['es-MX', 'es', 'en-US', 'en']);
  def(navigator, 'language', 'es-MX');
  def(navigator, 'platform', 'Win32');
  def(navigator, 'hardwareConcurrency', FP.cores);
  def(navigator, 'deviceMemory', FP.memoria);
  def(navigator, 'maxTouchPoints', FP.max_touch);
  def(navigator, 'pdfViewerEnabled', true);
  def(navigator, 'vendor', 'Google Inc.');
  if (!window.chrome) { window.chrome = {}; }
  window.chrome.app = {
    isInstalled: false,
    InstallState: {DISABLED: 'disabled', INSTALLED: 'installed', NOT_INSTALLED: 'not_installed'},
    RunningState: {CANNOT_RUN: 'cannot_run', READY_TO_RUN: 'ready_to_run', RUNNING: 'running'}
  };
  window.chrome.runtime = {
    OnInstalledReason: {}, OnRestartRequiredReason: {}, PlatformArch: {},
    PlatformOs: {}, RequestUpdateCheckStatus: {},
    connect: function () {}, sendMessage: function () {}
  };
  window.chrome.csi = function () {
    return {onloadT: Date.now(), startE: Date.now(), pageT: 1200, tran: 15};
  };
  window.chrome.loadTimes = function () {
    const t = Date.now() / 1000;
    return {
      commitLoadTime: t, connectionInfo: 'h2', finishDocumentLoadTime: 0,
      finishLoadTime: 0, firstPaintAfterLoadTime: 0, firstPaintTime: 0,
      navigationType: 'Other', npnNegotiatedProtocol: 'h2', requestTime: t,
      startLoadTime: t, wasAlternateProtocolAvailable: false,
      wasFetchedViaSpdy: true, wasNpnNegotiated: true
    };
  };
  const conn = navigator.connection || {};
  conn.effectiveType = '4g';
  conn.rtt = 50 + rnd(40);
  conn.downlink = 8 + rnd(6);
  conn.saveData = false;
  def(navigator, 'connection', conn);
  const origQuery = navigator.permissions.query.bind(navigator.permissions);
  navigator.permissions.query = function (p) {
    if (p.name === 'notifications') {
      return Promise.resolve({state: Notification.permission, onchange: null});
    }
    return origQuery(p);
  };
  if (window.__GLSPOOF !== false) {
    const gp = WebGLRenderingContext.prototype.getParameter;
    WebGLRenderingContext.prototype.getParameter = function (p) {
      if (p === 37445 || p === 7936) { return FP.gpu_vendor; }
      if (p === 37446 || p === 7937) { return FP.gpu_renderer; }
      return gp.call(this, p);
    };
    if (window.WebGL2RenderingContext) {
      const gp2 = WebGL2RenderingContext.prototype.getParameter;
      WebGL2RenderingContext.prototype.getParameter = function (p) {
        if (p === 37445) { return FP.gpu_vendor; }
        if (p === 37446) { return FP.gpu_renderer; }
        return gp2.call(this, p);
      };
    }
  }
  const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
  HTMLCanvasElement.prototype.toDataURL = function (type, q) {
    try {
      if (window.__CANVAS !== false) {
        const ctx = this.getContext('2d');
        if (ctx) {
          const d = ctx.getImageData(0, 0, this.width || 1, this.height || 1);
          for (let i = 0; i < d.data.length; i += 4) {
            d.data[i] = d.data[i] ^ (rnd(2));
          }
          ctx.putImageData(d, 0, 0);
        }
      }
    } catch (e) {}
    return origToDataURL.call(this, type, q);
  };
  if (window.__AUDIO !== false && window.AudioBuffer) {
    const origGet = AudioBuffer.prototype.getChannelData;
    AudioBuffer.prototype.getChannelData = function (ch) {
      const arr = origGet.call(this, ch);
      for (let i = 0; i < arr.length; i += 1000) {
        arr[i] += (rnd(100) - 50) / 1e7;
      }
      return arr;
    };
  }
  const plugs = [
    {name: 'PDF Viewer', filename: 'internal-pdf-viewer'},
    {name: 'Chrome PDF Viewer', filename: 'internal-pdf-viewer'},
    {name: 'Chromium PDF Viewer', filename: 'internal-pdf-viewer'},
    {name: 'Microsoft Edge PDF Viewer', filename: 'internal-pdf-viewer'},
    {name: 'WebKit built-in PDF', filename: 'internal-pdf-viewer'}
  ];
  plugs.item = (i) => plugs[i] || null;
  plugs.namedItem = (n) => plugs.find(p => p.name === n) || null;
  plugs.refresh = () => {};
  def(navigator, 'plugins', plugs);
  const mimes = [{type: 'application/pdf', suffixes: 'pdf', description: 'Portable Document Format'}];
  mimes.item = (i) => mimes[i] || null;
  mimes.namedItem = (n) => mimes.find(m => m.type === n) || null;
  def(navigator, 'mimeTypes', mimes);
  window.__FP = undefined;
})();
"""


def ua_desde_fp(fp: dict) -> str:
    base = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    return (base + " (KHTML, like Gecko) Chrome/" +
            fp.get("ua_version", UA_VERS[0]) + " Safari/537.36")


def headers_fp(fp: dict) -> dict:
    major = fp.get("ua_version", "131").split(".")[0]
    return {
        "Accept-Language": "es-MX,es;q=0.9,en-US;q=0.8,en;q=0.7",
        "sec-ch-ua": ('"Chromium";v="%s", "Google Chrome";v="%s", '
                      '"Not?A_Brand";v="24"' % (major, major)),
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
    }


def browser_args(fp: dict) -> list:
    return [
        "--disable-blink-features=AutomationControlled",
        "--no-first-run", "--no-default-browser-check",
        "--disable-dev-shm-usage",
        "--window-size=%d,%d" % (fp["screen_w"], fp["screen_h"]),
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
        "--enforce-webrtc-ip-permission-check",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding", "--metrics-recording-only",
        "--no-service-autorun", "--password-store=basic",
        "--use-mock-keychain",
    ]


async def apply_stealth(context, fp: dict, cfg: dict) -> None:
    s = cfg["stealth"]
    prelude = "; ".join([
        "window.__FP = " + json.dumps(fp),
        "window.__GLSPOOF = " + json.dumps(s["webgl_spoof"]),
        "window.__CANVAS = " + json.dumps(s["canvas_noise"]),
        "window.__AUDIO = " + json.dumps(s["audio_noise"]),
    ])
    await context.add_init_script(prelude + "\n" + STEALTH_TEMPLATE)
    scr = [
        "Object.defineProperty(screen,'width',{get:()=>%d});" % fp["screen_w"],
        "Object.defineProperty(screen,'height',{get:()=>%d});" % fp["screen_h"],
        "Object.defineProperty(screen,'availWidth',{get:()=>%d});" % fp["screen_w"],
        "Object.defineProperty(screen,'availHeight',{get:()=>%d});" % (fp["screen_h"] - 40),
        "Object.defineProperty(window,'devicePixelRatio',{get:()=>%s});" % fp["dpr"],
    ]
    await context.add_init_script("".join(scr))
    if s["nivel"] == "alto":
        try:
            from playwright_stealth import Stealth
            await Stealth().apply_stealth_async(context)
            log.info("stealth: Stealth()")
            return
        except Exception as e:
            log.debug("Stealth(): %s", e)
        try:
            from playwright_stealth import stealth_async
            for pg in context.pages:
                await stealth_async(pg)
            log.info("stealth: stealth_async")
        except Exception as e:
            log.debug("stealth_async: %s", e)
            log.info("stealth: parches propios")


# ---------------------------------------------------------------- humano
def espera(factor: float = 1.0) -> float:
    mu = math.log(max(0.35, 0.95 * factor))
    return min(9.0, random.lognormvariate(mu, 0.45))


async def hpause(cfg: dict, factor: float = 1.0) -> None:
    await asyncio.sleep(espera(factor))


async def htype(loc, text: str, cfg: dict) -> None:
    t = str(text)
    for i, ch in enumerate(t):
        if (cfg["stealth"]["typos"] and ch.isalpha()
                and random.random() < 0.035 and i < len(t) - 1):
            await loc.type(random.choice("qwertyuiopasdfghjklzxcvbnm"),
                           delay=random.randint(40, 130))
            await asyncio.sleep(random.uniform(0.05, 0.18))
            await loc.press("Backspace")
            await asyncio.sleep(random.uniform(0.03, 0.1))
        await loc.type(ch, delay=random.randint(48, 175))
        if random.random() < 0.07:
            await asyncio.sleep(random.uniform(0.12, 0.45))
    if cfg["stealth"]["typos"]:
        try:
            if (await loc.input_value()) != t:
                await loc.fill("")
                await loc.type(t, delay=60)
        except Exception as e:
            log.debug("htype verificación: %s", e)


def _bezier(p0, p1, p2, p3, t):
    u = 1 - t
    x = u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0]
    y = u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1]
    return (x, y)


async def hclick(page, loc, cfg: dict) -> bool:
    try:
        await loc.scroll_into_view_if_needed(timeout=4000)
        box = await loc.bounding_box()
        if box and cfg["stealth"]["bezier"]:
            tx = box["x"] + box["width"] * random.uniform(0.32, 0.68)
            ty = box["y"] + box["height"] * random.uniform(0.32, 0.68)
            start = (tx - random.randint(60, 220), ty - random.randint(30, 160))
            c1 = (start[0] + random.randint(-90, 90), start[1] + random.randint(-60, 120))
            c2 = (tx + random.randint(-70, 70), ty + random.randint(-40, 60))
            pasos = random.randint(14, 24)
            for i in range(1, pasos + 1):
                x, y = _bezier(start, c1, c2, (tx, ty), i / pasos)
                await page.mouse.move(x + random.uniform(-1.2, 1.2),
                                      y + random.uniform(-1.2, 1.2))
                await asyncio.sleep(random.uniform(0.006, 0.018))
            await page.mouse.move(tx + random.uniform(-0.6, 0.6),
                                  ty + random.uniform(-0.6, 0.6))
            await asyncio.sleep(random.uniform(0.04, 0.16))
            await page.mouse.down()
            await asyncio.sleep(random.uniform(0.05, 0.13))
            await page.mouse.up()
            return True
        if box:
            await page.mouse.click(box["x"] + box["width"] / 2,
                                   box["y"] + box["height"] / 2)
            return True
        await loc.click(timeout=5000)
        return True
    except Exception as e:
        log.debug("hclick: %s", e)
        try:
            await loc.click(timeout=3000, force=True)
            return True
        except Exception as e2:
            log.debug("hclick force: %s", e2)
            return False


async def hscroll(page, cfg: dict) -> None:
    try:
        total = random.randint(140, 520)
        pasos = random.randint(4, 9)
        for i in range(pasos):
            paso = total / pasos * (1 - i / (pasos * 1.6))
            await page.mouse.wheel(0, int(paso))
            await asyncio.sleep(random.uniform(0.05, 0.16))
        if random.random() < 0.3:
            await asyncio.sleep(random.uniform(0.3, 0.9))
            await page.mouse.wheel(0, -random.randint(40, 130))
    except Exception as e:
        log.debug("hscroll: %s", e)


async def hleer(page, cfg: dict, texto: str) -> None:
    if not cfg["stealth"]["lectura"]:
        return
    seg = min(7.0, max(0.5, len(texto) / 55 * random.uniform(0.7, 1.5)))
    await asyncio.sleep(seg)


async def hidle(page, cfg: dict) -> None:
    if not cfg["stealth"]["idle"] or random.random() > 0.35:
        return
    try:
        vp = page.viewport_size or {"width": 1366, "height": 768}
        for _ in range(random.randint(1, 3)):
            await page.mouse.move(random.randint(20, vp["width"] - 20),
                                  random.randint(20, vp["height"] - 20),
                                  steps=random.randint(5, 14))
            await asyncio.sleep(random.uniform(0.3, 1.4))
        await asyncio.sleep(random.uniform(2.5, 18))
    except Exception as e:
        log.debug("hidle: %s", e)


# ---------------------------------------------------------------- entrada
def _stdin_char(timeout: float):
    if os.name == "nt":
        import msvcrt
        if msvcrt.kbhit():
            return msvcrt.getwch()
        time.sleep(0.04)
        return None
    import select
    try:
        r, _, _ = select.select([sys.stdin], [], [], min(0.2, max(0.0, timeout)))
    except Exception:
        return None
    if r:
        return sys.stdin.read(1)
    return None


async def ask_user(prompt: str, timeout: float | None = None,
                   default: str = "") -> str:
    """Lee una línea sin bloquear el event loop y con timeout opcional."""
    sys.stdout.write(prompt)
    sys.stdout.flush()
    if not sys.stdin or not sys.stdin.isatty():
        try:
            return (await asyncio.to_thread(lambda: input(""))).strip() or default
        except EOFError:
            return default
    buf = ""
    inicio = time.time()
    while True:
        if timeout is not None and time.time() - inicio > timeout:
            sys.stdout.write("\n  (tiempo agotado -> %s)\n" % (default or "seguir"))
            sys.stdout.flush()
            return default
        ch = _stdin_char(0.2)
        if ch is None:
            await asyncio.sleep(0.03)
            continue
        if ch in ("\r", "\n"):
            sys.stdout.write("\n")
            sys.stdout.flush()
            return buf.strip() or default
        if ch in ("\x7f", "\x08"):
            if buf:
                buf = buf[:-1]
                sys.stdout.write("\b \b")
                sys.stdout.flush()
            continue
        if ch in ("\x00", "\xe0"):
            if os.name == "nt":
                import msvcrt
                msvcrt.getwch()
            continue
        if ch == "\x03":
            raise KeyboardInterrupt
        if ch.isprintable():
            buf += ch
            sys.stdout.write(ch)
            sys.stdout.flush()


async def first(page, sels: list, visible: bool = True):
    for s in sels:
        try:
            for el in await page.query_selector_all(s):
                if not visible or await el.is_visible():
                    return el
        except Exception as e:
            log.debug("first %s: %s", s, e)
            continue
    return None


# ---------------------------------------------------------------- asistente
def _ask(label: str, default: str = "", validate=None, secret: bool = False) -> str:
    while True:
        suffix = (" [%s]" % default) if default != "" else ""
        if secret:
            raw = getpass.getpass("  " + label + suffix + ": ") or str(default)
        else:
            raw = input("  " + label + suffix + ": ").strip() or str(default)
        if validate:
            ok, msg = validate(raw)
            if not ok:
                print("    ! " + msg)
                continue
        return raw


def _int_validate(lo: int, hi: int):
    def v(x: str):
        try:
            n = int(x)
        except ValueError:
            return False, "número entero"
        return (lo <= n <= hi), ("entre %d y %d" % (lo, hi))
    return v


def _float_validate(lo: float, hi: float):
    def v(x: str):
        try:
            n = float(x)
        except ValueError:
            return False, "número"
        return (lo <= n <= hi), ("entre %s y %s" % (lo, hi))
    return v


def _cp_validate(x: str):
    return (bool(re.fullmatch(r"\d{5}", x)), "CP de 5 dígitos")


def _email_validate(x: str):
    return (bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", x, re.I)),
            "correo válido")


async def _prueba_login(cfg: dict) -> bool:
    from playwright.async_api import async_playwright
    fp = cargar_fingerprint(cfg)
    pw = await async_playwright().start()
    ctx = None
    try:
        ctx = await launch(pw, cfg, fp)
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await page.goto(cfg["url_login"], wait_until="domcontentloaded")
        await close_consent(page)
        ok = await login(page, cfg)
        if ok:
            await page.goto(cfg["url_home"], wait_until="domcontentloaded")
            await asyncio.sleep(2)
            ok = await esta_logueado(page)
        return ok
    finally:
        if ctx:
            try:
                await ctx.close()
            except Exception as e:
                log.debug("cierre: %s", e)
        await pw.stop()


def wizard(cfg: dict) -> dict:
    print("\n" + "=" * 68)
    print("  ASISTENTE DE INSTALACIÓN — ysense_bot v" + VERSION)
    print("=" * 68)
    print("""
Seis pasos. Nada se ejecuta hasta que termines.

  PASO 1  Credenciales de ysense (se guardan cifradas)
  PASO 2  Perfil demográfico (para pasar filtros)
  PASO 3  Comportamiento
  PASO 4  Captchas (opcional)
  PASO 5  Proxy residencial (opcional pero recomendado)
  PASO 6  Validación y primer login
""")
    input("  ENTER para comenzar... ")

    print("\n-- PASO 1: credenciales --")
    cfg["login"]["email"] = _ask("Correo de la cuenta", cfg["login"]["email"],
                                 _email_validate)
    cfg["login"]["password_enc"] = enc(_ask("Contraseña", secret=True))

    print("\n-- PASO 2: perfil demográfico --")
    p = cfg["profile"]
    p["nombre"] = _ask("Nombre (como en la cuenta)", p["nombre"])
    p["edad"] = int(_ask("Edad", str(p["edad"]), _int_validate(18, 90)))
    p["genero"] = _ask("Género (Hombre/Mujer)", p["genero"])
    p["estado"] = _ask("Estado", p["estado"])
    p["ciudad"] = _ask("Ciudad (de aquí sale la geolocalización)", p["ciudad"])
    p["cp"] = _ask("Código postal", p["cp"], _cp_validate)
    p["ingreso_mensual"] = _ask("Ingreso mensual MXN (rango)", p["ingreso_mensual"])
    p["educacion"] = _ask("Educación", p["educacion"])
    p["empleo"] = _ask("Situación laboral", p["empleo"])
    p["estado_civil"] = _ask("Estado civil", p["estado_civil"])
    p["hijos"] = int(_ask("Hijos", str(p["hijos"]), _int_validate(0, 15)))
    p["hogar_personas"] = int(_ask("Personas en el hogar",
                                   str(p["hogar_personas"]), _int_validate(1, 20)))
    p["vivienda"] = _ask("Vivienda (Propia/Rentada/Familiar)", p["vivienda"])
    p["auto"] = _ask("¿Auto propio? (Sí/No)", p["auto"])
    p["fuma"] = _ask("¿Fumas? (Sí/No)", p["fuma"])

    print("\n-- PASO 3: comportamiento --")
    b = cfg["behavior"]
    b["ask_when_unsure"] = _ask("¿Preguntarte cuando dude? (s/n)", "s").lower().startswith("s")
    b["headless"] = _ask("¿Navegador en segundo plano? (s/n)", "n").lower().startswith("s")
    b["priorizar_offerwalls"] = _ask("¿Priorizar offerwalls? (s/n)", "s").lower().startswith("s")
    b["min_payout"] = float(_ask("Paga mínima por objetivo en USD",
                                 str(b["min_payout"]), _float_validate(0.0, 20.0)))
    b["max_surveys"] = int(_ask("Máximo de objetivos por sesión",
                                str(b["max_surveys"]), _int_validate(1, 200)))
    b["max_minutes"] = int(_ask("Minutos máximos por sesión",
                                str(b["max_minutes"]), _int_validate(5, 600)))
    b["descanso_prob"] = float(_ask("Probabilidad de descanso largo (0-1)",
                                    str(b["descanso_prob"]), _float_validate(0.0, 1.0)))

    print("\n-- PASO 4: captchas --")
    cfg["captcha"]["api_key"] = _ask("API key de 2captcha (opcional)",
                                     cfg["captcha"]["api_key"])

    print("\n-- PASO 5: proxy --")
    usa = _ask("¿Usar proxy? (s/n)", "n").lower().startswith("s")
    cfg["proxy"]["activo"] = usa
    if usa:
        cfg["proxy"]["server"] = _ask("Servidor (host:puerto)", cfg["proxy"]["server"])
        cfg["proxy"]["username"] = _ask("Usuario (ENTER si no lleva)", "")
        if cfg["proxy"]["username"]:
            cfg["proxy"]["password_enc"] = enc(_ask("Contraseña del proxy", secret=True))

    save_config(cfg)
    cargar_fingerprint(cfg, regen=True)

    print("\n-- PASO 6: validación --")
    input("  ENTER para abrir el navegador y probar el login automático... ")
    try:
        ok = asyncio.run(_prueba_login(cfg))
    except Exception as e:
        log.error("prueba de login: %s", e)
        ok = False
    if ok:
        print("\n  login correcto. Configuración válida.")
    else:
        print("\n  login NO confirmado. Revisa credenciales, proxy o captcha "
              "con --wizard de nuevo.")
    return cfg


# ---------------------------------------------------------------- consentimiento
JS_CERRAR = """
() => {
  const h = document.getElementById('transcend-shadow-root');
  if (!h || !h.shadowRoot) return false;
  for (const id of ['SaveAndClose', 'OpenModal']) {
    const b = h.shadowRoot.getElementById(id);
    if (b) { b.click(); return true; }
  }
  return false;
}
"""

JS_LIBERAR = """
() => {
  try {
    if (window.airgap && window.airgap.setConsent) {
      window.airgap.setConsent({isTrusted: true, type: 'click'}, {NoticeAck: true});
      return true;
    }
  } catch (e) {}
  return false;
}
"""


async def close_consent(page) -> bool:
    try:
        if not await page.query_selector("#transcend-shadow-root"):
            return False
        for _ in range(12):
            if await page.evaluate(JS_CERRAR):
                await asyncio.sleep(1.1)
                log.info("banner cerrado.")
                return True
            await asyncio.sleep(0.7)
        return bool(await page.evaluate(JS_LIBERAR))
    except Exception as e:
        log.debug("consent: %s", e)
        return False


# ---------------------------------------------------------------- captcha
CAPTCHA_PAIRS = (("iframe[src*='recaptcha']", "recaptcha"),
                 ("iframe[src*='hcaptcha.com']", "hcaptcha"),
                 ("iframe[src*='challenges.cloudflare.com']", "turnstile"))
CAPTCHA_CAMPOS = {"recaptcha": "g-recaptcha-response",
                  "hcaptcha": "h-captcha-response",
                  "turnstile": "cf-turnstile-response"}


async def detect_captcha(page):
    for sel, kind in CAPTCHA_PAIRS:
        try:
            for fr in await page.query_selector_all(sel):
                box = await fr.bounding_box()
                if box and box["width"] > 40 and box["height"] > 40:
                    return kind, fr
        except Exception as e:
            log.debug("detect_captcha %s: %s", sel, e)
    for sel, kind in ((".g-recaptcha", "recaptcha"), (".h-captcha", "hcaptcha"),
                      (".cf-turnstile", "turnstile")):
        try:
            for el in await page.query_selector_all(sel):
                if await el.is_visible():
                    return kind, None
        except Exception:
            continue
    return None, None


async def hay_token(page) -> bool:
    try:
        return bool(await page.evaluate("""() => {
          const s = 'textarea[name="g-recaptcha-response"],' +
                    'textarea[name="h-captcha-response"],' +
                    'input[name="cf-turnstile-response"]';
          for (const el of document.querySelectorAll(s)) {
            if ((el.value || el.innerHTML || '').length > 20) return true;
          }
          return false;
        }"""))
    except Exception:
        return False


async def sitekey_de(page, fr, kind: str, cfg: dict) -> str:
    try:
        for el in await page.query_selector_all(
                "[data-sitekey], .g-recaptcha, .h-captcha, .cf-turnstile"):
            sk = await el.get_attribute("data-sitekey")
            if sk:
                return sk
        if fr:
            src = await fr.get_attribute("src") or ""
            m = re.search(r"[?&](?:k|sitekey)=([^&]+)", src)
            if m:
                return m.group(1)
    except Exception as e:
        log.debug("sitekey: %s", e)
    return cfg["captcha"].get("sitekey", SITEKEY)


class TwoCaptcha:
    def __init__(self, k: str):
        self.k = k
        self.api = "https://2captcha.com"

    async def solve(self, kind: str, sitekey: str, url: str):
        import httpx
        if not sitekey:
            log.warning("2captcha: sin sitekey.")
            return None
        method = {"recaptcha": "userrecaptcha", "hcaptcha": "hcaptcha",
                  "turnstile": "turnstile"}.get(kind)
        if not method:
            return None
        campo = "googlekey" if kind == "recaptcha" else "sitekey"
        try:
            async with httpx.AsyncClient(timeout=40) as c:
                r = await c.post(self.api + "/in.php", data={
                    "key": self.k, "method": method, campo: sitekey,
                    "pageurl": url, "json": 1})
                d = r.json()
                if d.get("status") != 1:
                    log.warning("2captcha: %s", d.get("request"))
                    return None
                tid = d["request"]
                for _ in range(40):
                    await asyncio.sleep(5)
                    r = await c.get(self.api + "/res.php", params={
                        "key": self.k, "action": "get", "id": tid, "json": 1})
                    d = r.json()
                    if d.get("status") == 1:
                        return d["request"]
                    if d.get("request") != "CAPCHA_NOT_READY":
                        log.warning("2captcha: %s", d.get("request"))
                        return None
        except Exception as e:
            log.warning("2captcha excepción: %s", e)
        return None


JS_TOKEN = """
([t, n]) => {
  const sel = '#' + n + ', textarea[name="' + n + '"], [name="' + n + '"]';
  for (const el of document.querySelectorAll(sel)) {
    el.innerHTML = t;
    el.value = t;
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
  }
  try {
    if (window.___grecaptcha_cfg) {
      const cl = window.___grecaptcha_cfg.clients;
      for (const k in cl) {
        for (const j in cl[k]) {
          for (const q in cl[k][j]) {
            const o = cl[k][j][q];
            if (o && typeof o.callback === 'function') { o.callback(t); }
          }
        }
      }
    }
  } catch (e) {}
}
"""


async def inject_token(page, token: str, kind: str) -> None:
    await page.evaluate(JS_TOKEN, [token, CAPTCHA_CAMPOS.get(kind, "g-recaptcha-response")])


async def esperar_captcha(page, cfg: dict) -> bool:
    fin = time.time() + float(cfg["captcha"].get("espera_seg", 240))
    while time.time() < fin:
        if await hay_token(page):
            return True
        if not (await detect_captcha(page))[0]:
            return True
        await asyncio.sleep(3)
    return False


async def handle_captcha(page, cfg: dict) -> bool:
    kind, fr = await detect_captcha(page)
    if not kind:
        return False
    log.warning("CAPTCHA: %s", kind)
    beep()
    key = cfg["captcha"].get("api_key", "").strip()
    if key:
        sk = await sitekey_de(page, fr, kind, cfg)
        tok = await TwoCaptcha(key).solve(kind, sk, page.url)
        if tok:
            await inject_token(page, tok, kind)
            await asyncio.sleep(1.4)
            if await esperar_captcha(page, cfg):
                log.info("captcha resuelto.")
                return True
            log.warning("token inyectado sin efecto.")
    if cfg["behavior"]["headless"]:
        print("\n  >>> CAPTCHA pendiente (%s). Esperando resolución manual..." % kind)
        return await esperar_captcha(page, cfg)
    print("\n  >>> CAPTCHA pendiente en el navegador (%s)." % kind)
    await ask_user("  Resuélvelo y pulsa ENTER... ", timeout=300, default="")
    if await esperar_captcha(page, cfg):
        return True
    log.warning("captcha sin resolver.")
    return False


# ---------------------------------------------------------------- texto
def norm(s: str) -> str:
    s = (s or "").lower()
    for a, b in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"),
                 ("ñ", "n"), ("ü", "u")):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9\- ]", " ", s).strip()


def nums(s: str) -> list:
    return [int(x) for x in re.findall(r"\d+", s.replace(",", "").replace(".", ""))]


def score_option(v: str, o: str) -> float:
    v, o = norm(v), norm(o)
    if not v or not o:
        return 0.0
    if v == o:
        return 100.0
    if len(v) <= 3 and v in o.split():
        return 85.0
    if v in o or o in v:
        return 80.0
    vn, on = nums(v), nums(o)
    if vn:
        for n in vn:
            if n in on:
                return 70.0
        if len(vn) >= 2 and on and all(vn[0] <= n <= vn[-1] for n in on):
            return 65.0
    t = set(v.split()) & set(o.split())
    if not t:
        return 0.0
    return 45.0 * len(t) / max(len(set(v.split())), 1)


KEYWORDS = {
    "edad": ["edad", "años", "age"],
    "genero": ["género", "genero", "sexo", "gender"],
    "cp": ["código postal", "codigo postal", "postal"],
    "estado": ["estado", "provincia", "state"],
    "ciudad": ["ciudad", "municipio", "city"],
    "ingreso_mensual": ["ingreso", "income", "salario", "sueldo"],
    "educacion": ["educación", "educacion", "education", "escolaridad"],
    "empleo": ["empleo", "ocupación", "ocupacion", "laboral", "trabajo"],
    "estado_civil": ["estado civil", "marital", "casado"],
    "hijos": ["hijos", "children", "hijo"],
    "hogar_personas": ["personas en el hogar", "household"],
    "vivienda": ["vivienda", "home ownership", "renta"],
    "auto": ["auto", "carro", "vehículo", "vehiculo"],
    "fuma": ["fuma", "tabaco", "smoke"],
}

NEUTRAS = ["a veces", "regular", "neutral", "ni de acuerdo ni en desacuerdo",
           "algunas veces", "de vez en cuando", "3", "media", "moderadamente"]

RESPUESTAS_ABIERTAS = [
    "Depende del precio y de la marca, suelo comparar antes de decidir.",
    "No tengo una respuesta fija, cambia según la temporada.",
    "Sí, con cierta frecuencia, sobre todo entre semana.",
    "Casi nunca, solo cuando hace falta.",
    "Me parece razonable, aunque podría mejorar la variedad.",
    "Prefiero lo conocido antes que probar algo nuevo.",
]


def match_key(q: str):
    q = norm(q)
    best, bl = None, 0
    for k, ws in KEYWORDS.items():
        for w in ws:
            if norm(w) in q and len(w) > bl:
                best, bl = k, len(w)
    return best


# ---------------------------------------------------------------- DOM
JS_VIS = """
  const vis = (el) => {
    if (!el || !el.getClientRects().length) return false;
    const st = getComputedStyle(el);
    return st.display !== 'none' && st.visibility !== 'hidden' &&
           st.opacity !== '0';
  };
"""

JS_OPCIONES = """
() => {
""" + JS_VIS + """
  const out = [];
  const vistos = new Set();
  const push = (el, txt) => {
    const t = (txt || '').replace(/\\s+/g, ' ').trim();
    if (!t || t.length > 220) return;
    const k = t.toLowerCase().slice(0, 70);
    if (vistos.has(k)) return;
    vistos.add(k);
    el.setAttribute('data-bot-opt', String(out.length));
    out.push(t);
  };
  for (const el of document.querySelectorAll(
      "input[type=radio], input[type=checkbox], [role=radio], [role=checkbox]")) {
    if (!vis(el)) continue;
    let txt = el.value || '';
    const lab = el.id ? document.querySelector('label[for="' + el.id + '"]') : null;
    if (lab) txt = lab.innerText;
    else if (el.closest('label')) txt = el.closest('label').innerText;
    else if (el.parentElement) txt = el.parentElement.innerText;
    push(el, txt);
  }
  if (out.length === 0) {
    const sels = ['.answer', '.option', '.choice', 'li[role=option]',
                  '[class*=answer]', '[class*=option]', '[class*=choice]'];
    for (const s of sels) {
      for (const el of document.querySelectorAll(s)) {
        if (!vis(el)) continue;
        if (el.querySelector('.answer, .option, .choice')) continue;
        push(el, el.innerText);
      }
      if (out.length > 1) break;
    }
  }
  return out;
}
"""

JS_MATRIZ = """
() => {
""" + JS_VIS + """
  const out = [];
  const texto = (r) => {
    let t = r.value || '';
    const lab = r.id ? document.querySelector('label[for="' + r.id + '"]') : null;
    if (lab) t = lab.innerText;
    else if (r.closest('label')) t = r.closest('label').innerText;
    else if (r.parentElement) t = r.parentElement.innerText;
    return (t || '').replace(/\\s+/g, ' ').trim().slice(0, 80);
  };
  for (const tr of document.querySelectorAll('tr')) {
    if (!vis(tr)) continue;
    const radios = [...tr.querySelectorAll("input[type=radio], [role=radio]")]
      .filter(vis);
    if (radios.length < 2) continue;
    const celda = tr.querySelector('th, td');
    const fila = ((celda ? celda.innerText : '') || '')
      .replace(/\\s+/g, ' ').trim().slice(0, 120);
    const celdas = radios.map(texto);
    if (!celdas.some(c => c)) continue;
    radios.forEach((r, i) =>
      r.setAttribute('data-bot-mopt', out.length + ':' + i));
    out.push({fila: fila, celdas: celdas});
  }
  return out;
}
"""

JS_CANDIDATOS = """
() => {
""" + JS_VIS + """
  const out = [];
  const vistos = new Set();
  const zona = document.querySelector('form') || document.querySelector('main') ||
               document.body;
  const excl = /(atras|back|salir|exit|logout|menu|inicio|home|privacidad|terminos)/i;
  for (const el of zona.querySelectorAll('div, li, a, span, td')) {
    if (!vis(el)) continue;
    if (el.querySelector('div, li, a, td, input')) continue;
    const st = getComputedStyle(el);
    const clic = st.cursor === 'pointer' || el.tagName === 'A' ||
                 el.getAttribute('role') === 'button';
    if (!clic) continue;
    const t = (el.innerText || '').replace(/\\s+/g, ' ').trim();
    if (!t || t.length > 160) continue;
    if (excl.test(t)) continue;
    const k = t.toLowerCase().slice(0, 60);
    if (vistos.has(k)) continue;
    vistos.add(k);
    el.setAttribute('data-bot-cand', String(out.length));
    out.push(t);
  }
  return out;
}
"""

JS_ENUNCIADO = """
() => {
""" + JS_VIS + """
  const sels = ['legend', 'h1', 'h2', 'h3', 'h4', '.question-title',
                '.question-text', '[class*=questionTitle]', '[class*=questionText]'];
  for (const s of sels) {
    for (const el of document.querySelectorAll(s)) {
      if (!vis(el)) continue;
      const t = (el.innerText || '').replace(/\\s+/g, ' ').trim();
      if (t.length > 8) return t.slice(0, 300);
    }
  }
  const q = document.querySelector('.question, [class*=question]');
  if (q && vis(q)) {
    return (q.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 300);
  }
  return '';
}
"""

JS_TIPO = """
() => {
""" + JS_VIS + """
  const radios = [...document.querySelectorAll("input[type=radio]")].filter(vis);
  const checks = [...document.querySelectorAll("input[type=checkbox]")].filter(vis);
  const selects = [...document.querySelectorAll('select')].filter(vis);
  const textos = [...document.querySelectorAll(
      "input[type=text], input[type=number], input[type=email], textarea")]
      .filter(vis);
  if (radios.length > 4) {
    const filas = [...document.querySelectorAll('tr')].filter(tr =>
      vis(tr) && tr.querySelectorAll("input[type=radio]").length > 1);
    if (filas.length > 1) return 'matriz';
  }
  if (radios.length > 0 && radios.length >= checks.length) return 'unica';
  if (checks.length > 0) return 'multiple';
  if (radios.length > 0) return 'unica';
  if (selects.length > 0) return 'desplegable';
  if (textos.length > 0) return 'texto';
  return 'desconocido';
}
"""

JS_BOTONES = """
() => {
""" + JS_VIS + """
  const patrones = [
    /^\\s*(comenzar|empezar|iniciar|start|begin|participar|acceder|ir a la encuesta|tomar encuesta)\\s*$/i,
    /^\\s*(siguiente|continuar|next|continue|enviar|submit|finalizar|terminar)\\s*$/i,
    /(siguiente|continuar|next|continue|comenzar|empezar|iniciar|start|enviar|submit)/i
  ];
  const out = [];
  const vistos = new Set();
  let i = 0;
  for (const el of document.querySelectorAll(
      'button, input[type=submit], a[role=button], a.btn, a.button, [class*=btn]')) {
    if (!vis(el) || el.disabled) continue;
    const t = (el.innerText || el.value || '').replace(/\\s+/g, ' ').trim();
    if (!t || t.length > 60) continue;
    const k = t.toLowerCase();
    if (vistos.has(k)) continue;
    let nivel = 0;
    for (let p = 0; p < patrones.length; p++) {
      if (patrones[p].test(t)) { nivel = p + 1; break; }
    }
    if (!nivel) continue;
    vistos.add(k);
    el.setAttribute('data-bot-btn', String(i));
    out.push({i: i, t: t, nivel: nivel});
    i++;
  }
  out.sort((a, b) => a.nivel - b.nivel);
  return out;
}
"""

JS_HAY_INICIO = """
() => {
""" + JS_VIS + """
  const re = /(comenzar|empezar|iniciar|start|begin|participar|acceder|tomar encuesta)/i;
  for (const el of document.querySelectorAll(
      'button, a, input[type=submit], [role=button]')) {
    if (!vis(el)) continue;
    if (re.test((el.innerText || el.value || ''))) return true;
  }
  return false;
}
"""

JS_ESTADO_SELECCION = """
(el) => {
  if (!el) return false;
  const c = el.matches && el.matches('input')
    ? el : el.querySelector && el.querySelector('input');
  if (c) return !!c.checked;
  return el.getAttribute && (el.getAttribute('aria-checked') === 'true' ||
                             el.getAttribute('aria-selected') === 'true');
}
"""


async def frame_activo(page):
    try:
        principal = await page.inner_text("body")
    except Exception as e:
        log.debug("frame_activo body: %s", e)
        principal = ""
    tiene = await page.query_selector(
        "input[type=radio], input[type=checkbox], select, textarea")
    if tiene and len(norm(principal)) > 150:
        return page
    for fr in page.frames:
        if fr == page.main_frame:
            continue
        try:
            txt = await fr.inner_text("body")
        except Exception:
            continue
        if len(norm(txt)) < 120:
            continue
        try:
            if await fr.query_selector("input, select, textarea, [role=radio], "
                                       ".answer, .option"):
                return fr
        except Exception:
            continue
    return page


async def obtener_opciones(frame) -> list:
    try:
        return await frame.evaluate(JS_OPCIONES)
    except Exception as e:
        log.debug("opciones: %s", e)
        return []


async def obtener_matriz(frame) -> list:
    try:
        return await frame.evaluate(JS_MATRIZ)
    except Exception as e:
        log.debug("matriz: %s", e)
        return []


async def opciones_respaldo(frame) -> list:
    out, vistos = [], set()
    sels = [".answer", ".option", ".choice", "li[role=option]",
            "[class*=answer]", "[class*=option]"]
    for s in sels:
        try:
            for el in await frame.query_selector_all(s):
                if not await el.is_visible():
                    continue
                t = re.sub(r"\s+", " ", (await el.inner_text()) or "").strip()
                if not t or len(t) > 220:
                    continue
                k = t.lower()[:60]
                if k in vistos:
                    continue
                vistos.add(k)
                out.append((el, t))
        except Exception as e:
            log.debug("respaldo %s: %s", s, e)
            continue
        if len(out) > 1:
            break
    return out


async def obtener_enunciado(frame) -> str:
    try:
        return await frame.evaluate(JS_ENUNCIADO)
    except Exception:
        return ""


async def tipo_pregunta(frame) -> str:
    try:
        return await frame.evaluate(JS_TIPO)
    except Exception:
        return "desconocido"


async def clicar_boton(frame, page, cfg: dict) -> bool:
    try:
        botones = await frame.evaluate(JS_BOTONES)
    except Exception as e:
        log.debug("botones: %s", e)
        botones = []
    for b in botones:
        try:
            loc = await frame.query_selector("[data-bot-btn='%d']" % b["i"])
            if loc and await hclick(page, loc, cfg):
                log.debug("    boton: %s", b["t"][:40])
                return True
        except Exception as e:
            log.debug("clic boton: %s", e)
            continue
    return False


async def forzar_avance(page, frame, cfg: dict) -> bool:
    try:
        enfocado_texto = await page.evaluate(
            "() => { const a = document.activeElement;"
            " return !!a && (a.tagName === 'TEXTAREA' ||"
            " (a.tagName === 'INPUT' && a.type === 'text')); }")
    except Exception:
        enfocado_texto = False
    try:
        if not enfocado_texto:
            await page.keyboard.press("Enter")
            await asyncio.sleep(1.2)
        el = await page.query_selector("input[type=submit]")
        if el and await hclick(page, el, cfg):
            return True
    except Exception as e:
        log.debug("forzar enter: %s", e)
    try:
        cands = await frame.evaluate(JS_CANDIDATOS)
        if cands:
            el = await frame.query_selector("[data-bot-cand='0']")
            if el:
                return await hclick(page, el, cfg)
    except Exception as e:
        log.debug("forzar candidato: %s", e)
    return False


# ---------------------------------------------------------------- clasificador
MARCAS_FIN_OK_FUERTE = ["encuesta completada", "has completado",
                        "thank you for completing", "survey complete",
                        "pago acreditado", "respuestas enviadas",
                        "completaste la encuesta"]
MARCAS_FIN_OK = ["gracias por participar", "gracias por tu participacion"]
MARCAS_FIN_BAD = ["no calificas", "lamentablemente", "desafortunadamente",
                  "no cumples", "not qualify", "screened out", "unfortunately",
                  "descalificad", "cuota llena", "cupo lleno"]
MARCAS_BLOQUEO = ["checking your browser", "just a moment", "verificando",
                  "access denied", "acceso denegado"]


async def clasificar(page, cfg: dict) -> tuple:
    if "accounts.google" in page.url:
        return "login", None
    kind, _ = await detect_captcha(page)
    if kind and not await hay_token(page):
        return "captcha", None

    frame = await frame_activo(page)
    try:
        texto = norm((await frame.inner_text("body"))[:5000])
    except Exception:
        texto = ""

    if any(m in texto for m in MARCAS_BLOQUEO):
        return "bloqueo", frame
    if any(m in texto for m in MARCAS_FIN_OK_FUERTE):
        return "fin_ok", frame
    if any(m in texto for m in MARCAS_FIN_BAD):
        return "fin_bad", frame
    if any(m in texto for m in MARCAS_FIN_OK):
        return "fin_ok", frame

    tarjetas = await page.query_selector(
        "[data-survey-id], a[href*='/survey/'], a[href*='offertoro' i]")
    es_listado = "/surveys" in page.url or "/offers" in page.url
    if es_listado and tarjetas and frame == page:
        return "listado", frame

    tipo = await tipo_pregunta(frame)
    if tipo != "desconocido":
        return "pregunta", frame

    opciones = await obtener_opciones(frame)
    if len(opciones) > 1:
        return "pregunta", frame

    try:
        if await frame.evaluate(JS_HAY_INICIO):
            return "ficha", frame
    except Exception as e:
        log.debug("hay_inicio: %s", e)

    if len(texto) > 80:
        return "pregunta", frame
    return "desconocido", frame


# ---------------------------------------------------------------- motor
class Motor:
    def __init__(self, cfg: dict, memoria: Memoria):
        self.cfg = cfg
        self.p = cfg["profile"]
        self.mem = memoria

    def _opcion_neutra(self, opciones: list) -> int:
        for i, o in enumerate(opciones):
            if norm(o) in NEUTRAS:
                return i
        return 0

    async def _consentimiento(self, page, frame) -> int:
        """Marca checkboxes de aceptación si los hay. Devuelve cuántos marcó."""
        try:
            sels = ["input[type=checkbox]", "[role=checkbox]"]
            marcados = 0
            for s in sels:
                for el in await frame.query_selector_all(s):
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
                                     r"terms|agree|privacy)", norm(txt)):
                        continue
                    if await el.evaluate("(e) => e.checked"):
                        continue
                    if await hclick(page, el, self.cfg):
                        marcados += 1
                        await asyncio.sleep(random.uniform(0.1, 0.3))
            return marcados
        except Exception as e:
            log.debug("consentimiento: %s", e)
            return 0

    async def responder(self, page, frame) -> str:
        tipo = await tipo_pregunta(frame)
        enunciado = await obtener_enunciado(frame)

        if tipo == "matriz":
            return await self._matriz(page, frame, enunciado)

        await self._consentimiento(page, frame)

        opciones = await obtener_opciones(frame)
        respaldo = []

        if tipo == "texto":
            return await self._texto(page, frame, enunciado)

        if tipo == "desplegable":
            return await self._desplegable(page, frame, enunciado)

        if not opciones:
            respaldo = await opciones_respaldo(frame)
            opciones = [t for _, t in respaldo]

        if not opciones:
            return "sin_opciones"

        firma = Memoria.firma(enunciado, opciones)
        previas = self.mem.obtener(firma)

        if tipo == "multiple":
            elegidas = previas if previas else await self._elegir_varias(
                page, enunciado, opciones)
            marcadas = await self._marcar_varias(page, frame, opciones,
                                                 elegidas, respaldo)
            if not marcadas:
                return "sin_opciones"
            self.mem.guardar(firma, enunciado, elegidas)
            log.info("  [multiple] %s -> %s", enunciado[:50], elegidas)
            return "ok"

        if previas:
            idx = [i for i, o in enumerate(opciones) if o in previas]
            if idx and await self._marcar_una(page, frame, idx[0], respaldo):
                log.info("  [memoria] %s -> %s", enunciado[:50],
                         opciones[idx[0]][:50])
                return "ok"

        idx = await self._elegir_una(page, enunciado, opciones)
        if not await self._marcar_una(page, frame, idx, respaldo):
            return "sin_opciones"
        self.mem.guardar(firma, enunciado, [opciones[idx]])
        log.info("  [%s] %s -> %s", tipo, enunciado[:50], opciones[idx][:50])
        return "ok"

    async def _elegir_una(self, enunciado: str, opciones: list) -> int:
        clave = match_key(enunciado)
        valor = self.p.get(clave) if clave else None
        if valor not in (None, ""):
            orden = sorted(range(len(opciones)),
                           key=lambda i: score_option(str(valor), opciones[i]),
                           reverse=True)
            if orden and score_option(str(valor), opciones[orden[0]]) >= 45:
                return orden[0]
        if re.search(r"(tercera|3ra)\s+opcion", norm(enunciado)) and len(opciones) >= 3:
            return 2
        neutra = self._opcion_neutra(opciones)
        if self.cfg["behavior"]["ask_when_unsure"]:
            return await self._preguntar(enunciado, opciones, False, neutra)
        return neutra

    async def _elegir_varias(self, enunciado: str, opciones: list) -> list:
        clave = match_key(enunciado)
        valor = self.p.get(clave) if clave else None
        if valor:
            elegidas = [o for o in opciones if score_option(str(valor), o) >= 45]
            if elegidas:
                return elegidas[:3]
        if self.cfg["behavior"]["ask_when_unsure"]:
            return await self._preguntar(enunciado, opciones, True)
        return [opciones[0]]

    async def _preguntar(self, enunciado: str, opciones: list, multi: bool,
                         neutra: int = 0):
        beep()
        print("\n  --- PREGUNTA ---")
        print("  " + re.sub(r"\s+", " ", enunciado)[:380])
        for i, t in enumerate(opciones, 1):
            print("   %d. %s" % (i, t[:88]))
        timeout = 25 if self.cfg["behavior"]["headless"] else None
        if multi:
            while True:
                r = (await ask_user("  Números separados por coma: ",
                                    timeout=timeout, default="1")).strip()
                idx = [int(x) - 1 for x in re.findall(r"\d+", r)]
                idx = [i for i in idx if 0 <= i < len(opciones)]
                if idx:
                    return [opciones[i] for i in idx]
                if timeout:
                    return [opciones[0]]
        while True:
            r = (await ask_user("  Número (ENTER = %d): " % (neutra + 1),
                                timeout=timeout, default=str(neutra + 1))).strip()
            if r.isdigit() and 1 <= int(r) <= len(opciones):
                return int(r) - 1
            if timeout:
                return neutra

    async def _verificar(self, el) -> bool:
        try:
            return bool(await el.evaluate(JS_ESTADO_SELECCION, el))
        except Exception:
            return True

    async def _marcar_una(self, page, frame, idx: int, respaldo: list) -> bool:
        candidatos = []
        try:
            el = await frame.query_selector("[data-bot-opt='%d']" % idx)
            if el:
                candidatos.append(el)
        except Exception as e:
            log.debug("marcar_una attr: %s", e)
        if idx < len(respaldo):
            candidatos.append(respaldo[idx][0])
        try:
            lista = await frame.query_selector_all("input[type=radio], [role=radio]")
            if idx < len(lista):
                candidatos.append(lista[idx])
        except Exception as e:
            log.debug("marcar_una lista: %s", e)
        for el in candidatos:
            if await hclick(page, el, self.cfg) and await self._verificar(el):
                return True
        return False

    async def _marcar_varias(self, page, frame, opciones, elegidas,
                             respaldo) -> int:
        marcadas = 0
        for o in elegidas:
            if o not in opciones:
                continue
            i = opciones.index(o)
            candidatos = []
            try:
                el = await frame.query_selector("[data-bot-opt='%d']" % i)
                if el:
                    candidatos.append(el)
            except Exception:
                pass
            if i < len(respaldo):
                candidatos.append(respaldo[i][0])
            for el in candidatos:
                if await hclick(page, el, self.cfg) and await self._verificar(el):
                    marcadas += 1
                    await asyncio.sleep(random.uniform(0.1, 0.35))
                    break
        return marcadas

    async def _matriz(self, page, frame, enunciado: str) -> str:
        filas = await obtener_matriz(frame)
        if not filas:
            return "sin_opciones"
        firma = Memoria.firma(enunciado, [f.get("fila", "") for f in filas])
        previas = self.mem.obtener(firma)
        elegidas, marcadas = [], 0
        for i, fila in enumerate(filas):
            celdas = fila.get("celdas") or []
            if not celdas:
                continue
            idx = self._opcion_neutra(celdas)
            if previas and i < len(previas) and previas[i] in celdas:
                idx = celdas.index(previas[i])
            else:
                clave = match_key(fila.get("fila", ""))
                valor = self.p.get(clave) if clave else None
                if valor not in (None, ""):
                    orden = sorted(range(len(celdas)),
                                   key=lambda j: score_option(str(valor), celdas[j]),
                                   reverse=True)
                    if orden and score_option(str(valor), celdas[orden[0]]) >= 45:
                        idx = orden[0]
            elegidas.append(celdas[idx])
            try:
                el = await frame.query_selector("[data-bot-mopt='%d:%d']" % (i, idx))
                if el and await hclick(page, el, self.cfg):
                    marcadas += 1
                    await asyncio.sleep(random.uniform(0.08, 0.25))
            except Exception as e:
                log.debug("matriz fila %d: %s", i, e)
        log.info("  [matriz] %d/%d filas marcadas", marcadas, len(filas))
        if not marcadas:
            return "sin_opciones"
        self.mem.guardar(firma, enunciado, elegidas)
        return "ok"

    async def _desplegable(self, page, frame, enunciado: str) -> str:
        try:
            sel = await frame.query_selector("select")
            if not sel:
                return "sin_opciones"
            opciones = await sel.query_selector_all("option")
            textos, saltar = [], 0
            for o in opciones:
                t = (await o.inner_text() or "").strip()
                if not t:
                    continue
                if re.match(r"^(selecciona|select|--|elegir|choose)", norm(t)):
                    saltar += 1
                    continue
                textos.append(t)
            if not textos:
                return "sin_opciones"
            clave = match_key(enunciado)
            valor = self.p.get(clave) if clave else None
            idx = self._opcion_neutra(textos)
            if valor not in (None, ""):
                orden = sorted(range(len(textos)),
                               key=lambda i: score_option(str(valor), textos[i]),
                               reverse=True)
                if orden and score_option(str(valor), textos[orden[0]]) >= 45:
                    idx = orden[0]
            await sel.select_option(index=idx + saltar)
            log.info("  [select] %s -> %s", enunciado[:40], textos[idx][:40])
            return "ok"
        except Exception as e:
            log.debug("select: %s", e)
            return "sin_opciones"

    async def _texto(self, page, frame, enunciado: str) -> str:
        clave = match_key(enunciado)
        valor = str(self.p.get(clave, "")) if clave else ""
        try:
            campo = await frame.query_selector("textarea")
            if not campo:
                campo = await frame.query_selector(
                    "input[type=number], input[type=text]:not([name*=search])"
                    ":not([id*=search])")
            if not campo:
                return "sin_opciones"
            if not valor:
                semilla = int(hashlib.md5(norm(enunciado).encode()).hexdigest()[:6], 16)
                valor = RESPUESTAS_ABIERTAS[semilla % len(RESPUESTAS_ABIERTAS)]
            try:
                await campo.fill("")
            except Exception:
                pass
            await hclick(page, campo, self.cfg)
            await htype(campo, valor, self.cfg)
            log.info("  [texto] %s -> %s", enunciado[:40], valor[:50])
            return "ok"
        except Exception as e:
            log.debug("texto: %s", e)
            return "sin_opciones"


# ---------------------------------------------------------------- navegador
async def launch(pw, cfg: dict, fp: dict):
    PROFILE.mkdir(parents=True, exist_ok=True)
    kw = {}
    if cfg["proxy"].get("activo") and cfg["proxy"].get("server"):
        kw["proxy"] = {"server": cfg["proxy"]["server"]}
        if cfg["proxy"].get("username"):
            kw["proxy"]["username"] = cfg["proxy"]["username"]
            kw["proxy"]["password"] = dec(cfg["proxy"].get("password_enc", ""))
        log.info("proxy activo: %s", cfg["proxy"]["server"])
    base = dict(
        user_data_dir=str(PROFILE),
        headless=cfg["behavior"]["headless"],
        args=browser_args(fp),
        ignore_default_args=["--enable-automation"],
        viewport={"width": fp["viewport_w"], "height": fp["viewport_h"]},
        screen={"width": fp["screen_w"], "height": fp["screen_h"]},
        device_scale_factor=fp["dpr"],
        locale="es-MX",
        timezone_id="America/Mexico_City",
        user_agent=ua_desde_fp(fp),
        geolocation={"latitude": fp["lat"], "longitude": fp["lon"]},
        permissions=["geolocation", "notifications"],
        accept_downloads=True,
        extra_http_headers=headers_fp(fp),
        **kw,
    )
    canal = cfg["stealth"].get("channel", "")
    if canal:
        try:
            ctx = await pw.chromium.launch_persistent_context(channel=canal, **base)
            await apply_stealth(ctx, fp, cfg)
            return ctx
        except Exception as e:
            log.warning("canal %s no disponible (%s); uso Chromium empaquetado.",
                        canal, e)
    ctx = await pw.chromium.launch_persistent_context(**base)
    await apply_stealth(ctx, fp, cfg)
    return ctx


async def esta_logueado(page) -> bool:
    try:
        if "login" in page.url or await page.query_selector("#loginform"):
            return False
        for s in ("#logout", "a[href*='logout']", "a[href*='salir']",
                  "a[href*='sign-out']", "[data-logged-in='true']"):
            if await page.query_selector(s):
                return True
        h = norm((await page.inner_text("header"))[:1500])
        return not any(x in h for x in ("iniciar sesion", "unete ahora",
                                        "crear cuenta", "sign in", "join now",
                                        "sign up"))
    except Exception as e:
        log.debug("esta_logueado: %s", e)
        return False


async def login(page, cfg: dict) -> bool:
    email = cfg["login"].get("email", "")
    pwd_txt = dec(cfg["login"].get("password_enc", ""))
    if not email or not pwd_txt:
        log.warning("sin credenciales utilizables.")
        return False
    await page.goto(cfg["url_login"], wait_until="domcontentloaded")
    await close_consent(page)
    u = await first(page, cfg["selectors"]["login_email"])
    p = await first(page, cfg["selectors"]["login_pass"])
    if not u or not p:
        log.error("campos de login ausentes.")
        return False
    await hclick(page, u, cfg)
    await htype(u, email, cfg)
    await hpause(cfg)
    await hclick(page, p, cfg)
    await htype(p, pwd_txt, cfg)
    await hpause(cfg, 1.3)
    if await detect_captcha(page)[0]:
        await handle_captcha(page, cfg)
    b = await first(page, cfg["selectors"]["login_submit"])
    if b:
        await hclick(page, b, cfg)
    else:
        await p.press("Enter")
    try:
        await page.wait_for_load_state("networkidle", timeout=25000)
    except Exception as e:
        log.debug("networkidle: %s", e)
        await asyncio.sleep(5)
    for _ in range(3):
        if await esta_logueado(page):
            log.info("sesión iniciada.")
            return True
        if await detect_captcha(page)[0]:
            await handle_captcha(page, cfg)
            b = await first(page, cfg["selectors"]["login_submit"])
            if b:
                await hclick(page, b, cfg)
                await asyncio.sleep(5)
        else:
            await asyncio.sleep(3)
    log.error("login falló.")
    timeout = 60 if cfg["behavior"]["headless"] else 300
    await ask_user("  Revisa el navegador y pulsa ENTER... ", timeout=timeout,
                   default="")
    return await esta_logueado(page)


# ---------------------------------------------------------------- runner
def paga(texto: str, cfg: dict) -> float:
    t = (texto or "").replace(",", ".")
    m = re.search(r"\$\s?(\d+(?:\.\d{1,2})?)", t)
    if m:
        return float(m.group(1))
    m = re.search(r"(\d+(?:\.\d{1,2})?)\s*(?:pts|puntos|points)", t, re.I)
    if m:
        ratio = float(cfg["behavior"].get("puntos_por_dolar", 100) or 100)
        return round(float(m.group(1)) / ratio, 2)
    return 0.0


class Runner:
    def __init__(self, ctx, cfg: dict, state: dict, memoria: Memoria):
        self.ctx = ctx
        self.cfg = cfg
        self.state = state
        self.motor = Motor(cfg, memoria)
        self.deadline = time.time() + cfg["behavior"]["max_minutes"] * 60
        self.fallidas = {}

    def _record(self, t: str, r: str, a: float = 0.0) -> None:
        self.state.setdefault("surveys", []).append(
            {"ts": datetime.now().isoformat(), "title": t[:120],
             "result": r, "amount": a})
        if r == "completed":
            self.state["completed"] = self.state.get("completed", 0) + 1
            self.state["earnings"] = round(self.state.get("earnings", 0.0) + a, 2)
        elif r == "disqualified":
            self.state["disqualified"] = self.state.get("disqualified", 0) + 1
        save_state(self.state)

    async def run(self) -> int:
        page = self.ctx.pages[0] if self.ctx.pages else await self.ctx.new_page()
        await page.bring_to_front()
        await page.goto(self.cfg["url_home"], wait_until="domcontentloaded")
        await close_consent(page)
        if not await esta_logueado(page):
            if not await login(page, self.cfg):
                return 0
        if self.cfg["behavior"]["calentamiento"]:
            await self._calentar(page)

        done, resultados = 0, 0
        while done < self.cfg["behavior"]["max_surveys"]:
            if time.time() > self.deadline:
                break
            if page.is_closed():
                page = await self.ctx.new_page()
            await page.goto(self.cfg["url_surveys"], wait_until="domcontentloaded")
            await close_consent(page)
            tarjetas = await self._tarjetas(page)
            if not tarjetas:
                log.info("sin objetivos sobre el umbral. Refresco en 75 s.")
                await asyncio.sleep(75)
                self.deadline += 75
                continue
            el, kind, monto, clave = tarjetas[0]
            try:
                title = (await el.inner_text() or "objetivo").strip()
                title = title.replace("\n", " ")[:100]
            except Exception as e:
                log.debug("titulo: %s", e)
                title = "objetivo"
            log.info("[%d] (%s $%.2f) %s", done + 1, kind, monto, title)
            try:
                res = await self._encuesta(page, el)
            except Exception:
                log.error(traceback.format_exc())
                await self._dump(page)
                res = "error"
            self._record(title, res, monto)
            resultados += 1
            done += 1
            if res not in ("completed", "disqualified"):
                self.fallidas[clave] = self.fallidas.get(clave, 0) + 1
            log.info("    %s | ok=%d desc=%d", res, self.state.get("completed", 0),
                     self.state.get("disqualified", 0))
            if random.random() < self.cfg["behavior"]["descanso_prob"]:
                pausa = random.uniform(120, 480)
                log.info("    descanso %.1f min", pausa / 60)
                await asyncio.sleep(pausa)
                self.deadline += pausa
        return resultados

    async def _calentar(self, page) -> None:
        log.info("calentamiento de perfil...")
        for _ in range(random.randint(2, 4)):
            await hscroll(page, self.cfg)
            await asyncio.sleep(random.uniform(1.5, 6))
        await hidle(page, self.cfg)
        for link in ("Encuestas", "Surveys", "Ofertas", "Offers"):
            try:
                a = await page.query_selector("a:has-text('%s')" % link)
                if a:
                    await hclick(page, a, self.cfg)
                    await asyncio.sleep(random.uniform(2.5, 6))
                    await page.go_back(wait_until="domcontentloaded")
                    await asyncio.sleep(random.uniform(1, 3))
            except Exception as e:
                log.debug("calentar %s: %s", link, e)

    async def _tarjetas(self, page) -> list:
        out = []
        if self.cfg["behavior"]["priorizar_offerwalls"]:
            for s in self.cfg["selectors"]["offerwall_card"]:
                for el in await page.query_selector_all(s):
                    try:
                        if await el.is_visible():
                            out.append((el, "offerwall",
                                        paga(await el.inner_text() or "", self.cfg)))
                    except Exception:
                        continue
        for s in self.cfg["selectors"]["survey_card"]:
            for el in await page.query_selector_all(s):
                try:
                    if await el.is_visible():
                        out.append((el, "survey",
                                    paga(await el.inner_text() or "", self.cfg)))
                except Exception:
                    continue
        minimo = self.cfg["behavior"]["min_payout"]
        vistos, uniq = set(), []
        for el, k, m in out:
            try:
                txt = re.sub(r"\s+", " ", (await el.inner_text()) or "").strip()
            except Exception:
                txt = ""
            if not txt:
                continue
            clave = norm(txt)[:70]
            if clave in vistos or m < minimo:
                continue
            vistos.add(clave)
            uniq.append((el, k, m, clave))
        uniq.sort(key=lambda x: (self.fallidas.get(x[3], 0),
                                 x[1] != "offerwall", -x[2]))
        return uniq

    async def _encuesta(self, page, card) -> str:
        antes = set(self.ctx.pages)
        await hclick(page, card, self.cfg)
        await asyncio.sleep(random.uniform(3, 5))
        if len(self.ctx.pages) > len(antes):
            page = self.ctx.pages[-1]
            await page.bring_to_front()

        sin_cambio, ultimo_hash = 0, ""
        sin_opciones, bloqueos = 0, 0
        try:
            for paso in range(400):
                if time.time() > self.deadline:
                    return "timeout"
                if page.is_closed():
                    return "cerrada"
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=15000)
                except Exception as e:
                    log.debug("load_state: %s", e)
                await close_consent(page)

                estado, frame = await clasificar(page, self.cfg)

                try:
                    cuerpo = norm((await page.inner_text("body"))[:1500])
                except Exception:
                    cuerpo = ""
                huella = hashlib.md5((estado + cuerpo).encode()).hexdigest()
                if huella == ultimo_hash:
                    sin_cambio += 1
                else:
                    ultimo_hash, sin_cambio = huella, 0
                log.info("    paso %d estado=%s", paso + 1, estado)
                if sin_cambio >= 4:
                    await self._dump(page)
                    return "estancada"

                if estado == "fin_ok":
                    return "completed"
                if estado == "fin_bad":
                    return "disqualified"
                if estado == "bloqueo":
                    bloqueos += 1
                    if bloqueos > 6:
                        await self._dump(page)
                        return "bloqueado"
                    await asyncio.sleep(45)
                    continue
                bloqueos = 0
                if estado == "captcha":
                    if not await handle_captcha(page, self.cfg):
                        await self._dump(page)
                        return "captcha_pendiente"
                    continue
                if estado == "login":
                    if not await login(page, self.cfg):
                        return "login_caido"
                    continue
                if estado == "ficha":
                    await hleer(page, self.cfg, await page.inner_text("body"))
                    if not await clicar_boton(page, page, self.cfg):
                        if not await forzar_avance(page, page, self.cfg):
                            return "ficha_sin_boton"
                    await asyncio.sleep(random.uniform(2, 4))
                    continue

                if estado == "pregunta":
                    r = await self.motor.responder(page, frame)
                    if r == "sin_opciones":
                        sin_opciones += 1
                        log.warning("    sin opciones (intento %d)", sin_opciones)
                        if sin_opciones >= 2:
                            await self._dump(page)
                        if sin_opciones > 4:
                            return "sin_opciones"
                        await forzar_avance(page, frame, self.cfg)
                        await asyncio.sleep(2)
                        continue
                    sin_opciones = 0
                    await hpause(self.cfg)
                    avanzado = await clicar_boton(frame, page, self.cfg)
                    if not avanzado:
                        avanzado = await clicar_boton(page, page, self.cfg)
                    if not avanzado:
                        await forzar_avance(page, frame, self.cfg)
                    await asyncio.sleep(random.uniform(1.2, 2.6))
                    continue

                if estado == "listado":
                    return "volvio_listado"

                await asyncio.sleep(2)
            return "max_pasos"
        finally:
            for p in set(self.ctx.pages) - antes:
                if p is not page and not p.is_closed():
                    try:
                        await p.close()
                    except Exception as e:
                        log.debug("cierre pestaña: %s", e)

    async def _dump(self, page) -> None:
        try:
            s = datetime.now().strftime("%Y%m%d_%H%M%S")
            (DEBUG_DIR / (s + ".html")).write_text(await page.content(),
                                                   encoding="utf-8")
            await page.screenshot(path=str(DEBUG_DIR / (s + ".png")),
                                  full_page=True)
            log.info("    volcado en %s", DEBUG_DIR / (s + ".png"))
        except Exception as e:
            log.debug("dump: %s", e)


# ---------------------------------------------------------------- ciclo
async def session(cfg: dict) -> int:
    from playwright.async_api import async_playwright
    fp = cargar_fingerprint(cfg)
    state = load_state()
    memoria = Memoria(cfg)
    pw = await async_playwright().start()
    ctx = None
    try:
        ctx = await launch(pw, cfg, fp)
        return await Runner(ctx, cfg, state, memoria).run()
    finally:
        memoria.flush()
        if ctx:
            try:
                await ctx.close()
            except Exception as e:
                log.debug("cierre ctx: %s", e)
        await pw.stop()


async def main_loop(cfg: dict, una: bool = False) -> None:
    fallos = 0
    while fallos <= 5:
        progreso = 0
        try:
            progreso = await session(cfg)
        except KeyboardInterrupt:
            log.info("detenido.")
            return
        except Exception:
            fallos += 1
            w = min(60 * fallos, 300)
            log.error("caída #%d, reintento en %ds\n%s", fallos, w,
                      traceback.format_exc())
            await asyncio.sleep(w)
            continue
        if progreso > 0:
            fallos = 0
        if una:
            return
        lo = cfg["session"]["pausa_entre_sesiones_min"]
        hi = cfg["session"]["pausa_entre_sesiones_max"]
        pausa = random.uniform(lo, hi)
        log.info("próxima sesión en %.0f min (Ctrl-C para salir).", pausa)
        try:
            await asyncio.sleep(pausa * 60)
        except KeyboardInterrupt:
            log.info("detenido.")
            return


# ---------------------------------------------------------------- CLI
async def do_test(cfg: dict) -> None:
    from playwright.async_api import async_playwright
    fp = cargar_fingerprint(cfg)
    pw = await async_playwright().start()
    ctx = None
    try:
        ctx = await launch(pw, cfg, fp)
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await page.goto(cfg["url_login"], wait_until="domcontentloaded")
        await asyncio.sleep(2)
        print("\n  webdriver: %s" % await page.evaluate("() => navigator.webdriver"))
        print("  plataforma: %s" % await page.evaluate("() => navigator.platform"))
        print("  plugins: %s" % await page.evaluate("() => navigator.plugins.length"))
        print("  UA: %s" % await page.evaluate("() => navigator.userAgent"))
        print("  login: %s" % ("OK" if await login(page, cfg) else "FALLÓ"))
        if await esta_logueado(page):
            await page.goto(cfg["url_surveys"], wait_until="domcontentloaded")
            await asyncio.sleep(2)
            estado, _ = await clasificar(page, cfg)
            tarjetas = await Runner(ctx, cfg, load_state(),
                                    Memoria(cfg))._tarjetas(page)
            print("  estado: %s" % estado)
            print("  objetivos: %d" % len(tarjetas))
            for _, k, m, _ in tarjetas[:5]:
                print("    %s $%.2f" % (k, m))
    finally:
        if ctx:
            await ctx.close()
        await pw.stop()


async def do_diagnostico(cfg: dict) -> None:
    from playwright.async_api import async_playwright
    fp = cargar_fingerprint(cfg)
    pw = await async_playwright().start()
    ctx = None
    try:
        ctx = await launch(pw, cfg, fp)
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await page.goto(cfg["url_login"], wait_until="domcontentloaded")
        await close_consent(page)
        if not await esta_logueado(page):
            await login(page, cfg)
        await page.goto(cfg["url_surveys"], wait_until="domcontentloaded")
        await close_consent(page)
        await asyncio.sleep(2)
        runner = Runner(ctx, cfg, load_state(), Memoria(cfg))
        tarjetas = await runner._tarjetas(page)
        print("\n  tarjetas: %d" % len(tarjetas))
        if tarjetas:
            await hclick(page, tarjetas[0][0], cfg)
            await asyncio.sleep(5)
            if len(ctx.pages) > 1:
                page = ctx.pages[-1]
            await asyncio.sleep(3)
            estado, frame = await clasificar(page, cfg)
            tipo = await tipo_pregunta(frame)
            opciones = await obtener_opciones(frame)
            matriz = await obtener_matriz(frame)
            enunciado = await obtener_enunciado(frame)
            botones = await frame.evaluate(JS_BOTONES)
            print("  URL: %s" % page.url)
            print("  frames: %d" % len(page.frames))
            print("  estado: %s" % estado)
            print("  tipo: %s" % tipo)
            print("  opciones: %d" % len(opciones))
            print("  filas matriz: %d" % len(matriz))
            print("  enunciado: %s" % enunciado[:120])
            print("  botones: %s" % [b["t"][:25] for b in botones][:6])
            await runner._dump(page)
            print("  volcado en %s" % DEBUG_DIR)
    finally:
        if ctx:
            await ctx.close()
        await pw.stop()


def do_check(cfg: dict) -> int:
    ok = True
    for mod in ("playwright", "httpx", "cryptography", "playwright_stealth"):
        try:
            __import__(mod)
            print("%-19s OK" % mod)
        except ImportError:
            print("%-19s FALTA" % mod)
            ok = False
    print("%-19s %s" % ("navegador", "OK" if _browser_instalado() else "FALTA"))
    if not _browser_instalado():
        ok = False
    print("%-19s %s" % ("config", "OK" if CONFIG_PATH.exists() else "FALTA"))
    if CONFIG_PATH.exists():
        print("%-19s %s" % ("perfil", cfg["profile"].get("ciudad") or "vacío"))
        print("%-19s %s" % ("credenciales",
                            "OK" if dec(cfg["login"].get("password_enc", ""))
                            else "sin descifrar"))
        print("%-19s %s" % ("memoria",
                            "%d firmas" % len(Memoria(cfg).data)
                            if MEM_PATH.exists() else "vacía"))
    return 0 if ok else 1


def borrar_todo() -> None:
    import shutil
    for p in (CONFIG_PATH, STATE_PATH, MEM_PATH, FP_PATH, KEY_PATH):
        p.unlink(missing_ok=True)
    shutil.rmtree(PROFILE, ignore_errors=True)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    setup_logging()
    BASE.mkdir(parents=True, exist_ok=True)
    ap = argparse.ArgumentParser(description="ysense_bot v" + VERSION)
    ap.add_argument("--wizard", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--diagnostico", action="store_true")
    ap.add_argument("--reset", action="store_true", help="borra la config")
    ap.add_argument("--reset-todo", action="store_true",
                    help="borra config, estado, memoria, perfil y clave")
    ap.add_argument("--olvidar-memoria", action="store_true")
    ap.add_argument("--regen-fingerprint", action="store_true")
    ap.add_argument("--una-sesion", action="store_true")
    ap.add_argument("--no-ask", action="store_true")
    a = ap.parse_args()

    if a.reset_todo:
        borrar_todo()
        print("todo borrado.")
    if a.reset:
        CONFIG_PATH.unlink(missing_ok=True)
    if a.olvidar_memoria:
        MEM_PATH.unlink(missing_ok=True)

    cfg, corrupto = load_config()
    if a.no_ask:
        cfg["behavior"]["ask_when_unsure"] = False
    if a.regen_fingerprint:
        cargar_fingerprint(cfg, regen=True)
        print("fingerprint regenerado.")
        return 0
    if a.check:
        return do_check(cfg)

    if a.wizard or corrupto or not CONFIG_PATH.exists():
        ensure_dependencies()
        cfg = wizard(cfg)
        save_config(cfg)

    if not adquirir_lock():
        print("ya hay otra instancia corriendo (o un lock huérfano en %s)."
              % LOCK_PATH)
        return 1
    try:
        if a.test:
            asyncio.run(do_test(cfg))
        elif a.diagnostico:
            asyncio.run(do_diagnostico(cfg))
        else:
            asyncio.run(main_loop(cfg, a.una_sesion))
    except KeyboardInterrupt:
        print("\nDetenido.")
    finally:
        liberar_lock()
    return 0


if __name__ == "__main__":
    sys.exit(main())