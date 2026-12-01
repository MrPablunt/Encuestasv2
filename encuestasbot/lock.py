"""Bloqueo de sesión compartido por consola y panel."""

import os


def _pid_activo(pid):
    if not 0 < pid <= 0x7FFFFFFF:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        abrir = kernel.OpenProcess
        abrir.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        abrir.restype = wintypes.HANDLE
        cerrar = kernel.CloseHandle
        cerrar.argtypes = (wintypes.HANDLE,)
        handle = abrir(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if handle:
            cerrar(handle)
            return True
        return ctypes.get_last_error() != 87  # Otros errores no prueban que el PID haya desaparecido.
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


class Bloqueo:
    def __init__(self):
        self._archivo = self._marca = None

    def adquirir(self, marca):
        marca.parent.mkdir(parents=True, exist_ok=True)
        # El archivo de bloqueo del sistema permanece en disco: no debe recrearse
        # mientras otro proceso pueda mantener un descriptor sobre él.
        archivo = marca.with_name(marca.name + ".guard").open("a+b")
        try:
            if os.name == "nt":
                import msvcrt

                archivo.seek(0)
                msvcrt.locking(archivo.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(archivo, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            archivo.close()
            return False

        adquirido = False
        try:
            if marca.exists():
                raw = marca.read_text(encoding="utf-8").strip()
                # Un proceso de una versión anterior puede estar escribiendo el PID.
                if not 0 < len(raw) <= 10 or not raw.isascii() or not raw.isdecimal() or _pid_activo(int(raw)):
                    return False
                marca.unlink()
            with marca.open("x", encoding="utf-8") as f:
                f.write(str(os.getpid()))
            self._archivo, self._marca = archivo, marca
            adquirido = True
            return True
        except FileExistsError:
            return False
        finally:
            if not adquirido:
                archivo.close()

    def liberar(self):
        archivo, marca = self._archivo, self._marca
        if archivo is not None:
            self._archivo = self._marca = None
            try:
                marca.unlink(missing_ok=True)
            finally:
                archivo.close()
