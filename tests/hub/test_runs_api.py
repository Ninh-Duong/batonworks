"""The admin routes of the approval gates: admin token only, plain errors, nothing of the subject leaks (spec 011 T095, FR-047)."""
from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from typing import Any

from mcp.server import Server
from starlette.testclient import TestClient

from batonworks.flow.gates import GateController
from batonworks.flow.run_store import GATE_CHANNELS
from batonworks.flow.store import JobStore
from batonworks.hub.admin import runs_api
from batonworks.hub.admin.api import create_dashboard_routes
from batonworks.hub.http import create_http_app
from tests.helpers.fakes import FakeProtector, FakeRuntime

CLIENT_TOKEN = "test-client-bearer-token-value-0000"
ADMIN_TOKEN = "test-admin-bearer-token-value-0000"
HOST = {"Host": "127.0.0.1:8765"}
ADMIN = {**HOST, "Authorization": f"Bearer {ADMIN_TOKEN}"}
CLIENT = {**HOST, "Authorization": f"Bearer {CLIENT_TOKEN}"}
GATE = "/dashboard/api/runs/run_1/gates/plan"
SECRET_SUBJECT = "SECRET-SUBJECT-TEXT"


class Refusal(Exception):
    """What the controller raises for a refusal: a plain sentence and an HTTP status (flow.gates.GateError)."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


class FakeGates:
    """Answers the four controller calls and records them."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.failure: Exception | None = None

    async def pending(self) -> list[dict[str, Any]]:
        self.calls.append(("pending",))
        return [{"run_id": "run_1", "pipeline": "ticket-to-pr", "gate": "plan", "digest": "d1", "summary": "Add a retry"}]

    async def subject(self, run_id: str, gate: str, *, offset: int = 0, limit: int = 4000) -> dict[str, Any]:
        self.calls.append(("subject", run_id, gate, offset, limit))
        if self.failure is not None:
            raise self.failure
        if gate == "other":
            raise Refusal("There is no such gate on this run.", 404)
        return {"gate": gate, "digest": "d1", "state": "pending", "subject": "the plan"[offset:offset + limit], "next_offset": None}

    async def decide(self, run_id: str, gate: str, action: str, digest: str, *, channel: str) -> dict[str, Any]:
        self.calls.append(("decide", run_id, gate, action, digest, channel))
        if digest == "stale":
            raise Refusal("The digest is not the one of the pending subject: read the gate again to get the current one.", 400)
        if run_id == "run_done":
            raise Refusal("The plan gate was already approved.", 409)
        return {"state": "approved" if action == "approve" else "rejected"}

    async def remove_worktree(self, run_id: str) -> dict[str, Any]:
        self.calls.append(("remove_worktree", run_id))
        if run_id == "run_nope":
            raise Refusal("There is no such run.", 404)
        return {"removed": True, "path": "work/run_1"}


def app_for(gates: Any) -> Any:
    routes = create_dashboard_routes(FakeRuntime(), gates=gates)
    return create_http_app(Server("runs-api"), CLIENT_TOKEN, host="127.0.0.1", port=8765, admin_token=ADMIN_TOKEN, custom_routes=routes)


class RunRoutesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.gates = FakeGates()
        self.app = app_for(self.gates)

    def test_every_route_needs_the_admin_token_and_the_client_token_is_not_enough(self) -> None:
        requests = (("GET", "/dashboard/api/runs?state=awaiting_gate", None), ("GET", GATE, None),
                    ("POST", GATE, {"action": "approve", "digest": "d1"}), ("POST", "/dashboard/api/runs/run_1/worktree/remove", {}))
        with TestClient(self.app) as client:
            for method, path, body in requests:
                with self.subTest(route=f"{method} {path}"):
                    headers = {"X-Batonworks-Channel": "cli"}
                    self.assertEqual(client.request(method, path, headers={**HOST, **headers}, json=body).status_code, 401)
                    self.assertEqual(client.request(method, path, headers={**CLIENT, **headers}, json=body).status_code, 403)
            self.assertEqual(self.gates.calls, [])
            for method, path, body in requests:
                with self.subTest(admin=f"{method} {path}"):
                    self.assertEqual(client.request(method, path, headers={**ADMIN, "X-Batonworks-Channel": "cli"}, json=body).status_code, 200)

    def test_the_waiting_gates_are_listed_and_only_awaiting_gate_is_a_known_state(self) -> None:
        with TestClient(self.app) as client:
            listed = client.get("/dashboard/api/runs?state=awaiting_gate", headers=ADMIN)
            other = client.get("/dashboard/api/runs?state=done", headers=ADMIN)
            missing = client.get("/dashboard/api/runs", headers=ADMIN)
        self.assertEqual(listed.json(), {"runs": [{"run_id": "run_1", "pipeline": "ticket-to-pr", "gate": "plan", "digest": "d1",
                                                   "summary": "Add a retry"}]})
        self.assertEqual((other.status_code, missing.status_code), (400, 400))
        self.assertIn("awaiting_gate", other.json()["error"])
        self.assertEqual(self.gates.calls, [("pending",)])

    def test_the_subject_is_read_a_page_at_a_time(self) -> None:
        with TestClient(self.app) as client:
            page = client.get(f"{GATE}?offset=4&limit=3", headers=ADMIN)
            default = client.get(GATE, headers=ADMIN)
            bad = [client.get(f"{GATE}?{query}", headers=ADMIN) for query in ("offset=x", "limit=1.5", "offset=")]
        self.assertEqual(page.json(), {"gate": "plan", "digest": "d1", "state": "pending", "subject": "pla", "next_offset": None})
        self.assertEqual(default.json()["subject"], "the plan")
        self.assertEqual(self.gates.calls[:2], [("subject", "run_1", "plan", 4, 3), ("subject", "run_1", "plan", 0, 4000)])
        self.assertEqual([response.status_code for response in bad], [400, 400, 400])
        self.assertEqual(len(self.gates.calls), 2)

    def test_approve_and_reject_pass_the_digest_and_the_channel_the_caller_states(self) -> None:
        with TestClient(self.app) as client:
            approved = client.post(GATE, headers={**ADMIN, "X-Batonworks-Channel": "status-app"}, json={"action": "approve", "digest": "d1"})
            rejected = client.post(GATE, headers={**ADMIN, "X-Batonworks-Channel": "cli"}, json={"action": "reject", "digest": "d1"})
        self.assertEqual((approved.json(), rejected.json()), ({"state": "approved"}, {"state": "rejected"}))
        self.assertEqual(self.gates.calls, [("decide", "run_1", "plan", "approve", "d1", "status-app"),
                                            ("decide", "run_1", "plan", "reject", "d1", "cli")])

    def test_a_missing_or_unknown_channel_is_refused(self) -> None:
        body = {"action": "approve", "digest": "d1"}
        with TestClient(self.app) as client:
            missing = client.post(GATE, headers=ADMIN, json=body)
            unknown = [client.post(GATE, headers={**ADMIN, "X-Batonworks-Channel": value}, json=body) for value in ("mcp", "CLI", "")]
        self.assertEqual([response.status_code for response in (missing, *unknown)], [400] * 4)
        self.assertIn("X-Batonworks-Channel", missing.json()["error"])
        self.assertEqual(self.gates.calls, [])

    def test_a_malformed_decision_is_refused_before_the_controller(self) -> None:
        headers = {**ADMIN, "X-Batonworks-Channel": "cli"}
        with TestClient(self.app) as client:
            responses = [
                client.post(GATE, headers=headers, content=b"not json"),
                client.post(GATE, headers=headers, json=["approve"]),
                client.post(GATE, headers=headers, json={"action": "maybe", "digest": "d1"}),
                client.post(GATE, headers=headers, json={"action": "approve"}),
                client.post(GATE, headers=headers, json={"action": "approve", "digest": ""}),
                client.post(GATE, headers=headers, json={"action": "approve", "digest": 7}),
            ]
        self.assertEqual([response.status_code for response in responses], [400] * 6)
        self.assertTrue(all(set(response.json()) == {"error"} for response in responses))
        self.assertEqual(self.gates.calls, [])

    def test_a_refusal_keeps_its_status_and_its_sentence(self) -> None:
        headers = {**ADMIN, "X-Batonworks-Channel": "cli"}
        with TestClient(self.app) as client:
            stale = client.post(GATE, headers=headers, json={"action": "approve", "digest": "stale"})
            done = client.post("/dashboard/api/runs/run_done/gates/plan", headers=headers, json={"action": "approve", "digest": "d1"})
            unknown = client.get("/dashboard/api/runs/run_1/gates/other", headers=ADMIN)
        self.assertEqual((stale.status_code, done.status_code, unknown.status_code), (400, 409, 404))
        self.assertEqual(done.json(), {"error": "The plan gate was already approved."})
        self.assertEqual(unknown.json(), {"error": "There is no such gate on this run."})

    def test_the_worktree_is_removed_and_an_unknown_run_is_a_404(self) -> None:
        with TestClient(self.app) as client:
            removed = client.post("/dashboard/api/runs/run_1/worktree/remove", headers=ADMIN)
            unknown = client.post("/dashboard/api/runs/run_nope/worktree/remove", headers=ADMIN)
        self.assertEqual(removed.json(), {"removed": True, "path": "work/run_1"})
        self.assertEqual((unknown.status_code, unknown.json()), (404, {"error": "There is no such run."}))

    def test_an_unexpected_failure_is_a_plain_500_that_holds_neither_its_text_nor_a_trace(self) -> None:
        self.gates.failure = RuntimeError(f"disk full while reading {SECRET_SUBJECT}")
        with TestClient(self.app, raise_server_exceptions=False) as client, self.assertLogs("batonworks.hub.admin.runs_api", "WARNING") as logged:
            response = client.get(GATE, headers=ADMIN)
        self.assertEqual((response.status_code, response.json()), (500, {"error": "The gate request could not be handled."}))
        self.assertNotIn(SECRET_SUBJECT, response.text + "\n".join(logged.output))
        self.assertNotIn("Traceback", response.text)

    def test_the_routes_are_not_cached(self) -> None:
        with TestClient(self.app) as client:
            self.assertEqual(client.get(GATE, headers=ADMIN).headers["cache-control"], "no-store")

    def test_run_routes_exist_only_when_a_controller_is_given(self) -> None:
        def paths(routes: list[Any]) -> set[str]:
            return {route.path for route in routes}

        self.assertFalse({path for path in paths(create_dashboard_routes(FakeRuntime())) if "/runs" in path})
        given = paths(create_dashboard_routes(FakeRuntime(), gates=self.gates))
        self.assertTrue({"/dashboard/api/runs", "/dashboard/api/runs/{run_id:str}/gates/{gate:str}",
                         "/dashboard/api/runs/{run_id:str}/worktree/remove"} <= given)
        self.assertIn("/dashboard/api/status", given)

    def test_the_channels_the_route_accepts_are_the_ones_the_store_accepts(self) -> None:
        self.assertEqual(runs_api.CHANNELS, GATE_CHANNELS)


class NoEngine:
    async def gate_decided(self, run_id: str, gate: str, approved: bool) -> None:
        return None

    async def gate_expired(self, run_id: str, gate: str) -> None:
        return None

    async def remove_worktree(self, run_id: str) -> dict[str, Any]:
        raise KeyError(run_id)


class RealControllerTest(unittest.TestCase):
    """The seam between the parts: the flow controller's refusals reach the client as they are."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = JobStore(Path(folder.name) / "jobs.sqlite3", protector=FakeProtector(), retention_days=30)
        self.addCleanup(self.store.close)
        self.run_id = self.store.create_run("ticket-to-pr", "implement AB-123")
        self.store.set_run_state(self.run_id, "awaiting_gate")
        self.digest = self.store.create_gate(self.run_id, "plan", f"{SECRET_SUBJECT} step one. step two.")
        self.app = app_for(GateController(self.store, NoEngine(), wait=timedelta(minutes=30)))
        self.path = f"/dashboard/api/runs/{self.run_id}/gates/plan"

    def test_a_decision_goes_through_and_a_second_one_is_a_409(self) -> None:
        headers = {**ADMIN, "X-Batonworks-Channel": "cli"}
        with TestClient(self.app) as client:
            listed = client.get("/dashboard/api/runs?state=awaiting_gate", headers=ADMIN).json()["runs"]
            page = client.get(f"{self.path}?limit=10", headers=ADMIN).json()
            first = client.post(self.path, headers=headers, json={"action": "approve", "digest": self.digest})
            second = client.post(self.path, headers=headers, json={"action": "reject", "digest": self.digest})
        self.assertEqual([item["run_id"] for item in listed], [self.run_id])
        self.assertEqual((page["digest"], page["next_offset"], len(page["subject"])), (self.digest, 10, 10))
        self.assertEqual((first.status_code, first.json()), (200, {"state": "approved"}))
        self.assertEqual((second.status_code, second.json()), (409, {"error": "The plan gate was already approved."}))
        self.assertEqual(self.store.get_gate(self.run_id, "plan")["channel"], "cli")

    def test_refusals_hold_no_subject_text(self) -> None:
        headers = {**ADMIN, "X-Batonworks-Channel": "cli"}
        with TestClient(self.app) as client:
            responses = [
                client.post(self.path, headers=headers, json={"action": "approve", "digest": "wrong"}),
                client.post(self.path.replace("plan", "diff"), headers=headers, json={"action": "approve", "digest": self.digest}),
                client.post("/dashboard/api/runs/run_nope/gates/plan", headers=headers, json={"action": "approve", "digest": self.digest}),
                client.post(f"/dashboard/api/runs/{self.run_id}/worktree/remove", headers=ADMIN),
                client.get(f"{self.path}?limit=0", headers=ADMIN),
            ]
        self.assertEqual([response.status_code for response in responses], [400, 404, 404, 404, 400])
        for response in responses:
            self.assertEqual(set(response.json()), {"error"})
            self.assertNotIn(SECRET_SUBJECT, response.text)
        self.assertEqual(self.store.get_gate(self.run_id, "plan")["state"], "pending")


if __name__ == "__main__":
    unittest.main()
