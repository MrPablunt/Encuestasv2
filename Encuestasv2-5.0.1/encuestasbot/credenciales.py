"""Clave Fernet para las credenciales locales."""
import os


def _fernet(path, crear=False):
    from cryptography.fernet import Fernet

    if not crear:
        return Fernet(path.read_bytes())
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "wb") as key:
            key.write(Fernet.generate_key())
    return Fernet(path.read_bytes())
