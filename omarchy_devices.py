"""Paired devices: registration, per-phone tokens and permissions, ring and
status, and phone-to-phone introductions."""

import json
import os
import re
import secrets
import subprocess
import threading
import time

APP = "omarchy-remote"
RUNTIME = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), APP)
OUTBOX_ROOT = os.path.join(os.environ.get("XDG_STATE_HOME",
                                          os.path.expanduser("~/.local/state")),
                           "omarchy-remote", "outbox")

# Late-bound from the service at startup (functions look these up at call time).
fingerprint = None
phone_devices = None

# --- paired devices -------------------------------------------------------
#
# The QR code carries a *pairing key*, not the API token. A phone trades that key
# for a token of its own at /api/pair, and its token is what every later request
# uses. That is what makes "which phone" a real identity instead of a shared
# secret: one paired phone cannot read or answer another's clipboard, files, or
# notifications.
DEVICES_FILE = os.path.join(RUNTIME, "devices.json")
PAIRING_FILE = os.path.join(RUNTIME, "pairing")
# The bar is a local client and needs a token too. It is a device so it goes
# through the same authentication, but it is not a phone: it never appears in the
# device lists.
LOCAL_DEVICE = "local"
DEVICES_LOCK = threading.RLock()
# How long a device counts as online after its last request.
DEVICE_ONLINE_SECONDS = 8
# Per-device capabilities. A paired phone is a trusted remote for media,
# pointer, keyboard and notifications, but the actions that can run commands
# or change the system are separate permissions the owner grants explicitly on
# this computer (`omarchy-remote perms <device> allow terminal`). The local
# bar client is always allowed everything.
DEVICE_PERMS = ("terminal", "system_update", "bluetooth_forget", "apps_launch", "obs_control")
DEFAULT_PERMS = {
    "terminal": False,
    "system_update": False,
    "bluetooth_forget": False,
    "apps_launch": True,
    "obs_control": False,
}
# (bar widget, action) pairs that need a permission before they run.
BAR_ACTION_PERMS = {
    ("omarchy.system-update", "update"): "system_update",
    ("omarchy.bluetooth", "forget"): "bluetooth_forget",
    ("omarchy.menu", "launch"): "apps_launch",
}
# Pairing attempts per address, so the key cannot be brute-forced from the LAN.
PAIR_ATTEMPTS = {}
PAIR_MAX_ATTEMPTS = 12
PAIR_WINDOW = 300


def safe_device_id(value):
    """A device id is used as a directory name, so keep it boring."""
    value = re.sub(r"[^A-Za-z0-9_-]", "", str(value or ""))
    return value[:64] or "device"


def read_devices():
    try:
        with open(DEVICES_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_devices(devices):
    tmp = DEVICES_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(devices, handle)
    os.chmod(tmp, 0o600)
    os.replace(tmp, DEVICES_FILE)


def register_device(device_id, name, proof=None):
    """Create a device, or refresh one the caller can prove it owns.

    A device id is a claim, not a credential: anyone holding the pairing key
    could otherwise send an existing id and be handed that phone's token, which
    would let one phone read another's clipboard, files and notifications. A
    presented token is therefore the real identity: it resolves to the device
    that owns it. Only when there is no such token does the claimed id matter,
    and then it is reused only if it is free.
    """
    requested = safe_device_id(device_id)
    name = (name or "Phone").strip()[:60] or "Phone"
    with DEVICES_LOCK:
        devices = read_devices()
        presented = (proof or "").encode("utf-8", "ignore")
        owner_id = None
        if presented:
            for candidate_id, candidate in devices.items():
                stored = (candidate.get("token") or "").encode("utf-8", "ignore")
                if (stored and len(stored) == len(presented)
                        and secrets.compare_digest(stored, presented)):
                    owner_id = candidate_id
                    break
        device_id = owner_id or requested
        entry = devices.get(device_id)
        if entry is not None and owner_id is None:
            # The id is taken by another phone. Same name on purpose: a second
            # phone is a second device, never a second key to the first one.
            # Check uniqueness *after* the length cap: a 64-character id plus a
            # suffix used to truncate back onto an existing id, and writing it
            # would have replaced that phone's token with ours.
            counter = 2
            while True:
                suffix = f"-{counter}"
                base = requested[:max(1, 64 - len(suffix))]
                candidate = base + suffix
                if candidate not in devices and candidate != requested:
                    break
                counter += 1
            device_id = candidate
            entry = None
        entry = entry or {}
        token = entry.get("token") or secrets.token_urlsafe(32)
        devices[device_id] = {
            "name": name,
            "token": token,
            "created": entry.get("created") or int(time.time()),
            "lastSeen": int(time.time()),
        }
        if device_id != requested:
            print(f"omarchy-remote: pairing handed out a new id {device_id} "
                  f"(id {requested} is taken)", flush=True)
        write_devices(devices)
    return device_id, token


def device_by_token(token):
    if not token:
        return None, None
    encoded = token.encode("utf-8", "ignore")
    with DEVICES_LOCK:
        for device_id, entry in read_devices().items():
            stored = (entry.get("token") or "").encode("utf-8", "ignore")
            if stored and len(stored) == len(encoded) and secrets.compare_digest(stored, encoded):
                return device_id, entry
    return None, None


def device_perms(device_id):
    """The capabilities of one device; missing entries take DEFAULT_PERMS."""
    if device_id == LOCAL_DEVICE:
        return {perm: True for perm in DEVICE_PERMS}
    entry = read_devices().get(device_id) or {}
    stored = entry.get("perms") if isinstance(entry.get("perms"), dict) else {}
    return {perm: bool(stored.get(perm, DEFAULT_PERMS[perm])) for perm in DEVICE_PERMS}


def device_has_perm(device_id, perm):
    return bool(device_perms(device_id).get(perm))


def set_device_perm(device_id, perm, allow):
    """Grants or revokes one capability of a paired device (not the bar)."""
    if perm not in DEVICE_PERMS:
        raise ValueError(f"unknown permission {perm!r}")
    if device_id == LOCAL_DEVICE:
        raise ValueError("the local client always has every permission")
    with DEVICES_LOCK:
        devices = read_devices()
        entry = devices.get(device_id)
        if not isinstance(entry, dict):
            return False
        perms = dict(device_perms(device_id))
        perms[perm] = bool(allow)
        entry["perms"] = perms
        write_devices(devices)
    return True


def touch_device(device_id):
    with DEVICES_LOCK:
        devices = read_devices()
        entry = devices.get(device_id)
        if entry is None:
            return
        entry["lastSeen"] = int(time.time())
        write_devices(devices)


def online_devices():
    now = int(time.time())
    out = []
    for device_id, entry in read_devices().items():
        if device_id == LOCAL_DEVICE:
            continue
        status = device_status(device_id) or {}
        out.append({
            "id": device_id,
            "name": entry.get("name") or "Phone",
            "online": now - int(entry.get("lastSeen") or 0) <= DEVICE_ONLINE_SECONDS,
            "battery": status.get("battery", -1),
            "charging": bool(status.get("charging", False)),
            # True while the phone has a reachable listener for direct
            # phone-to-phone sharing (registered in the last 30 seconds).
            "p2p": p2p_endpoint(device_id) is not None,
        })
    out.sort(key=lambda item: item["name"].lower())
    return out


# --- device status, ringing, and direct phone-to-phone -------------------
#
# Status (battery) and ring requests are short-lived runtime facts: the phone
# re-reports battery every few seconds and a ring either gets picked up or
# expires, so neither belongs in devices.json. Direct phone-to-phone endpoints
# and introduction tokens are also kept in memory; the per-phone TLS material
# for its listener is persisted in the state directory so it survives restarts.
DEVICE_STATUS = {}
DEVICE_STATUS_LOCK = threading.Lock()
RINGS = {}
RINGS_LOCK = threading.Lock()
RING_TTL = 90
P2P_ROOT = os.path.join(os.path.dirname(OUTBOX_ROOT), "p2p")
P2P_ENDPOINTS = {}
P2P_TOKENS = {}
P2P_LOCK = threading.Lock()
P2P_ENDPOINT_TTL = 30
P2P_TOKEN_TTL = 600


def set_device_status(device_id, battery, charging):
    try:
        level = int(battery)
    except (TypeError, ValueError):
        return False
    level = max(0, min(100, level))
    with DEVICE_STATUS_LOCK:
        DEVICE_STATUS[device_id] = {"battery": level, "charging": bool(charging),
                                    "at": int(time.time())}
    return True


def device_status(device_id):
    with DEVICE_STATUS_LOCK:
        entry = DEVICE_STATUS.get(device_id)
        return dict(entry) if entry else None


def request_ring(device_id):
    with RINGS_LOCK:
        now = int(time.time())
        for key, value in list(RINGS.items()):
            if now - value.get("at", 0) > RING_TTL:
                RINGS.pop(key, None)
        entry = {"id": secrets.token_urlsafe(9), "at": now}
        RINGS[device_id] = entry
        return entry


def pending_ring(device_id):
    with RINGS_LOCK:
        entry = RINGS.get(device_id)
        if not entry:
            return None
        if int(time.time()) - entry.get("at", 0) > RING_TTL:
            RINGS.pop(device_id, None)
            return None
        return {"id": entry["id"], "at": entry["at"]}


def clear_ring(device_id, ring_id):
    with RINGS_LOCK:
        entry = RINGS.get(device_id)
        if entry and entry.get("id") == ring_id:
            RINGS.pop(device_id, None)
            return True
        return False


def p2p_cert_paths(device_id):
    os.makedirs(P2P_ROOT, mode=0o700, exist_ok=True)
    name = safe_device_id(device_id)
    return os.path.join(P2P_ROOT, name + ".pem"), os.path.join(P2P_ROOT, name + ".key")


def p2p_credentials(device_id):
    """TLS material for one phone's own listener, generated once per phone.

    The phone never has to generate a self-signed certificate itself: this
    computer already depends on openssl for its own certificate. Senders pin
    the fingerprint this returns when the computer introduces them to the
    phone, so the phone's key never has to leave the phone after this hand-off.
    """
    cert, key = p2p_cert_paths(device_id)
    if not (os.path.isfile(cert) and os.path.isfile(key)):
        tmp_cert, tmp_key = cert + ".tmp", key + ".tmp"
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "ec",
             "-pkeyopt", "ec_paramgen_curve:prime256v1",
             "-keyout", tmp_key, "-out", tmp_cert,
             "-days", "365", "-nodes",
             "-subj", "/CN=omarchy-remote-p2p"],
            check=True, capture_output=True)
        os.chmod(tmp_key, 0o600)
        os.replace(tmp_key, key)
        os.replace(tmp_cert, cert)
    with open(cert, encoding="utf-8") as handle:
        cert_pem = handle.read()
    with open(key, encoding="utf-8") as handle:
        key_pem = handle.read()
    return {"certPem": cert_pem, "keyPem": key_pem,
            "fingerprint": fingerprint(cert)}


def p2p_register(device_id, host, port):
    try:
        port = int(port)
    except (TypeError, ValueError):
        return False
    if not isinstance(host, str) or not host or not (1 <= port <= 65535):
        return False
    cert, _key = p2p_cert_paths(device_id)
    if not os.path.isfile(cert):
        return False
    fp = fingerprint(cert)
    with P2P_LOCK:
        P2P_ENDPOINTS[device_id] = {"host": host, "port": port,
                                    "fingerprint": fp, "at": time.time()}
    return True


def p2p_endpoint(device_id):
    with P2P_LOCK:
        entry = P2P_ENDPOINTS.get(device_id)
        if not entry or time.time() - entry["at"] > P2P_ENDPOINT_TTL:
            return None
        return dict(entry)


def _p2p_peers_exist(sender, target):
    """True only while both phones are still paired with this computer."""
    if sender == LOCAL_DEVICE or target == LOCAL_DEVICE:
        return False
    devices = read_devices()
    return sender in devices and target in devices


def p2p_revoke(device_id):
    """Drop every direct-sharing endpoint and outstanding introduction that
    involves a device being unpaired, so a grant issued before the unpair can
    never be verified."""
    with P2P_LOCK:
        P2P_ENDPOINTS.pop(device_id, None)
        for key, value in list(P2P_TOKENS.items()):
            if value.get("from") == device_id or value.get("to") == device_id:
                P2P_TOKENS.pop(key, None)


def p2p_intro(sender, target):
    """Hand one phone the address, pin and one-use token for another phone."""
    if not _p2p_peers_exist(sender, target):
        return None
    endpoint = p2p_endpoint(target)
    if endpoint is None:
        return None
    now = time.time()
    token = secrets.token_urlsafe(24)
    with P2P_LOCK:
        for key, value in list(P2P_TOKENS.items()):
            if now - value.get("at", 0) > P2P_TOKEN_TTL:
                P2P_TOKENS.pop(key, None)
        P2P_TOKENS[token] = {"from": sender, "to": target, "at": now}
    names = {d["id"]: d["name"] for d in phone_devices()}
    return {"host": endpoint["host"], "port": endpoint["port"],
            "fingerprint": endpoint["fingerprint"], "token": token,
            "from": sender, "fromName": names.get(sender, "Phone"),
            "to": target}


def p2p_host_intro(target):
    """A browse session for this computer to reach a phone's own listener.

    The desktop app lists the phone's files and pulls them over the phone's
    TLS listener, pinning the certificate the computer itself issued. The
    token is only issued to the local client, is tied to one paired phone,
    stays valid for its short TTL (the browse window uses it for listing and
    fetching) and is revoked when the phone is unpaired.
    """
    if target == LOCAL_DEVICE:
        return None
    if target not in read_devices():
        return None
    endpoint = p2p_endpoint(target)
    if endpoint is None:
        return None
    now = time.time()
    token = secrets.token_urlsafe(24)
    with P2P_LOCK:
        for key, value in list(P2P_TOKENS.items()):
            if now - value.get("at", 0) > P2P_TOKEN_TTL:
                P2P_TOKENS.pop(key, None)
        P2P_TOKENS[token] = {"from": LOCAL_DEVICE, "to": target, "at": now,
                             "host": True}
    entry = read_devices().get(target) or {}
    return {"host": endpoint["host"], "port": endpoint["port"],
            "fingerprint": endpoint["fingerprint"], "token": token,
            "to": target, "name": entry.get("name") or "Phone"}


def p2p_verify(token, recipient):
    """Who is allowed to talk to this recipient, or None when the token fails.

    Phone-to-phone grants are one-use: the token is consumed under P2P_LOCK
    while both peers are still paired. A desktop browse grant is tied to the
    one paired recipient and stays valid for its TTL (never consumed), and is
    refused the moment the phone is unpaired.
    """
    if not isinstance(token, str) or not token:
        return None
    with P2P_LOCK:
        entry = P2P_TOKENS.get(token)
        if not entry or entry.get("to") != recipient:
            return None
        if time.time() - entry.get("at", 0) > P2P_TOKEN_TTL:
            P2P_TOKENS.pop(token, None)
            return None
        if entry.get("host"):
            if recipient == LOCAL_DEVICE or recipient not in read_devices():
                P2P_TOKENS.pop(token, None)
                return None
            return {"from": LOCAL_DEVICE, "fromName": "This computer"}
        sender = entry.get("from") or ""
        if not _p2p_peers_exist(sender, recipient):
            P2P_TOKENS.pop(token, None)
            return None
        P2P_TOKENS.pop(token, None)
    names = {d["id"]: d["name"] for d in phone_devices()}
    return {"from": sender, "fromName": names.get(sender, "Phone")}
