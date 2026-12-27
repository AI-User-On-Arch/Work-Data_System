"""Ask AI backend: context import/API, config blocks, ask/stt proxies."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from fastapi.testclient import TestClient

from backend.app import ask, work
from backend.app.config import (
    AiConfig,
    CompanyConfig,
    ConfigError,
    SttConfig,
    load_config,
)
from backend.app.main import create_app
from scripts import import_context

from .support import TEST_DATABASE_URL, DBTestCase

AI_ENV_KEYS = (
    "WD_AI_PROVIDER", "WD_AI_MODEL", "WD_AI_BASE_URL", "WD_AI_TIMEOUT_S",
    "WD_AI_API_KEY", "WD_STT_PROVIDER", "WD_STT_MODEL", "WD_STT_BASE_URL",
    "WD_STT_TIMEOUT_S", "WD_STT_API_KEY",
)


class FakeUpstream:
    """Loopback HTTP server standing in for local model/STT endpoints."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.routes: dict[str, tuple] = {}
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
                status, payload, delay = upstream.routes.get(
                    self.path, (404, {"detail": "not found"}, 0)
                )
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
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def reply_ask(self, content: str, *, status: int = 200, delay: float = 0) -> None:
        self.routes["/v1/chat/completions"] = (
            status,
            {"choices": [{"message": {"content": content}}]},
            delay,
        )

    def reply_stt(self, text: str, *, status: int = 200, delay: float = 0) -> None:
        self.routes["/v1/audio/transcriptions"] = (status, {"text": text}, delay)

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def wav_bytes(seconds: float = 1.0, byte_rate: int = 8000) -> bytes:
    data_size = int(byte_rate * seconds)
    header = (
        b"RIFF"
        + (36 + data_size).to_bytes(4, "little")
        + b"WAVE"
        + b"fmt "
        + (16).to_bytes(4, "little")
        + (1).to_bytes(2, "little")
        + (1).to_bytes(2, "little")
        + byte_rate.to_bytes(4, "little")
        + byte_rate.to_bytes(4, "little")
        + (1).to_bytes(2, "little")
        + (8).to_bytes(2, "little")
        + b"data"
        + data_size.to_bytes(4, "little")
    )
    return header + b"\x00" * data_size


class AskTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.upstream = FakeUpstream()
        self.tmp = tempfile.mkdtemp(prefix="work-data-ask-")
        self._old_attachments = os.environ.get("ATTACHMENTS_DIR")
        os.environ["ATTACHMENTS_DIR"] = self.tmp
        self.person = self.add_person("alice", "Alice")
        self.admin = self.add_user("admin", role="admin", name="Admin")
        self.member = self.add_user("member", role="member", name="Member")
        self.viewer = self.add_user("viewer", role="viewer", name="Viewer")
        self.type_id = self.add_type("Task")["id"]
        self.item = self.make_item(
            self.type_id,
            "Alpha pump",
            subject="Bay 2",
            details="boiler pressure high",
            owner_id=self.person,
        )
        self.other = self.make_item(self.type_id, "Racking inspection")

    def tearDown(self) -> None:
        self.upstream.stop()
        if self._old_attachments is None:
            os.environ.pop("ATTACHMENTS_DIR", None)
        else:
            os.environ["ATTACHMENTS_DIR"] = self._old_attachments
        shutil.rmtree(self.tmp, ignore_errors=True)
        super().tearDown()

    def _context_count(self) -> int:
        return self.conn.execute(
            "SELECT count(*) AS n FROM context_items"
        ).fetchone()["n"]

    def _context_doc(self) -> dict:
        return {
            "format": "work-data.context",
            "version": 1,
            "items": [
                {
                    "source_product": "company_integration",
                    "kind": "decision",
                    "source_id": "dec_boiler_1",
                    "title": "Boiler replacement decision",
                    "summary": "Replace the boiler pump before winter.",
                    "decided_by": "Owner",
                    "decided_at": "2026-12-20T10:00:00Z",
                    "source_url": "https://example.com/decisions/dec_boiler_1",
                    "source_updated_at": "2026-12-20T10:00:00+00:00",
                },
                {
                    "source_product": "company_integration",
                    "kind": "commitment",
                    "source_id": "com_1",
                    "title": "Monthly fire drill",
                    "summary": "Run the fire drill on the first Monday.",
                },
            ],
        }

    def _config(self, *, ai_local: bool = True, stt_local: bool = False) -> CompanyConfig:
        return CompanyConfig(
            name="Company",
            slug="company",
            config_version=1,
            ai=(
                AiConfig(
                    provider="local",
                    model="test-model",
                    base_url=self.upstream.url,
                    timeout_s=0.5,
                    api_key="test-key",
                )
                if ai_local
                else AiConfig()
            ),
            stt=(
                SttConfig(
                    provider="local",
                    model="whisper-test",
                    base_url=self.upstream.url,
                    timeout_s=0.5,
                    api_key="stt-key",
                )
                if stt_local
                else SttConfig()
            ),
        )

    def _client(self, user=None, **config_kwargs):
        app = create_app(
            config=self._config(**config_kwargs), database_url=TEST_DATABASE_URL
        )
        client = TestClient(app)
        if user is not None:
            self.login(client, user)
        return app, client

    def _env(self, values: dict[str, str]):
        class Ctx:
            def __enter__(self_inner):
                self_inner.patch = mock.patch.dict(os.environ, {}, clear=False)
                self_inner.patch.__enter__()
                for key in AI_ENV_KEYS:
                    os.environ.pop(key, None)
                os.environ.update(values)
                return self_inner

            def __exit__(self_inner, exc_type, exc, tb):
                return self_inner.patch.__exit__(exc_type, exc, tb)

        return Ctx()

    # -- context import and API ---------------------------------------------

    def test_context_import_idempotent_and_validation(self) -> None:
        doc = self._context_doc()
        first = ask.import_context_document(self.conn, doc)
        self.assertEqual(first, {"total": 2, "inserted": 2, "updated": 0})
        rows = self.conn.execute(
            "SELECT id, title, source_id FROM context_items ORDER BY source_id"
        ).fetchall()
        self.assertEqual(len(rows), 2)
        ids = {row["source_id"]: row["id"] for row in rows}
        self.assertTrue(all(value.startswith("ctx_") for value in ids.values()))

        doc["items"][0]["title"] = "Boiler replacement decision v2"
        second = ask.import_context_document(self.conn, doc)
        self.assertEqual(second, {"total": 2, "inserted": 0, "updated": 2})
        again = self.conn.execute(
            "SELECT id, title FROM context_items WHERE source_id = 'dec_boiler_1'"
        ).fetchone()
        self.assertEqual(again["id"], ids["dec_boiler_1"])
        self.assertEqual(again["title"], "Boiler replacement decision v2")
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) AS n FROM context_items"
            ).fetchone()["n"],
            2,
        )

        bad_docs = [
            [],
            {"format": "wrong", "version": 1, "items": []},
            {"format": "work-data.context", "version": 2, "items": []},
            {"format": "work-data.context", "version": 1, "items": "nope"},
            {"format": "work-data.context", "version": 1, "items": [
                {"source_product": "p", "kind": "k", "source_id": "s",
                 "summary": "x"}
            ]},
            {"format": "work-data.context", "version": 1, "items": [
                {"source_product": "p", "kind": "k", "source_id": "s",
                 "title": "t", "summary": "x" * 8001}
            ]},
            {"format": "work-data.context", "version": 1, "items": [
                {"source_product": "p", "kind": "k", "source_id": "s",
                 "title": "t", "summary": "x"},
                {"source_product": "p", "kind": "k", "source_id": "s",
                 "title": "t2", "summary": "y"},
            ]},
            {"format": "work-data.context", "version": 1, "items": [
                {"source_product": "p", "kind": "k", "source_id": "s",
                 "title": "t", "summary": "x", "decided_at": "not-a-date"}
            ]},
        ]
        for bad in bad_docs:
            with self.subTest(doc=bad):
                with self.assertRaises(work.WorkError) as ctx:
                    ask.import_context_document(self.conn, bad)
                self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) AS n FROM context_items"
            ).fetchone()["n"],
            2,
        )

    def test_context_api_any_role_search_detail_and_validation(self) -> None:
        ask.import_context_document(self.conn, self._context_doc())
        ctx_id = self.conn.execute(
            "SELECT id FROM context_items WHERE source_id = 'dec_boiler_1'"
        ).fetchone()["id"]
        _, viewer = self._client(self.viewer, ai_local=False)
        listed = viewer.get("/api/context", params={"q": "boiler"})
        self.assertEqual(listed.status_code, 200, listed.text)
        body = listed.json()
        self.assertEqual(body["total"], 1)
        self.assertEqual(body["items"][0]["id"], ctx_id)
        self.assertEqual(body["items"][0]["title"], "Boiler replacement decision")
        self.assertEqual(body["limit"], 50)
        self.assertEqual(body["offset"], 0)
        self.assertEqual(
            set(body["items"][0]),
            {"id", "source_product", "kind", "source_id", "title", "summary",
             "decided_by", "decided_at", "source_url", "source_updated_at",
             "synced_at"},
        )
        detail = viewer.get(f"/api/context/{ctx_id}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["source_id"], "dec_boiler_1")
        self.assertEqual(viewer.get("/api/context/ctx_missing").status_code, 404)
        for params in ({"limit": "0"}, {"limit": "201"}, {"limit": "abc"},
                       {"offset": "-1"}, {"offset": "abc"}):
            with self.subTest(params=params):
                bad = viewer.get("/api/context", params=params)
                self.assertEqual(bad.status_code, 400, bad.text)
        anonymous = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self.assertEqual(anonymous.get("/api/context").status_code, 401)

    def test_context_prune_dry_run_and_admin_delete(self) -> None:
        doc = self._context_doc()
        ask.import_context_document(self.conn, doc)
        other_doc = {
            "format": "work-data.context",
            "version": 1,
            "items": [
                {
                    "source_product": "other_product",
                    "kind": "decision",
                    "source_id": "other_1",
                    "title": "Other product record",
                    "summary": "Keep me.",
                }
            ],
        }
        ask.import_context_document(self.conn, other_doc)
        pruned_doc = {**doc, "items": [doc["items"][0]]}

        dry = ask.import_context_document(
            self.conn, pruned_doc, prune=True, dry_run=True
        )
        self.assertEqual(
            dry, {"total": 1, "inserted": 0, "updated": 1, "pruned": 1}
        )
        self.assertEqual(self._context_count(), 3)

        actual = ask.import_context_document(self.conn, pruned_doc, prune=True)
        self.assertEqual(
            actual, {"total": 1, "inserted": 0, "updated": 1, "pruned": 1}
        )
        ids = [
            row["source_id"]
            for row in self.conn.execute(
                "SELECT source_id FROM context_items ORDER BY source_id"
            ).fetchall()
        ]
        self.assertEqual(ids, ["dec_boiler_1", "other_1"])
        self.assertEqual(
            work.get_item(self.conn, self.item["id"])["title"], "Alpha pump"
        )

        target = self.conn.execute(
            "SELECT id FROM context_items WHERE source_id = 'other_1'"
        ).fetchone()["id"]
        for user in (self.member, self.viewer):
            _, client = self._client(user, ai_local=False)
            with self.subTest(delete_role=user["role"]):
                denied = client.delete(f"/api/admin/context/{target}")
                self.assertEqual(denied.status_code, 403, denied.text)
        anonymous = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self.assertEqual(
            anonymous.delete(f"/api/admin/context/{target}").status_code, 401
        )
        _, admin = self._client(self.admin, ai_local=False)
        deleted = admin.delete(f"/api/admin/context/{target}")
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(deleted.json(), {"ok": True})
        self.assertEqual(self._context_count(), 1)
        missing = admin.delete(f"/api/admin/context/{target}")
        self.assertEqual(missing.status_code, 404, missing.text)
        self.assertEqual(
            work.get_item(self.conn, self.item["id"])["title"], "Alpha pump"
        )

    def test_import_context_cli_prune_and_dry_run(self) -> None:
        doc = self._context_doc()
        ask.import_context_document(self.conn, doc)
        reduced = {**doc, "items": [doc["items"][0]]}
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        self.addCleanup(os.unlink, path)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(reduced, handle)
        with mock.patch.dict(os.environ, {"DATABASE_URL": TEST_DATABASE_URL}):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = import_context.main(
                    ["--file", path, "--prune", "--dry-run"]
                )
            self.assertEqual(code, 0, out.getvalue())
            self.assertIn(
                "Dry run: would import 1 context record(s): "
                "0 inserted, 1 updated, 1 would prune",
                out.getvalue(),
            )
            self.assertEqual(self._context_count(), 2)

            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = import_context.main(["--file", path, "--prune"])
            self.assertEqual(code, 0, out.getvalue())
            self.assertIn(
                "Imported 1 context record(s): "
                "0 inserted, 1 updated, 1 pruned",
                out.getvalue(),
            )
            self.assertEqual(self._context_count(), 1)

    def test_keyword_retrieval_weighted_title_stopwords_and_or_terms(self) -> None:
        title_item = self.make_item(self.type_id, "Boiler service")
        body_item = self.make_item(
            self.type_id, "Routine", details="boiler service"
        )
        winter_item = self.make_item(self.type_id, "Winter prep")
        records = ask._retrieve_work_items(
            self.conn, "THE boiler, service?", item_id=None
        )
        ids = [row["id"] for row in records]
        self.assertIn(title_item["id"], ids)
        self.assertIn(body_item["id"], ids)
        self.assertLess(ids.index(title_item["id"]), ids.index(body_item["id"]))
        self.assertNotIn(winter_item["id"], ids)

        or_records = ask._retrieve_work_items(
            self.conn, "boiler winter", item_id=None
        )
        or_ids = {row["id"] for row in or_records}
        self.assertTrue({title_item["id"], winter_item["id"]} <= or_ids)

        ask.import_context_document(
            self.conn,
            {
                "format": "work-data.context",
                "version": 1,
                "items": [
                    {
                        "source_product": "p",
                        "kind": "k",
                        "source_id": "c_title",
                        "title": "Pump check",
                        "summary": "Monday",
                    },
                    {
                        "source_product": "p",
                        "kind": "k",
                        "source_id": "c_body",
                        "title": "Routine",
                        "summary": "pump check",
                    },
                    {
                        "source_product": "p",
                        "kind": "k",
                        "source_id": "c_winter",
                        "title": "Alarm",
                        "summary": "winter",
                    },
                ],
            },
        )
        ctx = ask._retrieve_context(self.conn, "pump check")
        ctx_ids = [row["source_id"] for row in ctx]
        self.assertEqual(ctx_ids[0], "c_title")
        self.assertIn("c_body", ctx_ids)
        ctx_or = {
            row["source_id"]
            for row in ask._retrieve_context(self.conn, "pump winter")
        }
        self.assertTrue({"c_title", "c_body", "c_winter"} <= ctx_or)

    # -- config -------------------------------------------------------------

    def test_config_blocks_env_override_and_flags(self) -> None:
        with self._env({}):
            cfg = load_config()
            self.assertEqual(cfg.ai.provider, "none")
            self.assertEqual(cfg.stt.provider, "none")
        env = {
            "WD_AI_PROVIDER": "local",
            "WD_AI_MODEL": "local-model",
            "WD_AI_BASE_URL": "http://127.0.0.1:9999/v1",
            "WD_AI_TIMEOUT_S": "12.5",
            "WD_AI_API_KEY": "super-secret-key",
            "WD_STT_PROVIDER": "local",
            "WD_STT_MODEL": "whisper-local",
            "WD_STT_BASE_URL": "http://192.168.1.20:9000/v1/",
            "WD_STT_TIMEOUT_S": "20",
            "WD_STT_API_KEY": "stt-secret-key",
        }
        with self._env(env):
            cfg = load_config()
            self.assertEqual(cfg.ai.provider, "local")
            self.assertEqual(cfg.ai.model, "local-model")
            self.assertEqual(cfg.ai.base_url, "http://127.0.0.1:9999/v1")
            self.assertEqual(cfg.ai.timeout_s, 12.5)
            self.assertEqual(cfg.ai.api_key, "super-secret-key")
            self.assertNotIn("super-secret-key", repr(cfg.ai))
            self.assertEqual(cfg.stt.base_url, "http://192.168.1.20:9000/v1")
            self.assertEqual(cfg.stt.timeout_s, 20.0)
            self.assertNotIn("stt-secret-key", repr(cfg.stt))
            app = create_app(config=cfg, database_url=TEST_DATABASE_URL)
            client = TestClient(app)
            self.login(client, self.admin)
            response = client.get("/api/config")
            self.assertEqual(response.status_code, 200)
            data = response.json()
            self.assertTrue(data["ask_enabled"])
            self.assertTrue(data["stt_enabled"])
            self.assertNotIn("secret", response.text)
        with self._env({"WD_AI_PROVIDER": "local", "WD_AI_MODEL": "m",
                        "WD_AI_BASE_URL": "http://8.8.8.8/v1"}):
            with self.assertRaises(ConfigError):
                load_config()
        with self._env({"WD_STT_PROVIDER": "cloud"}):
            with self.assertRaises(ConfigError):
                load_config()

    # -- ask ----------------------------------------------------------------

    def test_ask_retrieval_citation_subset_actions_and_roles(self) -> None:
        ask.import_context_document(self.conn, self._context_doc())
        ctx_id = self.conn.execute(
            "SELECT id FROM context_items WHERE source_id = 'dec_boiler_1'"
        ).fetchone()["id"]
        content = json.dumps(
            {
                "answer": "Replace the pump [I1] [C1] [I9] [E1].",
                "citations": ["I1", "C1", "C9"],
                "actions": [
                    {"type": "open_item", "id": "I1"},
                    {"type": "open_context", "id": ctx_id},
                    {"type": "open_images", "id": "I1"},
                    {"type": "open_item", "id": "missing"},
                    {"type": "delete_item", "id": "I1"},
                    {"type": "open_item", "id": ctx_id},
                ],
            }
        )
        self.upstream.reply_ask(content)
        _, member = self._client(self.member, ai_local=True)
        response = member.post(
            "/api/ask",
            json={
                "question": "What about the boiler pump?",
                "conversation": [
                    {"role": "user", "content": "Hello"},
                    {"role": "assistant", "content": "Hi"},
                ],
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertFalse(data["not_found"])
        self.assertEqual(data["model"], "test-model")
        self.assertIn("[I1]", data["answer"])
        self.assertIn("[C1]", data["answer"])
        self.assertNotIn("[I9]", data["answer"])
        self.assertNotIn("[E1]", data["answer"])
        self.assertEqual(
            data["sources"],
            [
                {"kind": "work_item", "id": self.item["id"], "title": "Alpha pump"},
                {"kind": "context", "id": ctx_id,
                 "title": "Boiler replacement decision"},
            ],
        )
        self.assertEqual(
            data["actions"],
            [
                {"type": "open_item", "id": self.item["id"]},
                {"type": "open_context", "id": ctx_id},
                {"type": "open_images", "id": self.item["id"]},
            ],
        )
        self.assertEqual(len(self.upstream.requests), 1)
        sent = self.upstream.requests[0]
        self.assertEqual(sent["path"], "/v1/chat/completions")
        self.assertEqual(sent["headers"]["authorization"], "Bearer test-key")
        payload = json.loads(sent["body"])
        self.assertEqual(payload["model"], "test-model")
        messages = payload["messages"]
        self.assertEqual(messages[1]["content"], "Hello")
        self.assertIn("Alpha pump", messages[-1]["content"])
        self.assertIn("Boiler replacement decision", messages[-1]["content"])
        self.assertNotIn("Racking inspection", messages[-1]["content"])

        # Any signed-in role can ask; anonymous is 401.
        viewer = member
        self.login(viewer, self.viewer)
        self.login(member, self.member)
        _, viewer_client = self._client(self.viewer, ai_local=True)
        self.assertEqual(
            viewer_client.post("/api/ask", json={"question": "boiler pump"}).status_code,
            200,
        )
        anonymous = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self.assertEqual(
            anonymous.post("/api/ask", json={"question": "boiler"}).status_code, 401
        )

    def test_ask_zero_matches_no_model_call_and_invalid_body(self) -> None:
        _, client = self._client(self.member, ai_local=True)
        zero = client.post("/api/ask", json={"question": "zxqvbn nonexistent"})
        self.assertEqual(zero.status_code, 200, zero.text)
        self.assertEqual(
            zero.json(),
            {
                "answer": ask.NOT_FOUND_ANSWER,
                "sources": [],
                "actions": [],
                "not_found": True,
                "model": None,
                "truncated": False,
            },
        )
        self.assertEqual(len(self.upstream.requests), 0)

        bad_bodies = [
            {},
            {"question": ""},
            {"question": "   "},
            {"question": 5},
            {"question": "x" * (ask.ASK_QUESTION_MAX + 1)},
            {"question": "ok", "conversation": "nope"},
            {"question": "ok", "conversation": [{"role": "system", "content": "x"}]},
            {"question": "ok", "conversation": [{"role": "user", "content": ""}]},
            {"question": "ok", "item_id": "wrk_missing"},
            {"question": "ok", "item_id": ""},
        ]
        for body in bad_bodies:
            with self.subTest(body=list(body)):
                response = client.post("/api/ask", json=body)
                self.assertEqual(response.status_code, 400, response.text)
        broken = client.post(
            "/api/ask", content="{", headers={"Content-Type": "application/json"}
        )
        self.assertEqual(broken.status_code, 400)

        # item_id puts the focused item into retrieval even for a short query.
        self.upstream.reply_ask(
            json.dumps({"answer": "Open [I1].", "citations": ["I1"], "actions": []})
        )
        focused = client.post(
            "/api/ask", json={"question": "status?", "item_id": self.other["id"]}
        )
        self.assertEqual(focused.status_code, 200, focused.text)
        self.assertEqual(
            focused.json()["sources"][0]["id"], self.other["id"]
        )

    def test_ask_uncited_answer_becomes_not_found(self) -> None:
        self.upstream.reply_ask(
            json.dumps({"answer": "The pump is fine.", "citations": [], "actions": []})
        )
        _, client = self._client(self.member, ai_local=True)
        response = client.post("/api/ask", json={"question": "boiler pump"})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["answer"], ask.NOT_FOUND_ANSWER)
        self.assertEqual(data["sources"], [])
        self.assertTrue(data["not_found"])

    def test_ask_unconfigured_upstream_errors_timeout_and_rate_limit(self) -> None:
        _, unconfigured = self._client(self.member, ai_local=False)
        response = unconfigured.post("/api/ask", json={"question": "boiler"})
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.json()["detail"], "Ask AI is not configured")

        self.upstream.reply_ask("oops", status=500)
        _, client = self._client(self.member, ai_local=True)
        error = client.post("/api/ask", json={"question": "boiler pump"})
        self.assertEqual(error.status_code, 502, error.text)

        self.upstream.reply_ask(
            json.dumps({"answer": "x [I1]", "citations": ["I1"]}), delay=0.8
        )
        timed_out = client.post("/api/ask", json={"question": "boiler pump"})
        self.assertEqual(timed_out.status_code, 504, timed_out.text)

        self.upstream.reply_ask(
            json.dumps({"answer": "x [I1]", "citations": ["I1"]})
        )
        app, limited = self._client(self.member, ai_local=True)
        app.state.ask_limiter = ask.RateLimiter(limit=2, window_s=60)
        for _ in range(2):
            self.assertEqual(
                limited.post("/api/ask", json={"question": "boiler pump"}).status_code,
                200,
            )
        blocked = limited.post("/api/ask", json={"question": "boiler pump"})
        self.assertEqual(blocked.status_code, 429, blocked.text)

    # -- stt ----------------------------------------------------------------

    def test_stt_proxy_valid_formats_no_storage_and_any_role(self) -> None:
        self.upstream.reply_stt("check the boiler")
        _, viewer = self._client(self.viewer, ai_local=False, stt_local=True)
        clip = wav_bytes(1.0)
        response = viewer.post(
            "/api/stt",
            files={"file": ("clip.wav", clip, "audio/wav")},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"text": "check the boiler"})
        sent = self.upstream.requests[-1]
        self.assertEqual(sent["path"], "/v1/audio/transcriptions")
        self.assertEqual(sent["headers"]["authorization"], "Bearer stt-key")
        self.assertIn(b"whisper-test", sent["body"])
        self.assertIn(b"audio.wav", sent["body"])
        self.assertIn(b"RIFF", sent["body"])

        webm = b"\x1aE\xdf\xa3" + b"0" * 32
        accepted = viewer.post(
            "/api/stt",
            files={"file": ("clip.webm", webm, "audio/webm;codecs=opus")},
        )
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertIn(b"audio.webm", self.upstream.requests[-1]["body"])
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) AS n FROM attachments"
            ).fetchone()["n"],
            0,
        )
        self.assertEqual(os.listdir(self.tmp), [])

    def test_stt_errors_limits_and_rate_limit(self) -> None:
        _, unconfigured = self._client(self.member, ai_local=False, stt_local=False)
        response = unconfigured.post(
            "/api/stt", files={"file": ("clip.wav", wav_bytes(1), "audio/wav")}
        )
        self.assertEqual(response.status_code, 503, response.text)

        self.upstream.reply_stt("ok")
        _, client = self._client(self.member, ai_local=False, stt_local=True)
        bad_type = client.post(
            "/api/stt", files={"file": ("clip.mp3", b"ID3data", "audio/mpeg")}
        )
        self.assertEqual(bad_type.status_code, 400, bad_type.text)
        empty = client.post(
            "/api/stt", files={"file": ("clip.wav", b"", "audio/wav")}
        )
        self.assertEqual(empty.status_code, 400, empty.text)
        malformed_wav = client.post(
            "/api/stt", files={"file": ("clip.wav", b"notwav", "audio/wav")}
        )
        self.assertEqual(malformed_wav.status_code, 400, malformed_wav.text)
        long_wav = client.post(
            "/api/stt",
            files={"file": ("clip.wav", wav_bytes(61.0), "audio/wav")},
        )
        self.assertEqual(long_wav.status_code, 400, long_wav.text)
        too_big = client.post(
            "/api/stt",
            files={
                "file": (
                    "clip.webm",
                    b"\x1aE\xdf\xa3" + b"0" * ask.STT_MAX_BYTES,
                    "audio/webm",
                )
            },
        )
        self.assertEqual(too_big.status_code, 413, too_big.text)

        self.upstream.reply_stt("x", status=500)
        upstream_error = client.post(
            "/api/stt", files={"file": ("clip.webm", b"webm", "audio/webm")}
        )
        self.assertEqual(upstream_error.status_code, 502, upstream_error.text)

        self.upstream.reply_stt("x", delay=0.8)
        timed_out = client.post(
            "/api/stt", files={"file": ("clip.webm", b"webm", "audio/webm")}
        )
        self.assertEqual(timed_out.status_code, 504, timed_out.text)

        self.upstream.reply_stt("ok")
        app, limited = self._client(self.member, ai_local=False, stt_local=True)
        app.state.stt_limiter = ask.RateLimiter(limit=2, window_s=60)
        for _ in range(2):
            ok = limited.post(
                "/api/stt", files={"file": ("clip.webm", b"webm", "audio/webm")}
            )
            self.assertEqual(ok.status_code, 200, ok.text)
        blocked = limited.post(
            "/api/stt", files={"file": ("clip.webm", b"webm", "audio/webm")}
        )
        self.assertEqual(blocked.status_code, 429, blocked.text)
