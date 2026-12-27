"""Checklist steps: completion gate, toggles, closed items and reopen."""

from __future__ import annotations

from backend.app import work

from .support import DBTestCase


class ChecklistTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.owner = self.add_person("user1", "User 1", "Site Manager")
        self.actor = self.add_person("user2", "User 2", "Maintenance Lead")
        self.type = self.add_type(
            "Inspection", default_checklist=["Check condition", "Record readings"]
        )
        self.item = self.make_item(self.type["id"], "Weekly check", owner_id=self.owner)
        self.item_id = self.item["id"]

    def step_ids(self) -> list[str]:
        return [step["id"] for step in work.get_item(self.conn, self.item_id)["steps"]]

    def test_default_checklist_copied_in_order(self) -> None:
        steps = self.item["steps"]
        self.assertEqual(
            [step["label"] for step in steps],
            ["Check condition", "Record readings"],
        )
        self.assertEqual([step["position"] for step in steps], [1, 2])
        self.assertFalse(any(step["done"] for step in steps))
        self.assertEqual(self.item["steps_total"], 2)
        self.assertEqual(self.item["steps_done"], 0)

    def test_completion_gated_until_all_steps_done(self) -> None:
        with self.assertRaises(work.ChecklistIncomplete) as ctx:
            work.transition(self.conn, self.item_id, "complete", actor_id=self.owner)
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertIn("Check condition", str(ctx.exception))
        self.assertIn("Record readings", str(ctx.exception))

        first, second = self.step_ids()
        one_done = work.set_step(
            self.conn, self.item_id, first, True, actor_id=self.owner
        )
        self.assertEqual(one_done["steps_done"], 1)
        self.assertEqual(one_done["steps_total"], 2)
        step = one_done["steps"][0]
        self.assertTrue(step["done"])
        self.assertEqual(step["done_by"], self.owner)
        self.assertEqual(step["done_by_name"], "User 1")
        self.assertIsNotNone(step["done_at"])
        self.assertEqual(one_done["events"][0]["action"], "step_checked")
        self.assertEqual(
            one_done["events"][0]["detail"], {"step": "Check condition"}
        )

        with self.assertRaises(work.ChecklistIncomplete) as ctx:
            work.transition(self.conn, self.item_id, "complete", actor_id=self.owner)
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertIn("Record readings", str(ctx.exception))
        self.assertNotIn("Check condition", str(ctx.exception))

        work.set_step(self.conn, self.item_id, second, True, actor_id=self.owner)
        done = work.transition(
            self.conn,
            self.item_id,
            "complete",
            actor_id=self.actor,
            proof_note="All clear",
        )
        self.assertEqual(done["state"], "done")
        self.assertEqual(done["steps_done"], 2)
        self.assertEqual(done["proof_note"], "All clear")
        self.assertEqual(done["completed_by"], self.actor)
        self.assertEqual(done["events"][0]["action"], "completed")
        self.assertEqual(done["events"][0]["actor_id"], self.actor)

    def test_uncheck_clears_done_fields_and_logs_event(self) -> None:
        first = self.step_ids()[0]
        work.set_step(self.conn, self.item_id, first, True, actor_id=self.owner)
        # Toggling to the same value is a no-op with no extra event.
        same = work.set_step(self.conn, self.item_id, first, True, actor_id=self.actor)
        self.assertEqual(
            [e["action"] for e in same["events"]].count("step_checked"), 1
        )
        unchecked = work.set_step(
            self.conn, self.item_id, first, False, actor_id=self.actor
        )
        step = unchecked["steps"][0]
        self.assertFalse(step["done"])
        self.assertIsNone(step["done_at"])
        self.assertIsNone(step["done_by"])
        self.assertEqual(unchecked["events"][0]["action"], "step_unchecked")
        self.assertEqual(unchecked["events"][0]["actor_id"], self.actor)
        self.assertEqual(unchecked["events"][0]["detail"], {"step": "Check condition"})

    def test_closed_items_reject_checklist_toggles(self) -> None:
        first = self.step_ids()[0]
        # Cancelled item rejects toggles.
        work.transition(self.conn, self.item_id, "cancel", reason="Duplicate")
        with self.assertRaises(work.InvalidTransition) as ctx:
            work.set_step(self.conn, self.item_id, first, True)
        self.assertEqual(ctx.exception.status_code, 409)

        # Done item (from a second item with all steps ticked) rejects toggles.
        other = self.make_item(self.type["id"], "Second item")
        for step in other["steps"]:
            work.set_step(self.conn, other["id"], step["id"], True)
        work.transition(self.conn, other["id"], "complete", proof_note="OK")
        with self.assertRaises(work.InvalidTransition) as ctx:
            work.set_step(self.conn, other["id"], other["steps"][0]["id"], False)
        self.assertEqual(ctx.exception.status_code, 409)
        after = work.get_item(self.conn, other["id"])
        self.assertEqual(after["state"], "done")
        self.assertEqual(after["steps_done"], 2)

    def test_reopen_keeps_ticks_and_history_and_allows_toggles_again(self) -> None:
        steps = self.step_ids()
        for step_id in steps:
            work.set_step(self.conn, self.item_id, step_id, True, actor_id=self.owner)
        work.transition(self.conn, self.item_id, "complete", proof_note="Done")
        reopened = work.transition(self.conn, self.item_id, "reopen", actor_id=self.actor)
        self.assertEqual(reopened["state"], "open")
        self.assertEqual(reopened["steps_done"], 2)
        self.assertTrue(all(step["done"] for step in reopened["steps"]))
        actions = [event["action"] for event in reopened["events"]]
        # History is kept: newest reopen first, then complete, ticks and created.
        self.assertEqual(actions[0], "reopened")
        self.assertEqual(actions[1], "completed")
        self.assertEqual(actions.count("step_checked"), 2)
        self.assertEqual(actions[-1], "created")

        # Toggling works again after reopen and logs a new event.
        toggled = work.set_step(
            self.conn, self.item_id, steps[0], False, actor_id=self.actor
        )
        self.assertEqual(toggled["steps_done"], 1)
        self.assertEqual(toggled["events"][0]["action"], "step_unchecked")

    def test_unknown_step_rejected(self) -> None:
        with self.assertRaises(work.NotFound) as ctx:
            work.set_step(self.conn, self.item_id, "stp_missing", True)
        self.assertEqual(ctx.exception.status_code, 404)

    def test_explicit_checklist_overrides_type_default(self) -> None:
        item = self.make_item(
            self.type["id"], "Custom steps", checklist=["Only step", "  ", "Second"]
        )
        self.assertEqual(
            [step["label"] for step in item["steps"]], ["Only step", "Second"]
        )

    def test_events_newest_first_on_detail(self) -> None:
        first = self.step_ids()[0]
        work.set_step(self.conn, self.item_id, first, True, actor_id=self.owner)
        work.transition(self.conn, self.item_id, "start", actor_id=self.owner)
        detail = work.get_item(self.conn, self.item_id)
        self.assertEqual(
            [event["action"] for event in detail["events"]],
            ["started", "step_checked", "created"],
        )
        self.assertEqual(
            [event["seq"] for event in detail["events"]],
            sorted((event["seq"] for event in detail["events"]), reverse=True),
        )
