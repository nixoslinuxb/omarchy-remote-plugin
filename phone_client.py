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
import shutil
import ssl
import threading
import urllib.parse

# A download from a paired phone may never eat the last bytes of this
# computer's disk: the part file is bounded by what the listing promised and
# by the free space left with this much reserve.
RESERVE_BYTES = 512 * 1024 * 1024


def free_bytes(path):
    try:
        return shutil.disk_usage(str(path)).free
    except OSError:
        return 0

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
        self.permission_checked = False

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

    def _get(self, path, timeout=20, offset=0):
        """GET with one session refresh if the phone refused the token."""
        last_error = None
        for attempt in range(2):
            connection, token = self._connect(timeout=timeout)
            headers = {"X-P2P-Token": token, "Connection": "close"}
            if offset:
                headers["Range"] = f"bytes={int(offset)}-"
            try:
                connection.request("GET", path, headers=headers)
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

    def open_download(self, path, offset=0, timeout=30):
        """Start a download at `offset`, returning (connection, response, start).

        `start` is where the body begins: `offset` when the phone honoured the
        Range request, 0 when it sent the whole file again.
        """
        query = urllib.parse.urlencode({"path": path})
        connection, response = self._get(f"/p2p/fs/get?{query}", timeout=timeout,
                                         offset=offset)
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
        if response.status == 206:
            content_range = response.getheader("Content-Range") or ""
            start = 0
            if content_range.startswith("bytes "):
                first = content_range[6:].split("-")[0].strip()
                if first.isdigit():
                    start = int(first)
            return connection, response, start
        if response.status != 200:
            connection.close()
            if response.status == 416:
                raise PhoneError("phone", "The file is no longer that long on the phone.")
            raise PhoneError("phone", f"The phone could not send this file ({response.status}).")
        return connection, response, 0

    def _action(self, path, params=None, body=None, length=None, timeout=30):
        """One mutating request; returns the decoded JSON reply."""
        query = urllib.parse.urlencode(params or {})
        target = "/p2p/fs/" + path + (("?" + query) if query else "")
        last_error = None
        for attempt in range(2):
            connection, token = self._connect(timeout=timeout)
            try:
                headers = {"X-P2P-Token": token, "Connection": "close"}
                if body is not None:
                    headers["Content-Length"] = str(length if length is not None else len(body))
                connection.request("POST", target, body=body, headers=headers)
                response = connection.getresponse()
                raw = response.read()
                status = response.status
                connection.close()
            except (OSError, http.client.HTTPException) as error:
                last_error = error
                try:
                    connection.close()
                except OSError:
                    pass
                if attempt == 0:
                    try:
                        self.refresh_session()
                    except PhoneError:
                        pass
                    continue
                break
            try:
                data = json.loads(raw or b"{}")
            except ValueError:
                data = {}
            if status == 403 and data.get("error") == "permission":
                raise PhoneError("permission",
                                 "Allow files access on the phone: open Omarchy Remote and "
                                 "tap \"Share phone files\".")
            if status == 403 and attempt == 0:
                self.refresh_session()
                continue
            if status != 200:
                code = data.get("error") or f"HTTP {status}"
                if code == "denied":
                    raise PhoneError("denied", "This folder is not accessible from a computer.")
                if code == "exists":
                    raise PhoneError("phone", "That item already exists on the phone.")
                if code == "not empty":
                    raise PhoneError("phone", "The folder on the phone is not empty.")
                if code == "not found":
                    raise PhoneError("notfound", "Not found on the phone.")
                raise PhoneError("phone", f"The phone refused the change: {code}.")
            return data
        if last_error is not None and "permission" not in str(last_error):
            try:
                self.list("")
            except PhoneError as error:
                if error.code == "permission":
                    raise
            except OSError:
                pass
        raise PhoneError("unreachable", "Could not reach the phone. Keep Omarchy Remote open on it.") from last_error

    def put_file(self, path, local_path):
        """Copy one local file to the phone at relative `path` (atomic)."""
        local = str(local_path)
        length = os.path.getsize(local)
        if not self.permission_checked:
            # Surface a missing all-files grant before streaming the body.
            self.list("")
            self.permission_checked = True
        last_error = None
        for attempt in range(2):
            connection, token = self._connect(timeout=60)
            try:
                with open(local, "rb") as handle:
                    connection.request(
                        "POST", "/p2p/fs/put?" + urllib.parse.urlencode({"path": path}),
                        body=handle, headers={
                            "X-P2P-Token": token, "Content-Length": str(length),
                            "Connection": "close"})
                    response = connection.getresponse()
                    raw = response.read()
                    status = response.status
                connection.close()
            except (OSError, http.client.HTTPException) as error:
                last_error = error
                try:
                    connection.close()
                except OSError:
                    pass
                if attempt == 0:
                    try:
                        self.refresh_session()
                    except PhoneError:
                        pass
                    continue
                break
            try:
                data = json.loads(raw or b"{}")
            except ValueError:
                data = {}
            if status == 403 and data.get("error") == "permission":
                raise PhoneError("permission",
                                 "Allow files access on the phone: open Omarchy Remote and "
                                 "tap \"Share phone files\".")
            if status == 403 and attempt == 0:
                self.refresh_session()
                continue
            if status != 200:
                code = data.get("error") or f"HTTP {status}"
                if code == "denied":
                    raise PhoneError("denied", "This folder is not accessible from a computer.")
                raise PhoneError("phone", f"The phone refused {os.path.basename(local)}: {code}.")
            return int(data.get("size") or length)
        self.permission_checked = False
        try:
            self.list("")
            self.permission_checked = True
        except PhoneError as error:
            if error.code == "permission":
                raise
        except OSError:
            pass
        raise PhoneError("unreachable", "The phone stopped accepting the file.") from last_error

    def write_chunk(self, path, offset, data, truncate=False, timeout=30):
        """Writes a chunk at an offset (used by the FUSE mount)."""
        params = {"path": path, "offset": str(int(offset)),
                  "truncate": "1" if truncate else "0"}
        return self._action("write", params, body=data, length=len(data), timeout=timeout)

    def truncate(self, path, size):
        return self._action("truncate", {"path": path, "size": str(int(size))})

    def mkdir(self, path):
        return self._action("mkdir", {"path": path})

    def create(self, path, directory=False):
        if directory:
            return self._action("mkdir", {"path": path})
        # An empty write with truncate creates the file on the phone.
        return self.write_chunk(path, 0, b"", truncate=True)

    def rename(self, source, target):
        return self._action("rename", {"from": source, "to": target})

    def delete(self, path, directory=False):
        return self._action("delete", {"path": path, "dir": "1" if directory else "0"})

    def fetch(self, path, target, offset=0, limit=None):
        """Download one file to `target` (atomically via a .part file).

        With `offset` > 0 an existing `.part` file is resumed from that many
        bytes when the phone honours Range; otherwise it starts over. The
        number of bytes written is bounded by `limit` (the size the listing
        promised, when known) and by the free space on this computer.
        """
        connection, response, start = self.open_download(path, offset=offset)
        content_length = response.getheader("Content-Length")
        expected = int(content_length) if content_length and content_length.isdigit() else None
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part")
        written = 0
        try:
            if start > 0 and part.exists() and part.stat().st_size >= start:
                mode = "r+b"
            else:
                mode = "wb"
                start = 0
            if limit is not None and start > limit:
                mode = "wb"
                start = 0
            size_cap = limit if limit is not None else (
                start + expected if expected is not None else None)
            with open(part, mode) as handle:
                handle.seek(start)
                handle.truncate(start)
                handle.flush()
                # Measured at the actual local write position after settling
                # the partial, so a phone that sends an unexpected Range start
                # cannot raise the ceiling above the real free-space budget.
                disk_cap = start + max(0, free_bytes(target.parent) - RESERVE_BYTES)
                written = start
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    written += len(chunk)
                    if size_cap is not None and written > size_cap:
                        raise PhoneError("phone", "The phone sent more data than expected.")
                    if written > disk_cap:
                        raise PhoneError("disk", "Not enough free space on this computer for this file.")
                    handle.write(chunk)
                handle.truncate(written)
            if expected is not None and ((written - start) if start else written) != expected:
                raise PhoneError("phone", "The download was cut short.")
            if limit is not None and written != limit:
                raise PhoneError("phone", "The download size does not match the file listing.")
            os.replace(part, target)
            return written
        except (OSError, http.client.HTTPException) as error:
            raise PhoneError("unreachable", "The phone stopped sending this file.") from error
        finally:
            try:
                connection.close()
            except OSError:
                pass
