"""OBS Studio control over obs-websocket v5 on the loopback interface.

OBS 28+ ships the obs-websocket server itself (Tools → WebSocket Server
Settings); it listens on 127.0.0.1:4455 with a password. This module is a
small RFC 6455 WebSocket client plus the obs-websocket v5 request/response
protocol: authenticate, read the live state (stream/record/virtual-cam, scene,
sources, audio inputs, transitions, stats) and send control requests.

No third-party package is needed. Everything stays on this computer: the
socket only connects to the loopback address and the password is read from
OBS's own plugin config (or the plugin settings override).
"""

import base64
import hashlib
import json
import os
import secrets
import socket
import struct
import threading
import time
import urllib.parse


DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 4455
CONNECT_TIMEOUT = 1.5
IO_TIMEOUT = 4.0

# Late-bound from the service so the module can look up settings.
load_settings = None
_set_pref = None


def obs_config_path():
    """OBS's own obs-websocket config (port, password, server switch)."""
    override = os.environ.get("OBS_WEBSOCKET_CONFIG")
    if override:
        return override
    config_home = os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config"))
    return os.path.join(config_home, "obs-studio", "plugin_config",
                        "obs-websocket", "config.json")


def settings_key(settings):
    """The plugin (computer) preference: obs.control must be enabled first."""
    if not isinstance(settings, dict):
        return False
    obs = settings.get("obs")
    if isinstance(obs, dict):
        return bool(obs.get("enabled", False))
    return False


def obs_configured():
    """True when the computer allowed OBS control (omarchy-remote obs on)."""
    try:
        return settings_key(load_settings() if load_settings else {})
    except (OSError, ValueError, TypeError):
        return False


def ensure_obs_websocket_enabled():
    """Turns OBS's WebSocket server on and creates a password if it has none.

    OBS reads this file when it starts, so the change takes effect on the next
    start (or right away if OBS is already configured that way). Returns
    (changed, error); the user's port, password and other keys are kept.
    """
    path = obs_config_path()
    data = {}
    try:
        with open(path, encoding="utf-8") as handle:
            parsed = json.load(handle)
        if isinstance(parsed, dict):
            data = parsed
    except (OSError, ValueError):
        data = {}
    changed = not data.get("server_enabled", False)
    data["server_enabled"] = True
    if not data.get("server_password"):
        data["server_password"] = secrets.token_urlsafe(16)
        changed = True
    if not data.get("server_port"):
        data["server_port"] = DEFAULT_PORT
        changed = True
    data.setdefault("auth_required", True)
    data.setdefault("alerts_enabled", False)
    data.setdefault("first_load", False)
    if not changed and os.path.exists(path):
        return False, ""
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
            handle.write("\n")
        os.replace(tmp, path)
    except OSError as error:
        return False, str(error)
    return True, ""


def read_obs_config():
    """Port, password and server switch from OBS's obs-websocket config."""
    path = obs_config_path()
    data = {}
    try:
        with open(path, encoding="utf-8") as handle:
            parsed = json.load(handle)
        if isinstance(parsed, dict):
            data = parsed
    except (OSError, ValueError):
        data = {}
    port = data.get("server_port")
    try:
        port = int(port) if port else DEFAULT_PORT
    except (TypeError, ValueError):
        port = DEFAULT_PORT
    result = {
        "host": DEFAULT_HOST,
        "port": port,
        "password": str(data.get("server_password") or ""),
        "authRequired": bool(data.get("auth_required", bool(data.get("server_password")))),
        "serverEnabled": bool(data.get("server_enabled", False)),
        "configFound": bool(data),
    }
    # Optional plugin-level override (settings.json → "obs"): port/password/host.
    try:
        settings = load_settings() if load_settings else {}
    except (OSError, ValueError, TypeError):
        settings = {}
    override = settings.get("obs") if isinstance(settings, dict) else None
    if isinstance(override, dict):
        if override.get("port"):
            try:
                result["port"] = int(override["port"])
            except (TypeError, ValueError):
                pass
        if override.get("host"):
            result["host"] = str(override["host"])
        if override.get("password") is not None:
            result["password"] = str(override["password"])
    return result


# --------------------------------------------------------------------------
# RFC 6455 websocket framing (client side)
# --------------------------------------------------------------------------

def ws_accept_key(key):
    raw = (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")
    return base64.b64encode(hashlib.sha1(raw).digest()).decode("ascii")


def ws_frame(payload, opcode=0x1, mask_key=None):
    """One masked client frame (text by default, or pong/close)."""
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    data = bytearray([0x80 | (opcode & 0x0F)])
    length = len(payload)
    if length < 126:
        data.append(0x80 | length)
    elif length <= 0xFFFF:
        data.append(0x80 | 126)
        data += struct.pack("!H", length)
    else:
        data.append(0x80 | 127)
        data += struct.pack("!Q", length)
    key = mask_key or secrets.token_bytes(4)
    data += key
    data += bytes(byte ^ key[index % 4] for index, byte in enumerate(payload))
    return bytes(data)


def ws_server_frame(payload, opcode=0x1):
    """An unmasked server frame (used by the test fake OBS server)."""
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    data = bytearray([0x80 | (opcode & 0x0F)])
    length = len(payload)
    if length < 126:
        data.append(length)
    elif length <= 0xFFFF:
        data.append(126)
        data += struct.pack("!H", length)
    else:
        data.append(127)
        data += struct.pack("!Q", length)
    return bytes(data) + payload


def ws_read_exact(sock, count):
    data = bytearray()
    while len(data) < count:
        piece = sock.recv(count - len(data))
        if not piece:
            raise ConnectionError("websocket closed")
        data += piece
    return bytes(data)


def ws_read_frame(sock):
    """Reads one complete message (handles fragmented frames) as (opcode, bytes)."""
    message = bytearray()
    message_opcode = None
    while True:
        head = ws_read_exact(sock, 2)
        fin = bool(head[0] & 0x80)
        opcode = head[0] & 0x0F
        masked = bool(head[1] & 0x80)
        length = head[1] & 0x7F
        if length == 126:
            length = struct.unpack("!H", ws_read_exact(sock, 2))[0]
        elif length == 127:
            length = struct.unpack("!Q", ws_read_exact(sock, 8))[0]
        if length > 16 * 1024 * 1024:
            raise ValueError("websocket frame too large")
        mask = ws_read_exact(sock, 4) if masked else None
        payload = ws_read_exact(sock, length) if length else b""
        if mask:
            payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        if opcode in (0x8, 0x9, 0xA):
            # Control frames are never fragmented.
            return opcode, payload
        if opcode != 0:
            message_opcode = opcode
        if fin:
            return message_opcode or 0x1, bytes(message) + payload
        message += payload


# --------------------------------------------------------------------------
# obs-websocket v5 protocol helpers
# --------------------------------------------------------------------------

def obs_auth_response(password, salt, challenge):
    """obs-websocket v5 authentication string for Identify."""
    secret = base64.b64encode(hashlib.sha256((password + salt).encode("utf-8")).digest())
    return base64.b64encode(
        hashlib.sha256(secret + challenge.encode("ascii")).digest()).decode("ascii")


def obs_hello_auth(hello, password):
    """The Identify authentication field for a Hello message, or ''."""
    auth = (hello or {}).get("authentication")
    if not isinstance(auth, dict):
        return ""
    salt = str(auth.get("salt") or "")
    challenge = str(auth.get("challenge") or "")
    if not salt or not challenge:
        return ""
    return obs_auth_response(password or "", salt, challenge)


class ObsError(Exception):
    """A request or connection failure from OBS."""


class _PrefixedSocket:
    """A socket with bytes already read past the HTTP handshake served first."""

    def __init__(self, sock, prefix=b""):
        self._sock = sock
        self._prefix = bytearray(prefix)

    def recv(self, count):
        if self._prefix:
            piece = bytes(self._prefix[:count])
            del self._prefix[:len(piece)]
            return piece
        return self._sock.recv(count)

    def sendall(self, data):
        return self._sock.sendall(data)

    def close(self):
        return self._sock.close()


class ObsClient:
    """A persistent obs-websocket v5 connection with request/response."""

    def __init__(self, host=DEFAULT_HOST, port=DEFAULT_PORT, password=""):
        self.host = host
        self.port = int(port)
        self.password = password
        self.sock = None
        self.send_lock = threading.Lock()
        self.reader = None
        self.pending = {}
        self.pending_lock = threading.Lock()
        self.alive = False
        self.last_error = ""

    # -- connection ---------------------------------------------------------

    def connect(self):
        sock = socket.create_connection((self.host, self.port), timeout=CONNECT_TIMEOUT)
        sock.settimeout(IO_TIMEOUT)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        request = (
            f"GET / HTTP/1.1\r\nHost: {self.host}:{self.port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        sock.sendall(request)
        response = b""
        while b"\r\n\r\n" not in response:
            piece = sock.recv(1024)
            if not piece:
                sock.close()
                raise ObsError("OBS closed the connection during the handshake")
            response += piece
            if len(response) > 16384:
                sock.close()
                raise ObsError("bad websocket handshake")
        head, rest = response.split(b"\r\n\r\n", 1)
        lines = head.decode("latin-1").split("\r\n")
        if "101" not in (lines[0] if lines else ""):
            sock.close()
            raise ObsError("OBS WebSocket refused the upgrade (HTTP %s)" %
                           (lines[0] if lines else "?"))
        expected = ws_accept_key(key)
        accept = ""
        for line in lines[1:]:
            if line.lower().startswith("sec-websocket-accept:"):
                accept = line.split(":", 1)[1].strip()
        if accept != expected:
            sock.close()
            raise ObsError("bad websocket accept key")
        sock = _PrefixedSocket(sock, rest)
        self.sock = sock
        self.alive = True
        # Hello must be the first message.
        hello = self._recv_message_raw(sock)
        if hello is None or hello.get("op") != 0:
            self.alive = False
            sock.close()
            raise ObsError("OBS did not send Hello")
        hello_data = hello.get("d") or {}
        identify = {"rpcVersion": 1, "eventSubscriptions": 0}
        auth = obs_hello_auth(hello_data, self.password)
        if hello_data.get("authentication"):
            if not self.password:
                self.alive = False
                self.sock = None
                sock.close()
                raise ObsError("OBS requires a password (none in its config)")
            identify["authentication"] = auth
        self._send_json({"op": 1, "d": identify})
        deadline = time.monotonic() + IO_TIMEOUT
        while time.monotonic() < deadline:
            message = self._recv_message_raw(sock)
            if message is None:
                break
            if message.get("op") == 2:
                # Identified.
                self.reader = threading.Thread(target=self._read_loop, args=(sock,),
                                               daemon=True, name="obs-reader")
                self.reader.start()
                return True
            if message.get("op") == 7 and not (message.get("d") or {}).get(
                    "requestStatus", {}).get("result", True):
                self.alive = False
                self.sock = None
                sock.close()
                raise ObsError("OBS authentication failed (check the WebSocket password)")
        self.alive = False
        self.sock = None
        try:
            sock.close()
        except OSError:
            pass
        raise ObsError("OBS did not confirm Identify (wrong password?)")

    def _recv_message_raw(self, sock):
        while True:
            opcode, payload = ws_read_frame(sock)
            if opcode == 0x9:
                self._send_json_frame(ws_frame(payload, opcode=0xA))
                continue
            if opcode == 0x8:
                return None
            if opcode == 0xA:
                continue
            return json.loads(payload.decode("utf-8") or "{}")

    def _send_json_frame(self, data):
        with self.send_lock:
            if not self.sock:
                raise ObsError("not connected")
            self.sock.sendall(data)

    def _send_json(self, message):
        self._send_json_frame(ws_frame(json.dumps(message, separators=(",", ":"))))

    def _read_loop(self, sock):
        try:
            while self.alive:
                opcode, payload = ws_read_frame(sock)
                if opcode == 0x9:
                    self._send_json_frame(ws_frame(payload, opcode=0xA))
                    continue
                if opcode == 0x8:
                    break
                if opcode not in (0x1, 0x2):
                    continue
                message = json.loads(payload.decode("utf-8") or "{}")
                if message.get("op") == 7:
                    data = message.get("d") or {}
                    request_id = data.get("requestId") or ""
                    with self.pending_lock:
                        waiter = self.pending.pop(request_id, None)
                    if waiter is not None:
                        waiter["response"] = data
                        waiter["event"].set()
        except (OSError, ValueError, ObsError):
            pass
        finally:
            self.alive = False
            try:
                sock.close()
            except OSError:
                pass
            with self.pending_lock:
                for waiter in self.pending.values():
                    waiter["event"].set()
                self.pending.clear()

    # -- requests -----------------------------------------------------------

    def request(self, request_type, request_data=None, timeout=IO_TIMEOUT):
        """Sends one obs-websocket request and returns its responseData dict.

        Raises ObsError when the request fails or the connection is gone.
        """
        if not self.alive or not self.sock:
            raise ObsError(self.last_error or "OBS is not connected")
        request_id = secrets.token_hex(8)
        waiter = {"event": threading.Event(), "response": None}
        with self.pending_lock:
            self.pending[request_id] = waiter
        message = {"op": 6, "d": {"requestType": request_type,
                                  "requestId": request_id}}
        if request_data:
            message["d"]["requestData"] = request_data
        try:
            self._send_json(message)
        except OSError as error:
            with self.pending_lock:
                self.pending.pop(request_id, None)
            self.alive = False
            raise ObsError(f"OBS connection lost: {error}")
        if not waiter["event"].wait(timeout):
            with self.pending_lock:
                self.pending.pop(request_id, None)
            raise ObsError(f"OBS did not answer {request_type}")
        data = waiter["response"]
        if data is None:
            raise ObsError("OBS connection closed")
        status = data.get("requestStatus") or {}
        if not status.get("result", False):
            code = status.get("code")
            comment = status.get("comment") or ""
            raise ObsError(f"{request_type} failed ({code}) {comment}".strip())
        return data.get("responseData") or {}

    def close(self):
        self.alive = False
        sock, self.sock = self.sock, None
        if sock is not None:
            try:
                sock.sendall(ws_frame(b"", opcode=0x8))
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass


# --------------------------------------------------------------------------
# OBS control: one client per service, live state cache and actions
# --------------------------------------------------------------------------

class ObsControl:
    """Lazily connects to OBS and exposes a state snapshot plus actions."""

    def __init__(self):
        self.lock = threading.RLock()
        self.client = None
        self.signature = None
        self.cached = None
        self.cached_at = 0.0
        self.brief_cached = None
        self.brief_at = 0.0
        self.cache_ttl = 0.4

    def _drop(self, error=""):
        if self.client is not None:
            try:
                self.client.close()
            except OSError:
                pass
        self.client = None
        self.signature = None
        self.brief_cached = None
        self.last_error = error or ""

    def _ensure(self, config):
        signature = (config["host"], config["port"], config["password"])
        if self.client is not None and self.signature == signature and self.client.alive:
            return self.client
        self._drop()
        client = ObsClient(config["host"], config["port"], config["password"])
        try:
            client.connect()
        except (OSError, ValueError, ObsError) as error:
            self.last_error = str(error)
            return None
        self.client = client
        self.signature = signature
        self.last_error = ""
        return client

    def _request(self, request_type, request_data=None, timeout=None):
        client = self.client
        if client is None or not client.alive:
            raise ObsError("OBS is not connected")
        try:
            if timeout is None:
                return client.request(request_type, request_data)
            return client.request(request_type, request_data, timeout=timeout)
        except ObsError as error:
            if not client.alive:
                self._drop(str(error))
            raise

    def snapshot(self, force=False):
        """The whole OBS state for the phone page."""
        config = read_obs_config()
        if not obs_configured():
            return {"configured": False, "available": False,
                    "error": "OBS control is off on this computer (omarchy-remote obs on)",
                    "by": "omarchy"}
        if not config["serverEnabled"]:
            return {"configured": True, "available": False,
                    "error": "OBS WebSocket server is disabled (Tools → WebSocket Server Settings)"}
        with self.lock:
            now = time.monotonic()
            if (not force and self.cached is not None
                    and now - self.cached_at < self.cache_ttl):
                return self.cached
            client = self._ensure(config)
            if client is None:
                state = {"configured": True, "available": False,
                         "error": self.last_error or "OBS is not running"}
                self.cached = state
                self.cached_at = now
                return state
            try:
                state = self._read_state(config)
                state["configured"] = True
                state["available"] = True
                state["error"] = ""
            except (OSError, ValueError, ObsError) as error:
                self._drop(str(error))
                state = {"configured": True, "available": False,
                         "error": str(error) or "OBS connection lost"}
            self.cached = state
            self.cached_at = time.monotonic()
            return state

    def _read_state(self, config):
        version = self._request("GetVersion")
        stream = self._request("GetStreamStatus")
        record = self._request("GetRecordStatus")
        try:
            virtual = self._request("GetVirtualCamStatus").get("outputActive", False)
        except ObsError:
            virtual = False
        try:
            replay = self._request("GetReplayBufferStatus").get("outputActive", False)
        except ObsError:
            replay = False
        studio = bool(self._request("GetStudioModeEnabled").get("studioModeEnabled", False))
        program = self._current_scene("GetCurrentProgramScene")
        preview = ""
        if studio:
            try:
                preview = self._current_scene("GetCurrentPreviewScene")
            except ObsError:
                preview = ""
        scenes = []
        try:
            listing = self._request("GetSceneList")
            for item in listing.get("scenes") or []:
                if isinstance(item, dict) and item.get("sceneName"):
                    name = str(item["sceneName"])
                    scenes.append({"name": name, "active": name == program})
        except ObsError:
            pass
        # Sources (scene items) of the program scene with visibility.
        sources = []
        if program:
            try:
                items = self._request("GetSceneItemList", {"sceneName": program}).get("sceneItems") or []
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    name = str(item.get("sourceName") or "")
                    if not name:
                        continue
                    sources.append({
                        "id": item.get("sceneItemId"),
                        "name": name,
                        "visible": bool(item.get("sceneItemEnabled", True)),
                    })
            except ObsError:
                pass
        inputs = []
        captures = []
        try:
            listing = self._request("GetInputList").get("inputs") or []
            for item in listing:
                if not isinstance(item, dict) or not item.get("inputName"):
                    continue
                name = str(item["inputName"])
                kind = str(item.get("inputKind") or "")
                if "pipewire" in kind and "capture" in kind:
                    cursor = True
                    try:
                        settings = self._request("GetInputSettings", {"inputName": name}).get("inputSettings") or {}
                        cursor = bool(settings.get("ShowCursor", True))
                    except ObsError:
                        pass
                    captures.append({"name": name, "kind": kind, "cursor": cursor,
                                     "window": "window" in kind})
                    continue
                try:
                    mute = bool(self._request("GetInputMute", {"inputName": name}).get("inputMuted", False))
                    volume = self._request("GetInputVolume", {"inputName": name})
                except ObsError:
                    continue  # not an audio-capable input
                mul = volume.get("inputVolumeMul")
                db = volume.get("inputVolumeDb")
                inputs.append({
                    "name": name,
                    "kind": kind,
                    "mute": mute,
                    "volume": round(float(mul) * 100.0, 1) if isinstance(mul, (int, float)) else 0.0,
                    "db": round(float(db), 1) if isinstance(db, (int, float)) else -100.0,
                })
        except ObsError:
            pass
        transitions = []
        current_transition = ""
        transition_duration = 0
        try:
            listing = self._request("GetSceneTransitionList")
            for item in listing.get("transitions") or []:
                if isinstance(item, dict) and item.get("transitionName"):
                    transitions.append(str(item["transitionName"]))
            current_transition = str(listing.get("currentSceneTransitionName") or "")
        except ObsError:
            pass
        try:
            current = self._request("GetCurrentSceneTransition")
            current_transition = str(current.get("transitionName") or current_transition)
            transition_duration = int(current.get("transitionDuration") or 0)
        except ObsError:
            pass
        stats = {}
        try:
            stats = self._request("GetStats")
        except ObsError:
            pass
        return {
            "obsVersion": str(version.get("obsVersion") or ""),
            "streaming": bool(stream.get("outputActive", False)),
            "streamDuration": int(stream.get("outputDuration") or 0),
            "recording": bool(record.get("outputActive", False)),
            "recordPaused": bool(record.get("outputPaused", False)),
            "recordDuration": int(record.get("outputDuration") or 0),
            "virtualCam": bool(virtual),
            "replayBuffer": bool(replay),
            "studioMode": studio,
            "scene": program,
            "previewScene": preview,
            "scenes": scenes,
            "sources": sources,
            "captures": captures,
            "inputs": inputs,
            "transitions": transitions,
            "transition": current_transition,
            "transitionDuration": transition_duration,
            "fps": round(float(stats.get("activeFps") or 0.0), 1),
            "cpu": round(float(stats.get("cpuUsage") or 0.0), 1),
            "skippedFrames": int(stats.get("renderSkippedFrames") or 0),
            "totalFrames": int(stats.get("renderTotalFrames") or 0),
            "updated": int(time.time()),
        }

    def _current_scene(self, request_type):
        data = self._request(request_type)
        name = data.get("sceneName") or data.get("currentProgramSceneName") or \
            data.get("currentPreviewSceneName") or ""
        return str(name)

    def brief(self, force=False):
        """Only what the game second screen needs: live/record flags and time.

        This avoids pulling scenes, sources and audio every second while a game
        is running. It returns None when OBS control is off or OBS is down.
        """
        if not obs_configured():
            return None
        with self.lock:
            now = time.monotonic()
            if (not force and self.brief_cached is not None
                    and now - self.brief_at < 1.0):
                return dict(self.brief_cached)
            cached = self.cached
            if (not force and cached is not None and cached.get("available")
                    and now - self.cached_at < self.cache_ttl):
                brief = self._brief_from(cached)
                self.brief_cached = brief
                self.brief_at = now
                return dict(brief)
            config = read_obs_config()
            if not config["serverEnabled"]:
                return None
            client = self._ensure(config)
            if client is None:
                return None
            try:
                stream = self._request("GetStreamStatus")
                record = self._request("GetRecordStatus")
            except ObsError:
                return None
            brief = {
                "available": True,
                "streaming": bool(stream.get("outputActive", False)),
                "streamDuration": int(stream.get("outputDuration") or 0),
                "recording": bool(record.get("outputActive", False)),
                "recordPaused": bool(record.get("outputPaused", False)),
                "recordDuration": int(record.get("outputDuration") or 0),
            }
            self.brief_cached = brief
            self.brief_at = now
            return dict(brief)

    @staticmethod
    def _brief_from(state):
        return {
            "available": True,
            "streaming": bool(state.get("streaming", False)),
            "streamDuration": int(state.get("streamDuration") or 0),
            "recording": bool(state.get("recording", False)),
            "recordPaused": bool(state.get("recordPaused", False)),
            "recordDuration": int(state.get("recordDuration") or 0),
        }

    # -- actions ------------------------------------------------------------

    def act(self, payload):
        """Runs one OBS action from the phone; returns (ok, error, state)."""
        if not obs_configured():
            return False, "OBS control is off on this computer (omarchy-remote obs on)", \
                self.snapshot(force=True)
        action = str(payload.get("action") or "")
        confirm = bool(payload.get("confirm", False))
        handlers = {
            "stream_start": ("StartStream", lambda p: None),
            "stream_stop": ("StopStream", lambda p: None),
            "stream_toggle": ("ToggleStream", lambda p: None),
            "record_start": ("StartRecord", lambda p: None),
            "record_stop": ("StopRecord", lambda p: None),
            "record_toggle": ("ToggleRecord", lambda p: None),
            "record_pause": ("ToggleRecordPause", lambda p: None),
            "virtualcam_start": ("StartVirtualCam", lambda p: None),
            "virtualcam_stop": ("StopVirtualCam", lambda p: None),
            "virtualcam_toggle": ("ToggleVirtualCam", lambda p: None),
            "replay_start": ("StartReplayBuffer", lambda p: None),
            "replay_stop": ("StopReplayBuffer", lambda p: None),
            "replay_toggle": ("ToggleReplayBuffer", lambda p: None),
            "replay_save": ("SaveReplayBuffer", lambda p: None),
            "studio_transition": ("TriggerStudioModeTransition", lambda p: None),
            "studio_mode": ("SetStudioModeEnabled",
                            lambda p: {"studioModeEnabled": bool(p.get("on", False))}),
            "scene": ("SetCurrentProgramScene",
                      lambda p: {"sceneName": str(p.get("name") or "")}),
            "preview_scene": ("SetCurrentPreviewScene",
                              lambda p: {"sceneName": str(p.get("name") or "")}),
            "transition": ("SetCurrentSceneTransition",
                           lambda p: {"transitionName": str(p.get("name") or "")}),
            "transition_duration": ("SetCurrentSceneTransitionDuration",
                                    lambda p: {"transitionDuration": max(0, min(60000, int(p.get("ms") or 0)))}),
            "input_mute": ("SetInputMute",
                           lambda p: {"inputName": str(p.get("name") or ""),
                                      "inputMuted": bool(p.get("mute", True))}),
            "input_volume": ("SetInputVolume",
                             lambda p: {"inputName": str(p.get("name") or ""),
                                        "inputVolumeMul": max(0.0, min(1.0, float(p.get("value", 1.0)) / 100.0))}),
        }
        if action in ("stream_stop", "record_stop", "stream_toggle", "record_toggle"):
            # Stopping a live broadcast or a recording from a phone is a
            # destructive action: the phone must say confirm=true (its dialog).
            if not confirm:
                return False, "confirmation required", self.snapshot()
        if action in ("pick_source", "capture_cursor"):
            with self.lock:
                config = read_obs_config()
                if not config["serverEnabled"]:
                    return False, "OBS WebSocket server is disabled", self.snapshot(force=True)
                if self._ensure(config) is None:
                    return False, self.last_error or "OBS is not running", self.snapshot(force=True)
                try:
                    listing = self._request("GetInputList").get("inputs") or []
                    names = [str(item.get("inputName")) for item in listing
                             if isinstance(item, dict) and item.get("inputName")
                             and "pipewire" in str(item.get("inputKind") or "")
                             and "capture" in str(item.get("inputKind") or "")]
                    if not names:
                        return False, "no PipeWire capture source in OBS", self.snapshot(force=True)
                    if action == "pick_source":
                        # The system picker (screen or a single window) opens on
                        # the computer; the phone cannot answer it.
                        self._request("PressInputPropertiesButton",
                                      {"inputName": names[0], "propertyName": "Reload"}, timeout=2.0)
                        return True, "", self.snapshot(force=True)
                    show = bool(payload.get("on", True))
                    for name in names:
                        self._request("SetInputSettings", {
                            "inputName": name,
                            "inputSettings": {"ShowCursor": show},
                            "overlay": True})
                    return True, "", self.snapshot(force=True)
                except ObsError as error:
                    return False, str(error), self.snapshot(force=True)
        if action == "source_visible":
            name = str(payload.get("name") or "")
            visible = bool(payload.get("visible", True))
            if not name:
                return False, "missing source name", self.snapshot()
            with self.lock:
                try:
                    scene = self._current_scene("GetCurrentProgramScene")
                    items = self._request("GetSceneItemList", {"sceneName": scene}).get("sceneItems") or []
                    item_id = None
                    for item in items:
                        if isinstance(item, dict) and item.get("sourceName") == name:
                            item_id = item.get("sceneItemId")
                            break
                    if item_id is None:
                        return False, "source not found in the current scene", self.snapshot()
                    self._request("SetSceneItemEnabled", {
                        "sceneName": scene, "sceneItemId": item_id,
                        "sceneItemEnabled": visible})
                    return True, "", self.snapshot(force=True)
                except ObsError as error:
                    return False, str(error), self.snapshot(force=True)
        if action not in handlers:
            return False, "unknown action", self.snapshot()
        request_type, build = handlers[action]
        request_data = build(payload)
        with self.lock:
            config = read_obs_config()
            if not config["serverEnabled"]:
                return False, "OBS WebSocket server is disabled", self.snapshot(force=True)
            if self._ensure(config) is None:
                return False, self.last_error or "OBS is not running", self.snapshot(force=True)
            try:
                self._request(request_type, request_data)
            except ObsError as error:
                return False, str(error), self.snapshot(force=True)
            return True, "", self.snapshot(force=True)


OBS = ObsControl()
