"""Unit tests for the omarchy-remote service helpers.

Run with the system Python (it needs PyGObject, which the service itself
imports):

    /usr/bin/python3 -m unittest discover -s tests -v
"""

import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from importlib.machinery import SourceFileLoader
from unittest import mock


def load_module():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, "omarchy-remote")
    loader = SourceFileLoader("omarchy_remote_under_test", path)
    spec = importlib.util.spec_from_loader("omarchy_remote_under_test", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


M = load_module()


class TempHome(unittest.TestCase):
    """Gives each test its own HOME/XDG directories and patches the module's
    RUNTIME/STATE paths so nothing touches the real session."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="omarchy-remote-test-")
        self.home = os.path.join(self.tmp, "home")
        self.runtime = os.path.join(self.home, ".runtime")
        self.state = os.path.join(self.home, ".local", "state")
        self.config = os.path.join(self.home, ".config")
        self.data = os.path.join(self.home, ".local", "share")
        for path in (self.home, self.runtime, self.state, self.config, self.data):
            os.makedirs(path, exist_ok=True)
        self.env = {
            "HOME": self.home,
            "XDG_RUNTIME_DIR": self.runtime,
            "XDG_STATE_HOME": self.state,
            "XDG_CONFIG_HOME": self.config,
            "XDG_DATA_HOME": self.data,
        }
        self._saved_env = {key: os.environ.get(key) for key in self.env}
        os.environ.update(self.env)
        self.overrides = {
            "RUNTIME": self.runtime,
            "STATE_DIR": os.path.join(self.state, "omarchy-remote"),
            "SETTINGS_FILE": os.path.join(self.state, "omarchy-remote", "settings.json"),
            "DEVICES_FILE": os.path.join(self.runtime, "devices.json"),
            "PAIRING_FILE": os.path.join(self.runtime, "pairing"),
            "PID_FILE": os.path.join(self.runtime, "pid"),
            "STATE_FILE": os.path.join(self.runtime, "state.json"),
            "QR_FILE": os.path.join(self.runtime, "pair.png"),
            "MANGOHUD_DIR": os.path.join(self.state, "omarchy-remote", "mangohud"),
            "OUTBOX_ROOT": os.path.join(self.state, "omarchy-remote", "outbox"),
            "MENU_CACHE": {"at": 0.0, "apps": []},
            "WEATHER_CACHE": {"at": 0.0, "data": None},
            "ICON_CACHE": {},
            "SVG_PNG_CACHE": {},
            "LOG_FILE": os.path.join(self.runtime, "service.log"),
        }
        self.patches = []
        # The service is split into modules; each one looks up its own module
        # globals, so a constant has to be overridden wherever it lives.
        self.modules = [M, M._MOD_BAR, M._MOD_ICONS, M._MOD_DEVICES, M._MOD_MEDIA]
        for module in self.modules:
            for name, value in self.overrides.items():
                if hasattr(module, name):
                    patch = mock.patch.object(module, name, value)
                    patch.start()
                    self.patches.append(patch)

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, relative, text, mode=None):
        path = os.path.join(self.home, relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if isinstance(text, bytes):
            with open(path, "wb") as handle:
                handle.write(text)
        else:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
        if mode is not None:
            os.chmod(path, mode)
        return path


class DeviceTests(TempHome):
    def test_phone_token_survives_service_restart(self):
        phone_id, phone_token = M.register_device("phone-a", "Phone A")
        local_id, local_token = M.register_device(M.LOCAL_DEVICE, "This computer")
        # A restart re-registers the local client with its old token as proof,
        # exactly like serve() does.
        again_id, again_token = M.register_device(
            M.LOCAL_DEVICE, "This computer", proof=local_token)
        self.assertEqual((again_id, again_token), (local_id, local_token))
        found, _entry = M.device_by_token(phone_token)
        self.assertEqual(found, phone_id)
        # And pairing a new phone does not disturb the old one.
        other_id, _other_token = M.register_device("phone-b", "Phone B")
        self.assertNotEqual(other_id, phone_id)
        self.assertEqual(M.device_by_token(phone_token)[0], phone_id)

    def test_taken_id_without_proof_gets_a_new_id(self):
        first_id, first_token = M.register_device("phone-a", "Phone A")
        second_id, second_token = M.register_device("phone-a", "Intruder")
        self.assertNotEqual(second_id, first_id)
        self.assertEqual(M.device_by_token(first_token)[0], first_id)
        self.assertEqual(M.device_by_token(second_token)[0], second_id)

    def test_unsafe_device_id_is_normalised(self):
        self.assertEqual(M.safe_device_id("../../etc/passwd"), "etcpasswd")
        self.assertEqual(M.safe_device_id(""), "device")

    def test_permission_defaults_and_grant(self):
        phone_id, _ = M.register_device("phone-a", "Phone A")
        perms = M.device_perms(phone_id)
        self.assertFalse(perms["terminal"])
        self.assertFalse(perms["system_update"])
        self.assertFalse(perms["bluetooth_forget"])
        self.assertTrue(perms["apps_launch"])
        self.assertTrue(M.set_device_perm(phone_id, "terminal", True))
        self.assertTrue(M.device_has_perm(phone_id, "terminal"))
        self.assertTrue(M.set_device_perm(phone_id, "terminal", False))
        self.assertFalse(M.device_has_perm(phone_id, "terminal"))
        self.assertTrue(M.device_has_perm(M.LOCAL_DEVICE, "terminal"))
        with self.assertRaises(ValueError):
            M.set_device_perm(phone_id, "root", True)
        with self.assertRaises(ValueError):
            M.set_device_perm(M.LOCAL_DEVICE, "terminal", True)
        self.assertFalse(M.set_device_perm("missing", "terminal", True))


class AtomicWriteTests(TempHome):
    def test_symlinked_file_stays_linked(self):
        target = self.write("dotfiles/autostart.lua", 'hl.env("FOO", "1")\n', mode=0o640)
        link = os.path.join(self.config, "hypr", "autostart.lua")
        os.makedirs(os.path.dirname(link), exist_ok=True)
        os.symlink(target, link)
        M._write_atomic(link, 'hl.env("BAR", "2")\n')
        self.assertTrue(os.path.islink(link))
        self.assertEqual(open(target, encoding="utf-8").read(), 'hl.env("BAR", "2")\n')
        mode = os.stat(target).st_mode & 0o7777
        self.assertEqual(mode, 0o640)
        leftovers = [name for name in os.listdir(os.path.dirname(target)) if ".tmp" in name]
        self.assertEqual(leftovers, [])

    def test_rusthud_markers_follow_opt_in(self):
        manifest = os.path.join(self.data, "vulkan", "implicit_layer.d", "rusthud.x86_64.json")
        self.write(os.path.relpath(manifest, self.home), "{}\n")
        autostart = self.write(".config/hypr/autostart.lua", 'hl.env("FOO", "1")\n')
        user_mango = self.write(".local/share/MangoHud/user.conf", "fps\n")
        with mock.patch.object(M.shutil, "which", return_value=None):
            self.assertFalse(M.ensure_rusthud_setup())
            self.assertNotIn("RUSTHUD", open(autostart, encoding="utf-8").read())
            self.assertTrue(os.path.exists(user_mango))
            settings = M.load_settings()
            settings["fps"] = True
            M.save_settings(settings)
            self.assertTrue(M.ensure_rusthud_setup())
            text = open(autostart, encoding="utf-8").read()
            self.assertIn('hl.env("RUSTHUD", "1")', text)
            self.assertIn('hl.env("FOO", "1")', text)
            env_file = os.path.join(self.config, "environment.d", "90-omarchy-remote-fps.conf")
            self.assertEqual(open(env_file, encoding="utf-8").read().strip(), "RUSTHUD=1")
            settings = M.load_settings()
            settings["fps"] = False
            M.save_settings(settings)
            self.assertFalse(M.ensure_rusthud_setup())
            text = open(autostart, encoding="utf-8").read()
            self.assertNotIn("RUSTHUD", text)
            self.assertIn('hl.env("FOO", "1")', text)
            self.assertFalse(os.path.exists(env_file))
            self.assertTrue(os.path.exists(user_mango))


class IndicatorTests(TempHome):
    def indicator_dir(self):
        path = os.path.join(self.state, "omarchy", "indicators")
        os.makedirs(path, exist_ok=True)
        return path

    def test_reads_only_known_regular_files_without_following_links(self):
        directory = self.indicator_dir()
        with open(os.path.join(directory, "stay-awake"), "w", encoding="utf-8") as handle:
            handle.write("as 0\n")
        secret = self.write(".secrets/outside", "true-secret")
        os.symlink(secret, os.path.join(directory, "dnd"))
        os.makedirs(os.path.join(directory, "night-light"))
        result = M.bar_indicators()
        ids = [item["id"] for item in result["indicators"]]
        self.assertEqual(ids, ["stay-awake"])
        for item in result["indicators"]:
            self.assertEqual(set(item), {"id", "label", "active"})
            self.assertNotIn("as 0", json.dumps(result))
        self.assertTrue(result["indicators"][0]["active"])

    def test_oversized_indicator_file_is_bounded(self):
        directory = self.indicator_dir()
        with open(os.path.join(directory, "stay-awake"), "w", encoding="utf-8") as handle:
            handle.write("x" * 5000)
        self.assertTrue(M._read_indicator(directory, "stay-awake"))
        self.assertIsNone(M._read_indicator(directory, "not-known"))


class SettingsTests(TempHome):
    def test_weather_unit_goes_through_the_shell_settings_writer(self):
        calls = []

        def fake_ipc(target_and_method, *args):
            calls.append((target_and_method, args))
            return "ok"

        with mock.patch.object(M._MOD_BAR, "_shell_ipc", side_effect=fake_ipc):
            self.assertTrue(M._set_weather_unit("imperial"))
            self.assertTrue(M._set_weather_unit("metric"))
            self.assertFalse(M._set_weather_unit("kelvin"))
        self.assertEqual(calls[0], (("shell", "setBarWidget"),
                                    ("yhcramo.weather", "unit", '"imperial"', "{}")))
        self.assertEqual(calls[1][1][2], '"metric"')
        # The plugin does not rewrite shell.json itself any more.
        self.assertFalse(os.path.exists(os.path.join(self.config, "omarchy", "shell.json")))
        # A shell that refuses or is missing means the change did not happen.
        with mock.patch.object(M._MOD_BAR, "_shell_ipc", return_value=None):
            self.assertFalse(M._set_weather_unit("imperial"))
        with mock.patch.object(M._MOD_BAR, "_shell_ipc", return_value="could not find widget yhcramo.weather"):
            self.assertFalse(M._set_weather_unit("imperial"))

    def test_weather_gating_and_unit_conversion(self):
        settings = M.load_settings()
        settings["barWeather"] = True
        M.save_settings(settings)
        # No Weather widget on the bar -> disabled.
        self.write(".config/omarchy/shell.json", json.dumps({"bar": {"layout": {"left": []}}}))
        self.assertFalse(M.bar_weather_enabled())
        shell = {"bar": {"layout": {"centerEnd": [{"id": "yhcramo.weather", "unit": "imperial"}]}}}
        path = self.write(".config/omarchy/shell.json", json.dumps(shell))
        self.assertTrue(M.bar_weather_enabled())
        metric = {
            "where": "X", "unit": "C",
            "current": {"temp": 10.0, "apparent": 8.0, "wind": 16.0},
            "hourly": [{"time": "t", "temp": 10.0}],
            "daily": [{"date": "d", "max": 12.0, "min": 4.0}],
        }
        converted = M._weather_with_unit(metric)
        self.assertEqual(converted["unit"], "F")
        self.assertEqual(converted["current"]["temp"], 50.0)
        self.assertEqual(converted["current"]["wind"], 9.9)
        self.assertEqual(converted["daily"][0]["min"], 39.2)
        self.assertEqual(metric["unit"], "C")  # input not mutated
        # Opt-in off hides the weather page even with the widget present.
        settings = M.load_settings()
        settings["barWeather"] = False
        M.save_settings(settings)
        self.assertFalse(M.bar_workspaces is None)
        self.assertFalse(M.bar_weather_enabled())
        self.assertIsNone(M.bar_detail("yhcramo.weather"))

    def test_weather_fetch_refuses_an_expired_deadline(self):
        with self.assertRaises(TimeoutError):
            M._fetch_weather_json("/v1/forecast", 1024, time.monotonic() - 1.0)

    def test_weather_fetch_deadline_interrupts_a_hanging_read(self):
        import http.client as http_client

        class HangingConnection:
            sock = None

            def __init__(self, host, timeout=None):
                self.timeout = timeout

            def request(self, *args, **kwargs):
                time.sleep(5.0)

            def close(self):
                pass

        started = time.monotonic()
        with mock.patch.object(http_client, "HTTPSConnection", HangingConnection):
            with self.assertRaises(TimeoutError):
                M._fetch_weather_json("/v1/forecast", 1024, time.monotonic() + 0.15)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 1.5, f"deadline did not interrupt the read ({elapsed:.1f}s)")

    def test_weather_fetch_rejects_oversized_body(self):
        import http.client as http_client

        class BigResponse:
            status = 200
            sock = None

            def __init__(self):
                self.left = 5000

            def read(self, size=-1):
                if self.left <= 0:
                    return b""
                chunk = b"x" * min(size, self.left)
                self.left -= len(chunk)
                return chunk

        class BigConnection:
            sock = None

            def __init__(self, host, timeout=None):
                pass

            def request(self, *args, **kwargs):
                pass

            def getresponse(self):
                return BigResponse()

            def close(self):
                pass

        with mock.patch.object(http_client, "HTTPSConnection", BigConnection):
            with self.assertRaises(ValueError):
                M._fetch_weather_json("/v1/forecast", 1024, time.monotonic() + 5.0)


class PathTests(unittest.TestCase):
    def test_safe_relative_parts_blocks_traversal_and_hidden_segments(self):
        self.assertEqual(M.safe_relative_parts("DCIM/camera/a.jpg"), ["DCIM", "camera", "a.jpg"])
        self.assertIsNone(M.safe_relative_parts("../../etc/passwd"))
        self.assertIsNone(M.safe_relative_parts("DCIM/../etc/passwd"))
        # A leading slash is stripped, so the path is still relative to the
        # destination folder and cannot escape it.
        self.assertEqual(M.safe_relative_parts("/etc/passwd"), ["etc", "passwd"])
        self.assertIsNone(M.safe_relative_parts("DCIM/.hidden"))
        self.assertIsNone(M.safe_relative_parts(""))
        self.assertIsNone(M.safe_relative_parts(42))
        self.assertEqual(M.safe_filename("../../x", "fallback"), "x")
        self.assertEqual(M.safe_filename("..", "fallback"), "fallback")


class NetworkTests(TempHome):
    def test_wifi_password_never_appears_in_arguments(self):
        calls = []

        def fake_run(command, **kwargs):
            calls.append(list(command))
            return subprocess.CompletedProcess(command, 0, "Error: no network\n", "")

        with mock.patch.object(M._MOD_BAR, "_run_command", side_effect=fake_run), \
             mock.patch.object(M._MOD_BAR, "_nm_device_path", side_effect=OSError("no bus")):
            error = M.nm_wifi_connect("SomeNetwork", "s3cret-pass")
        self.assertIsNotNone(error)
        for command in calls:
            self.assertNotIn("s3cret-pass", " ".join(command))

    def test_saved_profile_activates_by_uuid_and_checks_exit_status(self):
        calls = []

        def fake_subprocess_run(command, **kwargs):
            calls.append(list(command))
            if "show" in command and "--active" in command:
                return subprocess.CompletedProcess(command, 0, "OtherNet\n", "")
            if "show" in command:
                return subprocess.CompletedProcess(cmd_list(command), 0, "uuid-1:SomeNetwork:802-11-wireless\n", "")
            # nmcli connection up fails, but still prints a line: exit status decides.
            return subprocess.CompletedProcess(command, 4, "Error: Connection activation failed: (7) Secrets were required\n", "")

        def cmd_list(c):
            return c

        with mock.patch.object(M.subprocess, "run", side_effect=fake_subprocess_run), \
             mock.patch.object(M._MOD_BAR, "_nm_device_path", side_effect=OSError("no bus")):
            error = M.nm_wifi_connect("SomeNetwork", "ignored-secret")
        self.assertIsNotNone(error)
        up_calls = [c for c in calls if "up" in c]
        self.assertEqual(up_calls[0][:4], ["nmcli", "connection", "up", "uuid"])
        self.assertNotIn("ignored-secret", json.dumps(calls))

    def test_saved_profile_success_requires_the_active_connection(self):
        calls = []

        def fake_subprocess_run(command, **kwargs):
            calls.append(list(command))
            if "--active" in command:
                return subprocess.CompletedProcess(command, 0, "SomeNetwork\n", "")
            if "show" in command:
                return subprocess.CompletedProcess(command, 0, "uuid-1:SomeNetwork:802-11-wireless\n", "")
            return subprocess.CompletedProcess(command, 0, "Device 'wlo1' successfully activated\n", "")

        with mock.patch.object(M.subprocess, "run", side_effect=fake_subprocess_run):
            self.assertIsNone(M.nm_wifi_connect("SomeNetwork", "ignored-secret"))
        self.assertTrue(any("--active" in c for c in calls))

    def test_saved_profile_exit_zero_but_not_active_is_failure(self):
        def fake_subprocess_run(command, **kwargs):
            if "--active" in command:
                return subprocess.CompletedProcess(command, 0, "OtherNet\n", "")
            if "show" in command:
                return subprocess.CompletedProcess(command, 0, "uuid-1:SomeNetwork:802-11-wireless\n", "")
            return subprocess.CompletedProcess(command, 0, "", "")

        with mock.patch.object(M.subprocess, "run", side_effect=fake_subprocess_run), \
             mock.patch.object(M._MOD_BAR, "_nm_device_path", side_effect=OSError("no bus")):
            self.assertIsNotNone(M.nm_wifi_connect("SomeNetwork", "x"))

    def test_wifi_connect_rejects_empty_ssid(self):
        self.assertEqual(M.nm_wifi_connect("", "x"), "bad ssid")


class HyprTests(TempHome):
    def test_workspaces_include_windows_and_at_least_four_tabs(self):
        workspaces = [{"id": 1, "name": "1", "monitor": "DP-1", "windows": 2}]
        clients = [
            {"address": "0xabc", "workspace": {"id": 1}, "class": "foot", "title": "Terminal"},
            {"address": "0xdef", "workspace": {"id": 2}, "class": "firefox", "title": "Web"},
            {"address": "0x999", "workspace": {"id": -99}, "class": "special", "title": "scratch"},
        ]

        def fake_hypr_json(*args):
            if args[:2] == ("workspaces", "-j"):
                return workspaces
            if args[:2] == ("activeworkspace", "-j"):
                return {"id": 1, "monitor": "DP-1", "name": "1"}
            if args[:2] == ("clients", "-j"):
                return clients
            return None

        with mock.patch.object(M._MOD_BAR, "hypr_json", side_effect=fake_hypr_json):
            data = M.bar_workspaces()
        self.assertEqual(data["count"], 4)
        self.assertEqual(data["active"], 1)
        self.assertEqual([(w["address"], w["workspace"]) for w in data["windows"]],
                         [("0xabc", 1), ("0xdef", 2)])

    def test_move_window_validates_address(self):
        with mock.patch.object(M.subprocess, "run") as run:
            self.assertFalse(M.hypr_move_window("0xabc; rm -rf /", 2))
            self.assertFalse(M.hypr_move_window("0xabc", "two"))
            run.assert_not_called()

    def test_move_window_uses_lua_dispatcher_without_following(self):
        calls = []

        class Result:
            returncode = 0
            stdout = "ok\n"
            stderr = ""

        def fake_run(command, capture_output=True, text=True, timeout=3, env=None):
            calls.append(command)
            return Result()

        with mock.patch.object(M.subprocess, "run", side_effect=fake_run):
            self.assertTrue(M.hypr_move_window("0xabc123", 3))
        self.assertEqual(calls[0][:2], ["hyprctl", "eval"])
        self.assertIn("hl.dsp.window.move", calls[0][2])
        self.assertIn("address:0xabc123", calls[0][2])
        self.assertIn("follow = false", calls[0][2])

    def test_workspace_switch_rejects_bad_targets(self):
        with mock.patch.object(M.subprocess, "run") as run:
            self.assertFalse(M.hypr_workspace("two"))
            self.assertFalse(M.hypr_workspace("1; rm -rf /"))
            run.assert_not_called()


class IconTests(TempHome):
    def build_icon(self, relative, name, data=b"data"):
        path = self.write(relative + "/" + name, data)
        return path

    def test_resolve_prefers_hicolor_and_large_sizes(self):
        self.build_icon("icons_theme/Adwaita/48x48/apps/demo.png", "demo.png")
        self.build_icon("icons_theme/hicolor/16x16/apps/demo.png", "demo.png")
        big = self.build_icon("icons_theme/hicolor/256x256/apps/demo.png", "demo.png")
        self.build_icon("icons_theme/HighContrast/256x256/apps/demo.png", "demo.png")
        with mock.patch.object(M._MOD_ICONS, "ICON_ROOTS", [os.path.join(self.home, "icons_theme")]):
            self.assertEqual(M.resolve_app_icon("demo"), big)
            self.assertIsNone(M.resolve_app_icon("missing"))

    def test_absolute_icon_outside_roots_is_refused(self):
        outside = self.write("elsewhere/secret.png", "secret")
        with mock.patch.object(M._MOD_ICONS, "ICON_ROOTS", [os.path.join(self.home, "icons_theme")]):
            self.assertIsNone(M.resolve_app_icon(outside))

    def test_desktop_entry_icon_pointing_at_non_image_is_not_served(self):
        secret = self.write("icons_theme/hicolor/scalable/apps/evil.png", "this is not an image")
        self.write("apps/evil.desktop", "[Desktop Entry]\nType=Application\nName=Evil\nExec=evil\nIcon=evil\n")
        with mock.patch.object(M._MOD_BAR, "APP_DIRS", [("t", os.path.join(self.home, "apps"))]), \
             mock.patch.object(M._MOD_ICONS, "ICON_ROOTS", [os.path.join(self.home, "icons_theme")]):
            self.assertIsNone(M.bar_menu_icon("evil"))

    def test_icon_reader_validates_image_and_size(self):
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 100
        self.assertEqual(M._image_kind(png), "image/png")
        self.assertEqual(M._image_kind(b"/* XPM */\nstatic char *x[] = {};"), "image/x-xpixmap")
        self.assertEqual(M._image_kind(b"<?xml version=\"1.0\"?><svg xmlns=\"x\"></svg>"), "image/svg+xml")
        self.assertIsNone(M._image_kind(b"just text"))
        self.assertIsNone(M._image_kind(b"<html><body><svg></svg></body></html>"))
        with mock.patch.object(M._MOD_ICONS, "ICON_ROOTS", [os.path.join(self.home, "icons_theme")]):
            real = self.write("icons_theme/hicolor/48x48/apps/ok.png", png)
            read = M._read_icon_file(real)
            self.assertIsNotNone(read)
            self.assertEqual(read[1], "image/png")
            huge = self.write("icons_theme/hicolor/48x48/apps/huge.png",
                              b"\x89PNG\r\n\x1a\n" + b"0" * (M._MOD_ICONS.ICON_MAX_BYTES + 10))
            self.assertIsNone(M._read_icon_file(huge))
            text = self.write("icons_theme/hicolor/48x48/apps/text.png", "server config file")
            self.assertIsNone(M._read_icon_file(text))
            self.assertIsNone(M._read_icon_file("/etc/passwd"))

    def test_icon_symlink_is_resolved_only_inside_roots(self):
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 100
        outside = self.write("outside/real.png", png)
        with mock.patch.object(M._MOD_ICONS, "ICON_ROOTS", [os.path.join(self.home, "icons_theme")]):
            inside_dir = os.path.join(self.home, "icons_theme", "hicolor", "48x48", "apps")
            os.makedirs(inside_dir, exist_ok=True)
            link = os.path.join(inside_dir, "linked.png")
            os.symlink(outside, link)
            # Resolves outside the roots: refused even though the link sits inside.
            self.assertIsNone(M._read_icon_file(link))

    def test_svg_icon_is_rasterised_when_the_tool_exists(self):
        tool = shutil.which("rsvg-convert")
        if not tool:
            self.skipTest("rsvg-convert not installed")
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><rect width="24" height="24" fill="#f00"/></svg>'
        self.write("icons_theme/hicolor/scalable/apps/demo.svg", svg)
        with mock.patch.object(M._MOD_ICONS, "ICON_ROOTS", [os.path.join(self.home, "icons_theme")]):
            result = M._icon_response(os.path.join(self.home, "icons_theme", "hicolor", "scalable", "apps", "demo.svg"))
        self.assertIsNotNone(result)
        data, ctype = result
        self.assertEqual(ctype, "image/png")
        self.assertTrue(data.startswith(b"\x89PNG"))


class AgentTests(TempHome):
    def test_agents_summary(self):
        directory = os.path.join(self.state, "omarchy", "agents", "usage")
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, "codex.json"), "w", encoding="utf-8") as handle:
            json.dump({"id": "codex", "name": "Codex", "ready": True, "todayPrompts": 3,
                       "todayTotalTokens": 1200,
                       "limits": [{"label": "Session (5h)", "percent": 42.5, "resetsAt": "x"}],
                       "recentDays": [{"date": "2026-12-27", "messageCount": 3}],
                       "modelUsage": {"gpt": {"inputTokens": 100, "outputTokens": 50}}}, handle)
        with open(os.path.join(directory, "cursor.json"), "w", encoding="utf-8") as handle:
            json.dump({"id": "cursor", "name": "Cursor", "ready": False, "todayPrompts": 0}, handle)
        data = M.bar_agents()
        self.assertEqual(data["total"], 2)
        self.assertEqual(data["ready"], 1)
        self.assertEqual(data["todayPrompts"], 3)
        self.assertEqual(data["todayTokens"], 1200)
        self.assertEqual(data["peakLimit"], 42.5)
        self.assertEqual(data["providers"][0]["name"], "Codex")
        self.assertEqual(data["providers"][1]["name"], "Cursor")
        self.assertEqual(data["providers"][0]["models"][0]["tokens"], 150)

    def test_malformed_usage_numbers_fall_back_instead_of_crashing(self):
        directory = os.path.join(self.state, "omarchy", "agents", "usage")
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, "codex.json"), "w", encoding="utf-8") as handle:
            json.dump({"id": "codex", "name": "Codex", "ready": True,
                       "todayPrompts": "many", "todaySessions": None,
                       "todayTotalTokens": "x", "activeDays": [1, 2],
                       "recentDays": [{"date": "2026-12-27", "messageCount": "lots"}],
                       "limits": [{"label": "5h", "percent": "bad"},
                                  {"label": "weekly", "percent": 42}]}, handle)
        data = M.bar_agents()
        provider = data["providers"][0]
        self.assertEqual(provider["todayPrompts"], 0)
        self.assertEqual(provider["todaySessions"], 0)
        self.assertEqual(provider["todayTokens"], 0)
        self.assertEqual(provider["activeDays"], 0)
        self.assertEqual(provider["recent"][0]["messages"], 0)
        self.assertEqual([limit["percent"] for limit in provider["limits"]], [42.0])


class LiveWindowTests(TempHome):
    """The live-view verifier and the compositor evidence it relies on."""

    def session(self):
        return M.LiveSession()

    def test_fullscreen_null_blockers_is_unlocked_not_unknown(self):
        # Hyprland 0.57: fullscreen/solitary window -> solitaryBlockedBy null.
        live = self.session()
        self.assertEqual(live._lock_state([
            {"id": 0, "activeWorkspace": {"id": 1}, "solitaryBlockedBy": None},
        ]), "unlocked")
        self.assertEqual(live._lock_state([
            {"id": 0, "solitaryBlockedBy": ["WINDOWED", "CANDIDATE"]},
        ]), "unlocked")

    def test_lock_evidence_is_still_fail_closed(self):
        live = self.session()
        self.assertEqual(live._lock_state([{"solitaryBlockedBy": ["LOCK"]}]), "locked")
        self.assertEqual(live._lock_state([{"solitaryBlockedBy": ["WORKSPACE"]}]), "unknown")
        self.assertEqual(live._lock_state([{"id": 0}]), "unknown")
        self.assertEqual(live._lock_state([{"solitaryBlockedBy": "LOCK"}]), "unknown")
        self.assertEqual(live._lock_state([]), "unknown")
        self.assertEqual(live._lock_state(None), "unknown")

    def test_fullscreen_window_verifies_ok_with_null_blockers(self):
        live = self.session()
        monitors = [{"id": 0, "name": "DP-2", "x": 0, "y": 0, "width": 3440,
                     "height": 1440, "activeWorkspace": {"id": 1},
                     "solitaryBlockedBy": None}]
        layers = {"DP-2": {"levels": {
            "0": [{"namespace": "omarchy-background", "alpha": 1,
                   "x": 0, "y": 0, "w": 3440, "h": 1440}],
            "2": [{"namespace": "omarchy-bar", "alpha": 0,
                   "x": 0, "y": 0, "w": 3440, "h": 24}],
        }}}
        clients = [
            {"address": "0xabc", "class": "helium", "monitor": 0, "at": [0, 0],
             "size": [3440, 1440], "workspace": {"id": 1}, "fullscreen": 2,
             "focusHistoryID": 0, "mapped": True, "hidden": False},
            {"address": "0xdef", "class": "foot", "monitor": 0, "at": [3447, 36],
             "size": [1662, 1392], "workspace": {"id": 1}, "fullscreen": 0,
             "focusHistoryID": 1, "mapped": True, "hidden": False},
        ]
        window = {"address": "0xabc", "class": "helium"}
        state, region = live._evaluate_window(clients, monitors, window=window, layers=layers)
        self.assertEqual(state, "ok")
        self.assertEqual(region, {"x": 0, "y": 0, "w": 3440, "h": 1440, "monitor": 0})
        # A visible top-layer surface over the fullscreen region still hides it.
        layers["DP-2"]["levels"]["2"][0]["alpha"] = 1
        state, _ = live._evaluate_window(clients, monitors, window=window, layers=layers)
        self.assertEqual(state, "hidden")
        # A lock blocks a fullscreen window as well.
        monitors[0]["solitaryBlockedBy"] = ["LOCK"]
        state, _ = live._evaluate_window(clients, monitors, window=window, layers=layers)
        self.assertEqual(state, "hidden")


class MirrorInfoTests(TempHome):
    def test_switching_back_to_screen_clears_the_camera_flag(self):
        M.MIRROR.info = {}
        M.MIRROR.adopt_video_info({"w": 1200, "h": 1200, "codec": "hevc", "camera": True})
        self.assertTrue(M.MIRROR.info["camera"])
        M.MIRROR.adopt_video_info({"w": 1220, "h": 2712, "codec": "hevc"})
        self.assertFalse(M.MIRROR.info["camera"])
        self.assertEqual(M.MIRROR.info["w"], 1220)

    def test_camera_rotation_is_reported_and_cleared_for_screen(self):
        M.MIRROR.info = {}
        M.MIRROR.source = "camera"
        M.MIRROR.adopt_video_info({"w": 1728, "h": 1728, "codec": "hevc",
                                   "camera": True, "rotation": 90, "mirror": False})
        self.assertEqual(M.MIRROR.info["rotation"], 90)
        self.assertEqual(M.MIRROR.state("x")["info"]["rotation"], 90)
        # Screen header carries no rotation: the camera's must not stick.
        M.MIRROR.source = "screen"
        M.MIRROR.adopt_video_info({"w": 718, "h": 1600, "codec": "hevc"})
        self.assertEqual(M.MIRROR.info["rotation"], 0)
        self.assertFalse(M.MIRROR.info["mirror"])

    def test_phone_view_hides_a_header_from_the_other_source(self):
        M.MIRROR.info = {}
        M.MIRROR.source = "screen"
        M.MIRROR.adopt_video_info({"w": 1728, "h": 1728, "camera": True, "codec": "hevc"})
        # Nobody (phone or viewer) is told the camera header while the service
        # is on the screen source: the viewer must wait for the screen stream.
        self.assertEqual(M.MIRROR.state("phone")["info"], {})
        self.assertEqual(M.MIRROR.state()["info"], {})
        M.MIRROR.adopt_video_info({"w": 718, "h": 1600, "codec": "hevc"})
        self.assertEqual(M.MIRROR.state("phone")["info"]["w"], 718)

    def test_switch_source_revokes_request_before_restarting(self):
        M.MIRROR.requested = True
        M.MIRROR.streaming = True
        M.MIRROR.owner = "phone-a"
        M.MIRROR.source = "camera"
        M.MIRROR.info = {"w": 1728, "h": 1728, "camera": True, "audio": "aac"}
        launched = []

        def fake_start(**kwargs):
            launched.append((kwargs, M.MIRROR.requested, dict(M.MIRROR.info)))
            return True

        with mock.patch.object(M.MIRROR, "start", side_effect=fake_start), \
             mock.patch.object(M.MIRROR, "lock", threading.RLock()):
            M.MIRROR.switch_source("screen")
        self.assertEqual(launched[0][0]["source"], "screen")
        self.assertEqual(M.MIRROR.source, "screen")
        self.assertEqual(M.MIRROR.owner, "")
        self.assertNotIn("camera", M.MIRROR.info)
        self.assertEqual(M.MIRROR.info.get("audio"), "aac")


class MirrorControlTests(TempHome):
    def test_state_reports_each_phones_own_control_flag(self):
        M.MirrorControl.flags.clear()
        M.MirrorControl.set("phone-a", True)
        M.MirrorControl.set("phone-b", False)
        state = M.MIRROR.state("phone-a")
        self.assertTrue(state["control"])
        self.assertFalse(M.MIRROR.state("phone-b")["control"])
        # Session-wide view (no device) follows the owner/target.
        M.MIRROR.owner = "phone-b"
        self.assertFalse(M.MIRROR.state()["control"])
        M.MIRROR.owner = ""
        M.MirrorControl.flags.clear()


class MirrorLatencyTests(TempHome):
    def test_mirror_video_queue_is_a_short_latency_budget(self):
        # The server queue mirrors the phone's: a handful of chunks, not seconds.
        self.assertLessEqual(M.MIRROR.MAX_VIDEO_QUEUED, 12)
        self.assertGreaterEqual(M.MIRROR.MAX_VIDEO_QUEUED, 4)
        self.assertTrue(hasattr(M.MIRROR, "push_video"))


class HttpIntegrationTests(TempHome):
    """End-to-end HTTP checks against the real request handler on a local port."""

    def setUp(self):
        super().setUp()
        import http.client
        import threading
        self.http_client = http.client
        M.PAIR_ATTEMPTS.clear()
        M.Config.pairing_key = "test-pairing-key"
        M.Config.fingerprint = "00:11:22"
        self.phone_id, self.phone_token = M.register_device("test-phone-1", "Test Phone")
        self.local_id, self.local_token = M.register_device(M.LOCAL_DEVICE, "This computer")
        self.httpd = M.ThreadingHTTPServer(("127.0.0.1", 0), M.Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        M.PAIR_ATTEMPTS.clear()
        super().tearDown()

    def request(self, method, path, body=None, token=None, headers=None, raw=None):
        connection = self.http_client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        sent = dict(headers or {})
        if token is not None:
            sent["X-Token"] = token
        payload = raw
        if body is not None:
            payload = json.dumps(body).encode()
            sent.setdefault("Content-Type", "application/json")
        connection.request(method, path, body=payload, headers=sent)
        response = connection.getresponse()
        data = response.read()
        result = (response.status, dict(response.getheaders()), data)
        connection.close()
        return result

    def test_health_is_public_and_closes_the_connection(self):
        status, headers, data = self.request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data), {"ok": True})
        self.assertEqual(headers.get("Connection"), "close")

    def test_missing_or_wrong_token_is_rejected_and_closed(self):
        for token in (None, "not-a-real-token", ""):
            status, headers, data = self.request("GET", "/api/bar", token=token)
            self.assertEqual(status, 401)
            self.assertEqual(json.loads(data)["error"], "unauthorized")
            self.assertEqual(headers.get("Connection"), "close")

    def test_valid_token_reaches_the_handler(self):
        with mock.patch.object(M, "bar_items", return_value=[]):
            status, _, data = self.request("GET", "/api/bar", token=self.phone_token)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(data), {"items": []})
        status, _, data = self.request("GET", "/api/bar/omarchy.unknown", token=self.phone_token)
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(data)["error"], "unknown widget")

    def test_permission_gated_action_is_403_until_the_computer_grants_it(self):
        status, _, data = self.request("POST", "/api/terminal",
                                       body={"command": "ls"}, token=self.phone_token)
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(data)["error"], "permission required: terminal")
        self.assertEqual(json.loads(data)["permission"], "terminal")

        # A phone cannot grant itself the permission.
        status, _, data = self.request("POST", "/api/device/permissions",
                                       body={"device": self.phone_id, "perm": "terminal", "allow": True},
                                       token=self.phone_token)
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(data)["error"], "the computer grants permissions")

        status, _, data = self.request("POST", "/api/device/permissions",
                                       body={"device": self.phone_id, "perm": "terminal", "allow": True},
                                       token=self.local_token)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(data)["permissions"]["terminal"])

        with mock.patch.object(M, "launch_terminal", return_value=True) as launch:
            status, _, data = self.request("POST", "/api/terminal",
                                           body={"command": "ls"}, token=self.phone_token)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(data), {"ok": True})
            launch.assert_called_once_with("ls")
        with mock.patch.object(M, "launch_terminal", return_value=False):
            status, _, data = self.request("POST", "/api/terminal",
                                           body={"command": "ls"}, token=self.phone_token)
            self.assertEqual(status, 503)

        # Revoking takes effect immediately.
        self.request("POST", "/api/device/permissions",
                     body={"device": self.phone_id, "perm": "terminal", "allow": False},
                     token=self.local_token)
        status, _, _ = self.request("POST", "/api/terminal",
                                    body={"command": "ls"}, token=self.phone_token)
        self.assertEqual(status, 403)

    def test_bad_json_and_oversized_body_are_rejected(self):
        status, _, data = self.request("POST", "/api/clipboard", raw=b"{not json",
                                       headers={"Content-Type": "application/json"},
                                       token=self.phone_token)
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(data)["error"], "bad JSON")

        status, _, data = self.request("POST", "/api/clipboard",
                                       headers={"Content-Type": "application/json",
                                                "Content-Length": str(M.JSON_MAX_BYTES + 1)},
                                       raw=None, token=self.phone_token)
        self.assertEqual(status, 413)
        self.assertEqual(json.loads(data)["error"], "body too large")

    def test_pairing_exchanges_only_the_correct_key_for_a_token(self):
        status, headers, data = self.request("POST", "/api/pair",
                                             body={"key": "wrong", "name": "Intruder"})
        self.assertEqual(status, 401)
        self.assertEqual(headers.get("Connection"), "close")
        self.assertNotIn("token", json.loads(data))

        status, _, data = self.request("POST", "/api/pair",
                                       body={"key": "test-pairing-key", "name": "New Phone"})
        self.assertEqual(status, 200)
        reply = json.loads(data)
        self.assertTrue(reply["ok"])
        self.assertTrue(reply["token"])
        self.assertEqual(reply["name"], "New Phone")
        devices = M.read_devices()
        self.assertIn(reply["deviceId"], devices)
        self.assertNotIn("Intruder", [entry.get("name") for entry in devices.values()])
        with mock.patch.object(M, "bar_items", return_value=[]):
            status, _, _ = self.request("GET", "/api/bar", token=reply["token"])
            self.assertEqual(status, 200)

    def test_pairing_attempts_are_rate_limited(self):
        for _ in range(M.PAIR_MAX_ATTEMPTS):
            status, _, _ = self.request("POST", "/api/pair", body={"key": "wrong"})
            self.assertEqual(status, 401)
        status, headers, data = self.request("POST", "/api/pair",
                                             body={"key": "test-pairing-key", "name": "Late"})
        self.assertEqual(status, 429)
        self.assertEqual(json.loads(data)["error"], "too many pairing attempts")
        self.assertEqual(headers.get("Connection"), "close")


class FastInputBuildTests(TempHome):
    def test_fast_input_dex_is_compiled_from_the_repository_source(self):
        # The repository ships only UhidServer.java; the dex is built locally
        # (javac + d8 from the Android SDK) and cached per source hash. This is
        # what lets a reviewer verify the code that runs on the phone.
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.assertTrue(os.path.isfile(os.path.join(root, "tools", "UhidServer.java")))
        self.assertFalse(os.path.isfile(os.path.join(root, "tools", "omarchy-uhid.dex")))
        try:
            dex = M._build_fast_dex()
        except RuntimeError as error:
            self.skipTest(f"no JDK/Android SDK here: {error}")
        self.assertTrue(os.path.isfile(dex))
        self.assertIn(os.path.join("fast-input", "omarchy-uhid-"), dex)
        with open(dex, "rb") as handle:
            self.assertTrue(handle.read(4).startswith(b"dex\n"))
        self.assertEqual(M._build_fast_dex(), dex)

    def test_fast_input_without_a_jdk_explains_why(self):
        M.MIRROR.requested = True
        M.MIRROR.target = "phone-a"
        try:
            with mock.patch.object(M, "_build_fast_dex",
                                   side_effect=RuntimeError("javac is required")), \
                 mock.patch.object(M.shutil, "which", return_value="/usr/bin/adb"), \
                 mock.patch.object(M, "_adb_serial_for", return_value="serial-1"):
                ok, error = M.MIRROR.set_fast_input(True)
        finally:
            M.MIRROR.requested = False
            M.MIRROR.target = ""
        self.assertFalse(ok)
        self.assertIn("javac", error)


class ObsPickerTests(TempHome):
    """The phone-side source picker relay (ObsPicker) and the helper parsers."""

    def setUp(self):
        super().setUp()
        self.O = M._MOD_OBS
        self.picker = self.O.ObsPicker()
        self.patches = [
            mock.patch.object(self.O, "obs_configured", return_value=True),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        super().tearDown()

    def test_helper_parsers_match_the_portal_formats(self):
        import importlib.util
        from importlib.machinery import SourceFileLoader
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "omarchy-obs-picker")
        loader = SourceFileLoader("omarchy_obs_picker_test", path)
        spec = importlib.util.spec_from_loader("omarchy_obs_picker_test", loader)
        helper = importlib.util.module_from_spec(spec)
        loader.exec_module(helper)
        self.assertEqual(helper.parse_outputs("4:DP-2:0:0:3440:1440;2:HD:1:0:1920:1080;"), [
            {"name": "DP-2", "x": 0, "y": 0, "w": 3440, "h": 1440},
            {"name": "HD", "x": 1, "y": 0, "w": 1920, "h": 1080},
        ])
        self.assertEqual(helper.parse_windows("123[HC>]helium[HT>]Title[HE>]0[HA>]"), [
            {"handle": 123, "class": "helium", "title": "Title"},
        ])
        self.assertEqual(helper.parse_workspaces("1[HN>]1:1[HM>]0:[HE>]"), [
            {"id": 1, "name": "1"},
        ])
        self.assertEqual(helper.parse_outputs(""), [])
        self.assertEqual(helper.parse_windows(""), [])
        self.assertEqual(helper.parse_workspaces(""), [])

    def test_xdph_conf_points_at_the_helper_and_restores(self):
        conf = self.write("hypr/xdph.conf",
                          "screencopy {\n    allow_token_by_default = true\n"
                          "    custom_picker_binary = hyprland-preview-share-picker\n}\n")
        with mock.patch.dict(os.environ, {"XDPH_CONFIG": conf}):
            changed, error = self.O.enable_phone_picker()
            self.assertTrue(changed)
            self.assertEqual(error, "")
            text = open(conf).read()
            self.assertIn(f"custom_picker_binary = {self.O.picker_helper_path()}", text)
            self.assertIn("allow_token_by_default = true", text)
            self.assertTrue(self.O.phone_picker_enabled())
            changed, error = self.O.enable_phone_picker()
            self.assertFalse(changed)
            self.assertTrue(self.O.disable_phone_picker())
            self.assertIn("custom_picker_binary = hyprland-preview-share-picker",
                          open(conf).read())
            self.assertFalse(self.O.phone_picker_enabled())
        missing = os.path.join(os.environ["HOME"], "newdir", "xdph.conf")
        with mock.patch.dict(os.environ, {"XDPH_CONFIG": missing}):
            changed, error = self.O.enable_phone_picker()
            self.assertTrue(changed)
            self.assertEqual(error, "")
            body = open(missing).read()
            self.assertIn("screencopy {", body)
            self.assertIn(self.O.picker_helper_path(), body)

    def test_request_waits_for_the_phone_and_falls_back_without_one(self):
        lists = {"outputs": [{"name": "DP-2", "w": 3440, "h": 1440}],
                 "windows": [{"handle": 123, "class": "helium", "title": "Video"}],
                 "workspaces": [{"id": 1, "name": "1"}]}
        # No phone polling: the computer's picker runs immediately.
        self.assertEqual(self.picker.request(lists), {"useComputer": True})
        self.picker.note_phone_poll("phone-1")
        reply = self.picker.request(lists)
        request_id = reply["id"]
        snap = self.picker.snapshot()
        self.assertEqual(snap["id"], request_id)
        self.assertEqual([o["name"] for o in snap["outputs"]], ["DP-2"])
        self.assertEqual([w["title"] for w in snap["windows"]], ["Video"])
        self.assertEqual(self.picker.status(request_id, 0), {"state": "pending"})
        ok, error = self.picker.choose(request_id, "window:999")
        self.assertFalse(ok)
        self.assertEqual(error, "selection not available")
        ok, error = self.picker.choose(request_id, "screen:DP-2")
        self.assertTrue(ok, error)
        self.assertEqual(self.picker.status(request_id, 0),
                         {"state": "choose", "selection": "screen:DP-2"})
        self.assertIsNone(self.picker.snapshot())
        ok, error = self.picker.choose(request_id, "screen:DP-2")
        self.assertFalse(ok)
        self.assertEqual(error, "picker request expired")

    def test_restore_token_is_cleared_only_for_the_pipewire_capture(self):
        import glob as glob_mod
        scenes = os.path.join(os.environ["XDG_CONFIG_HOME"], "obs-studio",
                              "basic", "scenes")
        path = self.write(".config/obs-studio/basic/scenes/Untitled.json", json.dumps({
            "sources": [
                {"id": "pipewire-screen-capture-source", "name": "Capture",
                 "settings": {"RestoreToken": "abc", "ShowCursor": True}},
                {"id": "pulse_input_capture", "name": "Mic",
                 "settings": {"RestoreToken": "keep"}},
            ]
        }))
        self.assertEqual(self.O.clear_restore_tokens(), 1)
        data = json.loads(open(path).read())
        capture = data["sources"][0]["settings"]
        self.assertNotIn("RestoreToken", capture)
        self.assertTrue(capture["ShowCursor"])
        self.assertEqual(data["sources"][1]["settings"]["RestoreToken"], "keep")
        self.assertEqual(self.O.clear_restore_tokens(), 0)

    def test_computer_choice_supersede_and_stale_phone(self):
        lists = {"outputs": [{"name": "DP-2"}], "windows": [], "workspaces": []}
        self.picker.note_phone_poll("phone-1")
        first = self.picker.request(lists)["id"]
        second = self.picker.request(lists)["id"]
        self.assertNotEqual(first, second)
        self.assertEqual(self.picker.status(first, 0), {"state": "superseded"})
        ok, error = self.picker.choose(second, "computer")
        self.assertTrue(ok, error)
        self.assertEqual(self.picker.status(second, 0), {"state": "computer"})
        third = self.picker.request(lists)["id"]
        self.picker.supersede()
        self.assertEqual(self.picker.status(third, 0), {"state": "superseded"})
        fourth = self.picker.request(lists)["id"]
        # The phone stops polling the OBS page: fall back to the computer.
        self.picker.last_phone_poll = time.monotonic() - 30
        self.assertEqual(self.picker.status(fourth, 0), {"state": "computer"})
        self.assertIsNone(self.picker.snapshot())


class ObsHttpTests(TempHome):
    """The /api/obs endpoints through the real request handler."""

    def setUp(self):
        super().setUp()
        import http.client
        import threading
        self.http_client = http.client
        M.PAIR_ATTEMPTS.clear()
        M.Config.pairing_key = "test-pairing-key"
        M.Config.fingerprint = "00:11:22"
        self.phone_id, self.phone_token = M.register_device("test-phone-1", "Test Phone")
        self.local_id, self.local_token = M.register_device(M.LOCAL_DEVICE, "This computer")
        self.httpd = M.ThreadingHTTPServer(("127.0.0.1", 0), M.Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.snapshot = {"available": False, "error": "OBS is not running"}
        self.actions = []
        self.picker = M._MOD_OBS.ObsPicker()

        def act(payload):
            if payload.get("action") == "picker_choose":
                ok, error = self.picker.choose(str(payload.get("id") or ""),
                                               str(payload.get("choice") or ""))
                return ok, error, {"available": True, "error": None}
            self.actions.append(payload)
            return True, "", {"available": True, "error": None}

        self.patches = [
            mock.patch.object(M, "OBS", mock.Mock(
                snapshot=lambda force=False: dict(self.snapshot), act=act)),
            mock.patch.object(M, "PICKER", self.picker),
            mock.patch.object(M._MOD_OBS, "load_settings", side_effect=lambda: {"obs": {"enabled": True}}),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        M.PAIR_ATTEMPTS.clear()
        super().tearDown()

    def request(self, method, path, body=None, token=None):
        connection = self.http_client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {}
        payload = None
        if token is not None:
            headers["X-Token"] = token
        if body is not None:
            payload = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, json.loads(data)

    def test_state_needs_a_token_and_reports_permission(self):
        status, _ = self.request("GET", "/api/obs")
        self.assertEqual(status, 401)
        status, data = self.request("GET", "/api/obs", token=self.phone_token)
        self.assertEqual(status, 200)
        self.assertFalse(data["permission"])
        self.assertTrue(data["configured"])
        self.assertEqual(data["obs"]["error"], "OBS is not running")
        # /api/state tells the phone whether OBS control is opted in at all,
        # so the OBS entry can be hidden for people who do not use OBS.
        status, state = self.request("GET", "/api/state", token=self.phone_token)
        self.assertEqual(status, 200)
        self.assertTrue(state["obsEnabled"])
        with mock.patch.object(M._MOD_OBS, "load_settings", return_value={}):
            status, state = self.request("GET", "/api/state", token=self.phone_token)
            self.assertEqual(status, 200)
            self.assertFalse(state["obsEnabled"])

    def test_actions_need_the_obs_control_permission(self):
        status, data = self.request("POST", "/api/obs/action", {"action": "stream_start"},
                                    token=self.phone_token)
        self.assertEqual(status, 403)
        self.assertEqual(data["error"], "permission required: obs_control")
        self.assertEqual(self.actions, [])
        # The computer grants it; the phone cannot grant itself.
        status, _ = self.request("POST", "/api/device/permissions",
                                 {"device": self.phone_id, "perm": "obs_control", "allow": True},
                                 token=self.phone_token)
        self.assertEqual(status, 403)
        status, data = self.request("POST", "/api/device/permissions",
                                    {"device": self.phone_id, "perm": "obs_control", "allow": True},
                                    token=self.local_token)
        self.assertEqual(status, 200)
        self.assertTrue(data["permissions"]["obs_control"])
        status, data = self.request("POST", "/api/obs/action", {"action": "stream_start"},
                                    token=self.phone_token)
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(self.actions, [{"action": "stream_start"}])
        # The local client always has the permission.
        status, data = self.request("POST", "/api/obs/action", {"action": "scene", "name": "Chat"},
                                    token=self.local_token)
        self.assertEqual(status, 200)
        # The action reply repeats the permission so the phone keeps allowing
        # the controls after it replaces its state with the reply.
        self.assertTrue(data["permission"])
        self.assertIn("configured", data)

    def test_picker_offer_is_local_only_and_answered_by_the_phone(self):
        lists = {"outputs": [{"name": "DP-2", "x": 0, "y": 0, "w": 3440, "h": 1440}],
                 "windows": [{"handle": 123, "class": "helium", "title": "Video"}],
                 "workspaces": []}
        # A paired phone cannot invent picker offers or read the helper queue.
        status, _ = self.request("POST", "/api/obs/picker/request", lists,
                                 token=self.phone_token)
        self.assertEqual(status, 403)
        status, _ = self.request("GET", "/api/obs/picker/wait?id=x", token=self.phone_token)
        self.assertEqual(status, 403)
        # No phone has the OBS page open -> the computer picker is used.
        status, data = self.request("POST", "/api/obs/picker/request", lists,
                                    token=self.local_token)
        self.assertEqual(status, 200)
        self.assertEqual(data, {"useComputer": True})
        # Grant this phone OBS control, then let it poll the OBS page.
        self.request("POST", "/api/device/permissions",
                     {"device": self.phone_id, "perm": "obs_control", "allow": True},
                     token=self.local_token)
        status, data = self.request("GET", "/api/obs", token=self.phone_token)
        self.assertEqual(status, 200)
        self.assertIsNone(data["picker"])
        # The phone polled just above: the offer is routed to the phone.
        status, data = self.request("POST", "/api/obs/picker/request", lists,
                                    token=self.local_token)
        self.assertEqual(status, 200)
        request_id = data["id"]
        status, offer = self.request("GET", "/api/obs", token=self.phone_token)
        self.assertEqual(offer["picker"]["id"], request_id)
        self.assertEqual(offer["picker"]["windows"][0]["title"], "Video")
        status, waited = self.request("GET", "/api/obs/picker/wait?id=" + request_id,
                                      token=self.local_token)
        self.assertEqual(waited, {"state": "pending"})
        # Only offered targets are accepted.
        status, refused = self.request("POST", "/api/obs/action",
                                       {"action": "picker_choose", "id": request_id,
                                        "choice": "window:999"}, token=self.phone_token)
        self.assertEqual(status, 502)
        self.assertEqual(refused["error"], "selection not available")
        status, chosen = self.request("POST", "/api/obs/action",
                                      {"action": "picker_choose", "id": request_id,
                                       "choice": "screen:DP-2"}, token=self.phone_token)
        self.assertEqual(status, 200)
        self.assertIsNone(chosen["picker"])
        status, result = self.request("GET", "/api/obs/picker/wait?id=" + request_id,
                                      token=self.local_token)
        self.assertEqual(result, {"state": "choose", "selection": "screen:DP-2"})
        status, offer = self.request("GET", "/api/obs", token=self.phone_token)
        self.assertIsNone(offer["picker"])


class ViewerArgsTests(unittest.TestCase):
    def test_video_decoder_does_not_starve_cuda_probing(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        source = open(os.path.join(root, "omarchy-mirror-view"), encoding="utf-8").read()
        video = source[source.index("class Stream:"):source.index("class AudioStream"):
                       ] if "class AudioStream" in source[source.index("class Stream:"):] else source[source.index("class Stream:"):]
        # A tiny probesize with the CUDA decoder made the front-camera stream
        # (new keyframe after a flip) stop after one frame.
        self.assertNotIn('"-probesize", "32"', video)
        self.assertNotIn('"-analyzeduration", "0"', video)


class MirrorFlowTests(TempHome):
    """End-to-end mirror protocol: start, source switch, flip, fast input, stop.

    A fake phone talks to the real request handler over HTTP (including a
    chunked video upload), so a regression like a camera header sticking after
    switching back to the screen is caught here instead of on a device.
    """

    def setUp(self):
        super().setUp()
        import http.client
        import socket as socket_mod
        import threading
        self.http_client = http.client
        self.socket_mod = socket_mod
        self.threading = threading
        M.PAIR_ATTEMPTS.clear()
        M.Config.pairing_key = "test-pairing-key"
        M.Config.fingerprint = "00:11:22"
        self.phone_id, self.phone_token = M.register_device("test-phone-1", "Test Phone")
        self.local_id, self.local_token = M.register_device(M.LOCAL_DEVICE, "This computer")
        M.MirrorControl.flags.clear()
        self.reset_mirror()
        self.httpd = M.ThreadingHTTPServer(("127.0.0.1", 0), M.Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.thread = self.threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.sockets = []
        # The viewer window is a real subprocess: point it at a tiny script that
        # just sleeps, instead of the GTK mirror window.
        viewer = self.write("viewer.py", "import time\ntime.sleep(120)\n")
        self.patcher = mock.patch.object(M, "MIRROR_VIEW_BIN", viewer)
        self.patcher.start()

    def tearDown(self):
        for sock in self.sockets:
            run_catching = getattr(sock, "close", None)
            if run_catching:
                try:
                    sock.close()
                except OSError:
                    pass
        self.patcher.stop()
        self.reset_mirror()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        M.MirrorControl.flags.clear()
        M.PAIR_ATTEMPTS.clear()
        super().tearDown()

    def reset_mirror(self):
        m = M.MIRROR
        viewer = m.viewer
        try:
            m.stop(quiet=True)
        except (OSError, ValueError):
            pass
        if viewer is not None:
            try:
                viewer.wait(timeout=2)
            except (OSError, subprocess.SubprocessError):
                pass
        m.generation += 0
        m.drain("video")
        m.drain("audio")
        m.drain("input")
        m.info = {}
        m.stats = {}
        m.codec = "auto"
        m.source = "screen"
        m.target = ""
        m.owner = ""
        m.viewer = None
        m.fast = {"enabled": False, "ready": False, "port": M.MIRROR_FAST_PORT,
                  "token": "", "serial": "", "error": ""}

    def request(self, method, path, body=None, token=None):
        connection = self.http_client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {}
        payload = None
        if token is not None:
            headers["X-Token"] = token
        if body is not None:
            payload = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, data

    def upload_video(self, header, payload=b"\x00\x00\x00\x01data"):
        """Opens a chunked video upload as the phone would, and keeps it open."""
        sock = self.socket_mod.create_connection(("127.0.0.1", self.port), timeout=5)
        self.sockets.append(sock)
        request = (
            "POST /api/mirror/video HTTP/1.1\r\n"
            "Host: 127.0.0.1\r\n"
            f"X-Token: {self.phone_token}\r\n"
            "Transfer-Encoding: chunked\r\n"
            "Content-Type: video/h264\r\n\r\n"
        ).encode()
        data = json.dumps(header).encode() + b"\n" + payload
        chunk = b"%x\r\n" % len(data) + data + b"\r\n"
        sock.sendall(request + chunk)
        return sock

    def wait_for(self, predicate, timeout=3.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if predicate():
                return True
            time.sleep(0.02)
        return predicate()

    def test_source_switch_and_flip_keep_the_stream_header_honest(self):
        status, data = self.request("POST", "/api/mirror",
                                    {"action": "start", "source": "camera",
                                     "codec": "hevc", "device": self.phone_id},
                                    token=self.local_token)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(data)["ok"])
        self.assertEqual(M.MIRROR.target, self.phone_id)
        self.assertEqual(M.MIRROR.codec, "hevc")

        camera = self.upload_video({"w": 1728, "h": 1728, "codec": "hevc",
                                    "camera": True, "rotation": 90, "mirror": False})
        self.assertTrue(self.wait_for(lambda: M.MIRROR.info.get("camera") is True))
        status, data = self.request("GET", "/api/state", token=self.phone_token)
        phone_mirror = json.loads(data)["mirror"]
        self.assertEqual(phone_mirror["info"]["rotation"], 90)
        self.assertTrue(phone_mirror["info"]["camera"])

        # Flip the camera: the phone is asked for it through the input stream.
        status, data = self.request("POST", "/api/mirror", {"action": "flip"},
                                    token=self.local_token)
        self.assertEqual(status, 200)
        event = json.loads(M.MIRROR.input.get(timeout=1))
        self.assertEqual(event, {"t": "flip"})
        # A phone cannot flip the camera itself.
        status, _ = self.request("POST", "/api/mirror", {"action": "flip"},
                                 token=self.phone_token)
        self.assertEqual(status, 403)

        # Switch back to the screen: the camera header must vanish for both.
        status, data = self.request("POST", "/api/mirror", {"action": "source", "source": "screen"},
                                    token=self.local_token)
        self.assertEqual(status, 200)
        self.assertEqual(M.MIRROR.source, "screen")
        self.assertEqual(M.MIRROR.target, self.phone_id)
        status, data = self.request("GET", "/api/state", token=self.phone_token)
        self.assertEqual(json.loads(data)["mirror"]["info"], {})
        self.assertEqual(M.MIRROR.state()["info"], {})
        camera.close()
        screen = self.upload_video({"w": 718, "h": 1600, "codec": "hevc"})
        self.assertTrue(self.wait_for(
            lambda: M.MIRROR.info.get("w") == 718 and M.MIRROR.info.get("camera") is False))
        status, data = self.request("GET", "/api/state", token=self.phone_token)
        phone_mirror = json.loads(data)["mirror"]
        self.assertEqual(phone_mirror["info"]["w"], 718)
        self.assertEqual(phone_mirror["info"]["rotation"], 0)
        self.assertFalse(phone_mirror["info"]["camera"])

        status, _ = self.request("POST", "/api/mirror", {"action": "stop"},
                                 token=self.local_token)
        self.assertEqual(status, 200)
        self.assertFalse(M.MIRROR.requested)
        screen.close()

    def test_fast_input_is_reported_per_phone_and_visible_in_state(self):
        self.request("POST", "/api/mirror",
                     {"action": "start", "source": "screen", "device": self.phone_id},
                     token=self.local_token)
        self.upload_video({"w": 718, "h": 1600, "codec": "hevc"})
        self.assertTrue(self.wait_for(lambda: M.MIRROR.info.get("w") == 718))

        # The computer side enables fast input; on a machine without a matching
        # adb device the request is refused with a reason instead of hanging.
        with mock.patch.object(M.shutil, "which", return_value=None):
            status, data = self.request("POST", "/api/mirror",
                                        {"action": "fastinput", "enable": True},
                                        token=self.local_token)
            self.assertEqual(status, 409)
            self.assertIn("adb", json.loads(data)["error"])
        # Only the local client may enable it.
        status, _ = self.request("POST", "/api/mirror",
                                 {"action": "fastinput", "enable": True},
                                 token=self.phone_token)
        self.assertEqual(status, 403)

        # Simulate an enabled helper: the phone reports its socket connected.
        M.MIRROR.fast.update({"enabled": True, "ready": False,
                              "token": "abcdef", "port": 27183})
        status, data = self.request("POST", "/api/mirror",
                                    {"action": "control", "available": True, "fastInput": True},
                                    token=self.phone_token)
        self.assertEqual(status, 200)
        mirror = M.MIRROR.state(self.phone_id)
        self.assertTrue(mirror["control"])
        self.assertTrue(mirror["fastInput"]["enabled"])
        self.assertTrue(mirror["fastInput"]["ready"])
        self.assertEqual(mirror["fastInput"]["port"], 27183)
        self.assertEqual(mirror["fastInput"]["token"], "abcdef")
        # A different phone does not inherit the owner's fast-input readiness.
        other = M.MIRROR.state("someone-else")
        self.assertFalse(other["fastInput"]["ready"])
        self.assertEqual(other["fastInput"]["token"], "abcdef")


class FakeObsServer:
    """A tiny in-process obs-websocket v5 server (loopback, plain ws)."""

    def __init__(self, password="secret"):
        import socket as socket_mod
        self.socket_mod = socket_mod
        self.password = password
        self.salt = "saltysalt"
        self.challenge = "challengy"
        self.calls = []
        self.requests = []
        self.streaming = False
        self.recording = False
        self.scene = "Game"
        self.server = socket_mod.socket(socket_mod.AF_INET, socket_mod.SOCK_STREAM)
        self.server.setsockopt(socket_mod.SOL_SOCKET, socket_mod.SO_REUSEADDR, 1)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(4)
        self.port = self.server.getsockname()[1]
        self.stop = False
        self.thread = None

    def start(self):
        import threading
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        return self

    def close(self):
        self.stop = True
        try:
            self.server.close()
        except OSError:
            pass

    def _run(self):
        import socket as socket_mod
        self.server.settimeout(0.2)
        while not self.stop:
            try:
                conn, _ = self.server.accept()
            except (socket_mod.timeout, OSError):
                continue
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn):
        import socket as socket_mod
        O = M._MOD_OBS
        conn.settimeout(3)
        try:
            head = b""
            while b"\r\n\r\n" not in head:
                piece = conn.recv(1024)
                if not piece:
                    return
                head += piece
            lines = head.decode("latin-1").split("\r\n")
            key = ""
            for line in lines:
                if line.lower().startswith("sec-websocket-key:"):
                    key = line.split(":", 1)[1].strip()
            reply = (
                "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                "Connection: Upgrade\r\nSec-WebSocket-Accept: " +
                O.ws_accept_key(key) + "\r\n\r\n"
            ).encode("ascii")
            conn.sendall(reply)
            hello = {"op": 0, "d": {"obsWebSocketVersion": "5.5.0", "rpcVersion": 1,
                                    "authentication": {"salt": self.salt,
                                                       "challenge": self.challenge}}}
            conn.sendall(O.ws_server_frame(json.dumps(hello)))
            opcode, payload = O.ws_read_frame(conn)
            identify = json.loads(payload)
            if identify.get("op") != 1:
                return
            expected = O.obs_auth_response(self.password, self.salt, self.challenge)
            if (identify.get("d") or {}).get("authentication") != expected:
                conn.sendall(O.ws_server_frame(json.dumps(
                    {"op": 7, "d": {"requestId": "x", "requestStatus": {"result": False, "code": 4003}}})))
                return
            conn.sendall(O.ws_server_frame(json.dumps({"op": 2, "d": {"negotiatedRpcVersion": 1}})))
            while not self.stop:
                try:
                    opcode, payload = O.ws_read_frame(conn)
                except (OSError, ValueError, ConnectionError):
                    return
                if opcode == 8:
                    return
                if opcode == 9:
                    conn.sendall(O.ws_server_frame(payload, opcode=0xA))
                    continue
                message = json.loads(payload)
                if message.get("op") != 6:
                    continue
                data = message.get("d") or {}
                request_type = data.get("requestType")
                request_id = data.get("requestId")
                self.requests.append((request_type, data.get("requestData") or {}))
                result, code, response = self._answer(request_type, data.get("requestData") or {})
                conn.sendall(O.ws_server_frame(json.dumps({"op": 7, "d": {
                    "requestType": request_type, "requestId": request_id,
                    "requestStatus": {"result": result, "code": code},
                    "responseData": response}})))
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _answer(self, request_type, data):
        if request_type == "GetVersion":
            return True, 100, {"obsVersion": "31.1.0", "obsWebSocketVersion": "5.5.0"}
        if request_type == "GetStreamStatus":
            return True, 100, {"outputActive": self.streaming, "outputDuration": 5000}
        if request_type == "GetRecordStatus":
            return True, 100, {"outputActive": self.recording, "outputPaused": False,
                               "outputDuration": 7000}
        if request_type == "GetVirtualCamStatus":
            return True, 100, {"outputActive": False}
        if request_type == "GetReplayBufferStatus":
            return True, 100, {"outputActive": False}
        if request_type == "GetStudioModeEnabled":
            return True, 100, {"studioModeEnabled": False}
        if request_type == "GetCurrentProgramScene":
            return True, 100, {"sceneName": self.scene}
        if request_type == "GetSceneList":
            return True, 100, {"scenes": [{"sceneName": "Game"}, {"sceneName": "Chat"}]}
        if request_type == "GetSceneItemList":
            return True, 100, {"sceneItems": [
                {"sceneItemId": 1, "sourceName": "Camera", "sceneItemEnabled": True},
                {"sceneItemId": 2, "sourceName": "Overlay", "sceneItemEnabled": False},
            ]}
        if request_type == "GetInputList":
            return True, 100, {"inputs": [
                {"inputName": "Mic/Aux", "inputKind": "pulse_input_capture"},
                {"inputName": "Desktop Audio", "inputKind": "pulse_output_capture"},
                {"inputName": "Camera", "inputKind": "v4l2_input"},
                {"inputName": "Screen Capture (PipeWire)", "inputKind": "pipewire-screen-capture-source"},
            ]}
        if request_type == "GetInputSettings":
            if data.get("inputName") == "Screen Capture (PipeWire)":
                return True, 100, {"inputKind": "pipewire-screen-capture-source",
                                   "inputSettings": {"RestoreToken": "", "ShowCursor": True}}
            return False, 600, {}
        if request_type == "PressInputPropertiesButton":
            self.calls.append(("PressInputPropertiesButton", data))
            return True, 100, {}
        if request_type == "SetInputSettings":
            self.calls.append(("SetInputSettings", data))
            return True, 100, {}
        if request_type == "GetInputMute":
            if data.get("inputName") == "Camera":
                return False, 600, {}
            return True, 100, {"inputMuted": data.get("inputName") == "Mic/Aux"}
        if request_type == "GetInputVolume":
            if data.get("inputName") == "Camera":
                return False, 600, {}
            return True, 100, {"inputVolumeMul": 0.5, "inputVolumeDb": -6.0}
        if request_type == "GetSceneTransitionList":
            return True, 100, {"transitions": [{"transitionName": "Fade"},
                                                {"transitionName": "Cut"}],
                               "currentSceneTransitionName": "Fade"}
        if request_type == "GetCurrentSceneTransition":
            return True, 100, {"transitionName": "Fade", "transitionDuration": 300}
        if request_type == "GetStats":
            return True, 100, {"activeFps": 60.0, "cpuUsage": 4.5,
                               "renderSkippedFrames": 0, "renderTotalFrames": 100}
        if request_type == "StartStream":
            self.streaming = True
            self.calls.append(("StartStream", data))
            return True, 100, {}
        if request_type == "StopStream":
            self.streaming = False
            self.calls.append(("StopStream", data))
            return True, 100, {}
        if request_type == "SetCurrentProgramScene":
            self.scene = data.get("sceneName", self.scene)
            self.calls.append(("SetCurrentProgramScene", data))
            return True, 100, {}
        if request_type == "SetSceneItemEnabled":
            self.calls.append(("SetSceneItemEnabled", data))
            return True, 100, {}
        if request_type == "SetInputMute":
            self.calls.append(("SetInputMute", data))
            return True, 100, {}
        if request_type == "SetCurrentSceneTransition":
            self.calls.append(("SetCurrentSceneTransition", data))
            return True, 100, {}
        return True, 100, {}


class ObsTests(TempHome):
    def setUp(self):
        super().setUp()
        self.obs = FakeObsServer(password="obs-pass").start()
        self.config_path = self.write("obs-studio/plugin_config/obs-websocket/config.json",
                                      json.dumps({"server_enabled": True, "auth_required": True,
                                                  "server_port": self.obs.port,
                                                  "server_password": "obs-pass"}))
        self.settings = {"obs": {"enabled": True}}
        self.patches = [
            mock.patch.object(M._MOD_OBS, "load_settings", side_effect=lambda: self.settings),
            mock.patch.dict(os.environ, {"OBS_WEBSOCKET_CONFIG": self.config_path}),
            mock.patch.object(M._MOD_OBS, "OBS", M._MOD_OBS.ObsControl()),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        self.obs.close()
        super().tearDown()

    def test_websocket_helpers(self):
        O = M._MOD_OBS
        self.assertEqual(O.ws_accept_key("dGhlIHNhbXBsZSBub25jZQ=="),
                         "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")
        import base64 as b64
        import hashlib as hl
        secret = b64.b64encode(hl.sha256(b"passsalt").digest())
        expected = b64.b64encode(hl.sha256(secret + b"challenge").digest()).decode()
        self.assertEqual(O.obs_auth_response("pass", "salt", "challenge"), expected)
        self.assertEqual(O.obs_hello_auth({"authentication": {"salt": "salt",
                                                              "challenge": "challenge"}}, "pass"),
                         expected)
        self.assertEqual(O.obs_hello_auth({}, "pass"), "")
        # Client frames are masked; a masked frame parses back to its payload.
        frame = O.ws_frame('{"a":1}')
        self.assertTrue(frame[1] & 0x80)
        self.assertEqual(frame[0], 0x81)

    def test_config_is_read_from_obs_own_file_and_settings(self):
        O = M._MOD_OBS
        config = O.read_obs_config()
        self.assertTrue(config["serverEnabled"])
        self.assertEqual(config["port"], self.obs.port)
        self.assertEqual(config["password"], "obs-pass")
        self.settings = {"obs": {"enabled": True, "port": 4456, "password": "override"}}
        config = O.read_obs_config()
        self.assertEqual(config["port"], 4456)
        self.assertEqual(config["password"], "override")

    def test_snapshot_reports_live_state_scenes_sources_and_audio(self):
        O = M._MOD_OBS
        state = O.OBS.snapshot(force=True)
        self.assertTrue(state["available"], state.get("error"))
        self.assertEqual(state["obsVersion"], "31.1.0")
        self.assertFalse(state["streaming"])
        self.assertEqual(state["scene"], "Game")
        self.assertEqual([s["name"] for s in state["scenes"]], ["Game", "Chat"])
        self.assertEqual([(s["name"], s["visible"]) for s in state["sources"]],
                         [("Camera", True), ("Overlay", False)])
        # Only audio-capable inputs are listed, with mute and volume.
        self.assertEqual([(i["name"], i["mute"], i["volume"]) for i in state["inputs"]],
                         [("Mic/Aux", True, 50.0), ("Desktop Audio", False, 50.0)])
        # PipeWire capture inputs are reported with their cursor switch.
        self.assertEqual(state["captures"], [{"name": "Screen Capture (PipeWire)",
                                              "kind": "pipewire-screen-capture-source",
                                              "cursor": True, "window": False}])
        self.assertEqual(state["transition"], "Fade")
        self.assertEqual(state["transitionDuration"], 300)
        self.assertEqual(state["fps"], 60.0)

    def test_stream_actions_and_confirmation_for_stopping(self):
        O = M._MOD_OBS
        ok, error, state = O.OBS.act({"action": "stream_start"})
        self.assertTrue(ok, error)
        self.assertTrue(state["streaming"])
        # Stopping a stream needs the phone's confirmation dialog.
        ok, error, state = O.OBS.act({"action": "stream_stop"})
        self.assertFalse(ok)
        self.assertEqual(error, "confirmation required")
        self.assertTrue(state["streaming"])
        self.assertNotIn("StopStream", [c[0] for c in self.obs.calls])
        ok, error, state = O.OBS.act({"action": "stream_stop", "confirm": True})
        self.assertTrue(ok, error)
        self.assertFalse(state["streaming"])

    def test_scene_source_transition_and_audio_actions(self):
        O = M._MOD_OBS
        ok, error, state = O.OBS.act({"action": "scene", "name": "Chat"})
        self.assertTrue(ok, error)
        self.assertEqual(state["scene"], "Chat")
        ok, error, state = O.OBS.act({"action": "source_visible", "name": "Overlay", "visible": True})
        self.assertTrue(ok, error)
        self.assertIn(("SetSceneItemEnabled", {"sceneName": "Chat", "sceneItemId": 2,
                                               "sceneItemEnabled": True}), self.obs.calls)
        ok, error, _ = O.OBS.act({"action": "source_visible", "name": "Nope", "visible": True})
        self.assertFalse(ok)
        self.assertEqual(error, "source not found in the current scene")
        ok, error, _ = O.OBS.act({"action": "input_mute", "name": "Mic/Aux", "mute": False})
        self.assertTrue(ok, error)
        self.assertIn(("SetInputMute", {"inputName": "Mic/Aux", "inputMuted": False}), self.obs.calls)
        ok, error, _ = O.OBS.act({"action": "transition", "name": "Cut"})
        self.assertTrue(ok, error)
        self.assertIn(("SetCurrentSceneTransition", {"transitionName": "Cut"}), self.obs.calls)
        # Picking a source restarts OBS so the phone-side picker opens cleanly.
        with mock.patch.object(O, "restart_obs_for_picker", return_value=(True, "")) as restart:
            ok, error, _ = O.OBS.act({"action": "pick_source"})
        self.assertTrue(ok, error)
        restart.assert_called_once_with()
        # While live, changing the capture source is refused instead of
        # cutting the stream or recording.
        with mock.patch.object(O.OBS, "_read_state", return_value={
                "streaming": True, "recording": False}), \
                mock.patch.object(O, "restart_obs_for_picker") as restart:
            ok, error, _ = O.OBS.act({"action": "pick_source"})
        self.assertFalse(ok)
        self.assertIn("Stop streaming or recording", error)
        restart.assert_not_called()
        ok, error, _ = O.OBS.act({"action": "capture_cursor", "on": False})
        self.assertTrue(ok, error)
        self.assertIn(("SetInputSettings", {"inputName": "Screen Capture (PipeWire)",
                                            "inputSettings": {"ShowCursor": False},
                                            "overlay": True}), self.obs.calls)
        ok, error, _ = O.OBS.act({"action": "bogus"})
        self.assertFalse(ok)
        self.assertEqual(error, "unknown action")

    def test_brief_reports_only_live_flags(self):
        O = M._MOD_OBS
        ok, error, _ = O.OBS.act({"action": "stream_start"})
        self.assertTrue(ok, error)
        brief = O.OBS.brief(force=True)
        self.assertEqual(brief["streaming"], True)
        self.assertIn("streamDuration", brief)
        self.assertNotIn("scenes", brief)
        self.assertNotIn("inputs", brief)

    def test_enabling_websocket_creates_config_and_password(self):
        O = M._MOD_OBS
        with mock.patch.dict(os.environ, {"OBS_WEBSOCKET_CONFIG":
                                          self.write("empty-obs/ws.json", "{}")}):
            changed, error = O.ensure_obs_websocket_enabled()
            self.assertTrue(changed)
            self.assertEqual(error, "")
            config = O.read_obs_config()
            self.assertTrue(config["serverEnabled"])
            self.assertTrue(config["password"])
            self.assertEqual(config["port"], O.DEFAULT_PORT)
            changed, error = O.ensure_obs_websocket_enabled()
            self.assertFalse(changed)
            self.assertEqual(error, "")

    def test_obs_control_is_off_until_enabled_and_wrong_password_is_reported(self):
        O = M._MOD_OBS
        self.settings = {}
        state = O.OBS.snapshot(force=True)
        self.assertFalse(state["available"])
        self.assertIn("obs on", state["error"])
        self.settings = {"obs": {"enabled": True}}
        self.obs.password = "other"
        O.OBS._drop()
        state = O.OBS.snapshot(force=True)
        self.assertFalse(state["available"])
        self.assertTrue(state["error"])


if __name__ == "__main__":
    unittest.main()
