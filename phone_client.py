"""Shared client for browsing a paired phone's files over its TLS listener.

Used by the GTK file browser (omarchy-phone-files) and the FUSE mount
(omarchy-phone-fuse). The service issues a short-lived browse token to the
local client only (POST /api/phone/files/session); the phone's certificate,
which this computer issued, is pinned by fingerprint.
"""

import hashlib
import http.client
import json
import os
import ssl
import threading
import urllib.parse

RUNTIME = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "omarchy-remote")
STATE_FILE = os.path.join(RUNTIME, "state.json")
TOKEN_FILE = os.path.join(RUNTIME, "token")


class PhoneError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def normalize_fp(value):
    return "".join(ch for ch in (value or "").upper() if ch in "0123456789ABCDEF")


def local_request(method, path, payload=None, timeout=20):
    """Call this computer's own service with the bar's local token."""
    with open(STATE_FILE, encoding="utf-8") as handle:
        state = json.load(handle)
    with open(TOKEN_FILE, encoding="utf-8") as handle:
        token = handle.read().strip()
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    connection = http.client.HTTPSConnection(
        state.get("bind") or "127.0.0.1", int(state.get("port") or 8765),
        context=context, timeout=timeout)
    headers = {"X-Token": token}
    body = None
    if payload is not None:
        body = json.dumps(payload)
        headers["Content-Type"] = "application/json"
    connection.request(method, path, body=body, headers=headers)
    response = connection.getresponse()
    data = response.read()
    connection.close()
    try:
        parsed = json.loads(data or b"{}")
    except ValueError:
        parsed = {}
    return response.status, parsed


class PinnedConnection(http.client.HTTPSConnection):
    """HTTPS to the phone, accepting only the certificate the computer issued."""

    def __init__(self, host, port, fingerprint, timeout=20):
        super().__init__(host, port, context=ssl._create_unverified_context(),
                         timeout=timeout)
        self._pin = normalize_fp(fingerprint)

    def connect(self):
        super().connect()
        der = self.sock.getpeercert(binary_form=True) or b""
        actual = hashlib.sha256(der).hexdigest().upper()
        if not self._pin or actual != self._pin:
            self.close()
            raise OSError("Phone certificate does not match the paired fingerprint")


class PhoneClient:
    """Listings and file downloads from one phone's TLS listener."""

    def __init__(self, device_id):
        self.device_id = device_id
        self.session = None
        self.lock = threading.Lock()

    def refresh_session(self):
        try:
            status, data = local_request(
                "POST", "/api/phone/files/session", {"device": self.device_id})
        except (OSError, ValueError) as error:
            raise PhoneError("service", "The remote service is not reachable on this computer.") from error
        if status != 200 or not data.get("host") or not data.get("token"):
            message = data.get("error") or "The phone is not reachable for file browsing."
            if status == 404:
                raise PhoneError("device", "This phone is no longer paired.")
            raise PhoneError("unreachable", message)
        with self.lock:
            self.session = dict(data)
        return self.session

    def _connect(self, timeout=20):
        with self.lock:
            session = dict(self.session) if self.session else None
        if session is None:
            session = self.refresh_session()
        host = session["host"]
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        return PinnedConnection(host, int(session["port"]), session["fingerprint"],
                                timeout=timeout), session["token"]

    def _get(self, path, timeout=20):
        """GET with one session refresh if the phone refused the token."""
        last_error = None
        for attempt in range(2):
            connection, token = self._connect(timeout=timeout)
            try:
                connection.request("GET", path, headers={
                    "X-P2P-Token": token, "Connection": "close"})
                response = connection.getresponse()
                if response.status == 403 and attempt == 0:
                    response.read()
                    connection.close()
                    self.refresh_session()
                    continue
                return connection, response
            except (OSError, http.client.HTTPException) as error:
                last_error = error
                try:
                    connection.close()
                except OSError:
                    pass
                if attempt == 0:
                    # The phone may have restarted its listener on a new port.
                    try:
                        self.refresh_session()
                    except PhoneError:
                        pass
                    continue
                break
        raise PhoneError("unreachable",
                         "Could not reach the phone. Keep Omarchy Remote open on it, then press Refresh.") from last_error

    def list(self, path):
        query = urllib.parse.urlencode({"path": path})
        connection, response = self._get(f"/p2p/fs/list?{query}")
        try:
            raw = response.read()
        finally:
            connection.close()
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            data = {}
        if response.status == 403 and data.get("error") == "permission":
            raise PhoneError("permission",
                             "Allow files access on the phone: open Omarchy Remote and tap "
                             "\"Share phone files\".")
        if response.status != 200:
            code = data.get("error") or ""
            if code in ("denied", "cannot read directory"):
                # Android refuses some system folders (Android/data, ...).
                raise PhoneError("denied", "This folder is not accessible from a computer.")
            raise PhoneError("phone", code or f"Could not list the folder ({response.status}).")
        return data

    def open_download(self, path, timeout=30):
        """Start a download and return (connection, response) for streaming."""
        query = urllib.parse.urlencode({"path": path})
        connection, response = self._get(f"/p2p/fs/get?{query}", timeout=timeout)
        if response.status == 403:
            raw = response.read()
            try:
                data = json.loads(raw or b"{}")
            except ValueError:
                data = {}
            connection.close()
            if data.get("error") == "permission":
                raise PhoneError("permission",
                                 "Allow files access on the phone: open Omarchy Remote and "
                                 "tap \"Share phone files\".")
            raise PhoneError("phone", "The phone refused the download.")
        if response.status != 200:
            connection.close()
            raise PhoneError("phone", f"The phone could not send this file ({response.status}).")
        return connection, response

    def fetch(self, path, target):
        """Download one file to `target` (atomically via a .part file)."""
        connection, response = self.open_download(path)
        expected = response.getheader("Content-Length")
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part")
        written = 0
        try:
            with open(part, "wb") as handle:
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    handle.write(chunk)
                    written += len(chunk)
            if expected is not None and str(written) != str(expected):
                raise PhoneError("phone", "The download was cut short.")
            os.replace(part, target)
            return written
        except (OSError, http.client.HTTPException) as error:
            raise PhoneError("unreachable", "The phone stopped sending this file.") from error
        finally:
            try:
                if part.exists():
                    part.unlink()
            except OSError:
                pass
            try:
                connection.close()
            except OSError:
                pass
