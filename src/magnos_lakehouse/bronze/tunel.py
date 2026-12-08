"""Túnel SSH desde Databricks hasta el Postgres de veritas.

Analogía: es un pasillo privado y cifrado. Databricks llama a una puerta local
(127.0.0.1:<puerto>) y todo lo que entra sale por el otro extremo, dentro de
veritas, en 127.0.0.1:5432, que es donde escucha Postgres.

Dos cerraduras protegen el camino:
  1. SSH: usuario 'databricks' con su llave privada; en veritas esa llave solo
     permite abrir túneles hacia 127.0.0.1:5432 (permitopen).
  2. Postgres: rol 'databricks_ro', de solo lectura.

Uso:
    with tunel(host, "databricks", ruta_llave, huella) as puerto:
        con = pg8000.dbapi.connect(host="127.0.0.1", port=puerto, ...)
"""

import base64
import hashlib
import select
import socket
import threading
from contextlib import contextmanager

import paramiko

DESTINO = ("127.0.0.1", 5432)  # Postgres visto desde dentro de veritas


def huella_sha256(transporte: paramiko.Transport) -> str:
    """Huella SHA256 de la llave del servidor, con el mismo formato que muestra ssh."""
    crudo = transporte.get_remote_server_key().asbytes()
    return base64.b64encode(hashlib.sha256(crudo).digest()).decode().rstrip("=")


def _atender(cliente: socket.socket, transporte: paramiko.Transport) -> None:
    """Pasa bytes en ambos sentidos entre una conexión local y el canal SSH."""
    canal = None
    try:
        canal = transporte.open_channel("direct-tcpip", DESTINO, cliente.getpeername())
        while transporte.is_active():
            listos, _, _ = select.select([cliente, canal], [], [], 1.0)
            if cliente in listos:
                datos = cliente.recv(65536)
                if not datos:
                    break
                canal.sendall(datos)
            if canal in listos:
                datos = canal.recv(65536)
                if not datos:
                    break
                cliente.sendall(datos)
    except (OSError, EOFError, paramiko.SSHException):
        pass  # la conexión se cortó: se cierra abajo
    finally:
        if canal is not None:
            canal.close()
        cliente.close()


def _escuchar(servidor: socket.socket, transporte: paramiko.Transport) -> None:
    """Acepta conexiones locales y abre un canal SSH para cada una."""
    while True:
        try:
            cliente, _ = servidor.accept()
        except OSError:
            return  # el servidor local se cerró: fin de la hebra
        threading.Thread(target=_atender, args=(cliente, transporte), daemon=True).start()


@contextmanager
def tunel(host: str, usuario_ssh: str, ruta_llave: str, huella_esperada: str):
    """Abre el túnel, devuelve el puerto local y lo cierra al salir del 'with'."""
    transporte = paramiko.Transport((host, 22))
    servidor = None
    try:
        transporte.get_security_options().key_types = ["ssh-ed25519"]
        transporte.use_compression(True)
        transporte.start_client(timeout=15)

        # Cerradura 0: comprobar que hablamos con veritas y no con un impostor.
        huella = huella_sha256(transporte)
        if huella != huella_esperada:
            raise RuntimeError(f"Huella SSH distinta ({huella}). No se continúa.")

        llave = paramiko.Ed25519Key.from_private_key_file(ruta_llave)
        transporte.auth_publickey(usuario_ssh, llave)
        transporte.set_keepalive(30)

        servidor = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        servidor.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        servidor.bind(("127.0.0.1", 0))  # 0 = el sistema elige un puerto libre
        servidor.listen(5)
        puerto = servidor.getsockname()[1]
        threading.Thread(target=_escuchar, args=(servidor, transporte), daemon=True).start()

        yield puerto
    finally:
        if servidor is not None:
            servidor.close()
        transporte.close()