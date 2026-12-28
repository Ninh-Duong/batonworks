from __future__ import annotations

from tests.helpers.desktop import FakeOpener, TOKEN
import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from batonworks.hub.admin import control
from batonworks.desktop import i18n, prefs, status, theme, win32
from batonworks.desktop.status import HubSnapshot

DESKTOP = Path(__file__).resolve().parents[2] / "src" / "batonworks" / "desktop"
STATUS = {
    "ok": True,
    "children": {"mcp-server-logs": "connected", "mcp-jira-sync": "reconnecting", "mcp-read-source": "disabled",
                 "mcp-pr-companion": "credentials required"},
    "extensions": {"activityUi": True},
    "clients": [
        {"client": "claude-code", "live": True, "connections": 2},
        {"client": "antigravity", "live": True, "connections": 1},
        {"client": "codex", "live": False, "connections": 0},
    ],
}






def write_connection(root: Path) -> None:
    value = {"version": 1, "url": "http://127.0.0.1:8765", "token": TOKEN}
    (root / "connection.json").write_text(json.dumps(value), encoding="utf-8")


class StatusSnapshotTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        write_connection(self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def fetch(self, answers: dict[str, object]) -> tuple[HubSnapshot, FakeOpener]:
        opener = FakeOpener(answers)
        return status.fetch_snapshot(opener=opener, connection_file=self.root / "connection.json"), opener

    def test_running_hub_reports_children_tones_and_live_clients(self) -> None:
        snapshot, opener = self.fetch({"/health": {"ok": True}, "/dashboard/api/status": STATUS})
        self.assertEqual(snapshot.hub, "running")
        self.assertEqual(snapshot.tone, "ok")
        self.assertTrue(snapshot.activity_ui)
        self.assertEqual(
            [(row.server_id, row.tone) for row in snapshot.children],
            [("mcp-server-logs", "ok"), ("mcp-jira-sync", "wait"), ("mcp-read-source", "off"), ("mcp-pr-companion", "error")],
        )
        self.assertEqual(snapshot.clients, ("claude-code ×2", "antigravity"))
        self.assertEqual(snapshot.client_names, ("claude-code", "antigravity"))
        self.assertEqual(snapshot.recent, ("codex",))
        self.assertEqual(opener.requests[0], ("GET", "/health", None, status.REQUEST_TIMEOUT_SECONDS))
        self.assertEqual(opener.requests[1][:3], ("GET", "/dashboard/api/status", f"Bearer {TOKEN}"))

    def test_fast_mode_has_no_clients(self) -> None:
        fast = {"ok": True, "children": {}, "extensions": {"activityUi": False}}
        snapshot, _ = self.fetch({"/health": {"ok": True}, "/dashboard/api/status": fast})
        self.assertFalse(snapshot.activity_ui)
        self.assertEqual((snapshot.children, snapshot.clients), ((), ()))

    def test_unreachable_hub_is_stopped(self) -> None:
        for failure in (URLError("refused"), OSError("reset"), {"ok": False}):
            with self.subTest(failure=type(failure).__name__):
                snapshot, opener = self.fetch({"/health": failure})
                self.assertEqual(snapshot.hub, "stopped")
                self.assertEqual(len(opener.requests), 1)

    def test_stale_token_is_unauthorized_and_other_http_errors_are_stopped(self) -> None:
        for code, expected in ((401, "unauthorized"), (500, "stopped")):
            with self.subTest(code=code):
                error = HTTPError("http://127.0.0.1:8765/dashboard/api/status", code, "error", None, None)
                snapshot, _ = self.fetch({"/health": {"ok": True}, "/dashboard/api/status": error})
                self.assertEqual(snapshot.hub, expected)

    def test_missing_connection_file_is_not_installed(self) -> None:
        with tempfile.TemporaryDirectory() as empty:
            snapshot = status.fetch_snapshot(opener=FakeOpener({}), connection_file=Path(empty) / "connection.json")
        self.assertEqual(snapshot.hub, "not_installed")
        self.assertEqual(snapshot.tone, "off")

    def test_malformed_status_fields_are_ignored(self) -> None:
        snapshot = status.snapshot_from_status({"children": [], "extensions": None, "clients": {"x": 1}})
        self.assertEqual((snapshot.children, snapshot.clients, snapshot.activity_ui), ((), (), False))
        self.assertEqual(status.client_labels([{"live": True}, "junk", {"client": "a", "live": True, "connections": -1}]),
                         ("unknown", "a"))
        self.assertEqual(status.recent_clients([{"client": "a", "live": True}, {"client": "a"}, {"client": "b"}, {"client": "b"}, 3]),
                         ("b",))

    def test_the_bitnet_block_is_read_and_mapped_to_a_tone(self) -> None:
        snapshot = status.snapshot_from_status({"children": {}, "bitnet": {
            "installed": False, "enabled": False, "state": "installing", "restart_needed": False,
            "install": {"running": True, "step": "model", "progress": 42, "error": None},
        }})
        self.assertEqual(snapshot.bitnet, status.BitnetInfo(state="installing", installing=True, step="model", progress=42))
        self.assertEqual(snapshot.bitnet.tone, "wait")
        self.assertIsNone(status.snapshot_from_status({"children": {}}).bitnet)  # a Hub too old to report it
        odd = status.bitnet_from_status({"state": "ready", "installed": "yes", "install": {"progress": True, "step": 3}})
        self.assertEqual((odd.installed, odd.progress, odd.step), (False, None, None))
        states = ["ready", "installing", "starting", "restarting", "unavailable", "off", "not_installed", "stopped"]
        self.assertEqual([status.bitnet_tone(state) for state in states],
                         ["ok", "wait", "wait", "wait", "error", "off", "off", "off"])

    def test_child_tone_uses_only_the_four_documented_tones(self) -> None:
        states = ["connected", "connecting", "reconnecting", "disabled", "credentials required", "unavailable", "", "x"]
        self.assertEqual([status.child_tone(state) for state in states],
                         ["ok", "wait", "wait", "off", "error", "error", "error", "error"])
        self.assertEqual(set(status.HUB_TONES.values()) | {status.child_tone(s) for s in states}, set(status.TONES))
        self.assertEqual(set(theme.TONE_TOKENS), set(status.TONES))


class ThemeAndI18nTest(unittest.TestCase):
    def test_desktop_locales_do_not_depend_on_website_assets(self) -> None:
        self.assertEqual(i18n.LOCALES_DIR, DESKTOP / "locales")
        allowed = {"connection", "clients", "desktop"}
        for language in i18n.LANGUAGES:
            strings = i18n.load_strings(language)
            self.assertTrue(strings)
            self.assertLessEqual({key.split(".", 1)[0] for key in strings}, allowed)

    def test_palettes_share_tokens_and_tones(self) -> None:
        self.assertEqual(set(theme.LIGHT), set(theme.DARK))
        self.assertEqual(set(theme.GLASS), set(theme.THEMES))
        self.assertEqual(set(theme.TONE_TOKENS), set(status.TONES))
        self.assertEqual(theme.tone_color(theme.DARK, "error"), theme.DARK["red"])

    def test_stylesheet_is_frosted_only_with_glass(self) -> None:
        for name, palette in theme.PALETTES.items():
            with self.subTest(theme=name):
                look = theme.Appearance(theme=name)
                frosted = theme.stylesheet(look, glass_active=True)
                opaque = theme.stylesheet(look, glass_active=False)
                card_alpha = theme.GLASS[name]["card_alpha"]
                self.assertIn("QWidget#window { background: transparent; }", frosted)
                self.assertIn(theme.rgba(palette["surface"], card_alpha), frosted)
                self.assertEqual(theme.stylesheet(theme.Appearance(theme=name, glass=False), glass_active=True), opaque)
                self.assertIn(f"QWidget#window {{ background: {palette['canvas']}; }}", opaque)
                self.assertIn(f"QFrame#card {{ background: {palette['surface']};", opaque)
                # Buttons, sliders, and icons are Fluent widgets: the stylesheet no longer paints them.
                self.assertNotIn("QPushButton", opaque)
                self.assertNotIn("QSlider", opaque)

    @unittest.skipUnless(importlib.util.find_spec("qfluentwidgets"), "Fluent widgets are not installed")
    def test_fluent_follows_the_theme_and_the_windows_accent(self) -> None:
        with patch("qfluentwidgets.setTheme") as set_theme, patch("qfluentwidgets.setThemeColor") as set_color:
            theme.apply_fluent(theme.Appearance(theme="dark"), "#0078d4")
            theme.apply_fluent(theme.Appearance(theme="light"), None)
        self.assertEqual([call.args[0].value for call in set_theme.call_args_list], ["Dark", "Light"])
        self.assertEqual([call.args[0] for call in set_color.call_args_list], ["#0078d4", theme.LIGHT["blue"]])

    def test_the_accent_must_be_a_hex_color_readable_with_white_text(self) -> None:
        self.assertEqual(theme.accent_hex("#0078d4"), "#0078d4")
        # A pale accent (the one a Windows user may pick) keeps the fallback: white on it is too faint.
        for value in (None, "", "blue", "#abc", "#abcdefg", "#db9ee5", "#ffffff", "#zzzzzz"):
            with self.subTest(value=value):
                self.assertEqual(theme.accent_hex(value), theme.LIGHT["blue"])

    def test_user_overrides_change_the_card_and_tint(self) -> None:
        look = theme.Appearance(theme="dark", card_opacity=80, tint=10)
        self.assertEqual(theme.card_alpha(look), 0.8)
        self.assertEqual(theme.tint_alpha(look), 26)
        self.assertIn(theme.rgba(theme.DARK["surface"], 0.8), theme.stylesheet(look, glass_active=True))
        self.assertEqual(theme.backdrop_tint(look) >> 24, 26)
        for name in theme.THEMES:
            default = theme.Appearance(theme=name)
            self.assertEqual(theme.card_alpha(default), theme.default_card_opacity(name) / 100)
            self.assertEqual(theme.tint_alpha(default), round(theme.default_tint(name) * 255 / 100))
            low, high = theme.CARD_OPACITY_RANGE
            self.assertTrue(low <= theme.default_card_opacity(name) <= high)
            self.assertTrue(theme.TINT_RANGE[0] <= theme.default_tint(name) <= theme.TINT_RANGE[1])

    def test_color_helpers(self) -> None:
        self.assertEqual(theme.rgba("#2563eb", 0.5), "rgba(37, 99, 235, 0.5)")
        # Light tint: canvas #f4f6f9 at the default 33 % (alpha 0x54), packed as AABBGGRR.
        self.assertEqual(theme.backdrop_tint(theme.Appearance(theme="light")), 0x54F9F6F4)
        self.assertEqual(theme.backdrop_tint(theme.Appearance(theme="light", tint=0)), 0x00F9F6F4)

    def test_system_language_follows_the_windows_display_language(self) -> None:
        self.assertEqual(i18n.system_language(lambda: 0x042A), "vi")
        self.assertEqual(i18n.system_language(lambda: 0x0409), "en")
        self.assertIn(i18n.system_language(), i18n.LANGUAGES)

    def test_translator_fills_placeholders_and_falls_back(self) -> None:
        t = i18n.Translator("fr")
        self.assertEqual(t.language, "en")
        self.assertEqual(t("desktop.updated", time="10:42:05"), "Updated 10:42:05")
        self.assertEqual(t("no.such.key"), "no.such.key")
        self.assertEqual(t.state_label("connected"), "Connected")
        self.assertEqual(t.state_label("missing runtime"), "missing runtime")
        self.assertEqual(t.state_label(""), "Unknown status")
        t.set_language("vi")
        self.assertEqual(t("desktop.hub.running"), i18n.load_strings("vi")["desktop.hub.running"])

    def test_every_key_the_app_uses_exists_in_both_locales(self) -> None:
        source = "\n".join(path.read_text(encoding="utf-8") for path in DESKTOP.glob("*.py"))
        keys = {key for key in re.findall(r"""["']((?:desktop|connection|clients)\.[\w.]+)["']""", source)
                if not key.endswith(".json")}
        self.assertIn("desktop.button.startHub", keys)
        for language in i18n.LANGUAGES:
            with self.subTest(language=language):
                self.assertEqual(keys - set(i18n.load_strings(language)), set())


def _rgb(color: str) -> tuple[float, float, float]:
    return tuple(float(int(color[index:index + 2], 16)) for index in (1, 3, 5))


def _over(top: tuple[float, ...], bottom: tuple[float, ...], alpha: float) -> tuple[float, ...]:
    return tuple(upper * alpha + lower * (1 - alpha) for upper, lower in zip(top, bottom, strict=True))


def card_over_desktop(look: theme.Appearance, desktop: str) -> str:
    """The card's color as the user sees it: the card fill over the acrylic tint over the desktop."""
    palette = theme.PALETTES[look.theme]
    tint = _over(_rgb(palette["canvas"]), _rgb(desktop), theme.tint_alpha(look) / 255)
    rgb = _over(_rgb(palette["surface"]), tint, theme.card_alpha(look))
    return "#" + "".join(f"{round(channel):02x}" for channel in rgb)


class ContrastTest(unittest.TestCase):
    def test_contrast_is_the_wcag_ratio(self) -> None:
        self.assertAlmostEqual(theme.contrast("#000000", "#ffffff"), 21.0, places=2)
        self.assertAlmostEqual(theme.contrast("#ffffff", "#000000"), 21.0, places=2)  # order does not matter
        self.assertAlmostEqual(theme.contrast("#767676", "#ffffff"), 4.54, places=2)
        self.assertAlmostEqual(theme.contrast("#777777", "#777777"), 1.0, places=2)

    def test_default_text_on_the_card_meets_aa_on_a_white_or_black_desktop(self) -> None:
        # The worst cases: a white wallpaper and a black one, through the default acrylic tint and card opacity.
        for name in theme.THEMES:
            for desktop in ("#ffffff", "#000000"):
                card = card_over_desktop(theme.Appearance(theme=name), desktop)
                for token in ("ink", "muted"):
                    with self.subTest(theme=name, desktop=desktop, token=token):
                        self.assertGreaterEqual(theme.contrast(theme.PALETTES[name][token], card), 4.5)

    def test_the_chat_page_is_readable_and_its_input_is_seen(self) -> None:
        for name, palette in theme.PALETTES.items():
            for background, tokens in (("canvas", ("ink", "muted", "blue", "red")), ("surface", ("ink", "muted")), ("line", ("ink",))):
                for token in tokens:
                    with self.subTest(theme=name, background=background, token=token):
                        self.assertGreaterEqual(theme.contrast(palette[token], palette[background]), 4.5)
            edge = _over(_rgb(palette["muted"]), _rgb(palette["surface"]), theme.INPUT_EDGE_ALPHA)
            self.assertGreaterEqual(theme.contrast("#" + "".join(f"{round(channel):02x}" for channel in edge), palette["canvas"]), 3)
            rules = theme.stylesheet(theme.Appearance(theme=name, card_opacity=0), glass_active=True)
            self.assertIn(f'QFrame#card[solid="true"] {{ background: {palette["canvas"]}; }}', rules)  # whatever the glass is

    def test_the_breakpoints_are_ordered_and_the_first_size_uses_both_columns(self) -> None:
        widths = (theme.MINIMUM_SIZE[0], theme.WIDE_WIDTH, theme.TWO_COLUMN_WIDTH, theme.FIRST_SIZE[0])
        self.assertEqual(list(widths), sorted(set(widths)))


class PrefsTest(unittest.TestCase):
    def test_round_trip_keeps_only_known_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "desktop.json"
            choices = {"theme": "dark", "language": "vi", "glass": False, "card_opacity": 0, "tint": 0,
                       "glass_style": "clear", "compact": True, "compact_pos": [40, -8]}
            self.assertTrue(prefs.save_prefs(path, {**choices, "token": "x"}))
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), choices)
            self.assertEqual(prefs.load_prefs(path), choices)
            path.write_text(json.dumps({
                "theme": "neon", "language": "vi", "glass": "yes", "card_opacity": -1, "tint": True,
                "glass_style": "smoky", "compact": 1, "compact_pos": [1, True],
            }), encoding="utf-8")
            self.assertEqual(prefs.load_prefs(path), {"language": "vi"})
            path.write_text(json.dumps({"card_opacity": 101, "tint": 91, "glass": True, "compact_pos": [1, 2, 3]}),
                            encoding="utf-8")
            self.assertEqual(prefs.load_prefs(path), {"glass": True})

    def test_missing_broken_or_unwritable_files_are_harmless(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(prefs.load_prefs(root / "missing.json"), {})
            (root / "broken.json").write_text("{", encoding="utf-8")
            self.assertEqual(prefs.load_prefs(root / "broken.json"), {})
            (root / "list.json").write_text("[]", encoding="utf-8")
            self.assertEqual(prefs.load_prefs(root / "list.json"), {})
            (root / "taken").mkdir()
            self.assertFalse(prefs.save_prefs(root / "taken", {"theme": "dark"}))  # a directory cannot be replaced
        self.assertEqual(prefs.load_prefs(None), {})
        self.assertFalse(prefs.save_prefs(None, {"theme": "dark"}))


class Win32Test(unittest.TestCase):
    def test_second_copy_finds_the_mutex_taken(self) -> None:
        class Kernel32:
            def __init__(self, handle: int) -> None:
                self.handle = handle

            def CreateMutexW(self, _attributes, _owner, name):  # noqa: N802 - Win32 name
                self.name = name
                return self.handle

        first = Kernel32(7)
        self.assertEqual(win32.acquire_single_instance(first, lambda: 0), 7)
        self.assertEqual(first.name, win32.MUTEX_NAME)
        self.assertIsNone(win32.acquire_single_instance(Kernel32(7), lambda: win32.ERROR_ALREADY_EXISTS))
        self.assertTrue(win32.acquire_single_instance(Kernel32(0), lambda: 0))

    def test_style_window_sets_theme_corners_then_the_backdrop(self) -> None:
        calls: list[tuple] = []

        def set_attribute(hwnd: int, attribute: int, value: int) -> bool:
            calls.append(("attribute", hwnd, attribute, value))
            return True

        def set_backdrop(hwnd: int, tint: int, state: int) -> bool:
            calls.append(("backdrop", hwnd, tint, state))
            return True

        self.assertTrue(win32.style_window(5, True, 0x80112233, True, set_attribute, set_backdrop))
        self.assertEqual(calls, [
            ("attribute", 5, win32.DWMWA_USE_IMMERSIVE_DARK_MODE, 1),
            ("attribute", 5, win32.DWMWA_WINDOW_CORNER_PREFERENCE, win32.DWMWCP_ROUND),
            ("backdrop", 5, 0x80112233, win32.ACCENT_ENABLE_ACRYLICBLURBEHIND),
        ])
        calls.clear()
        # The Clear style: the light blur without the acrylic layer.
        self.assertTrue(win32.style_window(5, False, 0, True, set_attribute, set_backdrop, clear=True))
        self.assertEqual(calls[-1], ("backdrop", 5, 0, win32.ACCENT_ENABLE_BLURBEHIND))
        calls.clear()
        # Glass off removes a blur applied earlier and reports no backdrop.
        self.assertFalse(win32.style_window(5, False, 0, False, set_attribute, set_backdrop))
        self.assertEqual(calls[-1], ("backdrop", 5, 0, win32.ACCENT_DISABLED))

    def test_set_acrylic_sends_the_accent_policy(self) -> None:
        seen: list[tuple[int, int, int]] = []

        def apply(_hwnd, data) -> int:
            composition = data._obj
            accent = win32.ctypes.cast(composition.data, win32.ctypes.POINTER(win32._AccentPolicy)).contents
            seen.append((composition.attribute, accent.state, accent.gradient_color))
            return 1

        user32 = SimpleNamespace(SetWindowCompositionAttribute=apply)
        self.assertTrue(win32.set_acrylic(9, 0x55F9F6F4, user32=user32))
        self.assertTrue(win32.set_acrylic(9, 0, win32.ACCENT_DISABLED, user32=user32))
        self.assertEqual(seen, [
            (win32.WCA_ACCENT_POLICY, win32.ACCENT_ENABLE_ACRYLICBLURBEHIND, 0x55F9F6F4),
            (win32.WCA_ACCENT_POLICY, win32.ACCENT_DISABLED, 0),
        ])
        self.assertFalse(win32.set_acrylic(9, 0, user32=SimpleNamespace(SetWindowCompositionAttribute=lambda *_args: 0)))
        self.assertFalse(win32.set_acrylic(9, 0, user32=SimpleNamespace()))

    def test_set_window_attribute_reports_the_hresult(self) -> None:
        class Dwm:
            def __init__(self, result: int) -> None:
                self.result = result

            def DwmSetWindowAttribute(self, *_args):  # noqa: N802 - Win32 name
                return self.result

        self.assertTrue(win32.set_window_attribute(1, 20, 1, Dwm(0)))
        self.assertFalse(win32.set_window_attribute(1, 20, 1, Dwm(-2147024809)))
        with patch.object(win32, "_dwm", side_effect=OSError("no dwmapi")):
            self.assertFalse(win32.set_window_attribute(1, 20, 1))

    def test_system_theme_reads_the_apps_theme(self) -> None:
        def unreadable() -> int:
            raise OSError("no key")

        self.assertEqual(win32.system_theme(lambda: 1), "light")
        self.assertEqual(win32.system_theme(lambda: 0), "dark")
        self.assertEqual(win32.system_theme(unreadable), "light")

        def no_winreg() -> int:
            raise ModuleNotFoundError("No module named 'winreg'")  # what Linux and macOS raise

        self.assertEqual(win32.system_theme(no_winreg), "light")
        self.assertIn(win32.system_theme(), theme.THEMES)

    @unittest.skipUnless(hasattr(win32.ctypes, "WinDLL"), "Windows only")
    def test_capture_screen_returns_bgra_pixels(self) -> None:
        width, height, pixels = win32.capture_screen((0, 0, 3, 2))
        self.assertEqual((width, height, len(pixels)), (3, 2, 24))


class ControlTest(unittest.TestCase):
    def test_launch_batonctl_runs_hidden_windows_powershell(self) -> None:
        with patch.dict(control.os.environ, {"SystemRoot": "/sysroot"}), patch.object(control.subprocess, "Popen") as popen:
            control.launch_batonctl(["start"])
        command = popen.call_args.args[0]
        self.assertEqual(Path(command[0]).parts[-4:], ("System32", "WindowsPowerShell", "v1.0", "powershell.exe"))
        self.assertEqual(command[-3:], ["-File", str(control.BATONCTL_SCRIPT), "start"])
        self.assertIn("-NonInteractive", command)
        self.assertEqual(popen.call_args.kwargs["creationflags"], getattr(control.subprocess, "CREATE_NO_WINDOW", 0))

    def test_launch_batonctl_off_windows_raises_os_error(self) -> None:
        with patch.dict(control.os.environ, {}, clear=True), self.assertRaises(OSError):
            control.launch_batonctl(["start"])

    def test_run_batonctl_returns_output_and_maps_failures_to_os_error(self) -> None:
        done = SimpleNamespace(returncode=0, stdout='{"hub":true,"app":false}\n')
        with patch.dict(control.os.environ, {"SystemRoot": "/sysroot"}), \
                patch.object(control.subprocess, "run", return_value=done) as run:
            self.assertEqual(control.run_batonctl(["autostart"]), done.stdout)
        self.assertEqual(run.call_args.args[0][-2:], [str(control.BATONCTL_SCRIPT), "autostart"])
        self.assertEqual(run.call_args.kwargs["timeout"], control.BATONCTL_TIMEOUT_SECONDS)
        self.assertTrue(run.call_args.kwargs["capture_output"])
        failures = (SimpleNamespace(returncode=1, stdout=""), control.subprocess.TimeoutExpired("batonctl", 1))
        for failure in failures:
            with self.subTest(failure=type(failure).__name__), patch.dict(control.os.environ, {"SystemRoot": "/sysroot"}), \
                    patch.object(control.subprocess, "run", **({"side_effect": failure} if isinstance(failure, Exception)
                                                               else {"return_value": failure})), \
                    self.assertRaises(OSError):
                control.run_batonctl(["autostart"])

    def test_autostart_state_and_changes_go_through_batonctl(self) -> None:
        calls: list[list[str]] = []

        def run(arguments: list[str]) -> str:
            calls.append(arguments)
            return 'WARNING: noise\n{"hub": false, "app": true}\n'

        # Only the Hub's task: the desktop app manages its own sign-in entry.
        self.assertEqual(control.autostart_state(run), {"hub": False})
        self.assertEqual(control.set_autostart("hub", False, run), {"hub": False})
        self.assertEqual(calls, [["autostart"], ["autostart", "-Target", "hub", "-State", "off"]])
        for target in ("app", "everything"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                control.set_autostart(target, True, run)
        for output in ("", "not json", '{"hub": "yes"}', "[]"):
            with self.subTest(output=output), self.assertRaises(OSError):
                control.autostart_state(lambda _arguments, text=output: text)


if __name__ == "__main__":
    unittest.main()
