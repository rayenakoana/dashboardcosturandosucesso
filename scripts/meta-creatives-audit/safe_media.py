"""Transporte de imagens Meta: HTTPS com IP público fixado, sem credenciais."""
import http.client
import ipaddress
import socket
import ssl
import time
from urllib.parse import urlsplit, urljoin

ALLOWED_SUFFIXES = ("fbcdn.net", "cdninstagram.com", "fbsbx.com")
ALLOWED_EXACT = ("facebook.com", "www.facebook.com")
MIMES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 25_000_000

def validate_target(url):
    p = urlsplit(url)
    host = (p.hostname or "").lower()
    if (p.scheme != "https" or p.username or p.password
            or p.port not in (None, 443)
            or not (host in ALLOWED_EXACT or any(
                host == d or host.endswith("." + d) for d in ALLOWED_SUFFIXES))):
        raise ValueError("Destino de mídia não autorizado")
    return p, host

def public_addresses(host):
    values = list(dict.fromkeys(row[4][0] for row in
        socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)))
    if not values:
        raise ValueError("DNS vazio")
    for value in values:
        ip = ipaddress.ip_address(value)
        if not ip.is_global or ip.is_multicast:
            raise ValueError("IP não público")
    return sorted(values, key=lambda v: ":" in v)

class PinnedHTTPS(http.client.HTTPSConnection):
    def connect(self):
        ips = public_addresses(self.host)
        for ip in ips[:3]:
            raw = None
            try:
                raw = socket.create_connection((ip, 443), timeout=self.timeout)
                self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
                return
            except OSError:
                if raw:
                    raw.close()
        raise ConnectionError("Conexão de mídia indisponível")

def download(url, max_bytes=MAX_BYTES, timeout=15, budget=None):
    """Retorna bytes e MIME. Nunca segue destino sem validar antes de conectar."""
    deadline = time.monotonic() + timeout
    for hop in range(4):
        p, host = validate_target(url)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Tempo de mídia excedido")
        if budget:
            budget()
        conn = PinnedHTTPS(host, port=443, timeout=min(remaining, 8),
                           context=ssl.create_default_context())
        try:
            path = p.path or "/"
            if p.query:
                path += "?" + p.query
            conn.request("GET", path, headers={"Accept": "image/*"})
            with conn.getresponse() as response:
                if response.status in (301, 302, 303, 307, 308):
                    location = response.getheader("Location")
                    if not location or hop == 3:
                        raise ValueError("Redirecionamento inválido")
                    url = urljoin(url, location)
                    continue
                if response.status != 200:
                    raise ValueError("HTTP mídia " + str(response.status))
                mime = response.getheader("Content-Type", "").split(";")[0].strip().lower()
                if mime not in MIMES:
                    raise ValueError("MIME não permitido")
                length = response.getheader("Content-Length")
                if length and int(length) > max_bytes:
                    raise ValueError("Imagem excede limite")
                data = bytearray()
                while True:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Tempo de mídia excedido")
                    chunk = response.read(min(65536, max_bytes + 1 - len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) > max_bytes:
                        raise ValueError("Imagem excede limite")
                return bytes(data), mime
        finally:
            conn.close()
    raise ValueError("Redirecionamentos excedidos")
