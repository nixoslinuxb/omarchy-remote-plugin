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
        self.patches = [
            mock.patch.object(M, "RUNTIME", self.runtime),
            mock.patch.object(M, "STATE_DIR", os.path.join(self.state, "omarchy-remote")),
            mock.patch.object(M, "SETTINGS_FILE", os.path.join(self.state, "omarchy-remote", "settings.json")),
            mock.patch.object(M, "DEVICES_FILE", os.path.join(self.runtime, "devices.json")),
            mock.patch.object(M, "PAIRING_FILE", os.path.join(self.runtime, "pairing")),
            mock.patch.object(M, "PID_FILE", os.path.join(self.runtime, "pid")),
            mock.patch.object(M, "STATE_FILE", os.path.join(self.runtime, "state.json")),
            mock.patch.object(M, "QR_FILE", os.path.join(self.runtime, "pair.png")),
            mock.patch.object(M, "MANGOHUD_DIR", os.path.join(self.state, "omarchy-remote", "mangohud")),
            mock.patch.object(M, "MENU_CACHE", {"at": 0.0, "apps": []}),
            mock.patch.object(M, "WEATHER_CACHE", {"at": 0.0, "data": None}),
            mock.patch.object(M, "ICON_CACHE", {}),
            mock.patch.object(M, "SVG_PNG_CACHE", {}),
        ]
        for patch in self.patches:
            patch.start()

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
    def test_weather_unit_update_preserves_other_fields(self):
        shell = {
            "bar": {"layout": {"centerEnd": [
                {"id": "yhcramo.weather", "unit": "metric"},
                {"id": "omarchy.system-update"},
            ]}},
            "other": {"keep": True},
        }
        path = self.write(".config/omarchy/shell.json", json.dumps(shell, indent=2))
        self.assertTrue(M._set_weather_unit("imperial"))
        with open(path, encoding="utf-8") as handle:
            updated = json.load(handle)
        entry = updated["bar"]["layout"]["centerEnd"][0]
        self.assertEqual(entry["unit"], "imperial")
        self.assertEqual(updated["other"], {"keep": True})
        self.assertEqual(updated["bar"]["layout"]["centerEnd"][1], {"id": "omarchy.system-update"})
        # A concurrent edit made after the first read is preserved because the
        # file is re-read under the lock before writing.
        updated["other"]["concurrent"] = 7
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(updated, handle, indent=2)
        self.assertTrue(M._set_weather_unit("metric"))
        with open(path, encoding="utf-8") as handle:
            final = json.load(handle)
        self.assertEqual(final["other"]["concurrent"], 7)
        self.assertEqual(final["bar"]["layout"]["centerEnd"][0]["unit"], "metric")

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

        def fake_run(command, timeout=3):
            calls.append(list(command))
            return ""

        with mock.patch.object(M, "_run_command", side_effect=fake_run), \
             mock.patch.object(M, "_nm_device_path", side_effect=RuntimeError("no nm")):
            error = M.nm_wifi_connect("SomeNetwork", "s3cret-pass")
        self.assertIsNotNone(error)
        for command in calls:
            self.assertNotIn("s3cret-pass", " ".join(command))

    def test_saved_profile_activates_by_uuid(self):
        calls = []

        def fake_run(command, timeout=3):
            calls.append(list(command))
            if "show" in command:
                return "uuid-1:SomeNetwork:802-11-wireless\n"
            return "Device successfully activated"

        with mock.patch.object(M, "_run_command", side_effect=fake_run):
            error = M.nm_wifi_connect("SomeNetwork", "ignored-secret")
        self.assertIsNone(error)
        self.assertEqual(calls[1][:4], ["nmcli", "connection", "up", "uuid"])
        self.assertNotIn("ignored-secret", json.dumps(calls))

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

        with mock.patch.object(M, "hypr_json", side_effect=fake_hypr_json):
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
    def build_icon(self, relative, name):
        path = self.write(relative + "/" + name, "data")
        return path

    def test_resolve_prefers_hicolor_and_large_sizes(self):
        small = self.build_icon(".local/share/icons/Adwaita/16x16/apps/demo.png", "demo.png") if False else None
        self.build_icon("icons_theme/Adwaita/48x48/apps/demo.png", "demo.png")
        self.build_icon("icons_theme/hicolor/16x16/apps/demo.png", "demo.png")
        big = self.build_icon("icons_theme/hicolor/256x256/apps/demo.png", "demo.png")
        self.build_icon("icons_theme/HighContrast/256x256/apps/demo.png", "demo.png")
        with mock.patch.object(M, "ICON_ROOTS", [os.path.join(self.home, "icons_theme")]):
            self.assertEqual(M.resolve_app_icon("demo"), big)
            self.assertIsNone(M.resolve_app_icon("missing"))

    def test_absolute_icon_outside_roots_is_not_served_for_unknown_apps(self):
        outside = self.write("elsewhere/secret.png", "secret")
        with mock.patch.object(M, "APP_DIRS", [("t", os.path.join(self.home, "apps"))]), \
             mock.patch.object(M, "ICON_ROOTS", [os.path.join(self.home, "icons_theme")]):
            self.write("apps/demo.desktop", "[Desktop Entry]\nType=Application\nName=Demo\nExec=demo\nIcon=%s\n" % outside)
            self.assertIsNone(M.bar_menu_icon("demo-not-in-list"))
            self.assertIsNotNone(M.bar_menu_icon("demo"))

    def write(self, relative, text, mode=None):
        path = os.path.join(self.home, relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path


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


if __name__ == "__main__":
    unittest.main()
