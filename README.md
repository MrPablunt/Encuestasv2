<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:222b78e92fe3279a9f8a6bffdebb02766e78ea4f109c0ffe03b4834edeb777ff -->

# Encuestasv2 · ySense

Una aplicación para ySense, con consola y panel local. La versión 5 conserva el motor, el navegador, la memoria y la configuración de `ysense_bot.py`. El panel incluye ajustes de sesión, registro, estadísticas y exportación CSV.

## Instalación

Extrae todo el ZIP. Conserva `encuestasbot/` junto a `ysense_bot.py`. Con Python 3.10 o superior, abre una terminal en esa carpeta y ejecuta:

```sh
python -m pip install -r requirements.txt
python -m playwright install chromium
```

Las dependencias directas tienen versiones fijas. El programa no instala paquetes durante la ejecución.

## Primer uso

1. Si todavía no tienes configuración, ejecuta `python ysense_bot.py --wizard`.
2. El bot usa Ollama local por defecto con `qwen2.5:3b`. Con Ollama abierto y el modelo instalado, ejecuta `python ysense_bot.py --auditar-ia`. Usa datos ficticios y no abre encuestas. Las variables `OPENAI_*` permiten configurar otro endpoint.
3. Ejecuta `python ysense_bot.py --panel` y abre el enlace que imprime la consola. El botón de inicio ejecuta **una sesión automática**. Para revisar cada respuesta nueva desde la consola, usa `python ysense_bot.py --confirmar-todas --una-sesion`.

| Comando común | Qué hace |
| --- | --- |
| `python -m encuestasbot run --help` | Lista las opciones de consola. |
| `python -m encuestasbot doctor` | Diagnostica la apertura de una encuesta. |
| `python -m encuestasbot login` | Comprueba la sesión de ySense. |
| `python -m encuestasbot stats` | Muestra las estadísticas locales. |
| `python -m encuestasbot panel` | Inicia el panel local. |

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:e22a1275273fed9a56ab4357df9f77f0895bbf4ace9dd432305bddbfbceb4af9 -->

## Memoria de respuestas

Cuando confirmas una respuesta en la consola, el bot la guarda en `~/.ysense_bot/memoria.json`. Puede reutilizarla al repetir la pregunta y reconoce algunas formas equivalentes de preguntar por el sector de tu empresa, tu nivel de responsabilidad y el número total de empleados. Para reutilizarla en otra redacción, deben coincidir tu perfil y una opción de la lista, sin respuestas confirmadas en conflicto. Las respuestas inferidas no cuentan como confirmaciones. Esto no entrena al modelo ni modifica tu perfil.

## Actualización y datos existentes

<!-- /coderabbit-ai-generated:v1 -->

Conserva `~/.ysense_bot`: ahí se guardan la configuración, las credenciales, el navegador, la memoria, el historial y los registros que usan el panel y la consola. Si ya configuraste `~/.encuestasbot_compartido/persona.json`, ambos lo siguen leyendo; puedes editarlo desde el asistente. Con una fecha de nacimiento válida se calcula la edad; una edad sin fecha se conserva tal como está.

Los antiguos `bot_encuestas.py` y `ysense_bot_mx.py` se retiraron. Sus directorios locales `~/.encuestasbot` y `~/.ysense_bot_mx` no se borran ni migran automáticamente. Si solo usabas una de esas variantes, configura tus datos con `--wizard`. Las estadísticas antiguas, el historial de otros sitios y el proveedor de captcha exclusivo de MX no aparecen en el panel unificado.

## Privacidad y uso

El panel escucha en `127.0.0.1`. El enlace incorpora un token privado; no lo compartas. Los ajustes del panel no muestran credenciales. La contraseña usa Fernet con la clave junto a la configuración: es **ofuscación local**. Quien obtenga ambos archivos puede descifrarla. Los permisos POSIX no sustituyen los controles de acceso de NTFS.

Las respuestas inferidas pueden ser incorrectas. Si configuras un proveedor remoto de IA, el perfil y el historial relacionado pueden enviarse a ese proveedor. Consulta las reglas del servicio antes de automatizar: el proveedor puede rechazar respuestas o suspender cuentas por usos que no permite.

Una tarjeta sin importe visible puede abrirse aunque hayas configurado una recompensa mínima. Los importes desconocidos no se suman al total. El límite cuenta objetivos intentados; el historial distingue sus resultados.

## Pruebas

```sh
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
python -m ruff check .
python -m pytest -q
```

Los formularios y los datos de prueba son ficticios. No acreditan compatibilidad con todas las encuestas ni la calidad de las respuestas del modelo.

## Licencia

El código propio se distribuye con la [EULA de Encuestasv2](EULA.md) para uso personal. Los componentes de terceros conservan sus propias licencias.

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 -->
