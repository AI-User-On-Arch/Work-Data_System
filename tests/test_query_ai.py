"""AI query planner: auth, strict plan sanitization, citations, limits."""

from __future__ import annotations

import json
import threading
import time
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fastapi.testclient import TestClient

from backend.app import ask, work
from backend.app.config import AiConfig, CompanyConfig
from backend.app.main import create_app

from .support import TEST_DATABASE_URL, DBTestCase

TOKEN = "query-token"


class FakeQueryUpstream:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.responses: list[tuple[int, object, float]] = []
        upstream = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):  # noqa: A002
                return

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("content-length") or 0)
                body = self.rfile.read(length)
                upstream.requests.append(
                    {
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "body": body,
                    }
                )
                if upstream.responses:
                    status, payload, delay = upstream.responses.pop(0)
                else:
                    status, payload, delay = 404, {"detail": "not found"}, 0
                if delay:
                    time.sleep(delay)
                raw = (
                    payload
                    if isinstance(payload, bytes)
                    else json.dumps(payload).encode()
                )
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True
        )
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def reply(
        self,
        content: str,
        *,
        status: int = 200,
        delay: float = 0,
    ) -> None:
        self.responses.append(
            (
                status,
                {"choices": [{"message": {"content": content}}]},
                delay,
            )
        )

    def error(self, status: int = 500) -> None:
        self.responses.append((status, {"detail": "upstream error"}, 0))

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class QueryAskTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.upstream = FakeQueryUpstream()
        self.type_id = self.add_type("Task")["id"]
        self.person = self.add_person("alice", "Alice")
        self.team = self.add_team("ops", "Field Ops")
        self.admin = self.add_user("admin", role="admin", name="Admin")
        self.member = self.add_user(
            "member", role="member", name="Member", person_id=self.person
        )
        self.viewer = self.add_user("viewer", role="viewer", name="Viewer")
        self.today = date.today()
        self.a = self.make_item(
            self.type_id,
            "Alpha pump",
            owner_id=self.person,
            team_id=self.team,
            due_on=self.today - timedelta(days=1),
        )
        self.b = self.make_item(
            self.type_id, "Beta valve", due_on=self.today + timedelta(days=1)
        )
        work.transition(self.conn, self.b["id"], "start")
        self.c = self.make_item(self.type_id, "Gamma done")
        work.transition(self.conn, self.c["id"], "complete")
        self.app = self._make_app()
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.upstream.stop()
        super().tearDown()

    def _config(self, *, local: bool = True, timeout_s: float = 0.5):
        return CompanyConfig(
            name="Company",
            slug="company",
            config_version=1,
            export_token=TOKEN,
            ai=(
                AiConfig(
                    provider="local",
                    model="query-model",
                    base_url=self.upstream.url,
                    timeout_s=timeout_s,
                    api_key="query-key",
                )
                if local
                else AiConfig()
            ),
        )

    def _make_app(self, *, local: bool = True, timeout_s: float = 0.5):
        return create_app(
            config=self._config(local=local, timeout_s=timeout_s),
            database_url=TEST_DATABASE_URL,
        )

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {TOKEN}"}

    def _ask(self, client: TestClient, body, headers=None):
        return client.post(
            "/api/query/ask",
            json=body,
            headers=self._headers() if headers is None else headers,
        )

    def test_unconfigured_auth_bad_body_upstream_errors_and_timeout(self) -> None:
        unconfigured = TestClient(self._make_app(local=False))
        unavailable = self._ask(unconfigured, {"question": "open pump work?"})
        self.assertEqual(unavailable.status_code, 503, unavailable.text)
        self.assertEqual(
            unavailable.json(), {"detail": "AI query is not available"}
        )

        anon = TestClient(self._make_app())
        self.assertEqual(
            self._ask(anon, {"question": "pump"}, headers={}).status_code, 401
        )
        self.assertEqual(
            self._ask(
                anon, {"question": "pump"}, headers={"Authorization": "Bearer no"}
            ).status_code,
            401,
        )
        self.assertEqual(
            anon.get("/api/items", headers=self._headers()).status_code, 401
        )
        member = TestClient(self._make_app())

        for body in (
            {},
            {"question": ""},
            {"question": "   "},
            {"question": 12},
            {"question": "x" * 2001},
        ):
            with self.subTest(body=body):
                bad = self._ask(self.client, body)
                self.assertEqual(bad.status_code, 400, bad.text)
        malformed = self.client.post(
            "/api/query/ask",
            content=b"{not json",
            headers={**self._headers(), "Content-Type": "application/json"},
        )
        self.assertEqual(malformed.status_code, 400, malformed.text)
        self.assertEqual(self.upstream.requests, [])

        # Signed-in browser sessions may use the query planner; unconfigured is 503.
        unconfigured_member = TestClient(self._make_app(local=False))
        self.login(unconfigured_member, self.member)
        self.assertEqual(
            unconfigured_member.post(
                "/api/query/ask", json={"question": "pump"}
            ).status_code,
            503,
        )
        self.login(member, self.member)
        self.upstream.reply(
            json.dumps(
                {
                    "queries": [
                        {"endpoint": "items", "params": {"q": "pump"}}
                    ]
                }
            )
        )
        self.upstream.reply(
            json.dumps({"answer": "Alpha pump [I1].", "citations": ["I1"]})
        )
        member_ok = member.post("/api/query/ask", json={"question": "pump"})
        self.assertEqual(member_ok.status_code, 200, member_ok.text)
        self.assertEqual(member_ok.json()["citations"], [self.a["id"]])

        self.upstream.error(500)
        failed = self._ask(self.client, {"question": "pump"})
        self.assertEqual(failed.status_code, 503, failed.text)
        self.assertEqual(failed.json(), {"detail": "AI query is not available"})

        self.upstream.reply(
            json.dumps(
                {"queries": [{"endpoint": "items", "params": {"q": "pump"}}]}
            ),
            delay=0.8,
        )
        timed_out = self._ask(self.client, {"question": "pump"})
        self.assertEqual(timed_out.status_code, 504, timed_out.text)

    def test_valid_plan_executed_citations_and_admin_session(self) -> None:
        self.upstream.reply(
            json.dumps(
                {
                    "queries": [
                        {
                            "endpoint": "items",
                            "params": {
                                "state": "open",
                                "q": "pump",
                                "limit": 10,
                            },
                            "sql": "SELECT * FROM work_items",
                        }
                    ]
                }
            )
        )
        self.upstream.reply(
            json.dumps(
                {
                    "answer": "Alpha pump is open [I1] [I9] [E1].",
                    "citations": ["I1", "I9", "wrk_missing"],
                }
            )
        )
        response = self._ask(
            self.client, {"question": "Which pump work is still open?"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(set(body), {"answer", "queries", "citations"})
        self.assertIn("[I1]", body["answer"])
        self.assertNotIn("[I9]", body["answer"])
        self.assertNotIn("[E1]", body["answer"])
        self.assertEqual(body["citations"], [self.a["id"]])
        self.assertEqual(
            body["queries"],
            [
                {
                    "endpoint": "items",
                    "params": {"state": ["open"], "q": "pump", "limit": 10},
                }
            ],
        )
        self.assertEqual(len(self.upstream.requests), 2)
        sent_plan = self.upstream.requests[0]
        self.assertEqual(sent_plan["path"], "/v1/chat/completions")
        self.assertEqual(
            sent_plan["headers"]["authorization"], "Bearer query-key"
        )
        plan_body = json.loads(sent_plan["body"])
        self.assertEqual(plan_body["model"], "query-model")
        system_prompt = plan_body["messages"][0]["content"]
        for marker in (
            "GET /api/query/items",
            "GET /api/query/events",
            "state",
            "type_id",
            "owner_id",
            "team_id",
            "due_before",
            "completed_after",
            "overdue",
            "blocked",
            "handoff_source_id",
            "since_seq",
        ):
            self.assertIn(marker, system_prompt)
        self.assertIn("Which pump work is still open?", plan_body["messages"][1]["content"])
        second = json.loads(self.upstream.requests[1]["body"])
        self.assertIn("Alpha pump", second["messages"][1]["content"])
        self.assertIn("[I1]", second["messages"][1]["content"])

        # Events plan maps E# citations to returned event ids.
        self.upstream.reply(
            json.dumps(
                {
                    "queries": [
                        {
                            "endpoint": "events",
                            "params": {"since_seq": 0, "limit": 5},
                        }
                    ]
                }
            )
        )
        self.upstream.reply(
            json.dumps(
                {
                    "answer": "Latest event is [E1] [E99].",
                    "citations": ["E1", "E99"],
                }
            )
        )
        events_response = self._ask(
            self.client, {"question": "What happened most recently?"}
        )
        self.assertEqual(events_response.status_code, 200, events_response.text)
        events_body = events_response.json()
        expected_events = work.query_events(
            self.conn, self.app.state.config, since_seq=0, limit=5
        )["events"]
        self.assertEqual(
            events_body["queries"],
            [
                {
                    "endpoint": "events",
                    "params": {"since_seq": 0, "limit": 5},
                }
            ],
        )
        self.assertEqual(events_body["citations"], [expected_events[0]["id"]])
        self.assertIn("[E1]", events_body["answer"])
        self.assertNotIn("[E99]", events_body["answer"])

        # Admin session is accepted too.
        self.upstream.reply(
            json.dumps(
                {
                    "queries": [
                        {
                            "endpoint": "items",
                            "params": {"state": "in_progress", "q": "valve"},
                        }
                    ]
                }
            )
        )
        self.upstream.reply(
            json.dumps(
                {"answer": "Beta valve [I1].", "citations": ["I1"]}
            )
        )
        admin = TestClient(self.app)
        self.login(admin, self.admin)
        admin_response = admin.post(
            "/api/query/ask", json={"question": "Which valve is in progress?"}
        )
        self.assertEqual(admin_response.status_code, 200, admin_response.text)
        self.assertEqual(admin_response.json()["citations"], [self.b["id"]])

    def test_invalid_hallucinated_filters_stripped_and_safe(self) -> None:
        self.upstream.reply(
            json.dumps(
                {
                    "queries": [
                        {
                            "endpoint": "items",
                            "params": {
                                "state": "open",
                                "sql": "DROP TABLE work_items;",
                                "owner_id": 123,
                                "due_before": "not-a-date",
                                "limit": 9999,
                                "bogus": {"x": 1},
                                "method": "DELETE",
                            },
                        },
                        {
                            "endpoint": "items",
                            "params": {"sql": "DELETE FROM work_items"},
                        },
                    ]
                }
            )
        )
        self.upstream.reply(
            json.dumps(
                {
                    "answer": "Open work [I1] [I99].",
                    "citations": ["I1", "I99", "wrk_fake"],
                }
            )
        )
        response = self._ask(self.client, {"question": "Show open work"})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(
            body["queries"],
            [
                {
                    "endpoint": "items",
                    "params": {"state": ["open"], "limit": 200},
                }
            ],
        )
        serialized = json.dumps(body)
        self.assertNotIn("DROP TABLE", serialized)
        self.assertNotIn("DELETE FROM", serialized)
        self.assertNotIn("bogus", serialized)
        self.assertNotIn("not-a-date", serialized)
        self.assertNotIn("wrk_fake", serialized)
        self.assertNotIn("I99", serialized)
        valid_open_ids = {self.a["id"], self.b["id"]}
        self.assertTrue(set(body["citations"]) <= valid_open_ids)
        self.assertTrue(set(body["citations"]))

        # Unknown team id in a model filter degrades safely to zero rows.
        requests_before = len(self.upstream.requests)
        self.upstream.reply(
            json.dumps(
                {
                    "queries": [
                        {
                            "endpoint": "items",
                            "params": {
                                "team_id": "tm_missing",
                                "state": "open",
                            },
                        }
                    ]
                }
            )
        )
        safe = self._ask(self.client, {"question": "Team missing work"})
        self.assertEqual(safe.status_code, 200, safe.text)
        safe_body = safe.json()
        self.assertIn("not found", safe_body["answer"].lower())
        self.assertEqual(safe_body["citations"], [])
        self.assertEqual(safe_body["queries"], [])
        self.assertEqual(len(self.upstream.requests), requests_before + 1)

    def test_zero_rows_not_found_without_second_model_call(self) -> None:
        self.upstream.reply(
            json.dumps(
                {
                    "queries": [
                        {
                            "endpoint": "items",
                            "params": {"q": "zzzz-no-such-pump"},
                        }
                    ]
                }
            )
        )
        response = self._ask(
            self.client, {"question": "Anything about zzzz no such pump?"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIn("not found", body["answer"].lower())
        self.assertEqual(body["citations"], [])
        self.assertEqual(
            body["queries"],
            [
                {
                    "endpoint": "items",
                    "params": {"q": "zzzz-no-such-pump"},
                }
            ],
        )
        self.assertEqual(len(self.upstream.requests), 1)

    def test_rate_limit_429(self) -> None:
        self.app.state.ask_limiter = ask.RateLimiter(limit=2, window_s=60)
        plan = json.dumps(
            {
                "queries": [
                    {
                        "endpoint": "items",
                        "params": {"q": "zzzz-no-such-pump"},
                    }
                ]
            }
        )
        self.upstream.reply(plan)
        self.upstream.reply(plan)
        for _ in range(2):
            ok = self._ask(self.client, {"question": "nothing here"})
            self.assertEqual(ok.status_code, 200, ok.text)
        blocked = self._ask(self.client, {"question": "nothing here"})
        self.assertEqual(blocked.status_code, 429, blocked.text)
        self.assertEqual(len(self.upstream.requests), 2)
