"""Icon lookup and validation for the phone's bar pages.

A desktop entry's Icon= is a name looked up in the icon themes (hicolor,
breeze, Adwaita, ...), or occasionally an absolute path. Everything here treats
those values as untrusted: the resolved path must live under the icon
directories, the file is opened without following a symlink, a bounded read is
taken from that single descriptor, and the bytes must really be image data
(PNG, GIF, JPEG, XPM or SVG). SVG is rasterised to PNG with rsvg-convert when
installed.
"""

import hashlib
import os
import re
import shutil
import stat
import subprocess
import tempfile

ICON_CACHE = {}
ICON_ROOTS = [
    os.path.expanduser("~/.local/share/icons"),
    os.path.expanduser("~/.icons"),
    "/usr/share/icons",
    "/usr/share/pixmaps",
]
ICON_THEME_ORDER = ["hicolor", "breeze", "Adwaita", "default", "HighContrast", "breeze-dark", "AdwaitaLegacy"]
ICON_SIZE_ORDER = ["256x256", "512x512", "128x128", "128x128@2", "96x96", "64x64", "48x48", "32x32", "24x24", "22x22", "16x16", "scalable"]
ICON_MAX_BYTES = 512 * 1024


def _icon_score(path):
    """Lower is better: preferred themes first, then sane icon sizes."""
    parts = path.split(os.sep)[:-1]  # directories only; the file name may contain "x"
    theme = "other"
    size = "other"
    for index, part in enumerate(parts):
        if part == "icons" and index + 1 < len(parts):
            theme = parts[index + 1]
        if re.fullmatch(r"\d+x\d+(@\d+)?", part) or part in ("scalable", "symbolic"):
            size = part
    if theme == "pixmaps":
        theme_rank = len(ICON_THEME_ORDER) + 1
    elif theme in ICON_THEME_ORDER:
        theme_rank = ICON_THEME_ORDER.index(theme)
    else:
        theme_rank = len(ICON_THEME_ORDER) + 2
    if size in ICON_SIZE_ORDER:
        size_rank = ICON_SIZE_ORDER.index(size)
    else:
        size_rank = len(ICON_SIZE_ORDER) + 1
    ext_rank = 0 if path.endswith(".png") else (1 if path.endswith(".svg") else 2)
    return (theme_rank, ext_rank, size_rank, len(path))


def resolve_app_icon(icon_name):
    """Absolute path of the icon file for a desktop entry's Icon= value."""
    if not icon_name:
        return None
    if os.path.isabs(icon_name):
        return icon_name if (os.path.isfile(icon_name) and _inside_icon_roots(icon_name)) else None
    name = icon_name.strip()
    names = [name] if os.path.splitext(name)[1] in (".png", ".svg", ".xpm") else [
        name + ".png", name + ".svg", name + ".xpm"
    ]
    if name in ICON_CACHE:
        cached = ICON_CACHE[name]
        return cached if cached and os.path.isfile(cached) else None
    found = []
    for root in ICON_ROOTS:
        if not os.path.isdir(root):
            continue
        for directory, subdirs, files in os.walk(root):
            depth = directory[len(root):].count(os.sep)
            if depth >= 5 or len(found) >= 60:
                subdirs[:] = []
                continue
            lower = set(files)
            for candidate in names:
                if candidate in lower:
                    found.append(os.path.join(directory, candidate))
            subdirs[:] = [d for d in subdirs if d not in (
                "symbolic", "status", "mimetypes", "emblems", "places", "devices", "actions", "cursors")]
    if not found:
        ICON_CACHE[name] = None
        return None
    found.sort(key=_icon_score)
    ICON_CACHE[name] = found[0]
    return found[0]


SVG_PNG_CACHE = {}


def _rasterize_svg_bytes(data):
    """PNG bytes for a validated SVG document (96 px), or None when the tool is
    not installed or the conversion fails or grows past the icon cap."""
    key = hashlib.sha256(data).hexdigest()
    cached = SVG_PNG_CACHE.get(key)
    if cached is not None:
        return cached
    tool = shutil.which("rsvg-convert")
    if not tool:
        return None
    handle = None
    try:
        handle = tempfile.NamedTemporaryFile(suffix=".svg", delete=False)
        with handle:
            handle.write(data)
        result = subprocess.run([tool, "-w", "96", "-h", "96", handle.name],
                                capture_output=True, timeout=5)
        if result.returncode != 0 or not result.stdout or len(result.stdout) > ICON_MAX_BYTES:
            return None
        if not result.stdout.startswith(b"\x89PNG\r\n\x1a\n"):
            return None
        SVG_PNG_CACHE[key] = result.stdout
        return result.stdout
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        if handle is not None:
            try:
                os.unlink(handle.name)
            except OSError:
                pass


def _rasterize_svg(path):
    """Kept for callers that already hold a safe path: reads it bounded first."""
    read = _read_icon_file(path)
    if read is None:
        return None
    _data, ctype, validated = read
    if ctype != "image/svg+xml" or validated is None:
        return None
    return _rasterize_svg_bytes(validated)


def _inside_icon_roots(path):
    """True when `path` (already resolved) is under one of the icon roots."""
    resolved = os.path.realpath(path)
    for root in ICON_ROOTS:
        root_real = os.path.realpath(root)
        if resolved == root_real or resolved.startswith(root_real + os.sep):
            return True
    return False


def _image_kind(data):
    """Recognises an actual icon image; None when the bytes are anything else."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"/* XPM */"):
        return "image/x-xpixmap"
    head = data[:4096].lstrip(b"\xef\xbb\xbf\r\n\t ")
    if head.startswith(b"<?xml") or head.startswith(b"<svg") or head.startswith(b"<!DOCTYPE svg"):
        if b"<svg" in head.lower():
            return "image/svg+xml"
    return None


def _read_icon_file(path):
    """Reads a candidate icon safely: (bytes, ctype, svg_bytes_or_None) or None.

    The path must resolve inside the icon directories, the opened file must be
    a regular file reached without following a link at open time, the read is
    bounded to ICON_MAX_BYTES from that single descriptor, and the bytes must
    actually be an image — a desktop entry's Icon= pointing at any other local
    file is refused instead of being served to a phone.
    """
    if not path or not _inside_icon_roots(path):
        return None
    target = os.path.realpath(path)
    fd = None
    try:
        fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > ICON_MAX_BYTES:
            return None
        chunks = []
        total = 0
        while total <= ICON_MAX_BYTES:
            chunk = os.read(fd, min(65536, ICON_MAX_BYTES + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        data = b"".join(chunks)
    except OSError:
        return None
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
    if len(data) > ICON_MAX_BYTES:
        return None
    kind = _image_kind(data)
    if kind is None:
        return None
    return data, kind, data if kind == "image/svg+xml" else None


def _icon_response(path):
    """(bytes, content type) of a PNG/other image for an icon path, or None."""
    read = _read_icon_file(path)
    if read is None:
        return None
    data, kind, svg = read
    if kind == "image/svg+xml":
        raster = _rasterize_svg_bytes(svg)
        if raster is not None:
            return raster, "image/png"
        return data, "image/svg+xml"
    return data, kind


# Names the bar API (and its tests) use; the private helpers are part of the
# module's contract with omarchy_bar, which imports them with `import *`.
__all__ = [
    "ICON_CACHE", "ICON_ROOTS", "ICON_THEME_ORDER", "ICON_SIZE_ORDER",
    "ICON_MAX_BYTES", "SVG_PNG_CACHE",
    "resolve_app_icon", "_icon_score", "_rasterize_svg_bytes", "_rasterize_svg",
    "_inside_icon_roots", "_image_kind", "_read_icon_file", "_icon_response",
]
