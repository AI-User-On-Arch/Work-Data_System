"""img slice step 1: require_photo flag, item attachment metadata, photo gate."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from backend.app import work
from backend.app.main import create_app

from .support import TEST_DATABASE_URL, DBTestCase


class PhotoFlagAndGateTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self.admin = self.add_user("admin", role="admin")
        self.login(self.client, self.admin)

    def add_attachment(self, item_id: str, *, step_id: str | None = None) -> str:
        existing = work.get_item(self.conn, item_id)["attachments"]
        attachment_id = f"att_{item_id[-6:]}_{len(existing)}"
        self.conn.execute(
            """
            INSERT INTO attachments
                (id, item_id, step_id, filename, stored_name, mime, size_bytes,
                 caption, uploaded_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                attachment_id,
                item_id,
                step_id,
                "photo.jpg",
                attachment_id + ".jpg",
                "image/jpeg",
                1234,
                "Proof",
                self.admin["id"],
            ),
        )
        return attachment_id

    def test_type_create_exposes_require_photo_and_item_json(self) -> None:
        default = self.client.post("/api/types", json={"name": "Task"})
        self.assertEqual(default.status_code, 201)
        self.assertFalse(default.json()["require_photo"])

        flagged = self.client.post(
            "/api/types", json={"name": "Safety", "require_photo": True}
        )
        self.assertEqual(flagged.status_code, 201)
        self.assertTrue(flagged.json()["require_photo"])

        listed = {
            row["name"]: row for row in self.client.get("/api/types").json()["types"]
        }
        self.assertFalse(listed["Task"]["require_photo"])
        self.assertTrue(listed["Safety"]["require_photo"])

        item = self.client.post(
            "/api/items",
            json={"type_id": flagged.json()["id"], "title": "Check valve"},
        ).json()
        self.assertTrue(item["require_photo"])
        self.assertEqual(item["attachments"], [])

    def test_complete_requires_photo_when_type_flag_set(self) -> None:
        flagged = self.add_type("Safety", require_photo=True)
        plain = self.add_type("Task")
        item = self.make_item(flagged["id"], "Check valve", checklist=["Check"])
        plain_item = self.make_item(plain["id"], "Plain task")

        for step in item["steps"]:
            work.set_step(self.conn, item["id"], step["id"], True)

        with self.assertRaises(work.PhotoRequired) as ctx:
            work.transition(self.conn, item["id"], "complete")
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(
            str(ctx.exception), "A photo is required to complete this work"
        )
        response = self.client.post(
            f"/api/items/{item['id']}/transition", json={"action": "complete"}
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json(), {"detail": "A photo is required to complete this work"}
        )

        self.add_attachment(item["id"], step_id=item["steps"][0]["id"])
        done = work.transition(self.conn, item["id"], "complete")
        self.assertEqual(done["state"], "done")

        # Types without the flag still complete without any photo.
        self.assertEqual(
            work.transition(self.conn, plain_item["id"], "complete")["state"], "done"
        )

    def test_item_attachments_metadata_without_storage_fields(self) -> None:
        type_row = self.add_type("Task")
        item = self.make_item(type_row["id"], "Check pump", checklist=["Check"])
        attachment_id = self.add_attachment(
            item["id"], step_id=item["steps"][0]["id"]
        )

        loaded = work.get_item(self.conn, item["id"])
        self.assertEqual(len(loaded["attachments"]), 1)
        meta = loaded["attachments"][0]
        self.assertEqual(
            set(meta),
            {
                "id",
                "filename",
                "mime",
                "size_bytes",
                "caption",
                "step_id",
                "uploaded_by_name",
                "created_at",
            },
        )
        self.assertEqual(meta["id"], attachment_id)
        self.assertEqual(meta["filename"], "photo.jpg")
        self.assertEqual(meta["mime"], "image/jpeg")
        self.assertEqual(meta["size_bytes"], 1234)
        self.assertEqual(meta["caption"], "Proof")
        self.assertEqual(meta["step_id"], item["steps"][0]["id"])
        self.assertEqual(meta["uploaded_by_name"], "Admin")
        self.assertNotIn(attachment_id + ".jpg", str(loaded))
        listed = work.list_items(self.conn)
        self.assertTrue(listed["items"][0]["require_photo"] is False)


PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


class AttachmentApiTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="work-data-att-"))
        self._old_dir = os.environ.get("ATTACHMENTS_DIR")
        os.environ["ATTACHMENTS_DIR"] = str(self.tmp)
        self.client = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self.admin = self.add_user("admin", role="admin")
        self.login(self.client, self.admin)
        self.type_row = self.add_type("Task")
        self.item = self.make_item(
            self.type_row["id"], "Pump photo", checklist=["Inspect"]
        )

    def tearDown(self) -> None:
        if self._old_dir is None:
            os.environ.pop("ATTACHMENTS_DIR", None)
        else:
            os.environ["ATTACHMENTS_DIR"] = self._old_dir
        shutil.rmtree(self.tmp, ignore_errors=True)
        super().tearDown()

    def upload(
        self,
        client: TestClient | None = None,
        item_id: str | None = None,
        *,
        content: bytes = PNG_BYTES,
        filename: str = "photo.png",
        mime: str = "image/png",
        data: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ):
        return (client or self.client).post(
            f"/api/items/{item_id or self.item['id']}/attachments",
            files={"file": (filename, content, mime)},
            data=data or {},
            headers=headers or {},
        )

    def events(self, item_id: str, action: str) -> list[dict[str, Any]]:
        return [
            row
            for row in work.get_item(self.conn, item_id)["events"]
            if row["action"] == action
        ]

    def test_upload_read_delete_round_trip(self) -> None:
        step_id = self.item["steps"][0]["id"]
        res = self.upload(
            data={"caption": "Proof", "step_id": step_id},
            filename="../../etc/passwd.png",
        )
        self.assertEqual(res.status_code, 201, res.text)
        meta = res.json()
        self.assertEqual(
            set(meta),
            {
                "id",
                "filename",
                "mime",
                "size_bytes",
                "caption",
                "step_id",
                "uploaded_by_name",
                "created_at",
            },
        )
        self.assertEqual(meta["filename"], "passwd.png")
        self.assertEqual(meta["mime"], "image/png")
        self.assertEqual(meta["size_bytes"], len(PNG_BYTES))
        self.assertEqual(meta["caption"], "Proof")
        self.assertEqual(meta["step_id"], step_id)
        self.assertEqual(meta["uploaded_by_name"], "Admin")
        self.assertNotIn("stored", str(meta))

        stored = list(self.tmp.iterdir())
        self.assertEqual(len(stored), 1)
        self.assertTrue(stored[0].name.endswith(".png"))
        self.assertNotIn("passwd", stored[0].name)

        loaded = work.get_item(self.conn, self.item["id"])
        self.assertEqual([a["id"] for a in loaded["attachments"]], [meta["id"]])
        added = self.events(self.item["id"], "attachment_added")
        self.assertEqual(len(added), 1)
        self.assertEqual(added[0]["actor_label"], "Admin")
        self.assertEqual(
            added[0]["detail"]["attachment_id"], meta["id"]
        )

        file_res = self.client.get(f"/api/attachments/{meta['id']}/file")
        self.assertEqual(file_res.status_code, 200)
        self.assertEqual(file_res.content, PNG_BYTES)
        self.assertEqual(file_res.headers["content-type"], "image/png")
        self.assertEqual(file_res.headers["x-content-type-options"], "nosniff")
        self.assertIn("no-cache", file_res.headers["cache-control"])
        self.assertIn("private", file_res.headers["cache-control"])

        viewer = self.add_user("viewer", role="viewer")
        viewer_client = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self.login(viewer_client, viewer)
        self.assertEqual(
            viewer_client.get(f"/api/attachments/{meta['id']}/file").status_code,
            200,
        )

        deleted = self.client.delete(f"/api/attachments/{meta['id']}")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(deleted.json(), {"ok": True})
        self.assertFalse(stored[0].exists())
        self.assertEqual(
            self.client.get(f"/api/attachments/{meta['id']}/file").status_code, 404
        )
        self.assertEqual(
            self.client.delete(f"/api/attachments/{meta['id']}").status_code, 404
        )
        removed = self.events(self.item["id"], "attachment_removed")
        self.assertEqual(len(removed), 1)
        self.assertEqual(removed[0]["detail"]["attachment_id"], meta["id"])
        self.assertEqual(
            work.get_item(self.conn, self.item["id"])["attachments"], []
        )

    def test_roles_and_member_upload(self) -> None:
        member = self.add_user("member", role="member")
        member_client = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self.login(member_client, member)
        res = self.upload(member_client)
        self.assertEqual(res.status_code, 201, res.text)
        attachment_id = res.json()["id"]
        self.assertEqual(res.json()["uploaded_by_name"], "Member")

        ok = self.client.delete(f"/api/attachments/{attachment_id}")
        self.assertEqual(ok.status_code, 200)
        res = self.upload(member_client)
        attachment_id = res.json()["id"]

        viewer = self.add_user("viewer", role="viewer")
        viewer_client = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self.login(viewer_client, viewer)
        self.assertEqual(self.upload(viewer_client).status_code, 403)
        self.assertEqual(
            viewer_client.delete(f"/api/attachments/{attachment_id}").status_code,
            403,
        )
        self.assertEqual(
            viewer_client.get(f"/api/attachments/{attachment_id}/file").status_code,
            200,
        )

    def test_validation_errors(self) -> None:
        too_big = b"\x89PNG\r\n\x1a\n" + b"\x00" * (10 * 1024 * 1024)
        res = self.upload(content=too_big)
        self.assertEqual(res.status_code, 413)
        self.assertEqual(res.json(), {"detail": "file is too large (max 10 MB)"})

        bad_label = self.upload(content=b"hello", filename="a.txt", mime="text/plain")
        self.assertEqual(bad_label.status_code, 400)
        self.assertIn("unsupported image type", bad_label.json()["detail"])

        bad_magic = self.upload(content=b"not a png", mime="image/png")
        self.assertEqual(bad_magic.status_code, 400)
        self.assertIn("content does not match", bad_magic.json()["detail"])

        other = self.make_item(
            self.type_row["id"], "Other", checklist=["Inspect"]
        )
        res = self.upload(data={"step_id": other["steps"][0]["id"]})
        self.assertEqual(res.status_code, 400)
        self.assertEqual(
            res.json(), {"detail": "step_id does not belong to this item"}
        )

        res = self.client.post(
            f"/api/items/{self.item['id']}/attachments",
            json={"file": "x"},
        )
        self.assertEqual(res.status_code, 400)
        res = self.upload(headers={"origin": "http://evil.example"})
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.json(), {"detail": "invalid origin"})

        self.assertEqual(
            self.upload(item_id="missing-item").status_code, 404
        )

    def test_ten_photo_limit(self) -> None:
        for _ in range(10):
            self.assertEqual(self.upload().status_code, 201)
        res = self.upload()
        self.assertEqual(res.status_code, 409)
        self.assertIn("10 photos", res.json()["detail"])
        self.assertEqual(len(list(self.tmp.iterdir())), 10)

    def test_closed_item_rejects_upload_and_delete(self) -> None:
        res = self.upload()
        attachment_id = res.json()["id"]
        step_id = self.item["steps"][0]["id"]
        self.client.post(
            f"/api/items/{self.item['id']}/steps/{step_id}", json={"done": True}
        )
        done = self.client.post(
            f"/api/items/{self.item['id']}/transition", json={"action": "complete"}
        )
        self.assertEqual(done.status_code, 200, done.text)
        self.assertEqual(self.upload().status_code, 409)
        self.assertEqual(
            self.client.delete(f"/api/attachments/{attachment_id}").status_code, 409
        )

    def test_require_photo_gate_with_uploaded_photo(self) -> None:
        photo_type = self.add_type("PhotoTask", require_photo=True)
        item = self.make_item(photo_type["id"], "Photo gate", checklist=["Step"])
        work.set_step(self.conn, item["id"], item["steps"][0]["id"], True)
        with self.assertRaises(work.PhotoRequired):
            work.transition(self.conn, item["id"], "complete")
        self.assertEqual(self.upload(item_id=item["id"]).status_code, 201)
        self.assertEqual(
            work.transition(self.conn, item["id"], "complete")["state"], "done"
        )

    def test_config_reports_attachment_limits(self) -> None:
        cfg = self.client.get("/api/config").json()
        self.assertEqual(cfg["attachment_max_bytes"], 10 * 1024 * 1024)
        self.assertEqual(cfg["attachment_max_per_item"], 10)
