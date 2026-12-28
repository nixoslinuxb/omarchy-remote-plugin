"""The bar widget API behind the phone's Bar page.

GET /api/bar lists the widgets sitting on this computer's Omarchy bar
(shell.json) with a live one-line summary; GET /api/bar/<id> returns a
widget's detail data; POST /api/bar/<id>/action runs the few actions that make
sense from a phone. Every system value comes from local tools and files
(hyprctl, wpctl/pactl, nmcli, bluetoothctl, power profiles, the agent usage
directory, the Open-Meteo forecast gated behind a local opt-in). A handler
that is missing a capability is refused by the HTTP layer before an action
here runs.
"""

import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import tempfile
import threading
import time

from gi.repository import Gio, GLib

from omarchy_icons import *  # noqa: F401,F403

# Late-bound from the service at startup (functions look these up at call time).
STATS = None
Stats = None
load_settings = None
set_volume = None
volume_state = None
wpctl = None

# --------------------------------------------------------------------------
# bar widgets on the phone
# --------------------------------------------------------------------------
#
# The phone shows the widgets sitting on this computer's bar (shell.json) as
# native, animated pages: GET /api/bar lists them in bar order with a short
# live summary, GET /api/bar/<id> returns the detail data and
# POST /api/bar/<id>/action runs the few actions that make sense from a phone
# (switch workspace, change volume). Only the widgets understood here are
# listed; unknown or unsupported ones are simply left out.

def _as_float(value, default=None):
    """float() for a JSON or tool value that may be missing or malformed."""
    if value is None or isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number or number in (float("inf"), float("-inf")):
        return default
    return number


def _as_int(value, default=0):
    number = _as_float(value, None)
    return default if number is None else int(number)


BAR_SUPPORTED = {
    "yhcramo.weather": ("Weather", "cloud-sun"),
    "yhcramo.system-stats": ("System", "cpu"),
    "omarchy.elsewhen": ("World clocks", "globe"),
    "omarchy.clock": ("Clock", "clock"),
    "omarchy.workspaces": ("Workspaces", "grid"),
    "omarchy.audio": ("Audio", "volume-up"),
    "omarchy.network": ("Network", "wifi"),
    "omarchy.bluetooth": ("Bluetooth", "bluetooth"),
    "omarchy.power": ("Power", "battery"),
    "omarchy.monitor": ("Monitors", "monitor"),
    "omarchy.keyboard-layout": ("Keyboard layout", "keyboard"),
    "omarchy.system-update": ("Updates", "download"),
    "omarchy.agents": ("Agents", "agents"),
    "omarchy.menu": ("Apps", "grid"),
    "omarchy.indicators": ("Indicators", "bolt"),
    "omarchy.tray": ("Tray", "upload"),
    "omarchy.mv7plus": ("Shure MV7+", "mic"),
}

WMO_TEXT = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Rime fog", 51: "Light drizzle", 53: "Drizzle", 55: "Dense drizzle",
    56: "Freezing drizzle", 57: "Freezing drizzle", 61: "Light rain", 63: "Rain",
    65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain", 71: "Light snow",
    73: "Snow", 75: "Heavy snow", 77: "Snow grains", 80: "Light showers",
    81: "Showers", 82: "Violent showers", 85: "Snow showers", 86: "Snow showers",
    95: "Thunderstorm", 96: "Thunderstorm", 99: "Thunderstorm",
}

WEATHER_LOCK = threading.Lock()
WEATHER_CACHE = {"at": 0.0, "data": None}
WEATHER_TTL = 300.0
UPDATE_CACHE = {"at": 0.0, "available": False}


def shell_layout():
    """The bar layout from ~/.config/omarchy/shell.json, in bar order, as a
    list of (id, settings) pairs. Empty when the file is missing."""
    path = os.path.join(os.environ.get("XDG_CONFIG_HOME",
                                       os.path.expanduser("~/.config")),
                        "omarchy", "shell.json")
    try:
        with open(path, encoding="utf-8") as handle:
            config = json.load(handle)
    except (OSError, ValueError):
        return []
    bar = ((config or {}).get("bar") or {}).get("layout") or {}
    ordered = []
    for side in ("left", "centerBegin", "center", "centerEnd", "right"):
        for entry in bar.get(side) or []:
            if isinstance(entry, dict) and entry.get("id"):
                ordered.append((str(entry["id"]), entry))
    return ordered


def _bar_settings(item_id):
    for entry_id, settings in shell_layout():
        if entry_id == item_id:
            return settings
    return {}


def _run_command(command, timeout=3):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        return result.stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _hypr_env():
    """Hyprland's signature even when the service did not inherit it."""
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return None
    runtime = os.environ.get("XDG_RUNTIME_DIR", "/tmp")
    hypr = os.path.join(runtime, "hypr")
    try:
        candidates = [os.path.join(hypr, name) for name in os.listdir(hypr)
                      if os.path.isdir(os.path.join(hypr, name))]
        if candidates:
            signature = os.path.basename(max(candidates, key=os.path.getmtime))
            return dict(os.environ, HYPRLAND_INSTANCE_SIGNATURE=signature,
                        XDG_RUNTIME_DIR=runtime)
    except OSError:
        pass
    return None


def hypr_json(*args):
    try:
        out = subprocess.run(["hyprctl", *args], capture_output=True, text=True,
                             timeout=3, env=_hypr_env()).stdout
        return json.loads(out or "null")
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def hypr_dispatch(*args):
    try:
        return subprocess.run(["hyprctl", "dispatch", *args], capture_output=True,
                              text=True, timeout=3, env=_hypr_env()).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def hypr_workspace(target):
    """Switches to a workspace: a number, "next" or "prev".

    Newer Hyprland builds (and Omarchy's Lua config) dispatch through Lua:
    hyprctl dispatch is a Lua shorthand and hl.dsp.focus takes the workspace
    as a string or number. Older builds use `hyprctl dispatch workspace N`.
    """
    if target in ("next", "prev"):
        lua_target = "r+1" if target == "next" else "r-1"
        classic = "e+1" if target == "next" else "e-1"
    else:
        try:
            number = int(target)
        except (TypeError, ValueError):
            return False
        lua_target = str(number)
        classic = str(number)
    env = _hypr_env()
    try:
        result = subprocess.run(
            ["hyprctl", "eval", f'hl.dispatch(hl.dsp.focus({{ workspace = "{lua_target}" }}))'],
            capture_output=True, text=True, timeout=3, env=env)
        combined = ((result.stdout or "") + (result.stderr or "")).lower()
        if result.returncode == 0 and "error" not in combined:
            return True
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        result = subprocess.run(["hyprctl", "dispatch", "workspace", classic],
                                capture_output=True, text=True, timeout=3, env=env)
        combined = ((result.stdout or "") + (result.stderr or "")).lower()
        return result.returncode == 0 and "error" not in combined
    except (OSError, subprocess.SubprocessError):
        return False


def bar_weather_opt_in():
    """True when the user allowed the phone's Weather page to fetch forecasts
    through this computer (it needs the desktop location and makes an outbound
    request). Off by default; `omarchy-remote weather on` enables it."""
    return bool(load_settings().get("barWeather"))


def bar_weather_enabled():
    """Weather data is served only with the local opt-in and only while the
    Weather widget is actually on the computer's bar."""
    if not bar_weather_opt_in():
        return False
    return any(item_id == "yhcramo.weather" for item_id, _settings in shell_layout())


WEATHER_MAX_BYTES = 256 * 1024
WEATHER_DEADLINE_SECONDS = 8.0


class _WeatherAbort(Exception):
    pass


def _fetch_weather_json(path, limit, deadline):
    """Fetches an HTTPS JSON document within a hard total deadline.

    The whole operation runs in a worker thread; the caller waits until the
    deadline and, when it passes, shuts the socket down so a pending connect or
    read is interrupted immediately instead of waiting for the network. Each
    socket operation additionally gets the remaining budget as its timeout, so
    a slow trickle cannot stretch the total either.
    """
    result = {}
    done = threading.Event()
    state = {"connection": None, "aborted": False}
    lock = threading.Lock()

    def remaining():
        left = deadline - time.monotonic()
        if left <= 0 or state["aborted"]:
            raise _WeatherAbort("weather response deadline exceeded")
        return left

    def abort():
        with lock:
            state["aborted"] = True
            connection = state["connection"]
        if connection is not None:
            sock = getattr(connection, "sock", None)
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            try:
                connection.close()
            except (OSError, ValueError):
                pass

    def work():
        connection = None
        try:
            connection = http.client.HTTPSConnection("api.open-meteo.com", timeout=remaining())
            with lock:
                if state["aborted"]:
                    raise _WeatherAbort("weather response deadline exceeded")
                state["connection"] = connection
            connection.request("GET", path, headers={
                "User-Agent": "omarchy-shell (+https://github.com/omacom/omarchy)",
                "Accept": "application/json",
            })
            if connection.sock is not None:
                connection.sock.settimeout(remaining())
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError(f"weather response HTTP {response.status}")
            chunks = []
            total = 0
            while True:
                if connection.sock is not None:
                    connection.sock.settimeout(remaining())
                try:
                    chunk = response.read(16384)
                except OSError as error:
                    if state["aborted"]:
                        raise _WeatherAbort("weather response deadline exceeded") from error
                    raise
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:
                    raise ValueError("weather response too large")
                chunks.append(chunk)
            body = b"".join(chunks)
            if state["aborted"]:
                raise _WeatherAbort("weather response deadline exceeded")
            result["value"] = json.loads(body.decode("utf-8"))
        except BaseException as error:  # noqa: BLE001 - handed to the caller
            result["error"] = error
        finally:
            if connection is not None:
                try:
                    connection.close()
                except (OSError, ValueError):
                    pass
            done.set()

    worker = threading.Thread(target=work, name="rusthud-weather", daemon=True)
    worker.start()
    left = deadline - time.monotonic()
    if not done.wait(max(0.0, left)):
        abort()
        raise TimeoutError("weather response deadline exceeded")
    worker.join(timeout=0.2)
    if state["aborted"]:
        raise TimeoutError("weather response deadline exceeded")
    if "error" in result:
        error = result["error"]
        if isinstance(error, _WeatherAbort):
            raise TimeoutError("weather response deadline exceeded")
        raise error
    return result["value"]


def _weather_location():
    state = os.environ.get("XDG_STATE_HOME",
                           os.path.expanduser("~/.local/state"))
    for path in (os.path.join(state, "omarchy", "settings", "weather.json"),
                 os.path.join(os.path.expanduser("~/.config"), "omarchy", "weather.json")):
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            try:
                lat = float(data.get("latitude"))
                lon = float(data.get("longitude"))
            except (TypeError, ValueError):
                continue
            name = str(data.get("name") or "").strip() or f"{lat:.2f},{lon:.2f}"
            return name, lat, lon
    return "", None, None


def _weather_unit():
    for entry_id, settings in shell_layout():
        if entry_id == "yhcramo.weather":
            unit = str(settings.get("unit") or "metric").lower()
            return "imperial" if unit.startswith("imperial") else "metric"
    return "metric"


def _shell_ipc(target_and_method, *args):
    """Runs `omarchy-shell <target> <method> <args...>` and returns its reply.

    The Omarchy shell owns shell.json: its IPC mutator reads the live config it
    holds, applies the change and persists it atomically, so a change made here
    cannot overwrite the shell's own concurrent edits the way rewriting the
    file from a private copy could.
    """
    tool = shutil.which("omarchy-shell")
    if not tool:
        return None
    try:
        result = subprocess.run([tool, *target_and_method, *args], capture_output=True,
                                text=True, timeout=6)
    except (OSError, subprocess.SubprocessError):
        return None
    return (result.stdout or "").strip() if result.returncode == 0 else None


def _set_weather_unit(unit):
    """Sets the Weather bar widget's unit through the shell's own settings writer."""
    if unit not in ("metric", "imperial"):
        return False
    reply = _shell_ipc(("shell", "setBarWidget"), "yhcramo.weather", "unit",
                       json.dumps(unit), "{}")
    return reply == "ok"


def _weather_with_unit(data):
    """Returns a copy of the metric forecast converted to the widget's unit."""
    unit = _weather_unit()
    out = dict(data)
    out["unit"] = "F" if unit == "imperial" else "C"
    if unit != "imperial" or not data.get("current"):
        return out
    current = dict(data.get("current") or {})
    current["temp"] = _c_to_f(current.get("temp"))
    current["apparent"] = _c_to_f(current.get("apparent"))
    wind = _as_float(current.get("wind"), None)
    current["wind"] = round(wind * 0.621371, 1) if wind is not None else None
    out["current"] = current
    out["hourly"] = [
        {**entry, "temp": _c_to_f(entry.get("temp"))} for entry in (data.get("hourly") or [])
    ]
    out["daily"] = [
        {**entry, "max": _c_to_f(entry.get("max")), "min": _c_to_f(entry.get("min"))}
        for entry in (data.get("daily") or [])
    ]
    return out


def _c_to_f(value):
    try:
        return round(float(value) * 9.0 / 5.0 + 32.0, 1)
    except (TypeError, ValueError):
        return value


def bar_weather():
    """Current conditions, the next 24 hours and 7 days from Open-Meteo."""
    with WEATHER_LOCK:
        now = time.time()
        cached = WEATHER_CACHE["data"]
        if cached is not None and now - WEATHER_CACHE["at"] < WEATHER_TTL:
            return _weather_with_unit(cached)
    name, lat, lon = _weather_location()
    if lat is None or lon is None:
        return {"where": "", "error": "No weather location set on the computer"}
    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat:.4f}&longitude={lon:.4f}"
        "&current=temperature_2m,apparent_temperature,relative_humidity_2m,"
        "weather_code,wind_speed_10m"
        "&hourly=temperature_2m,weather_code,precipitation_probability"
        "&daily=weather_code,temperature_2m_max,temperature_2m_min"
        "&timezone=auto&forecast_days=7&wind_speed_unit=kmh"
    )
    try:
        deadline = time.monotonic() + WEATHER_DEADLINE_SECONDS
        path = url.split("open-meteo.com", 1)[1]
        raw = _fetch_weather_json(path, WEATHER_MAX_BYTES, deadline)
    except (OSError, ValueError, http.client.HTTPException, TimeoutError) as error:
        if cached is not None:
            return cached
        return {"where": name, "error": str(error)[:120]}
    current = raw.get("current") or {}
    hourly_raw = raw.get("hourly") or {}
    daily_raw = raw.get("daily") or {}
    current_time = str(current.get("time") or "")
    times = list(hourly_raw.get("time") or [])
    temps = list(hourly_raw.get("temperature_2m") or [])
    codes = list(hourly_raw.get("weather_code") or [])
    precips = list(hourly_raw.get("precipitation_probability") or [])
    start = 0
    if current_time in times:
        start = times.index(current_time)
    elif current_time[:13] in [t[:13] for t in times]:
        start = [t[:13] for t in times].index(current_time[:13])
    hourly = []
    for index in range(start, min(start + 24, len(times))):
        hourly.append({
            "time": times[index],
            "temp": temps[index] if index < len(temps) else None,
            "code": codes[index] if index < len(codes) else 0,
            "precip": precips[index] if index < len(precips) else None,
        })
    days = list(daily_raw.get("time") or [])
    dmax = list(daily_raw.get("temperature_2m_max") or [])
    dmin = list(daily_raw.get("temperature_2m_min") or [])
    dcode = list(daily_raw.get("weather_code") or [])
    daily = []
    for index, day in enumerate(days[:7]):
        daily.append({
            "date": day,
            "max": dmax[index] if index < len(dmax) else None,
            "min": dmin[index] if index < len(dmin) else None,
            "code": dcode[index] if index < len(dcode) else 0,
        })
    code = _as_int(current.get("weather_code"), 0)
    data = {
        "where": name,
        "unit": "C",
        "current": {
            "temp": current.get("temperature_2m"),
            "apparent": current.get("apparent_temperature"),
            "humidity": current.get("relative_humidity_2m"),
            "wind": current.get("wind_speed_10m"),
            "code": code,
            "text": WMO_TEXT.get(code, ""),
            "time": current_time,
        },
        "hourly": hourly,
        "daily": daily,
        "updated": int(now),
    }
    with WEATHER_LOCK:
        WEATHER_CACHE["at"] = now
        WEATHER_CACHE["data"] = data
    return _weather_with_unit(data)


def bar_system():
    snapshot = STATS.snapshot()
    uptime = None
    try:
        with open("/proc/uptime", encoding="utf-8") as handle:
            uptime = int(float(handle.read().split()[0]))
    except (OSError, ValueError):
        pass
    return {
        "cpu": {**(snapshot.get("cpu") or {}), "cores": os.cpu_count() or 0},
        "gpu": snapshot.get("gpu") or {},
        "ram": snapshot.get("ram") or {},
        "disk": snapshot.get("disk") or {},
        "host": os.uname().nodename,
        "uptime": uptime,
        "processes": _top_processes(),
    }


def _top_processes(limit=8):
    out = _run_command(["ps", "-eo", "pid,comm,%cpu,rss", "--sort=-%cpu", "--no-headers"], timeout=3)
    processes = []
    for line in out.splitlines()[: limit * 3]:
        parts = line.split()
        if len(parts) < 4:
            continue
        try:
            pid = int(parts[0])
            cpu = float(parts[2].replace(",", "."))
            rss_kb = int(parts[3])
        except ValueError:
            continue
        processes.append({
            "pid": pid,
            "name": " ".join(parts[1:-2]),
            "cpu": round(cpu, 1),
            "rssMb": round(rss_kb / 1024.0, 1),
        })
        if len(processes) >= limit:
            break
    return processes


def bar_elsewhen(settings):
    cities = []
    for city in settings.get("cities") or []:
        if isinstance(city, dict) and city.get("name") and city.get("zone"):
            cities.append({"name": str(city["name"]), "zone": str(city["zone"])})
    return {"cities": cities, "now": int(time.time()), "units": settings.get("units", "C")}


def bar_clock(settings):
    return {
        "format": settings.get("format") or "ddd d MMM HH:mm",
        "formatAlt": settings.get("formatAlt") or "",
        "now": int(time.time()),
    }


def bar_workspaces():
    spaces = hypr_json("workspaces", "-j") or []
    active = hypr_json("activeworkspace", "-j") or {}
    active_id = active.get("id") if isinstance(active, dict) else None
    active_id = _as_int(active_id, 0)
    items = []
    seen = set()
    for space in spaces if isinstance(spaces, list) else []:
        if not isinstance(space, dict):
            continue
        space_id = _as_int(space.get("id"), 0)
        if space_id <= 0 or space_id in seen:
            continue
        seen.add(space_id)
        items.append({
            "id": space_id,
            "name": str(space.get("name") or space_id),
            "monitor": str(space.get("monitor") or ""),
            "windows": 0,
            "active": space_id == active_id,
        })
    # A workspace that was just switched to may have no windows yet and not be
    # in `hyprctl workspaces` on every Hyprland build; keep it in the list.
    if active_id > 0 and active_id not in seen:
        items.append({
            "id": active_id,
            "name": str(active.get("name") or active_id),
            "monitor": str(active.get("monitor") or ""),
            "windows": 0,
            "active": True,
        })
    windows = []
    clients = hypr_json("clients", "-j") or []
    for client in clients if isinstance(clients, list) else []:
        if not isinstance(client, dict) or not client.get("address"):
            continue
        workspace = client.get("workspace")
        ws_id = _as_int(workspace.get("id") if isinstance(workspace, dict) else workspace, 0)
        if ws_id <= 0:
            continue
        windows.append({
            "address": str(client.get("address")),
            "workspace": ws_id,
            "class": str(client.get("class") or ""),
            "title": str(client.get("title") or ""),
            "floating": bool(client.get("floating")),
        })
    # The window count comes from the same client list the phone draws its app
    # tiles from, so the tab count and the tiles always agree.
    counts = {}
    for window in windows:
        counts[window["workspace"]] = counts.get(window["workspace"], 0) + 1
    for workspace_id, count in counts.items():
        if workspace_id not in seen:
            seen.add(workspace_id)
            items.append({
                "id": workspace_id,
                "name": str(workspace_id),
                "monitor": "",
                "windows": count,
                "active": workspace_id == active_id,
            })
    for item in items:
        item["windows"] = counts.get(item["id"], 0)
    items.sort(key=lambda item: item["id"])
    windows.sort(key=lambda item: (item["workspace"], item["class"].lower(), item["title"].lower()))
    highest = max([item["id"] for item in items] + [1])
    return {
        "workspaces": items,
        "windows": windows,
        "active": active_id,
        "monitor": str(active.get("monitor") or "") if isinstance(active, dict) else "",
        "count": max(4, highest),
    }


def hypr_move_window(address, workspace):
    """Moves a window to a workspace without following it."""
    if not re.fullmatch(r"0x[0-9a-fA-F]+", address or ""):
        return False
    try:
        workspace = int(workspace)
    except (TypeError, ValueError):
        return False
    env = _hypr_env()
    try:
        result = subprocess.run(
            ["hyprctl", "eval",
             f'hl.dispatch(hl.dsp.window.move({{ window = "address:{address}", workspace = "{workspace}", follow = false }}))'],
            capture_output=True, text=True, timeout=3, env=env)
        combined = ((result.stdout or "") + (result.stderr or "")).lower()
        if result.returncode == 0 and "error" not in combined:
            return True
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        result = subprocess.run(
            ["hyprctl", "dispatch", "movetoworkspacesilent", f"{workspace},address:{address}"],
            capture_output=True, text=True, timeout=3, env=env)
        combined = ((result.stdout or "") + (result.stderr or "")).lower()
        return result.returncode == 0 and "error" not in combined
    except (OSError, subprocess.SubprocessError):
        return False


def window_icon(class_name):
    """(bytes, content type) for the icon of the app owning a window class.

    Matches the desktop entry by StartupWMClass first, then by entry id, file
    name or display name (case-insensitive), and resolves its Icon= through the
    same validated theme lookup the Apps page uses.
    """
    wanted = (class_name or "").strip().lower()
    if not wanted:
        return None
    apps = bar_menu()["apps"]
    candidates = []
    for app in apps:
        keys = [
            (app.get("wmClass") or "").lower(),
            (app.get("id") or "").lower(),
            (app.get("id") or "").rsplit(".", 1)[-1].lower(),
            (app.get("name") or "").lower(),
        ]
        if wanted in keys:
            candidates.append((keys.index(wanted), app))
    candidates.sort(key=lambda item: item[0])
    for _priority, app in candidates:
        response = _icon_response(resolve_app_icon(app.get("icon") or ""))
        if response is not None:
            return response
    return None

def bar_audio():
    state = volume_state()
    inspect = wpctl("inspect", "@DEFAULT_AUDIO_SINK@")
    match = (re.search(r'node\.description = "([^"]*)"', inspect)
             or re.search(r'node\.nick = "([^"]*)"', inspect)
             or re.search(r'node\.name = "([^"]*)"', inspect))
    state["sink"] = match.group(1) if match else ""
    default_name = _run_command(["pactl", "get-default-sink"]).strip()
    sinks = []
    raw = _run_command(["pactl", "-f", "json", "list", "sinks"])
    try:
        parsed = json.loads(raw or "[]")
    except ValueError:
        parsed = []
    for sink in parsed if isinstance(parsed, list) else []:
        if not isinstance(sink, dict) or not sink.get("name"):
            continue
        volumes = list((sink.get("volume") or {}).values())
        percent = None
        if volumes:
            match = re.search(r"(\d+)%", str(volumes[0].get("value_percent") or ""))
            if match:
                percent = int(match.group(1))
        sinks.append({
            "name": str(sink.get("name")),
            "description": str(sink.get("description") or sink.get("name")),
            "driver": str(sink.get("driver") or ""),
            "muted": bool(sink.get("mute")),
            "volume": percent,
            "default": str(sink.get("name")) == default_name,
            "active": str(sink.get("state") or "").upper() == "RUNNING",
        })
    sinks.sort(key=lambda item: (not item["default"], item["description"].lower()))
    state["sinks"] = sinks
    state["defaultSink"] = default_name
    default_source = _run_command(["pactl", "get-default-source"]).strip()
    sources = []
    raw_sources = _run_command(["pactl", "-f", "json", "list", "sources"])
    try:
        parsed_sources = json.loads(raw_sources or "[]")
    except ValueError:
        parsed_sources = []
    for source in parsed_sources if isinstance(parsed_sources, list) else []:
        if not isinstance(source, dict) or not source.get("name"):
            continue
        if str(source.get("monitor_of_sink") or "") not in ("", "None"):
            continue
        if str(source.get("name", "")).endswith(".monitor"):
            continue
        volumes = list((source.get("volume") or {}).values())
        percent = None
        if volumes:
            match = re.search(r"(\d+)%", str(volumes[0].get("value_percent") or ""))
            if match:
                percent = int(match.group(1))
        sources.append({
            "name": str(source.get("name")),
            "description": str(source.get("description") or source.get("name")),
            "muted": bool(source.get("mute")),
            "volume": percent,
            "default": str(source.get("name")) == default_source,
        })
    sources.sort(key=lambda item: (not item["default"], item["description"].lower()))
    state["sources"] = sources
    state["defaultSource"] = default_source
    return state


NET_RATE = {"at": 0.0, "rx": 0, "tx": 0, "rx_kib_s": 0.0, "tx_kib_s": 0.0}
NET_RATE_LOCK = threading.Lock()
PING_CACHE = {"at": 0.0, "ms": None, "target": ""}
PING_TTL = 4.0


def _net_totals():
    rx = tx = 0
    try:
        with open("/proc/net/dev", encoding="utf-8") as handle:
            lines = handle.readlines()[2:]
    except OSError:
        return 0, 0
    for line in lines:
        if ":" not in line:
            continue
        name, data = line.split(":", 1)
        if name.strip() == "lo":
            continue
        fields = data.split()
        if len(fields) >= 9:
            try:
                rx += int(fields[0])
                tx += int(fields[8])
            except ValueError:
                pass
    return rx, tx


def net_throughput():
    """Download / upload rate in KiB/s between two consecutive calls."""
    rx, tx = _net_totals()
    now = time.time()
    with NET_RATE_LOCK:
        last = NET_RATE.get("at", 0.0)
        if last and now > last:
            dt = now - last
            NET_RATE["rx_kib_s"] = max(0.0, (rx - NET_RATE.get("rx", rx)) / dt / 1024.0)
            NET_RATE["tx_kib_s"] = max(0.0, (tx - NET_RATE.get("tx", tx)) / dt / 1024.0)
        NET_RATE["at"] = now
        NET_RATE["rx"] = rx
        NET_RATE["tx"] = tx
        return round(NET_RATE["rx_kib_s"], 1), round(NET_RATE["tx_kib_s"], 1)


def _default_gateway():
    for line in _run_command(["ip", "route"]).splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[0] == "default" and parts[1] == "via":
            return parts[2]
    return ""


def net_ping():
    """Round-trip time to the default gateway in ms (cached a few seconds)."""
    now = time.time()
    with NET_RATE_LOCK:
        if now - PING_CACHE["at"] < PING_TTL:
            return PING_CACHE["ms"], PING_CACHE["target"]
    target = _default_gateway() or "1.1.1.1"
    out = _run_command(["ping", "-c", "1", "-W", "1", target], timeout=3)
    match = re.search(r"time[=<]\s*([0-9.]+)\s*ms", out)
    ms = round(float(match.group(1)), 1) if match else None
    with NET_RATE_LOCK:
        PING_CACHE["at"] = time.time()
        PING_CACHE["ms"] = ms
        PING_CACHE["target"] = target
    return ms, target


def _nm_device_path():
    """D-Bus object path of the first Wi-Fi device."""
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    result = bus.call_sync(
        "org.freedesktop.NetworkManager", "/org/freedesktop/NetworkManager",
        "org.freedesktop.DBus.Properties", "Get",
        GLib.Variant("(ss)", ("org.freedesktop.NetworkManager", "Devices")),
        None, Gio.DBusCallFlags.NONE, 3000, None)
    for device in result.unpack()[0]:
        kind = bus.call_sync(
            "org.freedesktop.NetworkManager", device,
            "org.freedesktop.DBus.Properties", "Get",
            GLib.Variant("(ss)", ("org.freedesktop.NetworkManager.Device", "DeviceType")),
            None, Gio.DBusCallFlags.NONE, 3000, None).unpack()[0]
        if int(kind) == 2:  # NM_DEVICE_TYPE_WIFI
            return bus, device
    return bus, None


def _active_connection_names():
    """Names of the NetworkManager connections that are active right now."""
    try:
        result = subprocess.run(["nmcli", "-t", "-f", "NAME", "connection", "show", "--active"],
                                capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return set()
    if result.returncode != 0:
        return set()
    return {line.strip() for line in (result.stdout or "").splitlines() if line.strip()}


def nm_wifi_connect(ssid, password=""):
    """Connects to a Wi-Fi network; returns an error string or None.

    The password never appears in a process argument list: a saved profile
    with that SSID is activated through `nmcli connection up uuid <uuid>`,
    and a new network is handed to NetworkManager over D-Bus
    (AddAndActivateConnection), which keeps the pre-shared key out of
    `ps`/`/proc` for other local users.
    """
    if not ssid:
        return "bad ssid"
    try:
        saved = subprocess.run(
            ["nmcli", "-t", "-f", "UUID,NAME,TYPE", "connection", "show"],
            capture_output=True, text=True, timeout=6)
        for line in (saved.stdout or "").splitlines():
            parts = line.split(":")
            if len(parts) >= 3 and parts[1] == ssid and parts[2] == "802-11-wireless":
                # Saved profile: activation uses NetworkManager's own secret
                # store; no secret is passed here. Its exit status decides,
                # and the active connection list confirms the result.
                up = subprocess.run(
                    ["nmcli", "connection", "up", "uuid", parts[0]],
                    capture_output=True, text=True, timeout=30)
                if up.returncode == 0 and ssid in _active_connection_names():
                    return None
                break
    except (OSError, subprocess.SubprocessError):
        pass
    connection_path = None
    bus = None
    try:
        bus, device = _nm_device_path()
        if device is None:
            return "No Wi-Fi device"
        connection = {
            "connection": {"id": GLib.Variant("s", ssid), "type": GLib.Variant("s", "802-11-wireless")},
            "802-11-wireless": {
                "ssid": GLib.Variant("ay", ssid.encode("utf-8")),
                "mode": GLib.Variant("s", "infrastructure"),
            },
        }
        if password:
            connection["802-11-wireless-security"] = {
                "key-mgmt": GLib.Variant("s", "wpa-psk"),
                "psk": GLib.Variant("s", password),
            }
        result = bus.call_sync(
            "org.freedesktop.NetworkManager", "/org/freedesktop/NetworkManager",
            "org.freedesktop.NetworkManager", "AddAndActivateConnection",
            GLib.Variant("(a{sa{sv}}oo)", (connection, device, "/")),
            None, Gio.DBusCallFlags.NONE, 30000, None)
        connection_path, active_path = result.unpack()
        # Activation is asynchronous: wait for the active connection to reach
        # "activated" (2); state 4 means it failed (bad password, no network).
        deadline = time.monotonic() + 20.0
        activated = False
        while time.monotonic() < deadline:
            try:
                state = bus.call_sync(
                    "org.freedesktop.NetworkManager", active_path,
                    "org.freedesktop.DBus.Properties", "Get",
                    GLib.Variant("(ss)", ("org.freedesktop.NetworkManager.Connection.Active", "State")),
                    None, Gio.DBusCallFlags.NONE, 2000, None).unpack()[0]
            except GLib.Error:
                break  # the active connection is already gone: activation failed
            state = int(state)
            if state == 2:
                activated = True
                break
            if state == 4:
                break
            time.sleep(0.4)
        if activated:
            return None
    except GLib.Error as error:
        message = error.message or "Connection failed"
        if "Secrets were required" in message or "InvalidProperty" in message:
            message = "Wrong password or the network refused it"
        return message[:120]
    except (OSError, ValueError, TypeError, GLib.Error) as error:
        return str(error)[:120]
    finally:
        if bus is not None and connection_path and not (locals().get("activated") is True):
            # Remove the profile a failed attempt created so it does not linger
            # in the saved networks.
            try:
                bus.call_sync(
                    "org.freedesktop.NetworkManager", connection_path,
                    "org.freedesktop.NetworkManager.Settings.Connection", "Delete",
                    None, None, Gio.DBusCallFlags.NONE, 3000, None)
            except (OSError, GLib.Error):
                pass
    return "Could not connect: wrong password or the network is out of range"


def bar_network():
    connections = []
    active_names = set()
    out = _run_command(["nmcli", "-t", "-f", "NAME,TYPE,DEVICE", "connection", "show", "--active"])
    for line in out.splitlines():
        parts = line.split(":")
        if len(parts) >= 3 and parts[0] and parts[1] != "loopback":
            connections.append({"name": parts[0], "type": parts[1], "device": parts[2], "active": True})
            active_names.add(parts[0])
    saved = []
    for line in _run_command(["nmcli", "-t", "-f", "NAME,TYPE,DEVICE", "connection", "show"]).splitlines():
        parts = line.split(":")
        if len(parts) < 3 or not parts[0] or parts[1] in ("loopback",):
            continue
        saved.append({
            "name": parts[0],
            "type": parts[1],
            "device": parts[2],
            "active": parts[0] in active_names,
        })
    devices = []
    for line in _run_command(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"]).splitlines():
        parts = line.split(":")
        if len(parts) < 4 or parts[1] in ("loopback", "wifi-p2p"):
            continue
        devices.append({"device": parts[0], "type": parts[1], "state": parts[2], "connection": parts[3]})
    wifi = None
    wifi_networks = []
    radio = "enabled" in _run_command(["nmcli", "radio", "wifi"])
    wifi_device = next((d["device"] for d in devices if d["type"] == "wifi"), "")
    if wifi_device:
        for line in _run_command(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY",
                                  "device", "wifi", "list", "--rescan", "no"]).splitlines():
            # SSID may contain ':' so split from the right: IN-USE, SSID, SIGNAL, SECURITY
            parts = line.split(":")
            if len(parts) < 4:
                continue
            in_use, security, signal = parts[0], parts[-1], parts[-2]
            ssid = ":".join(parts[1:-2])
            if not ssid:
                continue
            entry = {
                "ssid": ssid,
                "signal": int(signal) if signal.isdigit() else None,
                "security": security.strip(),
                "inUse": in_use.strip() == "*",
            }
            wifi_networks.append(entry)
            if entry["inUse"] and wifi is None:
                wifi = entry
        wifi_networks.sort(key=lambda item: (-(item["signal"] or 0), item["ssid"]))
    ip = ""
    for line in _run_command(["ip", "-4", "-o", "addr", "show", "scope", "global"]).splitlines():
        bits = line.split()
        if len(bits) >= 4 and bits[1].startswith(("en", "wl")):
            ip = bits[3].split("/")[0]
            break
    down, up = net_throughput()
    ping_ms, ping_target = net_ping()
    primary = "wireless" if any(c["type"].startswith(("802-11", "wifi")) for c in connections) else (
        "wired" if any(c["type"].startswith("802-3") for c in connections) else "offline")
    return {
        "connections": connections,
        "saved": saved,
        "devices": devices,
        "wifi": wifi,
        "wifiNetworks": wifi_networks,
        "wifiRadio": radio,
        "wifiDevice": wifi_device,
        "primary": primary,
        "ip": ip,
        "downKib": down,
        "upKib": up,
        "pingMs": ping_ms,
        "pingTarget": ping_target,
    }


def bar_bluetooth():
    info = _run_command(["bluetoothctl", "show"])
    alias = re.search(r"Alias:\s*(.+)", info)
    mac = re.search(r"Controller\s+([0-9A-F:]+)", info)
    connected = []
    connected_macs = set()
    for line in _run_command(["bluetoothctl", "devices", "Connected"]).splitlines():
        parts = line.split(" ", 2)
        if len(parts) == 3 and parts[0] == "Device":
            connected.append({"mac": parts[1], "name": parts[2]})
            connected_macs.add(parts[1].upper())
    devices = []
    for line in _run_command(["bluetoothctl", "devices"]).splitlines():
        parts = line.split(" ", 2)
        if len(parts) != 3 or parts[0] != "Device":
            continue
        device_mac, name = parts[1], parts[2]
        devices.append({
            "mac": device_mac,
            "name": name,
            "connected": device_mac.upper() in connected_macs,
        })
    devices.sort(key=lambda item: (not item["connected"], item["name"].lower()))
    return {
        "powered": "Powered: yes" in info,
        "alias": alias.group(1).strip() if alias else "",
        "mac": mac.group(1) if mac else "",
        "connected": connected,
        "devices": devices,
    }


def bar_power():
    profiles = []
    for line in _run_command(["omarchy-powerprofiles-list", "--active-state"]).splitlines():
        parts = line.split()
        if parts and re.fullmatch(r"[a-z-]+", parts[0]):
            profiles.append({"name": parts[0], "active": len(parts) > 1 and parts[1] == "1"})
    on_ac = True
    battery = None
    try:
        for name in sorted(os.listdir("/sys/class/power_supply")):
            if not name.startswith("BAT"):
                continue
            base = os.path.join("/sys/class/power_supply", name)
            try:
                capacity = int(open(os.path.join(base, "capacity"), encoding="utf-8").read().strip())
            except (OSError, ValueError):
                capacity = None
            status = Stats._read(os.path.join(base, "status"))
            battery = {"percent": capacity, "status": status}
            break
    except OSError:
        pass
    if battery and str(battery.get("status") or "").lower() == "discharging":
        on_ac = False
    profile = _run_command(["powerprofilesctl", "get"]).strip() or None
    return {"battery": battery, "profile": profile, "profiles": profiles, "onAc": on_ac}


MONITOR_SCALE_PRESETS = ["1", "1.25", "1.6", "2", "3", "4"]
TEXT_SIZE_MIN = 9
TEXT_SIZE_MAX = 20


def _gcd(a, b):
    while b:
        a, b = b, a % b
    return a


def _clean_scale(scale, width, height):
    """Omarchy's effective scale for a requested one (same rule the shell
    uses: the scale snaps to 1/120 steps that divide the mode)."""
    try:
        requested, w, h = float(scale), float(width), float(height)
    except (TypeError, ValueError):
        return ""
    if requested <= 0 or w <= 0 or h <= 0:
        return ""
    divisor = _gcd(round(w * 120), round(h * 120))
    units = min(round(requested * 120), divisor)
    while divisor % units != 0:
        units += 1
    value = units / 120.0
    return str(round(value * 100) / 100)


def _monitor_state():
    """(brightness, focused name, monitors) from Omarchy's monitor state."""
    out = _run_command(["omarchy-monitor-state"], timeout=4)
    lines = out.splitlines()
    brightness = None
    focused = ""
    monitors = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            try:
                monitors = json.loads(stripped)
            except ValueError:
                pass
            continue
        if brightness is None:
            try:
                brightness = int(stripped)
                continue
            except ValueError:
                pass
        if stripped and not focused and not stripped.startswith(("{", "[")):
            focused = stripped
    return brightness, focused, monitors if isinstance(monitors, list) else []


def _text_size_state():
    out = _run_command(["omarchy-display-text-size"], timeout=3)
    size = re.search(r"text size:\s*(\d+)", out)
    gtk = re.search(r"text-scaling-factor:\s*([0-9.]+)", out)
    term = re.search(r"terminal font:\s*(\d+)", out)
    return {
        "px": int(size.group(1)) if size else 12,
        "min": TEXT_SIZE_MIN,
        "max": TEXT_SIZE_MAX,
        "gtk": float(gtk.group(1)) if gtk else 1.0,
        "terminalPt": int(term.group(1)) if term else 9,
    }


def bar_monitor():
    out = _run_command(["hyprctl", "monitors", "-j"], timeout=3)
    try:
        live = json.loads(out or "[]")
    except ValueError:
        live = []
    brightness, focused_name, state_monitors = _monitor_state()
    state_by_name = {m.get("name"): m for m in state_monitors if isinstance(m, dict)}
    out_list = []
    for monitor in live if isinstance(live, list) else []:
        if not isinstance(monitor, dict):
            continue
        name = str(monitor.get("name") or "")
        try:
            refresh = round(_as_float(monitor.get("refreshRate"), 0.0), 1)
        except (TypeError, ValueError):
            refresh = 0.0
        width = _as_int(monitor.get("width"), 0)
        height = _as_int(monitor.get("height"), 0)
        try:
            scale = float(monitor.get("scale") or 1.0)
        except (TypeError, ValueError):
            scale = 1.0
        modes = monitor.get("availableModes") or (state_by_name.get(name) or {}).get("availableModes") or []
        prefix = f"{width}x{height}@"
        rates = {}
        for mode in modes if isinstance(modes, list) else []:
            text = str(mode)
            if text.startswith(prefix) and text.endswith("Hz"):
                try:
                    rate = float(text[len(prefix):-2])
                except ValueError:
                    continue
                whole = round(rate)
                if whole not in rates or rate > rates[whole]:
                    rates[whole] = rate
        refreshes = [{"rate": rates[k], "whole": k} for k in sorted(rates, reverse=True)]
        scales = []
        for preset in MONITOR_SCALE_PRESETS:
            effective = _clean_scale(preset, width, height)
            if not any(item["effective"] == effective for item in scales):
                scales.append({"value": preset, "effective": effective})
        focused = bool(monitor.get("focused")) or name == focused_name
        out_list.append({
            "name": name,
            "description": str(monitor.get("description") or ""),
            "width": width,
            "height": height,
            "refresh": refresh,
            "scale": scale,
            "rotation": _as_int(monitor.get("transform"), 0),
            "focused": focused,
            "brightness": brightness if focused else None,
            "refreshes": refreshes,
            "scales": scales,
        })
    return {
        "monitors": out_list,
        "focused": focused_name,
        "textSize": _text_size_state(),
    }


def bar_keyboard():
    data = hypr_json("getoption", "input:kb_layout", "-j") or {}
    layout = str(data.get("str") or data.get("value") or "") if isinstance(data, dict) else ""
    keys = []
    devices = hypr_json("devices", "-j") or {}
    if isinstance(devices, dict):
        for keyboard in devices.get("keyboards") or []:
            if isinstance(keyboard, dict) and keyboard.get("name"):
                keys.append({
                    "name": str(keyboard.get("name")),
                    "layout": str(keyboard.get("layout") or ""),
                })
    if not layout and keys:
        layout = keys[0]["layout"]
    return {"layout": layout, "keyboards": keys}


def bar_updates():
    now = time.time()
    if now - UPDATE_CACHE["at"] > 1800:
        try:
            result = subprocess.run(["omarchy-update-available"], capture_output=True,
                                    text=True, timeout=20)
            UPDATE_CACHE["available"] = result.returncode == 0
            UPDATE_CACHE["at"] = now
        except (OSError, subprocess.SubprocessError):
            pass
    return {"available": bool(UPDATE_CACHE["available"])}


MENU_CACHE = {"at": 0.0, "apps": []}
MENU_TTL = 60.0
APP_DIRS = [
    ("~/.local/share/applications", os.path.expanduser("~/.local/share/applications")),
    ("/usr/local/share/applications", "/usr/local/share/applications"),
    ("/usr/share/applications", "/usr/share/applications"),
]


def bar_menu():
    """Applications from the desktop entry files (~/.local and /usr/share)."""
    now = time.time()
    with WEATHER_LOCK:
        if MENU_CACHE["apps"] and now - MENU_CACHE["at"] < MENU_TTL:
            return {"apps": MENU_CACHE["apps"]}
    apps = {}
    for _label, directory in APP_DIRS:
        try:
            names = sorted(name for name in os.listdir(directory) if name.endswith(".desktop"))
        except OSError:
            continue
        for name in names:
            app_id = name[:-len(".desktop")]
            if app_id in apps:
                continue
            try:
                with open(os.path.join(directory, name), encoding="utf-8", errors="replace") as handle:
                    text = handle.read()
            except OSError:
                continue
            values = {}
            in_entry = False
            for line in text.splitlines():
                line = line.strip()
                if line.startswith("["):
                    in_entry = line == "[Desktop Entry]"
                    continue
                if not in_entry or "=" not in line or line.startswith("#"):
                    continue
                key, value = line.split("=", 1)
                values.setdefault(key.strip(), value.strip())
            if values.get("Type", "Application") != "Application":
                continue
            if values.get("NoDisplay", "").lower() == "true" or values.get("Hidden", "").lower() == "true":
                continue
            name = values.get("Name", "")
            exec_line = values.get("Exec", "")
            if not name or not exec_line:
                continue
            apps[app_id] = {
                "id": app_id,
                "name": name,
                "comment": values.get("Comment", ""),
                "icon": values.get("Icon", ""),
                "wmClass": values.get("StartupWMClass", ""),
                "terminal": values.get("Terminal", "").lower() == "true",
                "categories": [c for c in values.get("Categories", "").split(";") if c][:4],
            }
    ordered = sorted(apps.values(), key=lambda item: item["name"].lower())
    with WEATHER_LOCK:
        MENU_CACHE["at"] = now
        MENU_CACHE["apps"] = ordered
    return {"apps": ordered}




def bar_menu_icon(app_id):
    """(bytes, content type) for one application's icon, or None."""
    for app in bar_menu()["apps"]:
        if app.get("id") == app_id:
            return _icon_response(resolve_app_icon(app.get("icon") or ""))
    return None


KNOWN_INDICATORS = [
    ("stay-awake", "Stay awake"),
    ("screen-recording", "Screen recording"),
    ("dnd", "Do not disturb"),
    ("night-light", "Night light"),
    ("remote-session", "Remote session"),
    ("reminder", "Reminders"),
]
INDICATOR_MAX_BYTES = 64


def _read_indicator(directory, name):
    """True/False for one indicator file, or None when it is absent/unsafe.

    Opens the known path with O_NOFOLLOW so a symlink is never followed,
    requires a regular file, and reads at most a few bytes: only the on/off
    state leaves this function, never the file's contents.
    """
    path = os.path.join(directory, name)
    fd = None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None
        data = os.read(fd, INDICATOR_MAX_BYTES)
    except OSError:
        return None
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
    text = data.decode("utf-8", "replace").strip()
    if name == "stay-awake":
        return bool(text)
    return bool(text) and text.lower() not in ("0", "off", "false", "no")


def bar_indicators():
    """The bar's indicator states: which status indicators are lit right now."""
    state = os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state"))
    indicators_dir = os.path.join(state, "omarchy", "indicators")
    items = []
    for name, label in KNOWN_INDICATORS:
        active = _read_indicator(indicators_dir, name)
        if active is None:
            continue
        items.append({"id": name, "label": label, "active": bool(active)})
    return {"indicators": items}


def bar_tray():
    """StatusNotifier tray items registered on the session bus."""
    items = []
    try:
        result = subprocess.run(
            ["busctl", "--user", "get-property", "org.kde.StatusNotifierWatcher",
             "/StatusNotifierWatcher", "org.kde.StatusNotifierWatcher",
             "RegisteredStatusNotifierItems"],
            capture_output=True, text=True, timeout=3)
        text = result.stdout or ""
        for match in re.finditer(r'"([^"]+)"', text):
            entry = match.group(1)
            if "/" in entry:
                service, path = entry.split("/", 1)
                service = service.split(".")[-1] if "." in service else service
                items.append({"id": entry, "name": service.replace("-", " ")})
            else:
                items.append({"id": entry, "name": entry})
    except (OSError, subprocess.SubprocessError):
        pass
    return {"items": items}


def bar_mv7plus():
    """Shure MV7+ microphone panel state from Omarchy's helper (read-only)."""
    tool = shutil.which("omarchy-audio-mv7plus")
    if not tool:
        return {"connected": False}
    out = _run_command([tool, "--json"], timeout=4)
    try:
        data = json.loads(out or "{}")
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("connected", False)
    return data


def bar_detail(item_id):
    if item_id == "yhcramo.weather":
        if not bar_weather_enabled():
            return None
        return bar_weather()
    if item_id == "yhcramo.system-stats":
        return bar_system()
    if item_id == "omarchy.elsewhen":
        return bar_elsewhen(_bar_settings(item_id))
    if item_id == "omarchy.clock":
        return bar_clock(_bar_settings(item_id))
    if item_id == "omarchy.workspaces":
        return bar_workspaces()
    if item_id == "omarchy.audio":
        return bar_audio()
    if item_id == "omarchy.network":
        return bar_network()
    if item_id == "omarchy.bluetooth":
        return bar_bluetooth()
    if item_id == "omarchy.power":
        return bar_power()
    if item_id == "omarchy.monitor":
        return bar_monitor()
    if item_id == "omarchy.agents":
        return bar_agents()
    if item_id == "omarchy.menu":
        return bar_menu()
    if item_id == "omarchy.indicators":
        return bar_indicators()
    if item_id == "omarchy.tray":
        return bar_tray()
    if item_id == "omarchy.mv7plus":
        return bar_mv7plus()
    if item_id == "omarchy.keyboard-layout":
        return bar_keyboard()
    if item_id == "omarchy.system-update":
        return bar_updates()
    return None


def bar_status(item_id):
    """One short line per widget for the selection list (fast paths only)."""
    try:
        if item_id == "yhcramo.weather":
            with WEATHER_LOCK:
                cached = WEATHER_CACHE["data"]
            if cached is None:
                cached = bar_weather()
            current = cached.get("current") or {}
            temp = current.get("temp")
            if temp is None or cached.get("error"):
                return cached.get("where") or "No location"
            value = _as_float(temp, None)
            if value is None:
                return cached.get("where") or "No location"
            return f"{round(value)}° · {current.get('text') or ''}".strip(" ·")
        if item_id == "yhcramo.system-stats":
            snap = STATS.snapshot()
            cpu = (snap.get("cpu") or {}).get("percent")
            ram = (snap.get("ram") or {}).get("percent")
            return f"CPU {cpu:.0f}% · RAM {ram:.0f}%" if cpu is not None and ram is not None else ""
        if item_id == "omarchy.elsewhen":
            cities = (_bar_settings(item_id).get("cities") or [])
            return f"{len(cities)} cities" if cities else "No cities"
        if item_id == "omarchy.clock":
            return time.strftime("%H:%M")
        if item_id == "omarchy.workspaces":
            data = bar_workspaces()
            count = len(data["workspaces"])
            return f"Workspace {data['active']} · {count} open" if count else ""
        if item_id == "omarchy.audio":
            data = bar_audio()
            return ("Muted" if data["muted"] else f"{data['volume']}%") + (f" · {data['sink']}" if data.get("sink") else "")
        if item_id == "omarchy.network":
            data = bar_network()
            if data["wifi"]:
                return data["wifi"]["ssid"]
            if data["connections"]:
                return data["connections"][0]["name"]
            return "Not connected"
        if item_id == "omarchy.bluetooth":
            data = bar_bluetooth()
            if not data["powered"]:
                return "Off"
            if data["connected"]:
                return f"{len(data['connected'])} connected"
            return "On"
        if item_id == "omarchy.power":
            data = bar_power()
            battery = data.get("battery")
            if battery and battery.get("percent") is not None:
                return f"{battery['percent']}% · {battery.get('status') or ''}".strip(" ·")
            return (data.get("profile") or "AC").capitalize()
        if item_id == "omarchy.monitor":
            data = bar_monitor()
            focused = next((m for m in data["monitors"] if m["focused"]), None) or (data["monitors"][0] if data["monitors"] else None)
            if focused:
                return f"{focused['width']}×{focused['height']} @ {focused['refresh']:g} Hz"
            return ""
        if item_id == "omarchy.agents":
            data = bar_agents()
            if data["total"] == 0:
                return "No agents"
            peak = data.get("peakLimit")
            parts = [f"{data['ready']} ready"]
            if peak is not None:
                parts.append(f"limit {round(peak)}%")
            elif data["todayPrompts"]:
                parts.append(f"{data['todayPrompts']} prompts today")
            return " · ".join(parts)
        if item_id == "omarchy.menu":
            return f"{len(bar_menu()['apps'])} apps"
        if item_id == "omarchy.indicators":
            active = [i["label"] for i in bar_indicators()["indicators"] if i["active"]]
            return ", ".join(active) if active else "None active"
        if item_id == "omarchy.tray":
            items = bar_tray()["items"]
            return f"{len(items)} items" if items else "Empty"
        if item_id == "omarchy.mv7plus":
            data = bar_mv7plus()
            return "Connected" if data.get("connected") else "Not connected"
        if item_id == "omarchy.keyboard-layout":
            return bar_keyboard().get("layout") or ""
        if item_id == "omarchy.system-update":
            return "Update available" if bar_updates().get("available") else "Up to date"
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return ""
    return ""


def bar_items():
    items = []
    for item_id, _settings in shell_layout():
        meta = BAR_SUPPORTED.get(item_id)
        if not meta:
            continue
        if item_id == "yhcramo.weather" and not bar_weather_enabled():
            continue
        items.append({
            "id": item_id,
            "title": meta[0],
            "icon": meta[1],
            "status": bar_status(item_id),
        })
    return items


def bar_agents():
    """AI agent usage collected by Omarchy (usage/*.json in the state dir)."""
    state = os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state"))
    root = os.path.join(state, "omarchy", "agents")
    usage_dir = os.path.join(root, "usage")
    order = []
    try:
        with open(os.path.join(root, "order.json"), encoding="utf-8") as handle:
            parsed = json.load(handle)
        if isinstance(parsed, list):
            for entry in parsed:
                if isinstance(entry, str):
                    order.append(entry)
                elif isinstance(entry, dict) and entry.get("id"):
                    order.append(str(entry["id"]))
    except (OSError, ValueError):
        pass
    providers = []
    try:
        names = sorted(name for name in os.listdir(usage_dir) if name.endswith(".json"))
    except OSError:
        names = []
    for filename in names:
        try:
            with open(os.path.join(usage_dir, filename), encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        limits = []
        for entry in data.get("limits") or []:
            if not isinstance(entry, dict):
                continue
            try:
                percent = float(entry.get("percent"))
            except (TypeError, ValueError):
                continue
            if percent < 0:
                continue
            label = str(entry.get("label") or "")
            title = str(entry.get("title") or "") or re.sub(r"\s*\(.*\)\s*", "", label).strip() or "Limit"
            limits.append({
                "title": title,
                "percent": round(percent, 1),
                "resetsAt": str(entry.get("resetsAt") or ""),
            })
        models = []
        for model_name, usage in (data.get("modelUsage") or {}).items():
            if not isinstance(usage, dict):
                continue
            tokens = 0
            for key in ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens"):
                try:
                    tokens += int(usage.get(key) or 0)
                except (TypeError, ValueError):
                    pass
            models.append({"name": str(model_name), "tokens": tokens})
        models.sort(key=lambda item: -item["tokens"])
        recent = []
        for day in data.get("recentDays") or []:
            if isinstance(day, dict) and day.get("date"):
                recent.append({"date": str(day["date"]), "messages": _as_int(day.get("messageCount"), 0)})
        providers.append({
            "id": str(data.get("id") or filename[:-5]),
            "name": str(data.get("name") or data.get("id") or filename[:-5]),
            "ready": bool(data.get("ready")),
            "limits": limits,
            "limitsStale": bool(data.get("limitsStale")),
            "statusText": str(data.get("usageStatusText") or ""),
            "authHelp": str(data.get("authHelpText") or ""),
            "tier": str(data.get("tierLabel") or ""),
            "todayPrompts": _as_int(data.get("todayPrompts"), 0),
            "todaySessions": _as_int(data.get("todaySessions"), 0),
            "todayTokens": _as_int(data.get("todayTotalTokens"), 0),
            "activeDays": _as_int(data.get("activeDays"), 0),
            "models": models[:5],
            "recent": recent[-7:],
            "updatedAt": str(data.get("updatedAt") or ""),
        })
    if order:
        rank = {item_id: index for index, item_id in enumerate(order)}
        providers.sort(key=lambda item: (rank.get(item["id"], 1000), item["name"].lower()))
    else:
        # Ready agents first, then by name; the bar shows the ready ones.
        providers.sort(key=lambda item: (not item["ready"], item["name"].lower()))

    def max_limit(provider):
        return max((limit["percent"] for limit in provider["limits"]), default=None)

    ready = [p for p in providers if p["ready"]]
    return {
        "providers": providers,
        "ready": len(ready),
        "total": len(providers),
        "todayPrompts": sum(p["todayPrompts"] for p in providers),
        "todayTokens": sum(p["todayTokens"] for p in providers),
        "peakLimit": max((v for v in (max_limit(p) for p in providers) if v is not None), default=None),
    }


def bar_action(item_id, body):
    action = str(body.get("action") or "")
    if item_id == "omarchy.workspaces":
        if action == "focus":
            try:
                workspace = int(body.get("id"))
            except (TypeError, ValueError):
                return {"error": "bad workspace"}
            if not hypr_workspace(workspace):
                return {"error": "could not switch workspace"}
            time.sleep(0.15)
            return bar_workspaces()
        if action in ("prev", "next"):
            if not hypr_workspace(action):
                return {"error": "could not switch workspace"}
            time.sleep(0.15)
            return bar_workspaces()
        if action == "move":
            address = str(body.get("address") or "")
            try:
                workspace = int(body.get("workspace"))
            except (TypeError, ValueError):
                return {"error": "bad workspace"}
            if not hypr_move_window(address, workspace):
                return {"error": "could not move window"}
            time.sleep(0.15)
            return bar_workspaces()
        return {"error": "bad action"}
    if item_id == "omarchy.audio":
        if action in ("up", "down", "mute", "set"):
            set_volume(action, body.get("value"))
            return bar_audio()
        if action == "set_default":
            name = str(body.get("name") or "")
            if not name:
                return {"error": "bad sink"}
            _run_command(["pactl", "set-default-sink", name])
            time.sleep(0.1)
            return bar_audio()
        if action == "set_source":
            name = str(body.get("name") or "")
            if not name:
                return {"error": "bad source"}
            _run_command(["pactl", "set-default-source", name])
            time.sleep(0.1)
            return bar_audio()
        return {"error": "bad action"}
    if item_id == "omarchy.bluetooth":
        if action in ("power_on", "power_off"):
            _run_command(["bluetoothctl", "power", "on" if action == "power_on" else "off"], timeout=5)
            time.sleep(0.2)
            return bar_bluetooth()
        if action in ("connect", "disconnect"):
            target = str(body.get("mac") or "")
            if not re.fullmatch(r"[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}", target):
                return {"error": "bad device"}
            _run_command(["bluetoothctl", action, target], timeout=12)
            time.sleep(0.2)
            return bar_bluetooth()
        if action == "scan":
            out = _run_command(["omarchy-bluetooth", "list", "--all", "--json"], timeout=14)
            data = bar_bluetooth()
            try:
                found = json.loads(out or "[]")
            except ValueError:
                found = []
            if isinstance(found, list):
                data["discovered"] = [
                    {
                        "mac": str(item.get("address") or ""),
                        "name": str(item.get("label") or item.get("name") or ""),
                        "connected": bool(item.get("connected")),
                        "paired": bool(item.get("paired") or item.get("bonded")),
                    }
                    for item in found if isinstance(item, dict) and item.get("address")
                ]
            else:
                data["discovered"] = []
            return data
        if action == "pair":
            target = str(body.get("mac") or "")
            if not re.fullmatch(r"[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}", target):
                return {"error": "bad device"}
            _run_command(["omarchy-bluetooth", "pair", target], timeout=25)
            time.sleep(0.5)
            return bar_bluetooth()
        if action == "forget":
            target = str(body.get("mac") or "")
            if not re.fullmatch(r"[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}", target):
                return {"error": "bad device"}
            _run_command(["omarchy-bluetooth", "forget", target], timeout=12)
            time.sleep(0.3)
            return bar_bluetooth()
        return {"error": "bad action"}
    if item_id == "omarchy.network":
        if action == "activate":
            name = str(body.get("name") or "")
            if not name:
                return {"error": "bad connection"}
            _run_command(["nmcli", "connection", "up", name], timeout=15)
            time.sleep(0.2)
            return bar_network()
        if action == "disconnect":
            device = str(body.get("device") or "")
            if not device:
                return {"error": "bad device"}
            _run_command(["nmcli", "device", "disconnect", device], timeout=8)
            time.sleep(0.2)
            return bar_network()
        if action == "wifi_connect":
            ssid = str(body.get("ssid") or "")
            password = str(body.get("password") or "")
            if not ssid:
                return {"error": "bad ssid"}
            error = nm_wifi_connect(ssid, password)
            if error:
                return {"error": error}
            time.sleep(0.3)
            return bar_network()
        if action in ("wifi_on", "wifi_off"):
            _run_command(["nmcli", "radio", "wifi", "on" if action == "wifi_on" else "off"], timeout=6)
            time.sleep(0.2)
            return bar_network()
        return {"error": "bad action"}
    if item_id == "omarchy.power":
        if action == "set_profile":
            name = str(body.get("name") or "")
            if name not in ("power-saver", "balanced", "performance"):
                return {"error": "bad profile"}
            data = bar_power()
            domain = "ac" if data.get("onAc", True) else "battery"
            _run_command(["omarchy-powerprofiles-set", domain, name], timeout=6)
            time.sleep(0.2)
            return bar_power()
        return {"error": "bad action"}
    if item_id == "yhcramo.weather":
        if action == "set_unit":
            unit = str(body.get("unit") or "")
            if unit not in ("metric", "imperial"):
                return {"error": "bad unit"}
            if not _set_weather_unit(unit):
                return {"error": "could not update shell.json"}
            time.sleep(0.1)
            return bar_weather()
        if action == "set_location":
            name = str(body.get("name") or "").strip()
            if not name or len(name) > 80:
                return {"error": "bad location"}
            coords = body.get("coords")
            command = ["omarchy-weather-location", "--set", name]
            if isinstance(coords, str) and re.fullmatch(r"-?[0-9.]+,-?[0-9.]+", coords):
                command.append(coords)
            _run_command(command, timeout=6)
            with WEATHER_LOCK:
                WEATHER_CACHE["at"] = 0.0
                WEATHER_CACHE["data"] = None
            time.sleep(0.2)
            return bar_weather()
        if action == "clear_location":
            _run_command(["omarchy-weather-location", "--clear"], timeout=6)
            with WEATHER_LOCK:
                WEATHER_CACHE["at"] = 0.0
                WEATHER_CACHE["data"] = None
            return bar_weather()
        return {"error": "bad action"}
    if item_id == "omarchy.menu":
        if action == "launch":
            app_id = str(body.get("id") or "")
            if not re.fullmatch(r"[A-Za-z0-9_.+@-]{1,120}", app_id):
                return {"error": "bad app"}
            known = {a["id"] for a in bar_menu()["apps"]}
            if app_id not in known:
                return {"error": "unknown app"}
            launcher = shutil.which("gtk-launch")
            if not launcher:
                return {"error": "gtk-launch not found"}
            try:
                subprocess.Popen([launcher, app_id], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
            except OSError as error:
                return {"error": str(error)}
            return {"launched": app_id}
        return {"error": "bad action"}
    if item_id == "omarchy.monitor":
        if action == "rotate":
            name = str(body.get("name") or "")
            try:
                degrees = int(body.get("degrees"))
            except (TypeError, ValueError):
                return {"error": "bad rotation"}
            if not name or degrees not in (0, 90, 180, 270):
                return {"error": "bad rotation"}
            _run_command(["omarchy-hyprland-monitor-rotate", "--monitor", name, str(degrees)], timeout=10)
            time.sleep(0.4)
            return bar_monitor()
        if action == "brightness":
            name = str(body.get("name") or "")
            try:
                percent = max(1, min(100, int(round(float(body.get("value"))))))
            except (TypeError, ValueError):
                return {"error": "bad brightness"}
            if not name:
                return {"error": "bad monitor"}
            _run_command(["omarchy-brightness-display", "--no-osd", "--monitor", name, f"{percent}%"], timeout=6)
            time.sleep(0.25)
            return bar_monitor()
        if action == "scale":
            name = str(body.get("name") or "")
            value = str(body.get("value") or "")
            if not name or not re.fullmatch(r"[0-9.]+", value):
                return {"error": "bad scale"}
            _run_command(["omarchy-hyprland-monitor-scaling", "--monitor", name, value], timeout=10)
            time.sleep(0.4)
            return bar_monitor()
        if action == "refresh":
            name = str(body.get("name") or "")
            resolution = str(body.get("resolution") or "")
            if not name or not re.fullmatch(r"\d+x\d+@[0-9.]+", resolution):
                return {"error": "bad resolution"}
            _run_command(["omarchy-hyprland-monitor-resolution", "--monitor", name, resolution], timeout=10)
            time.sleep(0.5)
            return bar_monitor()
        if action == "text_size":
            try:
                size = int(round(float(body.get("value"))))
            except (TypeError, ValueError):
                return {"error": "bad text size"}
            size = max(TEXT_SIZE_MIN, min(TEXT_SIZE_MAX, size))
            _run_command(["omarchy-display-text-size", str(size)], timeout=8)
            time.sleep(0.3)
            return bar_monitor()
        return {"error": "bad action"}
    if item_id == "omarchy.system-update":
        if action == "update":
            launcher = shutil.which("omarchy-launch-floating-terminal-with-presentation")
            if launcher:
                try:
                    subprocess.Popen([launcher, "omarchy-update"], stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, start_new_session=True)
                except OSError as error:
                    return {"error": str(error)}
                return {"available": bool(UPDATE_CACHE["available"]), "started": True}
            return {"error": "omarchy launcher not found"}
        if action == "check":
            UPDATE_CACHE["at"] = 0.0
            return bar_updates()
        return {"error": "bad action"}
    return {"error": "no action for this widget"}
