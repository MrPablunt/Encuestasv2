"""Interfaz del panel, servida exclusivamente en el equipo local."""

HTML = r"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Encuestasv2 · ySense</title>
<style>
:root{color-scheme:dark;font-family:system-ui,sans-serif;background:#11141c;color:#eef0f6}
body{max-width:900px;margin:auto;padding:24px}
header,.actions{display:flex;gap:12px;align-items:center;flex-wrap:wrap}
header{justify-content:space-between}
section{padding:16px;margin:12px 0;border:1px solid #3b4254;border-radius:10px;background:#1c2230}
h1,h2{margin:0 0 12px}
h2{font-size:1.15rem}
.summary{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:12px}
.summary div{padding:10px;background:#151a24;border-radius:6px}
.summary dt{color:#c6cbda}
.summary dd{font-size:1.3rem;font-weight:700;margin:0}
.fields{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:12px;margin:12px 0}
label{display:block}
input[type=number]{display:block;width:100%;box-sizing:border-box;margin-top:5px;padding:6px}
button{font:inherit;padding:7px 12px;border:1px solid #505c78;border-radius:6px;background:#293146;color:inherit;cursor:pointer}
button.primary{background:#284b8b}
button:disabled{opacity:.52;cursor:default}
:focus-visible{outline:2px solid #9fc5ff;outline-offset:3px}
pre{white-space:pre-wrap;overflow:auto;max-height:22rem;background:#11141c;padding:10px}
small,#estado{color:#c6cbda}
</style>
</head>
<body>
<header><h1>Encuestasv2 · ySense</h1><span id="version"></span></header>
<p id="estado">Conectando al panel…</p>
<p id="mensaje" role="status"></p>
<section aria-labelledby="titulo-sesion">
<h2 id="titulo-sesion">Sesión</h2>
<div class="actions">
<button id="iniciar" class="primary" disabled>Iniciar sesión automática</button>
<button id="detener" disabled>Detener</button>
<button id="auditar" disabled>Auditar IA</button>
<button id="csv" disabled>Exportar historial</button>
</div>
<dl class="summary">
<div><dt>Completadas</dt><dd id="completadas">—</dd></div>
<div><dt>Descartadas</dt><dd id="descartadas">—</dd></div>
<div><dt>Recompensa registrada (USD)</dt><dd id="ganado_usd">—</dd></div>
<div><dt>Resultados recientes</dt><dd id="resultados_recientes">—</dd></div>
</dl>
</section>
<section aria-labelledby="titulo-ajustes">
<h2 id="titulo-ajustes">Ajustes de sesión</h2>
<form id="ajustes">
<fieldset id="campos" disabled>
<legend>Límites y navegador</legend>
<div class="fields">
<label>Máximo de objetivos<input id="max_surveys" type="number" required min="1" max="200"></label>
<label>Minutos por sesión<input id="max_minutes" type="number" required min="5" max="600"></label>
<label>Recompensa mínima (USD)<input id="min_payout" type="number" required min="0" max="20" step="any"></label>
<label><input id="headless" type="checkbox"> Navegador en segundo plano</label>
<label><input id="priorizar_offerwalls" type="checkbox"> Priorizar offerwalls</label>
</div>
<button>Guardar ajustes</button>
</fieldset>
</form>
<p><small>Para editar el perfil y las credenciales, usa <code>python ysense_bot.py --wizard</code>.</small></p>
</section>
<section aria-labelledby="titulo-registro">
<h2 id="titulo-registro">Registro reciente</h2>
<pre id="registro" tabindex="0"></pre>
</section>
<script>
const G = id => document.getElementById(id);
let token = sessionStorage.getItem('ysense-token') || '';
function leerEnlace() {
  const fragmento = location.hash.slice(1);
  if (fragmento) {
    token = fragmento;
    sessionStorage.setItem('ysense-token', token);
    history.replaceState(null, '', location.pathname);
  }
}
leerEnlace();
let cargado = false, ocupado = false;
const campos = ['max_surveys', 'max_minutes', 'min_payout', 'headless', 'priorizar_offerwalls'];

async function api(ruta, datos) {
  const headers = {Authorization: 'Bearer ' + token};
  if (datos !== undefined) headers['Content-Type'] = 'application/json';
  const respuesta = await fetch(ruta, {headers, method: datos === undefined ? 'GET' : 'POST',
    body: datos === undefined ? undefined : JSON.stringify(datos)});
  if (!respuesta.ok) throw new Error((await respuesta.json()).error);
  return respuesta;
}
async function refrescar() {
  if (!token || ocupado) return;
  ocupado = true;
  try {
    const [estado, registro] = await Promise.all([
      api('/api/estado').then(r => r.json()), api('/api/registro').then(r => r.json())
    ]);
    G('version').textContent = 'v' + estado.version;
    G('estado').textContent = estado.activo
      ? (estado.deteniendo ? 'Deteniendo…' : estado.accion === 'auditoria' ? 'Auditando IA…' : 'Sesión en curso')
      : (estado.configurado ? 'Listo para iniciar' : 'Configura el bot primero con --wizard');
    for (const [id, valor] of Object.entries(estado.estadisticas)) G(id).textContent = valor;
    if (G('registro').textContent !== registro.texto) G('registro').textContent = registro.texto;
    if (!cargado) {
      for (const id of campos) {
        const el = G(id);
        if (el.type === 'checkbox') el.checked = Boolean(estado.ajustes[id]);
        else el.value = estado.ajustes[id] ?? '';
      }
      cargado = true;
    }
    if (estado.mensaje !== ultimoMensaje) {
      ultimoMensaje = estado.mensaje;
      if (ultimoMensaje) G('mensaje').textContent = ultimoMensaje;
    }
    G('iniciar').disabled = estado.activo || !estado.configurado;
    G('detener').disabled = !estado.activo || estado.deteniendo;
    G('auditar').disabled = estado.activo;
    G('csv').disabled = false;
    G('campos').disabled = estado.activo || !estado.configurado;
  } catch (e) {
    G('estado').textContent = e.message || 'No se pudo conectar con el panel.';
  } finally {
    ocupado = false;
  }
}
let ultimoMensaje = '';
async function accion(ruta, datos = {}) {
  try {
    await api('/api/' + ruta, datos);
    G('mensaje').textContent = ruta === 'ajustes' ? 'Ajustes guardados.' : 'Solicitud recibida.';
    await refrescar();
  } catch (e) { G('mensaje').textContent = e.message; }
}
G('iniciar').onclick = () => accion('iniciar');
G('detener').onclick = () => accion('detener');
G('auditar').onclick = () => accion('auditar');
G('ajustes').onsubmit = e => {
  e.preventDefault();
  accion('ajustes', Object.fromEntries(campos.map(id => {
    const el = G(id);
    return [id, el.type === 'checkbox' ? el.checked : el.valueAsNumber];
  })));
};
G('csv').onclick = async () => {
  try {
    const url = URL.createObjectURL(await (await api('/api/historial')).blob());
    const a = document.createElement('a'); a.href = url; a.download = 'ysense_historial.csv'; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (e) { G('mensaje').textContent = e.message; }
};
if (!token) G('estado').textContent = 'Abre el enlace del panel que aparece en la consola.';
else refrescar();
window.addEventListener('hashchange', () => { leerEnlace(); refrescar(); });
setInterval(refrescar, 2000);
</script>
</body>
</html>"""
