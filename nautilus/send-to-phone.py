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


class SendToPhone(GObject.GObject, Nautilus.MenuProvider):
    def _paths(self, files):
        paths = []
        seen = set()
        for item in files:
            if item.is_directory():
                continue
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

        label = "Send to phone" if len(paths) == 1 else f"Send {len(paths)} files to phone"
        item = Nautilus.MenuItem(
            name="OmarchyRemote::send-to-phone",
            label=label,
            icon="send-to",
        )
        item.connect("activate", self._on_activate, paths)
        return [item]

    def _on_activate(self, _menu, paths):
        directory = outbox_dir()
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
            source = os.path.basename(path)
            if not source:
                continue
            temporary = None
            try:
                # The outbox is polled while this runs: write to a dot-prefixed
                # temporary (skipped by the listing) and publish it only once
                # the copy is complete.
                fd, temporary = tempfile.mkstemp(prefix=".incoming-", dir=directory)
                with os.fdopen(fd, "wb") as out, open(path, "rb") as src:
                    shutil.copyfileobj(src, out, 65536)
                os.chmod(temporary, 0o600)
                publish(directory, temporary, source)
                queued += 1
            except OSError:
                # Never unlink a file another sender queued; only our temporary.
                pass
            finally:
                if temporary is not None:
                    try:
                        os.unlink(temporary)
                    except OSError:
                        pass
        if queued == 0:
            notify("Send to phone failed", "No file could be queued.")
            return
        if queued == 1:
            notify("Queued for phone", os.path.basename(paths[0]))
        else:
            notify("Queued for phone", f"{queued} files")
        if service_running():
            return
        # Nudge the service awake so the phone can pick the file up.
        binary = service_binary()
        if binary:
            Gio.Subprocess.new([binary, "start"], Gio.SubprocessFlags.NONE)
