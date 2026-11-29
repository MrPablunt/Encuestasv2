#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
 BOT DE ENCUESTAS PAGADAS - MEXICO - v2.1.0  (perfil ySense)
=============================================================================
 v2.1 arregla: infobar --no-sandbox, reCAPTCHA que no carga, perfil bloqueado,
 arranque fragil, red caida. Anade --doctor y --fresh-profile.

 Panel: ySense -> PayPal desde Mexico, minimo $10 USD.
 Alternativas: Toluna MX, LifePoints MX, SurveyTime, panel propio.

 Uso:
   python bot_encuestas.py              asistente
   python bot_encuestas.py --run        arrancar
   python bot_encuestas.py --doctor     diagnostico y reparacion
   python bot_encuestas.py --login      solo iniciar sesion
   python bot_encuestas.py --saldo      ver saldo
   python bot_encuestas.py --stats      resultados
   python bot_encuestas.py --fresh-profile  perfil de Chrome nuevo
   python bot_encuestas.py --reset      borrar todo
=============================================================================
"""

from __future__ import annotations

import csv
import difflib
import hashlib
import json
import os
import platform
import random
import re
import shutil
import subprocess
import sys
import time
import traceback
import unicodedata
import urllib.request
import venv as venv_mod
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path

VERSION = "2.1.0"
APP_NAME = "encuestasbot"
BASE_DIR = Path.home() / f".{APP_NAME}"
PROFILE_DIR = BASE_DIR / "perfil-chrome"
CAPTURAS_DIR = BASE_DIR / "capturas"
CONFIG_FILE = BASE_DIR / "config.json"
PERSONA_FILE = BASE_DIR / "persona.json"
VISTOS_FILE = BASE_DIR / "vistos.json"
LOG_FILE = BASE_DIR / "bot.log"
RESULTS_CSV = BASE_DIR / "resultados.csv"
STATE_FILE = BASE_DIR / "estado.json"
LOCK_FILE = BASE_DIR / "lock.pid"
VENV_DIR = Path(__file__).resolve().parent / ".venv"

MAX_PASOS_ENCUESTA = 90
ESPERA_MIN = 1.4
ESPERA_MAX = 3.9
ESPERA_EXTRA = 12

FALLO_RECAPTCHA = ["no fue posible conectarse al servicio de recaptcha",
                   "could not connect to the recaptcha service",
                   "recaptcha is not available", "recaptcha no disponible",
                   "recaptcha did not load", "error de recaptcha"]

# =============================================================================
# 1. UI
# =============================================================================

if os.name == "nt":
    os.system("")


class C:
    R = "\033[0m"; B = "\033[1m"; D = "\033[2m"
    RED = "\033[91m"; GRN = "\033[92m"; YEL = "\033[93m"
    BLU = "\033[94m"; MAG = "\033[95m"; CYA = "\033[96m"


def say(msg="", color=""):
    print(f"{color}{msg}{C.R}" if color else msg, flush=True)


def ok(m): say(f"  [OK] {m}", C.GRN)
def warn(m): say(f"  [!] {m}", C.YEL)
def err(m): say(f"  [X] {m}", C.RED)
def info(m): say(f"  [i] {m}", C.CYA)
def hr(): say("  " + "-" * 66, C.D)


def title(t):
    say(""); say("=" * 70, C.MAG); say(f"  {t}", C.B + C.MAG); say("=" * 70, C.MAG); say("")


def banner():
    say("")
    say(r"""
   ___  _  _ ___ ___ _  _ _____ ___ _____
  | __|| \| | __/ __| || |_   _/ __/ __|
  | _| | .` | _| (__| __ | | | \__ \__ \
  |___||_|\_|___\___|_||_| |_| |___/___/   MX  v2.1
""", C.CYA)
    say("  Bot de encuestas pagadas  |  panel: ySense", C.B)
    say("  Mexico | Chrome real | PayPal $10 USD | anti-deteccion", C.D)
    say("")


def ask(prompt, default=""):
    suffix = f" {C.D}[{default}]{C.R}" if default else ""
    try:
        val = input(f"  {C.B}>{C.R} {prompt}{suffix}: ").strip()
    except (EOFError, KeyboardInterrupt):
        say(""); sys.exit(0)
    return val or default


def ask_yes(prompt, default=True):
    d = "S" if default else "N"
    while True:
        r = ask(f"{prompt} (S/N)", d).upper()
        if r in ("S", "SI", "SÍ", "Y", "YES"): return True
        if r in ("N", "NO"): return False


def ask_choice(prompt, options, default=1):
    say("")
    for i, (_, label) in enumerate(options, 1):
        say(f"   {C.B}{i}{C.R}) {label}")
    say("")
    while True:
        r = ask(prompt, str(default))
        if r.isdigit() and 1 <= int(r) <= len(options):
            return options[int(r) - 1][0]
        err("Numero fuera de rango.")


# =============================================================================
# 2. LOG / UTILIDADES
# =============================================================================

def log(msg, level="INFO"):
    try:
        BASE_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} [{level}] {msg}\n")
    except Exception:
        pass


def norm(txt):
    if not txt:
        return ""
    txt = unicodedata.normalize("NFKD", txt)
    txt = "".join(c for c in txt if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", txt).strip().lower()


def human_pause(a=ESPERA_MIN, b=ESPERA_MAX):
    time.sleep(random.uniform(a, b))


def human_mouse(page):
    try:
        vp = page.viewport_size or {"width": 1366, "height": 800}
        for _ in range(random.randint(1, 3)):
            page.mouse.move(random.randint(40, max(60, vp["width"] - 40)),
                            random.randint(60, max(80, vp["height"] - 60)),
                            steps=random.randint(8, 26))
            time.sleep(random.uniform(0.05, 0.22))
    except Exception:
        pass


def human_type(locator, texto):
    try:
        locator.click(timeout=4000)
        locator.fill("")
        locator.press_sequentially(str(texto), delay=random.randint(45, 140))
    except Exception:
        try: locator.fill(str(texto))
        except Exception: pass


def visibles(locator):
    out = []
    try:
        for i in range(locator.count()):
            el = locator.nth(i)
            try:
                if el.is_visible(timeout=400):
                    out.append(el)
            except Exception:
                continue
    except Exception:
        pass
    return out


def primera_visible(page, selectores):
    for sel in selectores:
        try:
            for el in visibles(page.locator(sel)):
                return el
        except Exception:
            continue
    return None


def limpiar_txt(txt):
    return re.sub(r"\s+", " ", (txt or "")).strip()


def texto_pagina(page):
    try:
        return norm(page.locator("body").inner_text(timeout=2500))
    except Exception:
        return ""


def hay_fallo_recaptcha(page):
    cuerpo = texto_pagina(page)
    return any(t in cuerpo for t in FALLO_RECAPTCHA)


def capturar(page, nombre):
    try:
        CAPTURAS_DIR.mkdir(parents=True, exist_ok=True)
        ruta = CAPTURAS_DIR / f"{datetime.now():%Y%m%d-%H%M%S}-{nombre}.png"
        page.screenshot(path=str(ruta), timeout=8000)
        log(f"captura: {ruta}")
        return ruta
    except Exception:
        return None


# =============================================================================
# 3. ENTORNO / DEPENDENCIAS
# =============================================================================

def en_venv():
    return os.environ.get("SURVEYBOT_VENV") == "1"


def relanzar_en_venv():
    if en_venv():
        return
    if not VENV_DIR.exists():
        info("Creando entorno aislado (solo la primera vez)...")
        try:
            venv_mod.EnvBuilder(with_pip=True, clear=False).create(VENV_DIR)
        except Exception as e:
            warn(f"No pude crear el entorno aislado ({e}). Sigo con el Python actual.")
            return
    py = VENV_DIR / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not py.exists():
        warn("Entorno aislado incompleto. Sigo con el Python actual.")
        return
    try:
        subprocess.run([str(py), str(Path(__file__).resolve()), *sys.argv[1:]],
                       env=dict(os.environ, SURVEYBOT_VENV="1", PYTHONIOENCODING="utf-8"))
        sys.exit(0)
    except KeyboardInterrupt:
        sys.exit(0)


def python_ok():
    if sys.version_info < (3, 9):
        err(f"Necesitas Python 3.9+. Tienes {platform.python_version()}.")
        say("  https://www.python.org/downloads/  (marca 'Add Python to PATH')", C.D)
        return False
    return True


def instalar_dependencias():
    faltan = []
    for mod, pkg in (("patchright", "patchright"), ("requests", "requests")):
        try:
            __import__(mod)
        except ImportError:
            faltan.append(pkg)
    if not faltan:
        return True
    info(f"Instalando: {', '.join(faltan)}")
    for extra in ([], ["--user"]):
        try:
            r = subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", "--quiet",
                                *extra, *faltan], capture_output=True, text=True, timeout=600)
            if r.returncode == 0:
                return ok("Dependencias instaladas.") or True
        except Exception:
            continue
    err("No pude instalar dependencias. Prueba: pip install patchright requests")
    return False


def buscar_chrome():
    if os.name == "nt":
        for base in (os.environ.get("PROGRAMFILES", r"C:\Program Files"),
                     os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
                     os.environ.get("LOCALAPPDATA", "")):
            if not base:
                continue
            c = Path(base) / "Google/Chrome/Application/chrome.exe"
            if c.exists():
                return str(c)
    elif sys.platform == "darwin":
        c = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        if c.exists():
            return str(c)
    else:
        for n in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
            p = shutil.which(n)
            if p:
                return p
    return None


def preparar_navegador():
    if buscar_chrome():
        return "chrome"
    warn("No encontre Google Chrome.")
    if ask_yes("  ¿Descargo el navegador integrado automaticamente?", True):
        try:
            info("Descargando navegador (1-3 min)...")
            subprocess.run([sys.executable, "-m", "patchright", "install", "chromium"],
                           capture_output=True, text=True, timeout=900)
            return "chromium"
        except Exception as e:
            err(f"Fallo la descarga: {e}")
    say("  Instala Chrome a mano: https://www.google.com/chrome/", C.CYA)
    sys.exit(1)


# =============================================================================
# 4. RED / PREDEPÓSITO
# =============================================================================

def alcanzable(url, timeout=8):
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return 200 <= r.status < 400
    except Exception:
        return False


def preflight_red(sitio_url):
    """Avisa de bloqueos sin abortar nunca."""
    say("")
    info("Revisando red...")
    problemas = []
    for etiqueta, url in (("panel", sitio_url),
                          ("reCAPTCHA", "https://www.google.com/recaptcha/api.js"),
                          ("Google", "https://www.google.com/generate_204")):
        if not url:
            continue
        if alcanzable(url):
            ok(f"{etiqueta} accesible.")
        else:
            problemas.append(etiqueta)
            warn(f"{etiqueta} NO responde.")

    if "reCAPTCHA" in problemas or "Google" in problemas:
        say("")
        warn("Google/reCAPTCHA no es alcanzable desde esta red.")
        say("  Causas tipicas: VPN activa, DNS filtrado, antivirus o Pi-hole.", C.D)
        say("  El bot sigue, pero los captchas pueden no cargar.", C.D)
        say("  Prueba: desactiva la VPN, cambia DNS a 1.1.1.1 y reintenta.", C.D)
    say("")
    return not problemas


# =============================================================================
# 5. PERFIL / LANZAMIENTO ROBUSTO
# =============================================================================

def limpiar_bloqueos_perfil():
    """Borra los archivos de bloqueo que deja Chrome al cerrarse mal."""
    for n in ("SingletonLock", "SingletonCookie", "SingletonSocket", "lockfile"):
        p = PROFILE_DIR / n
        try:
            if p.exists() or p.is_symlink():
                p.unlink()
                log(f"lock eliminado: {n}")
        except Exception:
            pass


def perfil_escribible():
    try:
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        t = PROFILE_DIR / ".prueba"
        t.write_text("x")
        t.unlink()
        return True
    except Exception as e:
        log(f"perfil no escribible: {e}", "ERROR")
        return False


def args_lanzamiento(con_sandbox):
    a = ["--disable-blink-features=AutomationControlled",
         "--no-first-run", "--no-default-browser-check",
         "--lang=es-MX", "--start-maximized",
         "--disable-features=CalculateNativeWinOcclusion"]
    if sys.platform.startswith("linux"):
        a.append("--disable-dev-shm-usage")
    if not con_sandbox:
        a.append("--no-sandbox")
    return a


def abrir_contexto(pw, canal, cfg, perfil=None):
    """
    Cadena de arranque con fallback: sandbox ON -> OFF -> Chromium -> perfil nuevo.
    Nunca devuelve None: o lanza contexto o lanza RuntimeError explicado.
    """
    perfil = perfil or PROFILE_DIR
    sandbox_ok = True
    if sys.platform.startswith("linux"):
        try:
            if not Path("/proc/sys/kernel/unprivileged_userns_clone").exists():
                sandbox_ok = False
        except Exception:
            pass

    intentos = []
    if sandbox_ok:
        intentos.append((True, canal, perfil))
    intentos.append((False, canal, perfil))
    if canal != "chromium":
        intentos.append((False, "chromium", perfil))
    intentos.append((False, canal, BASE_DIR / "perfil-respaldo"))

    errores = []
    for n, (con_sandbox, ch, pr) in enumerate(intentos, 1):
        try:
            pr.mkdir(parents=True, exist_ok=True)
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=str(pr),
                channel=ch if ch == "chrome" else None,
                headless=not cfg.get("ventana_visible", True),
                args=args_lanzamiento(con_sandbox),
                ignore_default_args=["--enable-automation"],
                chromium_sandbox=con_sandbox,
                locale="es-MX", timezone_id="America/Mexico_City",
                viewport=None, accept_downloads=True,
                ignore_https_errors=True)
            log(f"navegador OK (intento {n}, sandbox={con_sandbox}, canal={ch}, perfil={pr})")
            if pr != PROFILE_DIR:
                warn(f"Usando perfil alterno: {pr.name}")
            return ctx
        except Exception as e:
            msg = str(e).split("\n")[0][:220]
            errores.append(f"#{n} sandbox={con_sandbox} canal={ch}: {msg}")
            log(f"fallo lanzamiento #{n}: {msg}", "WARN")
            if "singleton" in msg.lower() or "in use" in msg.lower() or "already" in msg.lower():
                limpiar_bloqueos_perfil()
            time.sleep(1.5)
    raise RuntimeError("No se pudo abrir el navegador.\n  " + "\n  ".join(errores))


# =============================================================================
# 6. SITIOS / CONFIG / PERSONA
# =============================================================================

SITES = {
    "ysense": {
        "nombre": "ySense", "url": "https://www.ysense.com/dashboard",
        "login": "https://www.ysense.com/login",
        "listas": ["https://www.ysense.com/survey", "https://www.ysense.com/surveys"],
        "tarjetas": ["[class*='survey-card']", "[class*='surveyCard']", "[class*='survey-item']",
                     "div[data-survey-id]", "a[href*='/survey/']", "[class*='SurveyCard']",
                     "button:has-text('Start')", "button:has-text('Comenzar')", "a:has-text('Start')"],
        "saldo": ["#balance", "[class*='balance']", "[class*='Balance']", "[class*='wallet']"],
        "pago": "PayPal / Payoneer / Skrill", "minimo": 10.0, "moneda": "USD",
    },
    "toluna": {
        "nombre": "Toluna Mexico", "url": "https://www.toluna.com/es-MX/",
        "login": "https://www.toluna.com/es-MX/",
        "listas": ["https://www.toluna.com/es-MX/"],
        "tarjetas": ["a[href*='survey']", "a[href*='Surveys']", "[class*='survey-card']",
                     "[class*='SurveyCard']"],
        "saldo": ["[class*='points']", "[class*='Points']"],
        "pago": "PayPal / transferencia / vales", "minimo": 15000.0, "moneda": "pts",
    },
    "lifepoints": {
        "nombre": "LifePoints Mexico", "url": "https://www.lifepointspanel.com/es-mx",
        "login": "https://www.lifepointspanel.com/es-mx",
        "listas": ["https://www.lifepointspanel.com/es-mx"],
        "tarjetas": ["a[href*='survey']", "[class*='survey']", "[data-testid*='survey']"],
        "saldo": ["[class*='points']", "[class*='balance']"],
        "pago": "PayPal / tarjetas de regalo", "minimo": 570.0, "moneda": "pts",
    },
    "surveytime": {
        "nombre": "SurveyTime ($1 por encuesta)", "url": "https://surveytime.io/",
        "login": "https://surveytime.io/", "listas": ["https://surveytime.io/"],
        "tarjetas": ["button:has-text('Start')", "a[href*='survey']",
                     "button:has-text('Take')", "[class*='survey']"],
        "saldo": ["[class*='balance']", "[class*='credit']"],
        "pago": "PayPal / Bitcoin", "minimo": 5.0, "moneda": "USD",
    },
    "generico": {
        "nombre": "Panel propio (tu URL)", "url": "", "login": "", "listas": [""],
        "tarjetas": ["a[href*='survey']", "a[href*='encuesta']", "a[href*='start']",
                     "button:has-text('Empezar')", "button:has-text('Comenzar')"],
        "saldo": ["[class*='balance']", "[class*='saldo']"],
        "pago": "segun el panel", "minimo": 10.0, "moneda": "USD",
    },
}

DEFAULT_CONFIG = {
    "sitio": "ysense", "url_custom": "", "captcha_key": "", "email": "", "password": "",
    "max_encuestas": 14, "pausa_entre_encuestas": [60, 150], "pausa_larga_cada": 5,
    "pausa_larga": [300, 600], "ventana_visible": True, "incluir_offers": False,
}


def cargar_json(path, default=None):
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return dict(default or {})


def guardar_json(path, data):
    try:
        BASE_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        warn(f"No pude guardar {path.name}: {e}")


@dataclass
class Persona:
    nombre: str = "Alejandro"
    apellido: str = "Ramirez"
    email: str = ""
    dia_nac: int = 14
    mes_nac: int = 6
    anio_nac: int = 1989
    edad: int = 36
    sexo: str = "Hombre"
    estado_civil: str = "Casado"
    hijos: str = "2"
    estudios: str = "Licenciatura"
    ocupacion: str = "Empleado de oficina"
    ingreso: str = "15,000 a 25,000"
    ciudad: str = "Guadalajara"
    estado: str = "Jalisco"
    cp: str = "44100"
    vivienda: str = "Propia"
    auto: str = "Si"
    intereses: list = field(default_factory=lambda: ["tecnologia", "deportes", "cocina", "viajes", "autos"])

    def edad_real(self):
        h = datetime.now()
        e = h.year - self.anio_nac
        if (h.month, h.day) < (self.mes_nac, self.dia_nac):
            e -= 1
        return max(18, e)

    def nacimiento_iso(self):
        return f"{self.anio_nac:04d}-{self.mes_nac:02d}-{self.dia_nac:02d}"


def cargar_persona():
    d = cargar_json(PERSONA_FILE, {})
    p = Persona()
    for k, v in d.items():
        if hasattr(p, k):
            setattr(p, k, v)
    p.edad = p.edad_real()
    return p


# =============================================================================
# 7. CAPTCHAS
# =============================================================================

class Captcha:
    API = "https://2captcha.com"

    def __init__(self, key):
        self.key = (key or "").strip()
        self.activo = bool(self.key)
        self._req = None

    @property
    def req(self):
        if self._req is None:
            import requests
            self._req = requests.Session()
        return self._req

    @staticmethod
    def detectar(page):
        try:
            for sel, tipo, campo in (
                ("iframe[src*='recaptcha/api2/anchor']", "recaptcha", "g-recaptcha-response"),
                ("iframe[src*='recaptcha/api2/bframe']", "recaptcha", "g-recaptcha-response"),
                ("iframe[src*='hcaptcha.com']", "hcaptcha", "h-captcha-response"),
                ("iframe[src*='challenges.cloudflare.com']", "turnstile", "cf-turnstile-response"),
                (".cf-turnstile", "turnstile", "cf-turnstile-response"),
                ("#g-recaptcha", "recaptcha", "g-recaptcha-response"),
                (".g-recaptcha", "recaptcha", "g-recaptcha-response"),
            ):
                loc = page.locator(sel)
                for i in range(min(loc.count(), 4)):
                    el = loc.nth(i)
                    try:
                        if not el.is_visible(timeout=300):
                            continue
                    except Exception:
                        continue
                    src = ""
                    try: src = el.get_attribute("src") or ""
                    except Exception: pass
                    m = re.search(r"k=([A-Za-z0-9_\-]{20,})", src)
                    sitekey = m.group(1) if m else ""
                    if not sitekey:
                        try: sitekey = el.get_attribute("data-sitekey") or ""
                        except Exception: pass
                    if sitekey:
                        return {"tipo": tipo, "sitekey": sitekey, "campo": campo}
        except Exception:
            pass
        return None

    def _enviar(self, tipo, sitekey, url):
        metodo = {"recaptcha": "userrecaptcha", "hcaptcha": "hcaptcha", "turnstile": "turnstile"}[tipo]
        try:
            j = self.req.post(f"{self.API}/in.php", data={
                "key": self.key, "method": metodo, "googlekey": sitekey,
                "sitekey": sitekey, "pageurl": url, "json": 1}, timeout=45).json()
            if j.get("status") == 1:
                return str(j.get("request"))
            log(f"2captcha in: {j}", "WARN")
        except Exception as e:
            log(f"2captcha envio: {e}", "ERROR")
        return None

    def _esperar(self, tid, limite=180):
        t0 = time.time()
        while time.time() - t0 < limite:
            time.sleep(5)
            try:
                j = self.req.get(f"{self.API}/res.php", params={
                    "key": self.key, "action": "get", "id": tid, "json": 1}, timeout=30).json()
                if j.get("status") == 1:
                    return j.get("request")
                if j.get("request") not in ("CAPCHA_NOT_READY", "CAPTCHA_NOT_READY"):
                    return None
            except Exception:
                continue
        return None

    @staticmethod
    def inyectar(page, campo, token):
        js = """
        ([campo, token]) => {
            const set = el => { el.value = token; el.innerHTML = token;
                el.dispatchEvent(new Event('input',{bubbles:true}));
                el.dispatchEvent(new Event('change',{bubbles:true})); };
            document.querySelectorAll(`textarea[name='${campo}'],textarea#${campo},input[name='${campo}']`).forEach(set);
            if (window.___grecaptcha_cfg && campo.includes('g-recaptcha')) {
              try { Object.values(window.___grecaptcha_cfg.clients||{}).forEach(c=>{
                const w=(o,d)=>{ if(d>5||!o||typeof o!=='object')return;
                  for(const k in o){ try{ if(o[k]&&typeof o[k].callback==='function')o[k].callback(token);
                    else if(typeof o[k]==='object')w(o[k],d+1);}catch(e){} } };
                w(c,0); }); } catch(e){}
            }
            return true; }"""
        try:
            page.evaluate(js, [campo, token])
            return True
        except Exception as e:
            log(f"inyeccion captcha: {e}", "ERROR")
            return False

    def resolver(self, page, intentos=2):
        det = self.detectar(page)
        if not det:
            return True
        if not self.activo:
            warn("Captcha detectado sin llave 2Captcha. Resuelvelo en Chrome (180 s)...")
            for _ in range(180):
                time.sleep(1)
                if not self.detectar(page):
                    ok("Captcha superado."); return True
            return False
        for n in range(1, intentos + 1):
            info(f"Captcha {det['tipo']}: enviando a 2Captcha ({n}/{intentos})...")
            tid = self._enviar(det["tipo"], det["sitekey"], page.url)
            if not tid:
                human_pause(2, 4); continue
            token = self._esperar(tid)
            if not token:
                continue
            self.inyectar(page, det["campo"], token)
            human_pause(0.8, 1.6)
            b = primera_visible(page, ["button:has-text('Verificar')", "button:has-text('Verify')",
                                       "#recaptcha-verify-button", "button[type='submit']"])
            if b:
                try: b.click(timeout=3000)
                except Exception: pass
            human_pause(1.5, 3)
            if not self.detectar(page):
                ok("Captcha resuelto."); return True
        return False


# =============================================================================
# 8. MOTOR DE RESPUESTAS
# =============================================================================

REGLAS = [
    (r"\b(edad|cuantos anios|how old)\b", "edad"),
    (r"\b(nacimiento|nacio|birth)\b", "nacimiento"),
    (r"\b(sexo|genero|gender)\b", "sexo"),
    (r"\b(estado civil|casado|soltero|marital)\b", "estado_civil"),
    (r"\b(hijos|ninos|children)\b", "hijos"),
    (r"\b(escolaridad|estudios|educacion|education)\b", "estudios"),
    (r"\b(ocupacion|trabaja|empleo|employment|occupation)\b", "ocupacion"),
    (r"\b(ingreso|salario|sueldo|income)\b", "ingreso"),
    (r"\b(ciudad|municipio|city)\b", "ciudad"),
    (r"\b(estado|entidad|state|province)\b", "estado"),
    (r"\b(codigo postal|zip|\bcp\b)\b", "cp"),
    (r"\b(vivienda|home ownership|renta)\b", "vivienda"),
    (r"\b(auto|automovil|car)\b", "auto"),
    (r"\b(nombre|name)\b", "nombre"),
    (r"\b(correo|email)\b", "email"),
]

NEGATIVOS = ("ninguna", "ninguno", "no se", "no aplica", "no sabe", "sin respuesta",
             "no tengo", "n/a", "na", "otros", "none", "other", "dont know")


class Respondedor:
    def __init__(self, persona):
        self.p = persona

    def valor(self, pregunta):
        q = norm(pregunta)
        for patron, campo in REGLAS:
            if re.search(patron, q):
                if campo == "nacimiento":
                    return self.p.nacimiento_iso()
                return str(getattr(self.p, campo, "") or "") or None
        return None

    @staticmethod
    def _puntaje(opcion, valor):
        o, v = norm(opcion), norm(str(valor))
        if not o:
            return 0.0
        if o == v:
            return 1.0
        nums = [int(n) for n in re.findall(r"\d+", o)]
        if nums and str(valor).isdigit():
            val = int(valor)
            if len(nums) >= 2 and nums[0] <= val <= nums[1]:
                return 0.95
            if len(nums) == 1 and abs(nums[0] - val) <= 1:
                return 0.8
        if v in o or o in v:
            return 0.85
        return difflib.SequenceMatcher(None, o, v).ratio() * 0.7

    def elegir_opcion(self, pregunta, opciones, evitar_negativos=True):
        if not opciones:
            return None
        valor = self.valor(pregunta)
        if valor:
            mejor, score = None, 0.0
            for idx, txt in opciones:
                s = self._puntaje(txt, valor)
                if s > score:
                    mejor, score = idx, s
            if mejor is not None and score >= 0.55:
                return mejor
        cand = list(opciones)
        if evitar_negativos and len(cand) > 2:
            f = [(i, t) for i, t in cand if norm(t) not in NEGATIVOS]
            if len(f) >= 2:
                cand = f
        centro = len(cand) / 2
        pesos = [1.0 / (1 + abs(pos - centro) * 0.55) for pos in range(len(cand))]
        return random.choices(cand, weights=pesos, k=1)[0][0]

    @staticmethod
    def attention(pregunta, opciones):
        q = norm(pregunta)
        if not re.search(r"(seleccione|marque|elija|escoja|indique|select|choose)", q):
            return None
        m = re.search(r"(?:opcion|respuesta|option)\s*(\d+)", q)
        if m and 1 <= int(m.group(1)) <= len(opciones):
            return opciones[int(m.group(1)) - 1][0]
        m = re.search(r"['\"“]([^'\"”]{3,40})['\"”]", pregunta)
        if m:
            for idx, txt in opciones:
                if norm(m.group(1)) in norm(txt):
                    return idx
        return None


# =============================================================================
# 9. PREGUNTAS
# =============================================================================

SEL_CONT = ["fieldset", "[role='radiogroup']", "table", "div[class*='question']",
            "div[id*='question']", "form div", "li[class*='question']"]


def leer_grupos(page):
    grupos = []
    try:
        for sel in SEL_CONT:
            for cont in visibles(page.locator(sel)):
                try:
                    if cont.evaluate("e => e.querySelectorAll('input,select,textarea').length") == 0:
                        continue
                except Exception:
                    continue
                pregunta = ""
                try:
                    for ps in ("legend", "h1", "h2", "h3", "h4", "[class*='title']", "p", "strong"):
                        loc = cont.locator(ps)
                        for i in range(min(loc.count(), 3)):
                            t = limpiar_txt(loc.nth(i).inner_text(timeout=600))
                            if len(t) > 3:
                                pregunta = t; break
                        if pregunta:
                            break
                except Exception:
                    pass

                opciones = []
                radios = cont.locator("input[type='radio']")
                for i in range(min(radios.count(), 40)):
                    r = radios.nth(i)
                    try:
                        if not r.is_visible(timeout=250):
                            continue
                        txt = ""
                        rid = r.get_attribute("id")
                        if rid:
                            lab = cont.locator(f"label[for='{rid}']")
                            if lab.count():
                                txt = limpiar_txt(lab.first.inner_text(timeout=500))
                        if not txt:
                            txt = limpiar_txt(r.evaluate(
                                "e => (e.closest('label')||e.parentElement)?.innerText || ''"))
                        if txt:
                            opciones.append((i, txt))
                    except Exception:
                        continue

                tipo = None
                if len(opciones) >= 2:
                    tipo = "radio"
                elif visibles(cont.locator("input[type='checkbox']")):
                    tipo = "checkbox"
                elif visibles(cont.locator("select")):
                    tipo = "select"
                elif visibles(cont.locator("textarea")):
                    tipo = "texto"
                elif visibles(cont.locator("input[type='text'],input[type='number'],input[type='email']")):
                    tipo = "input"
                if tipo:
                    grupos.append({"cont": cont, "pregunta": pregunta, "opciones": opciones, "tipo": tipo})
            if grupos:
                break
    except Exception as e:
        log(f"leer_grupos: {e}", "ERROR")
    return grupos


def responder_grupo(page, g, rsp):
    tipo, pregunta, opciones = g["tipo"], g["pregunta"], g["opciones"]
    try:
        if tipo == "radio":
            idx = Respondedor.attention(pregunta, opciones) or rsp.elegir_opcion(pregunta, opciones)
            if idx is None:
                return False
            g["cont"].locator("input[type='radio']").nth(idx).click(timeout=4000)
            human_pause(0.25, 0.7)
            return True
        if tipo == "checkbox":
            cajas = visibles(g["cont"].locator("input[type='checkbox']"))
            if not cajas:
                return False
            n = 1 if len(cajas) <= 2 else random.randint(1, min(2, len(cajas)))
            for c in random.sample(cajas, n):
                try:
                    c.click(timeout=3000); human_pause(0.15, 0.45)
                except Exception:
                    pass
            return True
        if tipo == "select":
            sel = g["cont"].locator("select").first
            ops = []
            for i in range(sel.locator("option").count()):
                o = sel.locator("option").nth(i)
                val = o.get_attribute("value")
                txt = limpiar_txt(o.inner_text(timeout=400))
                if val not in (None, "", "0") and txt and "seleccione" not in norm(txt):
                    ops.append((i, txt))
            idx = rsp.elegir_opcion(pregunta, ops)
            if idx is None:
                return False
            sel.select_option(index=idx, timeout=4000)
            return True
        if tipo in ("texto", "input"):
            campos = (visibles(g["cont"].locator("textarea"))
                      or visibles(g["cont"].locator("input[type='text'],input[type='number'],input[type='email']")))
            if not campos:
                return False
            el = campos[0]
            val = rsp.valor(pregunta)
            if not val:
                ti = (el.get_attribute("type") or "text").lower()
                val = (str(random.randint(1, 10)) if ti == "number"
                       else (rsp.p.email or "correo@ejemplo.com") if ti == "email"
                       else random.choice(["Si, estoy de acuerdo.", "Me parece una buena opcion.",
                                           "No tengo una opinion fuerte.", "Depende del caso."]))
            human_type(el, val)
            return True
    except Exception as e:
        log(f"responder_grupo: {e}", "ERROR")
    return False


# =============================================================================
# 10. BOTONES / ESTADOS
# =============================================================================

TXT_AVANCE = ["siguiente", "continuar", "next", "continue", "empezar", "comenzar", "iniciar",
              "start", "enviar", "submit", "finalizar", "terminar", "aceptar", "responder",
              "participar", "take survey", "start survey", "begin"]

SEL_BOTON = ["button", "input[type='submit']", "input[type='button']", "a[role='button']",
             "a.button", "a[class*='btn']", "[id*='next']", "[class*='next']",
             "[class*='siguiente']", "[class*='continue']"]


def boton_avance(page):
    for sel in SEL_BOTON:
        try:
            for el in visibles(page.locator(sel)):
                txt = norm(el.inner_text(timeout=400) or el.get_attribute("value") or "")
                if any(t in txt for t in TXT_AVANCE) and el.is_enabled(timeout=300):
                    return el
        except Exception:
            continue
    return None


FIN_TXT = ["gracias por participar", "gracias por tu participacion", "encuesta completada",
           "has completado", "completed", "thank you for", "survey complete",
           "respuestas registradas", "puntos acreditados", "credited"]
DESC_TXT = ["no calificas", "no cumples", "no eres elegible", "screened out", "no clasificaste",
            "no califica", "cuota llena", "quota full", "not eligible", "disqualified"]


def estado_pagina(page):
    cuerpo = texto_pagina(page)
    if not cuerpo:
        return "?"
    url = norm(page.url)
    if any(t in cuerpo for t in FIN_TXT) or re.search(r"(complete|thank|gracias|finaliz)", url):
        return "completada"
    if any(t in cuerpo for t in DESC_TXT):
        return "descartada"
    if any(x in url for x in ("login", "signin", "iniciar-sesion")):
        return "login"
    return "curso"


def cerrar_modales(page):
    for sel in ["button[aria-label*='close']", "[class*='modal'] button[class*='close']",
                "button:has-text('OK')", "button:has-text('Aceptar')",
                "button:has-text('Got it')"]:
        try:
            for el in visibles(page.locator(sel))[:2]:
                el.click(timeout=1500)
                human_pause(0.3, 0.8)
        except Exception:
            continue


# =============================================================================
# 11. RESULTADOS
# =============================================================================

def registrar(sitio, encuesta, resultado, segundos):
    nuevo = not RESULTS_CSV.exists()
    try:
        BASE_DIR.mkdir(parents=True, exist_ok=True)
        with open(RESULTS_CSV, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if nuevo:
                w.writerow(["fecha", "sitio", "encuesta", "resultado", "segundos"])
            w.writerow([datetime.now().strftime("%Y-%m-%d %H:%M:%S"), sitio,
                        encuesta[:120], resultado, int(segundos)])
    except Exception as e:
        log(f"registrar: {e}", "ERROR")


def mostrar_stats():
    title("RESULTADOS")
    if not RESULTS_CSV.exists():
        return info("Sin resultados todavia.")
    tot = comp = desc = 0
    por = {}
    with open(RESULTS_CSV, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            tot += 1
            if r["resultado"] == "completada":
                comp += 1; por[r["sitio"]] = por.get(r["sitio"], 0) + 1
            elif r["resultado"] == "descartada":
                desc += 1
    say(f"  Intentos    : {tot}")
    say(f"  Completadas : {comp}", C.GRN)
    say(f"  Descartadas : {desc}", C.YEL)
    if tot:
        say(f"  Exito       : {comp / tot * 100:.1f}%", C.CYA)
    for s, n in sorted(por.items(), key=lambda x: -x[1]):
        say(f"  - {s}: {n}")
    say(f"\n  {RESULTS_CSV}", C.D)


def cargar_vistos():
    return set(cargar_json(VISTOS_FILE, {"ids": []}).get("ids", []))


def guardar_vistos(ids):
    guardar_json(VISTOS_FILE, {"ids": list(ids)[-3000:]})


# =============================================================================
# 12. ENCUESTAS
# =============================================================================

def recargar_si_falla_recaptcha(page, veces=3):
    for _ in range(veces):
        if not hay_fallo_recaptcha(page):
            return True
        info("reCAPTCHA no cargó. Recargando...")
        try:
            page.reload(wait_until="domcontentloaded", timeout=45000)
        except Exception:
            try: page.goto(page.url, wait_until="domcontentloaded", timeout=45000)
            except Exception: return False
        human_pause(2.5, 5)
    return not hay_fallo_recaptcha(page)


def resolver_encuesta(page, cap, rsp):
    ultimo, sin_cambio, t0 = "", 0, time.time()
    for _ in range(MAX_PASOS_ENCUESTA):
        if time.time() - t0 > 60 * 45:
            return "atorada"
        try:
            page.wait_for_load_state("domcontentloaded", timeout=12000)
        except Exception:
            pass
        human_pause()

        if hay_fallo_recaptcha(page):
            recargar_si_falla_recaptcha(page, 2)

        est = estado_pagina(page)
        if est in ("completada", "descartada"):
            return est
        if est == "login":
            return "login"
        if Captcha.detectar(page):
            cap.resolver(page); human_pause(1, 2); continue

        try:
            firma = hashlib.md5(texto_pagina(page).encode()).hexdigest()
        except Exception:
            firma = str(random.random())

        respondidos = 0
        for g in leer_grupos(page):
            if responder_grupo(page, g, rsp):
                respondidos += 1
                human_mouse(page)
                human_pause(0.5, 1.4)

        b = boton_avance(page)
        if not b:
            if firma == ultimo and respondidos == 0:
                sin_cambio += 1
                if sin_cambio >= 2:
                    return "atorada"
            human_pause(1.5, 2.5)
            continue
        sin_cambio = 0
        try:
            b.click(timeout=6000)
        except Exception:
            try: b.evaluate("e => e.click()")
            except Exception: return "atorada"
        ultimo = firma
        human_pause(1.2, 2.8)
    return "atorada"


def obtener_lista(page, site):
    for url in site["listas"]:
        if not url:
            continue
        for intento in range(2):
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
                human_pause(2, 4)
                cerrar_modales(page)
                recargar_si_falla_recaptcha(page, 1)
                for sel in site["tarjetas"]:
                    loc = page.locator(sel)
                    if loc.count():
                        return sel, loc.count()
                break
            except Exception:
                if intento == 0:
                    time.sleep(3)
                    continue
    return None, 0


def leer_saldo(page, site):
    for sel in site["saldo"]:
        try:
            for el in visibles(page.locator(sel))[:3]:
                m = re.search(r"([\d.,]+)", el.inner_text(timeout=800) or "")
                if m:
                    return float(m.group(1).replace(",", ""))
        except Exception:
            continue
    m = re.search(r"(?:balance|saldo|wallet|credits?)[^\d$]{0,30}\$?\s?([\d.,]+)",
                  texto_pagina(page))
    if m:
        try:
            return float(m.group(1).replace(",", ""))
        except Exception:
            pass
    return None


# =============================================================================
# 13. ASISTENTE
# =============================================================================

def tutorial():
    title("COMO FUNCIONA")
    say("  Voy en este orden:")
    say("   1. Reviso Python, Chrome y red.")
    say("   2. Creo un perfil de Chrome aislado solo para esto.")
    say("   3. Abro Chrome y TU inicias sesion con Google una vez.")
    say("   4. Guardo la sesion y ya no vuelve a pedirla.")
    say("   5. Entro solo a las encuestas y las contesto.")
    say("   6. Registro cada resultado y tu saldo.")
    say("")
    warn("Durante el paso 3 no cierres la ventana de Chrome.")
    say("")
    if not ask_yes("  ¿Continuamos?", True):
        sys.exit(0)


def paso_captcha(cfg):
    title("PASO 1 de 3 - CAPTCHAS")
    say("  Para resolver captchas solos necesito una llave de 2Captcha")
    say("  (~$1-3 USD por cada 1,000). Si la dejas vacia, los resuelves tu.")
    say("  https://2captcha.com/auth/register", C.CYA)
    say("")
    if cfg.get("captcha_key") and ask_yes("  ¿Conservo la llave guardada?", True):
        return
    key = ask("Pega la llave (ENTER para omitir)")
    cfg["captcha_key"] = key
    ok("Guardada.") if key else warn("Sin llave: captchas manuales.")


def paso_cuenta(cfg):
    title("PASO 2 de 3 - TU CUENTA")
    say("  Usa una cuenta real de ySense con PayPal a tu nombre.")
    say("  El nombre de PayPal debe coincidir con el de la cuenta.")
    say("")
    cfg["email"] = ask("Correo de la cuenta", cfg.get("email", ""))
    if ask_yes("  ¿Guardo la contrasena para rellenarla automaticamente?", True):
        cfg["password"] = ask("Contrasena", cfg.get("password", ""))
    info("En el paso 3 puedes entrar con Google o con correo/contrasena.")


def paso_persona(persona, email):
    title("PASO 3 de 3 - PERFIL DE RESPUESTAS")
    say("  Responder siempre lo mismo evita descartes por incoherencia.")
    say("")
    say(f"  Propuesta: {persona.nombre} {persona.apellido}, {persona.edad} anios,")
    say(f"  {persona.ocupacion}, {persona.ciudad}, {persona.estado}.")
    say("")
    if ask_yes("  ¿La uso tal cual?", True):
        persona.email = email or persona.email
        return persona
    persona.nombre = ask("Nombre", persona.nombre)
    persona.apellido = ask("Apellido", persona.apellido)
    f = ask("Nacimiento (AAAA-MM-DD)", persona.nacimiento_iso())
    m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", f)
    if m:
        persona.anio_nac, persona.mes_nac, persona.dia_nac = int(m.group(1)), int(m.group(2)), int(m.group(3))
        persona.edad = persona.edad_real()
    persona.sexo = ask("Sexo", persona.sexo)
    persona.estado_civil = ask("Estado civil", persona.estado_civil)
    persona.ocupacion = ask("Ocupacion", persona.ocupacion)
    persona.ingreso = ask("Ingreso mensual MXN", persona.ingreso)
    persona.ciudad = ask("Ciudad", persona.ciudad)
    persona.estado = ask("Estado", persona.estado)
    persona.cp = ask("Codigo postal", persona.cp)
    persona.email = email or persona.email
    return persona


def configurar():
    cfg = {**DEFAULT_CONFIG, **cargar_json(CONFIG_FILE, {})}
    banner()
    tutorial()
    paso_captcha(cfg)
    paso_cuenta(cfg)
    persona = paso_persona(cargar_persona(), cfg["email"])
    guardar_json(PERSONA_FILE, asdict(persona))

    title("REVISION")
    say(f"  Panel   : {SITES[cfg['sitio']]['nombre']}")
    say(f"  Cuenta  : {cfg['email'] or '(sin correo)'}")
    say(f"  Captcha : {'2Captcha' if cfg['captcha_key'] else 'manual'}")
    say(f"  Tope    : {cfg['max_encuestas']} por sesion")
    guardar_json(CONFIG_FILE, cfg)
    ok("Configuracion guardada.")
    if not ask_yes("  ¿Arrancamos?", True):
        say("  Luego: python bot_encuestas.py --run", C.D)
        sys.exit(0)
    return cfg


# =============================================================================
# 14. DOCTOR
# =============================================================================

def doctor():
    """Diagnostico completo con reparaciones automaticas. Nunca aborta."""
    title(f"DOCTOR v{VERSION}")
    fallos = 0

    # Python
    if sys.version_info >= (3, 9):
        ok(f"Python {platform.python_version()}")
    else:
        err(f"Python {platform.python_version()} demasiado viejo"); fallos += 1

    # Dependencias
    for mod in ("patchright", "requests"):
        try:
            __import__(mod); ok(f"modulo {mod}")
        except ImportError:
            err(f"falta {mod}"); fallos += 1

    # Chrome
    ch = buscar_chrome()
    ok(f"Chrome: {ch}") if ch else warn("Sin Chrome: se usara Chromium")

    # Perfil
    if perfil_escribible():
        ok(f"Perfil escribible: {PROFILE_DIR}")
    else:
        err("Perfil no escribible"); fallos += 1
    limpiar_bloqueos_perfil()
    ok("Locks del perfil limpiados")

    # Disco
    try:
        libre = shutil.disk_usage(BASE_DIR).free / (1024 ** 3)
        (ok if libre > 1 else warn)(f"Disco libre: {libre:.1f} GB")
    except Exception:
        pass

    # Red
    for etiqueta, url in (("ySense", "https://www.ysense.com/login"),
                          ("reCAPTCHA", "https://www.google.com/recaptcha/api.js")):
        (ok if alcanzable(url) else err)(f"{etiqueta} alcanzable")
        if not alcanzable(url):
            fallos += 1

    # Prueba real de navegador + reCAPTCHA
    say("")
    info("Prueba real de navegador...")
    try:
        from patchright.sync_api import sync_playwright
        cfg = {**DEFAULT_CONFIG, "ventana_visible": False}
        with sync_playwright() as pw:
            ctx = abrir_contexto(pw, os.environ.get("SURVEYBOT_CHANNEL", "chrome"), cfg)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto("https://www.ysense.com/login", wait_until="domcontentloaded", timeout=45000)
            time.sleep(4)
            cuerpo = texto_pagina(page)
            if "sign in" in cuerpo or "iniciar" in cuerpo or "usuario" in cuerpo:
                ok("Pagina de login carga")
            else:
                warn("Pagina de login no reconocida"); fallos += 1
            if any(t in cuerpo for t in FALLO_RECAPTCHA):
                err("reCAPTCHA NO carga en el navegador")
                say("     Revisa VPN/DNS/antivirus. Con 1.1.1.1 suele resolverse.", C.D)
                capturar(page, "doctor-recaptcha")
                fallos += 1
            else:
                ok("reCAPTCHA operativo")
            ctx.close()
    except Exception as e:
        err(f"Fallo el arranque del navegador: {e}")
        log(traceback.format_exc(), "ERROR")
        fallos += 1

    say("")
    if fallos == 0:
        ok("Todo en orden.")
    else:
        warn(f"{fallos} problema(s). Revisa lo marcado con [X].")
        say(f"  Capturas y log en {BASE_DIR}", C.D)
    say("")


# =============================================================================
# 15. LOGIN
# =============================================================================

def asegurar_login(page, cfg):
    site = SITES[cfg["sitio"]]
    url = cfg.get("url_custom") if cfg["sitio"] == "generico" else site["url"]
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
    except Exception as e:
        err(f"No abri {url}: {e}")
        return False
    human_pause(2, 4)
    cerrar_modales(page)
    recargar_si_falla_recaptcha(page, 3)

    if estado_pagina(page) != "login" and "accounts.google.com" not in page.url:
        ok("Sesion activa.")
        return True

    title("INICIA SESION (SOLO ESTA VEZ)")
    say("  1. En Chrome pulsa 'Continue with Google' o usa correo/contrasena.")
    if cfg.get("email") and cfg.get("password"):
        say("     Puedo rellenar correo y contrasena por ti.")
    say("  2. Completa lo que pida Google.")
    say("  3. Cuando veas el panel, vuelve aqui.")
    say("")
    if hay_fallo_recaptcha(page):
        warn("reCAPTCHA no carga: recarga la pagina (F5) antes de intentar.")
    say("")

    if cfg.get("email") and cfg.get("password") and ask_yes(
            "  ¿Relleno correo y contrasena automaticamente?", False):
        try:
            e = primera_visible(page, ["input[type='email']", "input[name*='email']",
                                       "input[id*='email']", "input[type='text']"])
            if e:
                human_type(e, cfg["email"])
                b = primera_visible(page, ["button[type='submit']", "button:has-text('Next')",
                                           "button:has-text('Siguiente')"])
                if b: b.click(timeout=3000)
                human_pause(2, 3)
                p = primera_visible(page, ["input[type='password']"])
                if p:
                    human_type(p, cfg["password"])
                    b2 = primera_visible(page, ["button[type='submit']"])
                    if b2: b2.click(timeout=3000)
                human_pause(3, 5)
        except Exception as e:
            log(f"autollenado: {e}", "WARN")

    input(f"  {C.B}>{C.R} ENTER cuando ya estes dentro del panel... ")
    try:
        page.wait_for_load_state("domcontentloaded", timeout=15000)
    except Exception:
        pass

    for i in range(120):
        if "accounts.google.com" not in page.url and estado_pagina(page) != "login":
            ok("Sesion guardada en el perfil.")
            return True
        if i and i % 20 == 0:
            recargar_si_falla_recaptcha(page, 1)
        time.sleep(1)
    capturar(page, "login-fallido")
    err("Sin sesion. Revisa la captura y reintenta con --login.")
    return False


# =============================================================================
# 16. EJECUCION
# =============================================================================

def lock():
    try:
        if LOCK_FILE.exists():
            pid = int(LOCK_FILE.read_text().strip() or 0)
            if pid and pid != os.getpid():
                if os.name == "nt":
                    vivo = str(pid) in subprocess.run(["tasklist", "/FI", f"PID eq {pid}"],
                                                      capture_output=True, text=True).stdout
                else:
                    try:
                        os.kill(pid, 0); vivo = True
                    except OSError:
                        vivo = False
                if vivo:
                    err(f"Ya hay otro bot corriendo (PID {pid}).")
                    return False
        BASE_DIR.mkdir(parents=True, exist_ok=True)
        LOCK_FILE.write_text(str(os.getpid()))
    except Exception:
        pass
    return True


def unlock():
    try:
        LOCK_FILE.unlink(missing_ok=True)
    except Exception:
        pass


def ejecutar(cfg):
    from patchright.sync_api import sync_playwright

    site = SITES[cfg["sitio"]]
    rsp = Respondedor(cargar_persona())
    cap = Captcha(cfg.get("captcha_key", ""))

    title(f"ACTIVO - {site['nombre']}")
    info(f"Captcha: {'2Captcha' if cap.activo else 'manual'} | tope: {cfg['max_encuestas']}")
    info("Detener: Ctrl+C")
    preflight_red(site["url"])

    completadas = descartadas = 0
    limite = int(cfg["max_encuestas"])
    vistos = cargar_vistos()
    canal = os.environ.get("SURVEYBOT_CHANNEL", "chrome")

    with sync_playwright() as pw:
        try:
            ctx = abrir_contexto(pw, canal, cfg)
        except RuntimeError as e:
            err("No pude abrir Chrome.")
            say(f"  {e}", C.D)
            say("  Corre: python bot_encuestas.py --doctor", C.CYA)
            return

        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        if not asegurar_login(page, cfg):
            ctx.close(); return

        saldo = leer_saldo(page, site)
        if saldo is not None:
            info(f"Saldo: {saldo} {site['moneda']} (minimo {site['minimo']})")

        tanda = 0
        while completadas < limite:
            tanda += 1
            try:
                sel, n = obtener_lista(page, site)
                if not sel or n == 0:
                    warn("Sin encuestas en la lista. Espero 4 min...")
                    time.sleep(240)
                    if tanda > 6:
                        break
                    continue

                info(f"Tanda {tanda}: {n} elementos.")
                loc = page.locator(sel)
                total = min(loc.count(), n)
                for i in range(total):
                    if completadas >= limite:
                        break
                    try:
                        el = loc.nth(i)
                        if not el.is_visible(timeout=1500):
                            continue
                        txt = limpiar_txt(el.inner_text(timeout=1200))
                        clave = hashlib.md5((site["nombre"] + txt + str(i)).encode()).hexdigest()[:16]
                        if clave in vistos:
                            continue

                        antes = set(ctx.pages)
                        t0 = time.time()
                        info(f"[{i+1}/{total}] {txt[:60] or 'encuesta'}")

                        try:
                            el.scroll_into_view_if_needed(timeout=3000)
                            el.click(timeout=6000)
                        except Exception:
                            try: el.evaluate("e => e.click()")
                            except Exception: continue
                        human_pause(2, 4)

                        nuevas = [p for p in ctx.pages if p not in antes]
                        trabajo = nuevas[0] if nuevas else page
                        if trabajo is not page:
                            try: trabajo.wait_for_load_state("domcontentloaded", timeout=20000)
                            except Exception: pass
                        recargar_si_falla_recaptcha(trabajo, 2)

                        res = resolver_encuesta(trabajo, cap, rsp)
                        if res == "completada":
                            completadas += 1; ok(f"COMPLETADA ({completadas}/{limite})")
                        elif res == "descartada":
                            descartadas += 1; warn("Descartada.")
                        elif res == "login":
                            if not asegurar_login(page, cfg): break
                        else:
                            warn("Atorada, la salto.")
                            capturar(trabajo, "atorada")

                        vistos.add(clave); guardar_vistos(vistos)
                        registrar(cfg["sitio"], txt or page.url, res, time.time() - t0)
                        guardar_json(STATE_FILE, {"completadas": completadas,
                                                  "descartadas": descartadas,
                                                  "actualizado": datetime.now().isoformat()})

                        if trabajo is not page:
                            try: trabajo.close()
                            except Exception: pass
                        try: page.bring_to_front()
                        except Exception: pass

                        if completadas and completadas % int(cfg.get("pausa_larga_cada", 5)) == 0:
                            p = cfg.get("pausa_larga", [300, 600])
                            info(f"Descanso de {p[0]}-{p[1]} s...")
                            time.sleep(random.uniform(*p))
                        else:
                            human_pause(*cfg.get("pausa_entre_encuestas", [60, 150]))
                    except Exception as e:
                        log(f"item {i}: {e}\n{traceback.format_exc()}", "ERROR")
                        continue

                try:
                    page.goto(site["url"], wait_until="domcontentloaded", timeout=40000)
                    s2 = leer_saldo(page, site)
                    if s2 is not None:
                        info(f"Saldo: {s2} {site['moneda']}")
                        if s2 >= site["minimo"]:
                            ok(f"Minimo de cobro alcanzado ({site['minimo']}).")
                except Exception:
                    pass
            except KeyboardInterrupt:
                break
            except Exception as e:
                log(f"tanda: {e}\n{traceback.format_exc()}", "ERROR")
                err(f"Fallo de tanda: {e}")
                time.sleep(30)

        ctx.close()

    title("RESUMEN")
    say(f"  Completadas: {completadas}", C.GRN)
    say(f"  Descartadas: {descartadas}", C.YEL)


def consultar_saldo(cfg):
    from patchright.sync_api import sync_playwright
    site = SITES[cfg["sitio"]]
    with sync_playwright() as pw:
        ctx = abrir_contexto(pw, os.environ.get("SURVEYBOT_CHANNEL", "chrome"), cfg)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        if asegurar_login(page, cfg):
            s = leer_saldo(page, site)
            if s is None:
                warn("No pude leer el saldo. Revisalo en la ventana.")
                input("  ENTER para cerrar...")
            else:
                say(f"\n  Saldo: {s} {site['moneda']}", C.B)
                say(f"  Minimo: {site['minimo']} {site['moneda']}")
                ok("Puedes cobrar.") if s >= site["minimo"] else info(
                    f"Faltan {site['minimo'] - s:.2f}.")
        ctx.close()


def solo_login(cfg):
    from patchright.sync_api import sync_playwright
    with sync_playwright() as pw:
        ctx = abrir_contexto(pw, os.environ.get("SURVEYBOT_CHANNEL", "chrome"), cfg)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        if asegurar_login(page, cfg):
            ok("Sesion lista. Puedes cerrar esta ventana.")
            input("  ENTER para cerrar...")
        ctx.close()


# =============================================================================
# 17. MAIN
# =============================================================================

def ayuda():
    banner()
    say("  python bot_encuestas.py                  asistente")
    say("  python bot_encuestas.py --run            arrancar")
    say("  python bot_encuestas.py --doctor         diagnostico y reparacion")
    say("  python bot_encuestas.py --login          solo iniciar sesion")
    say("  python bot_encuestas.py --saldo          ver saldo")
    say("  python bot_encuestas.py --stats          resultados")
    say("  python bot_encuestas.py --fresh-profile  perfil nuevo")
    say("  python bot_encuestas.py --reset          borrar todo")
    say(f"\n  Datos: {BASE_DIR}", C.D)


def reset():
    title("BORRAR TODO")
    if not ask_yes(f"  ¿Borrar {BASE_DIR}?", False):
        return
    shutil.rmtree(BASE_DIR, ignore_errors=True)
    ok("Listo.")


def main():
    try:
        if "--help" in sys.argv or "-h" in sys.argv:
            return ayuda()
        if not python_ok():
            sys.exit(1)
        relanzar_en_venv()
        BASE_DIR.mkdir(parents=True, exist_ok=True)
        instalar_dependencias()

        if "--stats" in sys.argv:
            return mostrar_stats()
        if "--reset" in sys.argv:
            return reset()
        if "--fresh-profile" in sys.argv:
            shutil.rmtree(PROFILE_DIR, ignore_errors=True)
            shutil.rmtree(BASE_DIR / "perfil-respaldo", ignore_errors=True)
            ok("Perfil borrado. Tendras que iniciar sesion de nuevo.")
            if "--login" not in sys.argv and "--run" not in sys.argv:
                return

        os.environ["SURVEYBOT_CHANNEL"] = preparar_navegador()

        if "--doctor" in sys.argv:
            return doctor()

        if any(a in sys.argv for a in ("--run", "--saldo", "--login")):
            cfg = {**DEFAULT_CONFIG, **cargar_json(CONFIG_FILE, {})}
            if not CONFIG_FILE.exists():
                err("Sin configuracion. Corre el asistente primero.")
                sys.exit(1)
            banner()
        else:
            cfg = configurar()

        if not lock():
            sys.exit(1)
        try:
            if "--saldo" in sys.argv:
                consultar_saldo(cfg)
            elif "--login" in sys.argv:
                solo_login(cfg)
            else:
                ejecutar(cfg)
        finally:
            unlock()
    except KeyboardInterrupt:
        warn("Cancelado."); unlock()
    except Exception as e:
        err(f"Error: {e}")
        log(traceback.format_exc(), "FATAL")
        say(f"  Detalle en {LOG_FILE}", C.D)
        say("  Prueba: python bot_encuestas.py --doctor", C.CYA)
        unlock(); sys.exit(1)


if __name__ == "__main__":
    main()