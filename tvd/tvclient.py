"""Samsung Tizen TV client: REST (8001), WSS remote keys (8002), UPnP volume (9197).

Stdlib only. Ported from glass-home tools/tvremote.py. Never writes a token file and
never re-pairs: a refusal raises TVUnauthorized.
"""
from __future__ import annotations

import base64
import json
import os
import re
import socket
import ssl
import struct
import time
import urllib.error
import urllib.request
from typing import Optional


class TVError(Exception):
    pass


class TVUnauthorized(TVError):
    pass


class TVUnreachable(TVError):
    pass


ALLOWED_KEYS = ("POWER", "VOLUP", "VOLDOWN", "MUTE", "PLAY", "PAUSE", "RETURN", "HOME",
                "UP", "DOWN", "LEFT", "RIGHT", "ENTER")
# LAN-only calls: ignore HTTP(S)_PROXY and system proxies.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
RC_SERVICE ="urn:schemas-upnp-org:service:RenderingControl:1"


def key_message(name: str) -> dict:
    if name not in ALLOWED_KEYS:
        raise ValueError("key not allowed: %r" % (name,))
    return {"method": "ms.remote.control", "params": {
        "Cmd": "Click", "DataOfCmd": "KEY_" + name, "Option": "false",
        "TypeOfRemote": "SendRemoteKey"}}


def ws_frame(opcode: int, payload: bytes, mask: bytes) -> bytes:
    """Client-to-server masked frame, FIN set (RFC 6455)."""
    n = len(payload)
    if n < 126:
        header = struct.pack("!BB", 0x80 | opcode, 0x80 | n)
    elif n < 1 << 16:
        header = struct.pack("!BBH", 0x80 | opcode, 0x80 | 126, n)
    else:
        header = struct.pack("!BBQ", 0x80 | opcode, 0x80 | 127, n)
    return header + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload))


def soap_body(action: str, inner: str = "") -> bytes:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
        '<u:%s xmlns:u="%s"><InstanceID>0</InstanceID><Channel>Master</Channel>%s</u:%s>'
        '</s:Body></s:Envelope>' % (action, RC_SERVICE, inner, action)).encode()


def parse_volume(xml: str) -> int:
    m = re.search(r"<CurrentVolume>\s*(\d+)\s*</CurrentVolume>", xml or "")
    if not m:
        raise TVError("no CurrentVolume in response")
    return int(m.group(1))


def check_event(msg: dict) -> bool:
    """True on ms.channel.connect, False on other events; raises TVUnauthorized on refusal."""
    event = msg.get("event")
    if event == "ms.channel.connect":
        return True
    if event in ("ms.channel.unauthorized", "ms.channel.timeOut"):
        raise TVUnauthorized("TV refused the connection (%s)" % event)
    return False


class _WebSocket:
    """Just enough of RFC 6455 for the TV: text frames, ping/pong, close."""

    def __init__(self, ip: str, port: int, path: str, timeout: float):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # the TV presents a self-signed certificate
        try:
            raw = socket.create_connection((ip, port), timeout=timeout)
            self.sock = ctx.wrap_socket(raw, server_hostname=ip)
        except (OSError, ssl.SSLError) as e:
            raise TVUnreachable(str(e))
        self.buf = b""
        try:
            key = base64.b64encode(os.urandom(16)).decode()
            self.sock.sendall((
                "GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (path, ip, port, key)
            ).encode())
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise TVUnreachable("TV closed the connection during the handshake")
                head += chunk
            head, self.buf = head.split(b"\r\n\r\n", 1)
            status = head.split(b"\r\n", 1)[0].decode(errors="replace")
            if " 101 " not in status:
                raise TVUnreachable("WebSocket handshake refused: %s" % status)
        except (OSError, ssl.SSLError) as e:
            self.close()
            raise TVUnreachable(str(e))
        except TVError:
            self.close()
            raise

    def _read(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("TV closed the connection")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send_json(self, obj: dict) -> None:
        self.sock.sendall(ws_frame(0x1, json.dumps(obj).encode(), os.urandom(4)))

    def recv_json(self, deadline: float) -> dict:
        # The TV pings regularly, so a per-read timeout alone never fires: enforce a deadline.
        message = b""
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                raise socket.timeout("deadline passed")
            self.sock.settimeout(remaining)
            b1, b2 = self._read(2)
            fin, opcode, n = b1 & 0x80, b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._read(8))[0]
            mask = self._read(4) if b2 & 0x80 else None
            payload = self._read(n)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x9:
                self.sock.sendall(ws_frame(0xA, payload, os.urandom(4)))
                continue
            if opcode == 0xA:
                continue
            if opcode == 0x8:
                raise ConnectionError("TV closed the connection")
            message += payload
            if fin:
                return json.loads(message.decode("utf-8", errors="replace"))

    def close(self) -> None:
        try:
            self.sock.sendall(ws_frame(0x8, b"", os.urandom(4)))
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


class SamsungTV:
    def __init__(self, ip: str, token: str, client_name: str = "Mac remote",
                 rest_port: int = 8001, ws_port: int = 8002, upnp_port: int = 9197,
                 timeout: float = 4.0):
        self.ip, self.token, self.client_name = ip, token, client_name
        self.rest_port, self.ws_port, self.upnp_port = rest_port, ws_port, upnp_port
        self.timeout = timeout

    def _http(self, method: str, url: str, data: Optional[bytes] = None,
              headers: Optional[dict] = None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
        try:
            with _OPENER.open(req, timeout=self.timeout) as r:
                return r.status, r.read().decode(errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode(errors="replace")
        except (urllib.error.URLError, OSError) as e:  # socket.timeout is an OSError
            raise TVUnreachable(str(e))

    def _rest(self, method: str, path: str):
        return self._http(method, "http://%s:%d%s" % (self.ip, self.rest_port, path))

    def power_state(self) -> str:
        status, body = self._rest("GET", "/api/v2/")
        try:
            return json.loads(body)["device"]["PowerState"]
        except (ValueError, KeyError, TypeError):
            raise TVError("unexpected /api/v2/ response (HTTP %s)" % status)

    def app_status(self, app_id: str) -> Optional[dict]:
        status, body = self._rest("GET", "/api/v2/applications/" + app_id)
        if status == 404:
            return None
        try:
            d = json.loads(body)
            return {"running": bool(d["running"]), "visible": bool(d["visible"])}
        except (ValueError, KeyError, TypeError):
            raise TVError("unexpected app status response (HTTP %s)" % status)

    def _app_call(self, method: str, app_id: str) -> None:
        status, _ = self._rest(method, "/api/v2/applications/" + app_id)
        if status >= 400:
            raise TVError("%s app %s failed (HTTP %s)" % (method, app_id, status))

    def launch(self, app_id: str) -> None:
        self._app_call("POST", app_id)

    def close(self, app_id: str) -> None:
        self._app_call("DELETE", app_id)

    def key(self, name: str) -> None:
        msg = key_message(name)  # validates before any network use
        if not self.token:
            # An empty token makes the TV start a new pairing (an Allow prompt): never do that.
            raise TVUnauthorized("no token")
        cname = base64.b64encode(self.client_name.encode()).decode()
        path = "/api/v2/channels/samsung.remote.control?name=%s&token=%s" % (cname, self.token)
        ws = _WebSocket(self.ip, self.ws_port, path, self.timeout)
        try:
            deadline = time.time() + 10
            try:
                while not check_event(ws.recv_json(deadline)):
                    pass
            except (socket.timeout, ConnectionError, OSError) as e:
                raise TVUnreachable("no ms.channel.connect: %s" % e)
            except ValueError as e:  # non-JSON frame
                raise TVError("unreadable frame from TV: %s" % e)
            try:
                ws.send_json(msg)
            except OSError as e:
                raise TVUnreachable(str(e))
        finally:
            ws.close()

    def _soap(self, action: str, inner: str = "") -> str:
        status, body = self._http(
            "POST", "http://%s:%d/upnp/control/RenderingControl1" % (self.ip, self.upnp_port),
            data=soap_body(action, inner),
            headers={"Content-Type": 'text/xml; charset="utf-8"',
                     "SOAPACTION": '"%s#%s"' % (RC_SERVICE, action)})
        if status != 200:
            raise TVError("UPnP %s failed (HTTP %s)" % (action, status))
        return body

    def get_volume(self) -> int:
        return parse_volume(self._soap("GetVolume"))

    def set_volume(self, level: int) -> None:
        if isinstance(level, bool) or not isinstance(level, int) or not 0 <= level <= 100:
            raise ValueError("volume must be an int 0..100")
        self._soap("SetVolume", "<DesiredVolume>%d</DesiredVolume>" % level)
