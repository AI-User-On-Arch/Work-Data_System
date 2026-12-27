"""State machine transitions: valid paths plus invalid -> 409."""

from __future__ import annotations

from backend.app import work

from .support import DBTestCase


class StateMachineTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.owner = self.add_person("user1", "User 1", "Site Manager")
        self.actor = self.add_person("user2", "User 2", "Maintenance Lead")
        self.type = self.add_type("Task")

    def make_open(self, title: str = "Check pump") -> dict:
        return self.make_item(self.type["id"], title, owner_id=self.owner)

    def test_start_block_resume_complete_flow(self) -> None:
        item_id = self.make_open()["id"]

        started = work.transition(self.conn, item_id, "start", actor_id=self.owner)
        self.assertEqual(started["state"], "in_progress")
        self.assertIsNotNone(started["started_at"])
        self.assertEqual(started["events"][0]["action"], "started")
        self.assertEqual(started["events"][0]["actor_id"], self.owner)
        self.assertEqual(started["events"][0]["actor_label"], "User 1")
        self.assertEqual(
            started["events"][0]["detail"], {"from": "open", "to": "in_progress"}
        )
        started_at = started["started_at"]

        blocked = work.transition(
            self.conn, item_id, "block", actor_id=self.owner, reason="Waiting for parts"
        )
        self.assertEqual(blocked["state"], "blocked")
        self.assertEqual(blocked["blocked_reason"], "Waiting for parts")
        self.assertEqual(blocked["events"][0]["action"], "blocked")
        self.assertEqual(
            blocked["events"][0]["detail"],
            {"from": "in_progress", "to": "blocked", "reason": "Waiting for parts"},
        )

        resumed = work.transition(self.conn, item_id, "resume", actor_id=self.owner)
        self.assertEqual(resumed["state"], "in_progress")
        self.assertEqual(resumed["blocked_reason"], "")
        self.assertEqual(resumed["started_at"], started_at)
        self.assertEqual(resumed["events"][0]["action"], "resumed")

        completed = work.transition(
            self.conn,
            item_id,
            "complete",
            actor_id=self.owner,
            proof_note="  Pump checked OK  ",
        )
        self.assertEqual(completed["state"], "done")
        self.assertIsNotNone(completed["completed_at"])
        self.assertEqual(completed["completed_by"], self.owner)
        self.assertEqual(completed["completed_by_name"], "User 1")
        self.assertEqual(completed["proof_note"], "Pump checked OK")
        event = completed["events"][0]
        self.assertEqual(event["action"], "completed")
        self.assertEqual(
            event["detail"],
            {
                "from": "in_progress",
                "to": "done",
                "proof_note": "Pump checked OK",
            },
        )

    def test_complete_directly_from_open(self) -> None:
        item_id = self.make_open()["id"]
        done = work.transition(
            self.conn, item_id, "complete", actor_id=self.owner, proof_note="Done"
        )
        self.assertEqual(done["state"], "done")
        self.assertEqual(done["proof_note"], "Done")
        self.assertEqual(done["events"][0]["detail"]["from"], "open")

    def test_cancel_from_each_open_state_with_reason(self) -> None:
        # from open
        open_id = self.make_open("Cancel open")["id"]
        cancelled = work.transition(
            self.conn, open_id, "cancel", reason="Duplicate request"
        )
        self.assertEqual(cancelled["state"], "cancelled")
        self.assertEqual(
            cancelled["events"][0]["detail"],
            {"from": "open", "to": "cancelled", "reason": "Duplicate request"},
        )
        self.assertEqual(cancelled["events"][0]["actor_label"], "System")

        # from in_progress
        prog_id = self.make_open("Cancel in progress")["id"]
        work.transition(self.conn, prog_id, "start")
        self.assertEqual(
            work.transition(self.conn, prog_id, "cancel")["state"], "cancelled"
        )

        # from blocked, no reason -> no reason key
        blocked_id = self.make_open("Cancel blocked")["id"]
        work.transition(self.conn, blocked_id, "start")
        work.transition(self.conn, blocked_id, "block", reason="Hold")
        cancelled_blocked = work.transition(self.conn, blocked_id, "cancel")
        self.assertEqual(cancelled_blocked["state"], "cancelled")
        self.assertEqual(
            cancelled_blocked["events"][0]["detail"],
            {"from": "blocked", "to": "cancelled"},
        )

    def test_reopen_done_and_cancelled(self) -> None:
        done_id = self.make_open("Done item")["id"]
        work.transition(
            self.conn, done_id, "complete", actor_id=self.owner, proof_note="Proof"
        )
        reopened = work.transition(self.conn, done_id, "reopen", actor_id=self.actor)
        self.assertEqual(reopened["state"], "open")
        self.assertIsNone(reopened["completed_at"])
        self.assertIsNone(reopened["completed_by"])
        self.assertEqual(reopened["proof_note"], "")
        self.assertEqual(reopened["events"][0]["action"], "reopened")
        self.assertEqual(
            reopened["events"][0]["detail"], {"from": "done", "to": "open"}
        )

        cancelled_id = self.make_open("Cancelled item")["id"]
        work.transition(self.conn, cancelled_id, "cancel", reason="No longer needed")
        reopened_cancelled = work.transition(self.conn, cancelled_id, "reopen")
        self.assertEqual(reopened_cancelled["state"], "open")
        self.assertEqual(reopened_cancelled["events"][0]["detail"]["from"], "cancelled")

    def test_invalid_transitions_return_409(self) -> None:
        open_id = self.make_open("Open item")["id"]
        done_id = self.make_open("Done item")["id"]
        work.transition(self.conn, done_id, "complete")

        cases = [
            # (item id, action)
            (done_id, "start"),
            (open_id, "resume"),
            (open_id, "block"),
            (open_id, "reopen"),
            (done_id, "cancel"),
            (done_id, "block"),
            (done_id, "complete"),
        ]
        for item_id, action in cases:
            with self.subTest(action=action, state="done" if item_id == done_id else "open"):
                with self.assertRaises(work.InvalidTransition) as ctx:
                    work.transition(self.conn, item_id, action)
                self.assertEqual(ctx.exception.status_code, 409)

        # Unknown action is a validation error (400), missing item is 404.
        with self.assertRaises(work.WorkError) as ctx:
            work.transition(self.conn, open_id, "explode")
        self.assertEqual(ctx.exception.status_code, 400)
        with self.assertRaises(work.NotFound) as ctx:
            work.transition(self.conn, "wrk_missing", "start")
        self.assertEqual(ctx.exception.status_code, 404)

    def test_invalid_transition_leaves_state_and_history_unchanged(self) -> None:
        item_id = self.make_open()["id"]
        work.transition(self.conn, item_id, "start")
        before = work.get_item(self.conn, item_id)
        with self.assertRaises(work.InvalidTransition):
            work.transition(self.conn, item_id, "resume")
        after = work.get_item(self.conn, item_id)
        self.assertEqual(after["state"], "in_progress")
        self.assertEqual(len(after["events"]), len(before["events"]))
