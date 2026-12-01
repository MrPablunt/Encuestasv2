"""Punto de entrada común para ySense."""

import argparse
import importlib
import sys

COMANDOS = {
    "run": ("ysense_bot", []),
    "doctor": ("ysense_bot", ["--diagnostico"]),
    "login": ("ysense_bot", ["--login"]),
    "stats": ("ysense_bot", ["--stats"]),
    "panel": ("ysense_bot", ["--panel"]),
}

AYUDA = {
    "run": "ejecuta el bot",
    "doctor": "diagnostica la apertura de encuestas",
    "login": "comprueba la sesión de ySense",
    "stats": "muestra las estadísticas del bot",
    "panel": "abre el panel local",
}


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python -m encuestasbot",
        epilog="Pasa los argumentos del bot tras el subcomando; por ejemplo: run --help.",
    )
    parser.add_argument("comando", choices=COMANDOS, help="; ".join(f"{k}: {v}" for k, v in AYUDA.items()))
    parser.add_argument("opciones", nargs=argparse.REMAINDER, metavar="opciones")
    args = parser.parse_args(argv)
    modulo, argumentos = COMANDOS[args.comando]
    programa = importlib.import_module(modulo)
    anterior = sys.argv
    try:
        sys.argv = [programa.__file__, *argumentos, *args.opciones]
        return programa.main()
    finally:
        sys.argv = anterior
