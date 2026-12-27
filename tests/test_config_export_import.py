"""Config export/import (work-data.config v1)."""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import date

from fastapi.testclient import TestClient

from backend.app import work
from backend.app.main import create_app

from .support import TEST_DATABASE_URL, DBTestCase

FIELDS = [
    {"key": "site", "label": "Site", "kind": "text", "required": True},
    {
        "key": "risk",
        "label": "Risk",
        "kind": "select",
        "required": False,
        "options": ["Low", "High"],
    },
    {
        "key": "hours",
        "label": "Hours",
        "kind": "number",
        "required": False,
        "unit": "h",
        "min": 0,
        "max": 24,
    },
]


class ConfigExportImportTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.app = create_app(database_url=TEST_DATABASE_URL)
        self.admin_person = self.add_person("adminp", "Admin Person")
        self.admin = self.add_user(
            "admin", role="admin", name="Admin", person_id=self.admin_person
        )
        self.manager = self.add_user("manager", role="manager", name="Manager")
        self.member = self.add_user("member", role="member", name="Member")
        self.viewer = self.add_user("viewer", role="viewer", name="Viewer")

    def _client(self, user: dict | None = None) -> TestClient:
        client = TestClient(self.app)
        if user is not None:
            self.login(client, user)
        return client

    def _doc(self) -> dict:
        return {
            "schema": "work-data.config",
            "version": 1,
            "company": {"name": "Company", "slug": "company"},
            "work_types": [
                {
                    "name": "Inspection",
                    "description": "Routine check",
                    "default_checklist": ["Look", "Check"],
                    "default_recurrence_days": 14,
                    "require_photo": True,
                    "require_signoff": True,
                    "fields": copy.deepcopy(FIELDS),
                }
            ],
            "recurrence_rules": [
                {
                    "type_name": "Inspection",
                    "title": "Weekly inspection",
                    "subject": "Inspect",
                    "details": "Check the site",
                    "interval_days": 7,
                    "checklist": ["Look", "Check"],
                }
            ],
        }

    def _import(self, client: TestClient, doc: object, **extra):
        body = {"config": doc}
        body.update(extra)
        return client.post("/api/admin/config-import", json=body)

    def _counts(self) -> tuple[int, int]:
        types = self.conn.execute("SELECT count(*) AS n FROM work_types").fetchone()
        rules = self.conn.execute(
            "SELECT count(*) AS n FROM recurrence_rules"
        ).fetchone()
        return types["n"], rules["n"]

    def test_export_shape_admin_only_and_no_secrets(self) -> None:
        work.create_type(
            self.conn,
            name="Inspection",
            description="Routine check",
            default_checklist=["Look", "Check"],
            default_recurrence_days=14,
            require_photo=True,
            require_signoff=True,
            fields=self._doc()["work_types"][0]["fields"],
        )
        type_row = self.conn.execute(
            "SELECT id FROM work_types WHERE name = 'Inspection'"
        ).fetchone()
        rule = work.create_rule(
            self.conn,
            {
                "type_id": type_row["id"],
                "title": "Weekly inspection",
                "subject": "Inspect",
                "details": "Check the site",
                "interval_days": 7,
                "next_due_on": date(2027, 1, 4),
                "checklist": ["Look", "Check"],
            },
        )
        admin = self._client(self.admin)
        res = admin.get("/api/admin/config-export")
        self.assertEqual(res.status_code, 200, res.text)
        cd = res.headers.get("content-disposition", "")
        self.assertIn("attachment", cd)
        self.assertIn("work-data-company.config.json", cd)
        self.assertIn("application/json", res.headers.get("content-type", ""))
        doc = res.json()
        self.assertEqual(
            set(doc),
            {
                "schema",
                "version",
                "company",
                "work_types",
                "recurrence_rules",
                "checksum",
            },
        )
        self.assertEqual(doc["schema"], "work-data.config")
        self.assertEqual(doc["version"], 1)
        self.assertEqual(doc["company"], {"name": "Company", "slug": "company"})
        self.assertEqual(len(doc["work_types"]), 1)
        self.assertEqual(len(doc["recurrence_rules"]), 1)
        exported_type = doc["work_types"][0]
        self.assertEqual(
            set(exported_type),
            {
                "name",
                "description",
                "default_checklist",
                "default_recurrence_days",
                "require_photo",
                "require_signoff",
                "fields",
            },
        )
        self.assertEqual(exported_type["name"], "Inspection")
        self.assertEqual(exported_type["description"], "Routine check")
        self.assertEqual(exported_type["default_checklist"], ["Look", "Check"])
        self.assertEqual(exported_type["default_recurrence_days"], 14)
        self.assertIs(exported_type["require_photo"], True)
        self.assertIs(exported_type["require_signoff"], True)
        self.assertEqual(exported_type["fields"], FIELDS)
        exported_rule = doc["recurrence_rules"][0]
        self.assertEqual(
            set(exported_rule),
            {
                "type_name",
                "title",
                "subject",
                "details",
                "interval_days",
                "checklist",
            },
        )
        self.assertEqual(exported_rule["type_name"], "Inspection")
        self.assertEqual(exported_rule["title"], rule["title"])
        self.assertEqual(exported_rule["interval_days"], 7)
        self.assertEqual(exported_rule["checklist"], ["Look", "Check"])
        body = {key: value for key, value in doc.items() if key != "checksum"}
        canonical = json.dumps(
            body, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        self.assertEqual(
            doc["checksum"], hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        )
        text = json.dumps(doc)
        for forbidden in (
            '"id"',
            '"id_',
            "password",
            "scrypt",
            "token",
            "sessions",
            "users",
            "people",
            "teams",
            "owner_id",
            "type_id",
            "next_due_on",
        ):
            self.assertNotIn(forbidden, text)
        for user in (self.manager, self.member, self.viewer):
            client = self._client(user)
            self.assertEqual(client.get("/api/admin/config-export").status_code, 403)
            self.assertEqual(self._import(client, self._doc()).status_code, 403)
        self.assertEqual(
            self._client().get("/api/admin/config-export").status_code, 401
        )
        self.assertEqual(self._client().post(
            "/api/admin/config-import", json={"config": self._doc()}
        ).status_code, 401)
        self.assertEqual(self._counts(), (1, 1))

    def test_validation_rejects_bad_documents_without_writes(self) -> None:
        admin = self._client(self.admin)
        base = self._doc()
        cases: list[object] = []

        def mutate(fn):
            doc = copy.deepcopy(base)
            fn(doc)
            return doc

        cases.extend(
            [
                [],
                "nope",
                {},
                mutate(lambda d: d.pop("schema")),
                mutate(lambda d: d.update(schema="work-data.other")),
                mutate(lambda d: d.pop("version")),
                mutate(lambda d: d.update(version=2)),
                mutate(lambda d: d.update(version=True)),
                mutate(lambda d: d.update(extra=1)),
                mutate(lambda d: d.pop("company")),
                mutate(lambda d: d.update(company={"name": "Company"})),
                mutate(lambda d: d.update(company={"name": "C", "slug": "c", "x": 1})),
                mutate(lambda d: d.update(work_types="x")),
                mutate(lambda d: d.update(work_types=[])),
                mutate(lambda d: d.update(checksum=123)),
                mutate(lambda d: d["work_types"][0].update(extra=True)),
                mutate(lambda d: d["work_types"][0].pop("name")),
                mutate(lambda d: d["work_types"][0].update(name=" ")),
                mutate(lambda d: d["work_types"][0].update(name="x" * 81)),
                mutate(lambda d: d["work_types"][0].update(require_photo="yes")),
                mutate(lambda d: d["work_types"][0].update(require_signoff=1)),
                mutate(lambda d: d["work_types"][0].update(default_recurrence_days=0)),
                mutate(lambda d: d["work_types"][0].update(default_recurrence_days=True)),
                mutate(lambda d: d["work_types"][0].update(default_checklist="x")),
                mutate(lambda d: d["work_types"][0]["fields"].append(
                    {"key": "Bad Key", "label": "Bad", "kind": "text"}
                )),
                mutate(lambda d: d["work_types"][0]["fields"].append(
                    {"key": "other", "label": "Other", "kind": "text", "min": 1}
                )),
                mutate(lambda d: d["work_types"].append(
                    copy.deepcopy(d["work_types"][0])
                )),
                mutate(lambda d: d.update(recurrence_rules="x")),
                mutate(lambda d: d["recurrence_rules"][0].update(extra=1)),
                mutate(lambda d: d["recurrence_rules"][0].pop("type_name")),
                mutate(lambda d: d["recurrence_rules"][0].update(title="")),
                mutate(lambda d: d["recurrence_rules"][0].update(interval_days=0)),
                mutate(lambda d: d["recurrence_rules"][0].update(interval_days="7")),
                mutate(lambda d: d["recurrence_rules"][0].update(interval_days=True)),
                mutate(lambda d: d["recurrence_rules"][0].update(type_name="Missing")),
                mutate(lambda d: d["recurrence_rules"].append(
                    copy.deepcopy(d["recurrence_rules"][0])
                )),
                mutate(lambda d: d["recurrence_rules"][0].update(checklist="x")),
            ]
        )
        for case in cases:
            for dry_run in (True, False):
                res = self._import(admin, case, dry_run=dry_run)
                self.assertEqual(res.status_code, 400, (case, res.text))
        self.assertEqual(self._import(admin, base, dry_run="yes").status_code, 400)
        self.assertEqual(admin.post("/api/admin/config-import", json={}).status_code, 400)
        self.assertEqual(self._counts(), (0, 0))

    def test_preview_apply_and_idempotent_reimport_with_items_untouched(self) -> None:
        existing_type = work.create_type(
            self.conn,
            name="Inspection",
            description="Routine check",
            default_checklist=["Look", "Check"],
            default_recurrence_days=14,
            require_photo=True,
            require_signoff=True,
            fields=self._doc()["work_types"][0]["fields"],
        )
        work.create_rule(
            self.conn,
            {
                "type_id": existing_type["id"],
                "title": "Weekly inspection",
                "subject": "Inspect",
                "details": "Check the site",
                "interval_days": 7,
                "next_due_on": date(2027, 1, 4),
                "checklist": ["Look", "Check"],
            },
        )
        item = work.create_item(
            self.conn,
            {
                "type_id": existing_type["id"],
                "title": "Boiler check",
                "field_values": {"site": "Roof", "risk": "High", "hours": 2},
            },
        )
        before_item = work.get_item(self.conn, item["id"])
        doc = self._doc()
        doc["work_types"].append(
            {
                "name": "Repair",
                "description": "Fix it",
                "default_checklist": ["Part"],
                "default_recurrence_days": None,
                "require_photo": False,
                "require_signoff": False,
                "fields": [
                    {"key": "note", "label": "Note", "kind": "textarea", "required": False}
                ],
            }
        )
        doc["recurrence_rules"].append(
            {
                "type_name": "Repair",
                "title": "Monthly repair",
                "subject": "Repair",
                "details": "",
                "interval_days": 30,
                "checklist": ["Part", "Test"],
            }
        )
        admin = self._client(self.admin)
        self.assertEqual(self._counts(), (1, 1))

        preview = self._import(admin, doc, dry_run=True)
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertIs(body["ok"], True)
        self.assertIs(body["dry_run"], True)
        self.assertEqual(body["conflicts"], [])
        self.assertEqual(
            body["counts"],
            {
                "types_create": 1,
                "types_existing": 1,
                "rules_create": 1,
                "rules_existing": 1,
            },
        )
        self.assertEqual(self._counts(), (1, 1))

        applied = self._import(admin, doc, dry_run=False)
        self.assertEqual(applied.status_code, 200, applied.text)
        applied_body = applied.json()
        self.assertIs(applied_body["ok"], True)
        self.assertEqual(applied_body["counts"], body["counts"])
        self.assertEqual(applied_body["conflicts"], [])
        self.assertEqual(self._counts(), (2, 2))
        types = admin.get("/api/types").json()["types"]
        repair = next(t for t in types if t["name"] == "Repair")
        self.assertEqual(repair["description"], "Fix it")
        self.assertEqual(repair["default_checklist"], ["Part"])
        self.assertIsNone(repair["default_recurrence_days"])
        self.assertIs(repair["require_photo"], False)
        self.assertIs(repair["require_signoff"], False)
        self.assertEqual(
            repair["fields"],
            [{"key": "note", "label": "Note", "kind": "textarea", "required": False}],
        )
        rules = admin.get("/api/recurrences").json()["rules"]
        created_rule = next(r for r in rules if r["title"] == "Monthly repair")
        self.assertEqual(created_rule["type_name"], "Repair")
        self.assertEqual(created_rule["subject"], "Repair")
        self.assertEqual(created_rule["interval_days"], 30)
        self.assertEqual(created_rule["checklist"], ["Part", "Test"])
        self.assertIs(created_rule["active"], True)
        self.assertEqual(created_rule["next_due_on"], date.today().isoformat())
        self.assertIsNone(created_rule["owner_id"])
        self.assertIsNone(created_rule["asset_id"])

        after_item = work.get_item(self.conn, item["id"])
        self.assertEqual(after_item, before_item)
        self.assertEqual(after_item["fields"], before_item["fields"])

        again_preview = self._import(admin, doc, dry_run=True).json()
        self.assertEqual(
            again_preview["counts"],
            {
                "types_create": 0,
                "types_existing": 2,
                "rules_create": 0,
                "rules_existing": 2,
            },
        )
        again = self._import(admin, doc)
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["counts"], again_preview["counts"])
        self.assertEqual(self._counts(), (2, 2))

    def test_conflicts_return_409_or_preview_without_any_writes(self) -> None:
        existing_type = work.create_type(
            self.conn,
            name="Inspection",
            description="Different description",
            default_checklist=["Look", "Check"],
            default_recurrence_days=14,
            require_photo=True,
            require_signoff=True,
            fields=self._doc()["work_types"][0]["fields"],
        )
        admin = self._client(self.admin)
        doc = self._doc()
        doc["work_types"].append(
            {
                "name": "New Type",
                "description": "",
                "default_checklist": [],
                "default_recurrence_days": None,
                "require_photo": False,
                "require_signoff": False,
                "fields": [],
            }
        )
        preview = self._import(admin, doc, dry_run=True)
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertIs(body["ok"], False)
        self.assertEqual(len(body["conflicts"]), 1)
        self.assertEqual(body["conflicts"][0]["kind"], "work_type")
        self.assertEqual(body["conflicts"][0]["name"], "Inspection")
        self.assertTrue(body["conflicts"][0]["reason"])
        self.assertEqual(body["counts"]["types_create"], 1)
        self.assertEqual(body["counts"]["rules_create"], 1)
        self.assertEqual(self._counts(), (1, 0))

        res = self._import(admin, doc, dry_run=False)
        self.assertEqual(res.status_code, 409, res.text)
        self.assertIn("Inspection", res.json()["detail"])
        self.assertEqual(self._counts(), (1, 0))

        # Rule conflict after identical type: new type from same doc not created.
        work.create_rule(
            self.conn,
            {
                "type_id": existing_type["id"],
                "title": "Weekly inspection",
                "subject": "Inspect",
                "details": "Check the site",
                "interval_days": 30,
                "next_due_on": date(2027, 1, 4),
                "checklist": ["Look", "Check"],
            },
        )
        rule_doc = self._doc()
        rule_doc["work_types"][0]["description"] = "Different description"
        preview = self._import(admin, rule_doc, dry_run=True).json()
        kinds = {item["kind"] for item in preview["conflicts"]}
        self.assertEqual(kinds, {"recurrence_rule"})
        self.assertEqual(preview["counts"]["types_create"], 0)
        self.assertEqual(preview["counts"]["rules_create"], 0)
        res = self._import(admin, rule_doc, dry_run=False)
        self.assertEqual(res.status_code, 409)
        self.assertEqual(self._counts(), (1, 1))

        # Only the rule differs (type identical).
        self.conn.execute(
            "UPDATE work_types SET description = %s WHERE id = %s",
            ("Routine check", existing_type["id"]),
        )
        preview = self._import(admin, self._doc(), dry_run=True).json()
        self.assertIs(preview["ok"], False)
        self.assertEqual(
            [item["kind"] for item in preview["conflicts"]], ["recurrence_rule"]
        )
        res = self._import(admin, self._doc(), dry_run=False)
        self.assertEqual(res.status_code, 409)
        self.assertEqual(self._counts(), (1, 1))
