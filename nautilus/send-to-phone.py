"""Send to phone — Nautilus right-click action for Omarchy Remote.

Selected files are copied into the service's outbox; the phone picks them up on
its next poll and saves them. Unlike the phone-to-computer direction this uses
the PC's own filesystem, so there is no size limit.
"""

import os
import shutil
import stat
import tempfile
import subprocess

from gi import require_version

require_version("Nautilus", "4.1")

from gi.repository import GObject, Gio, Nautilus

APP_ID = "yhcramo.remote"


def outbox_dir():
    state = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(state, "omarchy-remote", "outbox")


def _safe_dir(path):
    """True when the outbox is a private directory we really own.

    A shared or attacker-owned state directory would let another local account
    read the queued file, or swap in a symlink so the copy writes somewhere we
    did not intend. Both are refused instead of being silently ignored.
    """
    absolute = os.path.abspath(path)
    # Resolving the whole path catches a symlink planted in any component
    # (state dir, omarchy-remote, or outbox itself).
    if os.path.realpath(absolute) != absolute:
        return False

    # The two directories this action creates must belong to us and be
    # owner-only; that is what keeps the queued bytes private.
    for folder in (os.path.dirname(absolute), absolute):
        try:
            info = os.lstat(folder)
        except OSError:
            return False
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            return False
        if stat.S_IMODE(info.st_mode) & 0o077:
            return False

    # Ancestors only need to be trustworthy as far as "another user cannot
    # replace an entry here": a sticky world-writable directory such as /tmp is
    # acceptable, a plain group-writable one is not.
    current = os.path.dirname(os.path.dirname(absolute))
    while True:
        try:
            info = os.lstat(current)
        except OSError:
            return False
        if stat.S_IMODE(info.st_mode) & 0o022 and not stat.S_IMODE(info.st_mode) & 0o1000:
            return False
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return True


def publish(directory, temporary, name):
    """Give a finished temporary its final name, atomically.

    `os.link` fails when the name is taken, so concurrent senders cannot
    overwrite each other and — unlike writing straight into the target — the
    phone never lists a file that is still being copied.
    """
    stem, dot, ext = name.rpartition(".")
    counter = 0
    while counter < 1000:
        suffix = f"-{counter}" if counter else ""
        candidate = (stem + suffix + dot + ext) if dot else (name + suffix)
        target = os.path.join(directory, candidate)
        try:
            os.link(temporary, target)
            return target
        except FileExistsError:
            counter += 1
    raise OSError("too many files with the same name")


def _safe_name(name):
    name = os.path.basename(name or "").strip()
    name = "".join(ch for ch in name if ch.isprintable() and ch not in "/\\\0")
    name = name.lstrip(".")
    return name or "file"


def _queue_one(directory, path, subdirs):
    """Copy one file into the outbox (optionally inside subfolders)."""
    target_dir = os.path.join(directory, *subdirs) if subdirs else directory
    if subdirs:
        os.makedirs(target_dir, mode=0o700, exist_ok=True)
    temporary = None
    try:
        fd, temporary = tempfile.mkstemp(prefix=".incoming-", dir=directory)
        with os.fdopen(fd, "wb") as out, open(path, "rb") as src:
            shutil.copyfileobj(src, out, 65536)
        os.chmod(temporary, 0o600)
        publish(target_dir, temporary, _safe_name(os.path.basename(path)))
        return True
    except OSError:
        return False
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass


def _queue_path(directory, path):
    """Queue a file, or every file of a folder tree, into the outbox.

    Folders keep their structure so the phone saves them under
    Downloads/OmarchyRemote/<folder>/...; symlinks and hidden entries are
    skipped so the queue never follows a link out of what was picked.
    """
    if not os.path.isdir(path):
        return 1 if _queue_one(directory, path, []) else 0
    top = _safe_name(os.path.basename(path))
    queued = 0
    for root, dirs, files in os.walk(path):
        dirs[:] = sorted(d for d in dirs
                         if not d.startswith(".")
                         and not os.path.islink(os.path.join(root, d)))
        rel = os.path.relpath(root, path)
        sub = [top]
        if rel != ".":
            sub += [p for p in rel.split(os.sep) if p]
        for name in sorted(files):
            if name.startswith("."):
                continue
            full = os.path.join(root, name)
            if os.path.islink(full) or not os.path.isfile(full):
                continue
            if _queue_one(directory, full, [_safe_name(p) for p in sub]):
                queued += 1
    return queued


def notify(title, body):
    """Best-effort desktop toast; the queue itself never depends on it."""
    if not shutil.which("notify-send"):
        return
    try:
        subprocess.run(["notify-send", "-a", APP_ID, title, body],
                       capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


def service_binary():
    """Path to the service shipped inside the installed plugin.

    A marketplace install keeps everything in the plugin directory, so there is
    no `omarchy-remote` on PATH. Only fall back to PATH for a hand-made layout
    that still copies the script into ~/.local/bin.
    """
    config = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    bundled = os.path.join(config, "omarchy", "plugins", APP_ID, "omarchy-remote")
    if os.path.isfile(bundled):
        return bundled
    return shutil.which("omarchy-remote")


def service_running():
    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    pid_path = os.path.join(runtime, "omarchy-remote", "pid")
    try:
        pid = int(open(pid_path, encoding="utf-8").read().strip())
        os.kill(pid, 0)
        with open(f"/proc/{pid}/cmdline", "rb") as handle:
            cmdline = handle.read().decode("utf-8", "replace")
        return "omarchy-remote" in cmdline and "_serve" in cmdline
    except (OSError, ValueError):
        return False


def runtime_dir():
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/tmp", "omarchy-remote")


def paired_devices():
    """Phones the service knows about, newest first by name.

    Read straight from the runtime files: the extension runs inside Nautilus and
    should not shell out to the service just to draw a menu.
    """
    import json

    runtime = runtime_dir()
    try:
        with open(os.path.join(runtime, "devices.json"), encoding="utf-8") as handle:
            devices = json.load(handle)
    except (OSError, ValueError):
        return []
    online = {}
    try:
        with open(os.path.join(runtime, "presence.json"), encoding="utf-8") as handle:
            presence = json.load(handle)
        for device_id, entry in (presence.get("devices") or {}).items():
            online[device_id] = bool(entry.get("online"))
    except (OSError, ValueError, AttributeError):
        pass

    out = []
    for device_id, entry in (devices or {}).items():
        if device_id == "local":          # this computer's own bar client
            continue
        out.append({
            "id": device_id,
            "name": (entry or {}).get("name") or "Phone",
            "online": online.get(device_id, False),
        })
    out.sort(key=lambda item: item["name"].lower())
    return out


def device_outbox(device_id):
    """outbox/<device>: one queue per phone, so files are never mixed up."""
    return os.path.join(outbox_dir(), device_id)


class SendToPhone(GObject.GObject, Nautilus.MenuProvider):
    def _paths(self, files):
        paths = []
        seen = set()
        for item in files:
            # Folders are queued with their contents, not skipped.
            location = item.get_location()
            path = location.get_path() if location else None
            if path and path not in seen:
                seen.add(path)
                paths.append(path)
        return paths

    def get_file_items(self, *args):
        files = args[0] if len(args) == 1 else args[1]
        paths = self._paths(files)
        if not paths:
            return []

        label = "Send to phone" if len(paths) == 1 else f"Send {len(paths)} items to phone"
        devices = paired_devices()

        # No phone paired yet: keep the item, but say so instead of doing nothing.
        if not devices:
            item = Nautilus.MenuItem(
                name="OmarchyRemote::send-to-phone",
                label=label,
                icon="send-to",
            )
            item.set_property("sensitive", False)
            item.set_property("tooltip", "Start the phone remote and scan its QR code first")
            return [item]

        item = Nautilus.MenuItem(
            name="OmarchyRemote::send-to-phone",
            label=label,
            icon="send-to",
        )

        # One phone is unambiguous: act on the click. Several phones get a
        # submenu so the destination is explicit.
        if len(devices) == 1:
            item.connect("activate", self._on_activate, paths, devices[0]["id"])
            return [item]

        submenu = Nautilus.Menu()
        for device in devices:
            entry = Nautilus.MenuItem(
                name="OmarchyRemote::send-to-" + device["id"],
                label=device["name"] + ("" if device["online"] else "  (offline)"),
                icon="send-to",
            )
            entry.set_property("sensitive", device["online"])
            entry.connect("activate", self._on_activate, paths, device["id"])
            submenu.append_item(entry)
        item.set_submenu(submenu)
        return [item]

    def _on_activate(self, _menu, paths, device_id):
        directory = device_outbox(device_id)
        try:
            os.makedirs(directory, mode=0o700, exist_ok=True)
            # Queued files can contain private documents. Make the directories
            # owner-only, but fail closed: a chmod that cannot be applied means
            # the queue may be readable by another account, so nothing is copied.
            for folder in (os.path.dirname(directory), directory):
                info = os.lstat(folder)
                if info.st_uid != os.getuid() or os.path.islink(folder):
                    raise OSError("outbox is not owned by this user")
                os.chmod(folder, 0o700)
        except OSError:
            notify("Send to phone failed", "The transfer folder is not private.")
            return
        if not _safe_dir(directory):
            notify("Send to phone failed", "The transfer folder is not private.")
            return

        queued = 0
        for path in paths:
            if not os.path.basename(path):
                continue
            queued += _queue_path(directory, path)
        if queued == 0:
            notify("Send to phone failed", "No file could be queued.")
            return
        name = next((d["name"] for d in paired_devices() if d["id"] == device_id),
                    "phone")
        if queued == 1 and len(paths) == 1 and os.path.isfile(paths[0]):
            notify("Queued for " + name, os.path.basename(paths[0]))
        else:
            notify("Queued for " + name, f"{queued} files")
        if service_running():
            return
        # Nudge the service awake so the phone can pick the file up.
        binary = service_binary()
        if binary:
            Gio.Subprocess.new([binary, "start"], Gio.SubprocessFlags.NONE)
