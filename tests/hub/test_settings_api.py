"""The settings API the desktop app uses instead of editing Hub files (dashboard/settings_api.py)."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from mcp.server import Server
from starlette.testclient import TestClient

from batonworks.core import config
from batonworks.hub import hub_settings
from batonworks.core.config import ServerSwitch
from batonworks.hub.admin.api import create_dashboard_routes
from batonworks.core.child_requirements import MissingGroup
from batonworks.hub.admin.settings_api import SettingsHandlers, settings_payload
from batonworks.hub.http import create_http_app
from tests.helpers.fakes import FakeRuntime

TOKEN = "test-settings-bearer-token-value"
HEADERS = {"Host": "127.0.0.1:8765", "Authorization": f"Bearer {TOKEN}"}


class SettingsApiFakeStore:
    """hub_settings stand-in: two children, one of them waiting for credentials."""

    def __init__(self) -> None:
        self.activity_ui, self.editable, self.fail_read, self.fail_write = False, True, False, False
        self.bitnet = False
        self.enabled = {"sample-child": True, "other-child": False}
        self.access_calls: list[tuple] = []

    def read_settings(self) -> hub_settings.HubSettings:
        if self.fail_read:
            raise OSError("unreadable")
        servers = tuple(ServerSwitch(server_id, enabled, "credentials required" if server_id == "sample-child" else None)
                        for server_id, enabled in self.enabled.items())
        return hub_settings.HubSettings(self.activity_ui, servers, self.editable, bitnet=self.bitnet)

    def _check(self) -> None:
        if self.fail_write or not self.editable:
            raise config.ConfigError("BATONWORKS_CONFIG is set; change that file instead")

    def set_extension(self, name: str, enabled: bool) -> None:
        self._check()
        if name == "bitnet":
            self.bitnet = enabled
        elif name == "activity-ui":
            self.activity_ui = enabled

    def set_server_enabled(self, server_id: str, enabled: bool) -> None:
        self._check()
        self.enabled[server_id] = enabled

    def set_access(self, *change: object) -> str:
        self._check()
        self.access_calls.append(change)
        return "saved"

    def prepare_child_config(self, server_id: str) -> Path:
        if server_id not in self.enabled:
            raise KeyError(server_id)
        if self.fail_write or not self.editable:
            raise config.ConfigError("BATONWORKS_CONFIG is set; change that file instead")
        return Path("/private/mcps") / f"{server_id}.json"

    def prepare_private_file(self, name: str) -> Path:
        if name not in ("projects", "agents"):
            raise KeyError(name)
        if self.fail_write:
            raise OSError("read-only")
        return Path("/private") / f"{name}.json"


class UncheckedStateTest(unittest.TestCase):
    """A child that never reports through `baton_health` cannot be checked by the Hub (its values live in its own files)."""

    GAP = MissingGroup("login", ("jira.api_token",))

    def state(self, enabled: bool, missing: tuple[str, ...], reports: dict) -> str:
        item = ServerSwitch("jira", enabled, missing=missing, requirements="declared",
                            missing_groups=(self.GAP,) if missing else ())
        return settings_payload(hub_settings.HubSettings(False, (item,), True), reports)["servers"][0]["state"]

    def test_an_enabled_child_with_gaps_and_no_report_is_unchecked(self) -> None:
        self.assertEqual(self.state(True, self.GAP.keys, {}), "unchecked")

    def test_a_report_a_disabled_child_or_no_gap_is_checked(self) -> None:
        self.assertEqual(self.state(True, self.GAP.keys, {"jira": {"login": "unset"}}), "checked")
        self.assertEqual(self.state(False, self.GAP.keys, {}), "checked")
        self.assertEqual(self.state(True, (), {}), "checked")


class SettingsApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = SettingsApiFakeStore()
        self.autostart = {"hub": True}
        self.autostart_fails = False
        handlers = SettingsHandlers(store=self.store, read_autostart=self.read_autostart, write_autostart=self.write_autostart)
        routes = create_dashboard_routes(FakeRuntime(), settings=handlers)
        app = create_http_app(
            Server("settings-test"), "test-client-bearer-token-value-0000", custom_routes=routes,
            admin_token=TOKEN,
        )
        # One client per test: the app's MCP session manager runs once.
        self.client = TestClient(app).__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def read_autostart(self) -> dict[str, bool]:
        if self.autostart_fails:
            raise OSError("batonctl failed")
        return dict(self.autostart)

    def write_autostart(self, target: str, enabled: bool) -> dict[str, bool]:
        self.assertEqual(target, "hub")
        self.autostart[target] = enabled
        return self.read_autostart()

    def call(self, method: str, path: str, body: object = None, headers: dict[str, str] = HEADERS):
        if method == "GET":
            return self.client.get(path, headers=headers)
        return self.client.post(path, headers=headers, content=json.dumps(body) if body is not None else b"{")

    def test_settings_are_read_as_booleans_and_ids_only(self) -> None:
        response = self.call("GET", "/dashboard/api/settings")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "editable": True, "activity_ui": False, "bitnet": False,
            "servers": [{"id": "sample-child", "enabled": True, "reason": "credentials required",
                         "missing": [], "requirements": "none", "config_file_exists": False, "state": "checked", "access": None},
                        {"id": "other-child", "enabled": False, "reason": None,
                         "missing": [], "requirements": "none", "config_file_exists": False, "state": "checked", "access": None}],
        })

    def test_the_private_file_route_returns_only_a_path(self) -> None:
        response = self.call("POST", "/dashboard/api/settings/files/projects")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"path": str(Path("/private/projects.json"))})
        self.assertEqual(self.call("POST", "/dashboard/api/settings/files/service").status_code, 404)
        self.store.fail_write = True
        self.assertEqual(self.call("POST", "/dashboard/api/settings/files/agents").status_code, 500)

    def test_the_config_file_route_returns_only_a_path(self) -> None:
        response = self.call("POST", "/dashboard/api/settings/servers/other-child/config-file")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.json()), {"path"})
        self.assertTrue(response.json()["path"].endswith("other-child.json"))

    def test_the_config_file_route_maps_unknown_and_refused_requests(self) -> None:
        self.assertEqual(self.call("POST", "/dashboard/api/settings/servers/no-such/config-file").status_code, 404)
        self.store.editable = False
        self.assertEqual(self.call("POST", "/dashboard/api/settings/servers/other-child/config-file").status_code, 409)

    def test_every_settings_route_needs_the_bearer(self) -> None:
        bare = {"Host": "127.0.0.1:8765"}
        for method, path in (("GET", "/dashboard/api/settings"), ("POST", "/dashboard/api/settings/tracking"),
                             ("POST", "/dashboard/api/settings/bitnet"),
                             ("POST", "/dashboard/api/settings/servers/other-child"),
                             ("GET", "/dashboard/api/settings/autostart")):
            with self.subTest(path=path):
                self.assertEqual(self.call(method, path, {"enabled": True}, headers=bare).status_code, 401)
        self.assertTrue(self.store.enabled["sample-child"] and not self.store.activity_ui and not self.store.bitnet)

    def test_tracking_and_children_are_changed_and_answered_with_the_new_settings(self) -> None:
        tracking = self.call("POST", "/dashboard/api/settings/tracking", {"enabled": True})
        self.assertEqual((tracking.status_code, tracking.json()["activity_ui"]), (200, True))
        child = self.call("POST", "/dashboard/api/settings/servers/other-child", {"enabled": True})
        self.assertEqual(child.status_code, 200)
        self.assertTrue(child.json()["servers"][1]["enabled"])
        self.assertTrue(self.store.enabled["other-child"])

    def test_bitnet_is_changed_and_answered_with_the_new_settings(self) -> None:
        bitnet = self.call("POST", "/dashboard/api/settings/bitnet", {"enabled": True})
        self.assertEqual((bitnet.status_code, bitnet.json()["bitnet"]), (200, True))
        self.assertTrue(self.store.bitnet)
        # Bad body
        self.assertEqual(self.call("POST", "/dashboard/api/settings/bitnet", {"enabled": "yes"}).status_code, 400)
        # Conflict when not editable
        self.store.editable = False
        refused = self.call("POST", "/dashboard/api/settings/bitnet", {"enabled": False})
        self.assertEqual(refused.status_code, 409)

    def test_bad_bodies_unknown_children_and_custom_configs_are_refused(self) -> None:
        for body in (None, {"enabled": "yes"}, {"enabled": 1}, ["enabled"]):
            with self.subTest(body=body):
                self.assertEqual(self.call("POST", "/dashboard/api/settings/tracking", body).status_code, 400)
                self.assertEqual(self.call("POST", "/dashboard/api/settings/servers/other-child", body).status_code, 400)
        self.assertEqual(self.call("POST", "/dashboard/api/settings/servers/missing", {"enabled": True}).status_code, 404)
        self.store.editable = False
        refused = self.call("POST", "/dashboard/api/settings/tracking", {"enabled": True})
        self.assertEqual(refused.status_code, 409)
        self.assertNotIn("BATONWORKS_CONFIG", refused.text)  # fixed messages only
        self.assertFalse(self.store.activity_ui)

    def test_unreadable_settings_are_a_server_error(self) -> None:
        self.store.fail_read = True
        self.assertEqual(self.call("GET", "/dashboard/api/settings").status_code, 500)
        self.assertEqual(self.call("POST", "/dashboard/api/settings/servers/other-child", {"enabled": True}).status_code, 500)

    def test_hub_sign_in_task_is_read_and_changed(self) -> None:
        self.assertEqual(self.call("GET", "/dashboard/api/settings/autostart").json(), {"hub": True})
        changed = self.call("POST", "/dashboard/api/settings/autostart", {"enabled": False})
        self.assertEqual(changed.json(), {"hub": False})
        self.assertEqual(self.call("POST", "/dashboard/api/settings/autostart", {"enabled": "off"}).status_code, 400)
        self.autostart_fails = True
        self.assertEqual(self.call("GET", "/dashboard/api/settings/autostart").status_code, 503)

    def test_server_toggle_invokes_live_reload_callback_when_configured(self) -> None:
        reloaded_ids: list[str] = []

        async def fake_reload(server_id: str) -> bool:
            reloaded_ids.append(server_id)
            return True

        handlers = SettingsHandlers(
            store=self.store, read_autostart=self.read_autostart, write_autostart=self.write_autostart,
            reload_server=fake_reload,
        )
        routes = create_dashboard_routes(FakeRuntime(), settings=handlers)
        app = create_http_app(
            Server("reload-test"), "test-client-bearer-token-value-0000", custom_routes=routes, admin_token=TOKEN,
        )
        with TestClient(app) as client:
            resp = client.post("/dashboard/api/settings/servers/other-child", headers=HEADERS, json={"enabled": True})
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.json()["reloaded"])
            self.assertEqual(reloaded_ids, ["other-child"])

    def test_an_access_switch_is_saved_then_applied_and_a_failure_changes_nothing(self) -> None:
        on = {"dev": True, "stg": True, "prod": True}
        groups = {"other-child": [{"group": "read", "switches": on}, {"group": "sync", "switches": {"all": True}},
                                  {"group": "execute", "switches": None}]}
        applied: list = []
        handlers = SettingsHandlers(store=self.store, read_autostart=self.read_autostart, write_autostart=self.write_autostart)
        handlers.use_access(lambda: groups, lambda *change: applied.append(change))
        app = create_http_app(Server("access-test"), "test-client-bearer-token-value-0000", admin_token=TOKEN,
                              custom_routes=create_dashboard_routes(FakeRuntime(), settings=handlers))
        with TestClient(app) as client:
            def post(group: object, env: object, enabled: object, server_id: str = "other-child"):
                return client.post(f"/dashboard/api/settings/servers/{server_id}/access", headers=HEADERS,
                                   json={"group": group, "env": env, "enabled": enabled})
            changed = post("read", "prod", False)
            self.assertEqual((changed.status_code, changed.json()["servers"][1]["access"]), (200, groups["other-child"]))
            self.assertEqual(post("sync", "all", False).status_code, 200)
            self.assertEqual(self.store.access_calls, [("other-child", "read", "prod", False), ("other-child", "sync", None, False)])
            self.assertEqual(applied, [("other-child", "saved"), ("other-child", "saved")])
            for body in (("read", "prod", "no"), ("read", None, True), (1, "prod", True)):
                self.assertEqual(post(*body).status_code, 400, body)
            for body in (("read", "all", True), ("sync", "dev", True), ("execute", "dev", True), ("data", "dev", True),
                         ("read", "dev", True, "sample-child")):
                self.assertEqual(post(*body).status_code, 404, body)
            self.store.fail_write = True
            self.assertEqual(post("read", "prod", True).status_code, 409)
            self.assertEqual(len(applied), 2)
            bare = client.post("/dashboard/api/settings/servers/other-child/access", headers={"Host": "127.0.0.1:8765"}, json={})
            self.assertEqual(bare.status_code, 401)

    def test_the_default_handlers_are_the_hub_owners(self) -> None:
        from batonworks.hub.admin import control

        handlers = SettingsHandlers()
        self.assertIs(handlers.store, hub_settings)
        self.assertIs(handlers.read_autostart, control.autostart_state)
        self.assertIs(handlers.write_autostart, control.set_autostart)
        self.assertEqual(settings_payload(hub_settings.HubSettings(True, (), False)),
                         {"editable": False, "activity_ui": True, "bitnet": False, "servers": []})


if __name__ == "__main__":
    unittest.main()
