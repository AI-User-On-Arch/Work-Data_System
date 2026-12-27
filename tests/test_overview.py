"""Overview buckets and counts against a fixed today."""

from __future__ import annotations

from datetime import timedelta

from backend.app import work

from .support import FIXED_TODAY, DBTestCase, at


class OverviewTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.user1 = self.add_person("user1", "User 1", "Site Manager")
        self.user2 = self.add_person("user2", "User 2", "Maintenance Lead")
        self.type = self.add_type("Task")
        self.items: dict[str, str] = {}
        self._build()

    def _add(self, key: str, offset: int | None, owner_id: str, **fields) -> str:
        due = None if offset is None else FIXED_TODAY + timedelta(days=offset)
        item = self.make_item(
            self.type["id"], key, owner_id=owner_id, due_on=due, **fields
        )
        self.items[key] = item["id"]
        return item["id"]

    def _build(self) -> None:
        _ = FIXED_TODAY
        # Overdue: unchanged, in progress, blocked.
        self._add("overdue_open", -1, self.user1, priority="high")
        in_prog = self._add("overdue_progress", -3, self.user2)
        work.transition(self.conn, in_prog, "start")
        blocked = self._add("overdue_blocked", -2, self.user1, priority="low")
        work.transition(self.conn, blocked, "start")
        work.transition(self.conn, blocked, "block", reason="Waiting on part")

        # Due today.
        self._add("today_open", 0, self.user1)
        today_progress = self._add("today_progress", 0, self.user2)
        work.transition(self.conn, today_progress, "start")

        # Next 7 days (inclusive boundary) and later.
        self._add("week_start", 1, self.user1)
        self._add("week_end", 7, self.user2)
        self._add("later", 8, self.user1)

        # Unscheduled.
        self._add("unscheduled_user1", None, self.user1)
        self._add("unscheduled_user2", None, self.user2)

        # Done items: inside/at boundary/outside the 6-day lookback window.
        d1 = self._add("done_today", -1, self.user1)
        work.transition(self.conn, d1, "complete", actor_id=self.user1)
        self.mark_done_at(d1, at(FIXED_TODAY), by=self.user1)

        d2 = self._add("done_6d", -8, self.user2)
        work.transition(self.conn, d2, "complete", actor_id=self.user2)
        self.mark_done_at(d2, at(FIXED_TODAY - timedelta(days=6)), by=self.user2)

        d3 = self._add("done_7d", -9, self.user2)
        work.transition(self.conn, d3, "complete", actor_id=self.user2)
        self.mark_done_at(d3, at(FIXED_TODAY - timedelta(days=7)), by=self.user2)

        # Cancelled is closed, never in overview.
        cancelled = self._add("cancelled_today", 0, self.user1)
        work.transition(self.conn, cancelled, "cancel", reason="No longer needed")

    def test_overview_counts_and_buckets(self) -> None:
        result = work.overview(self.conn, today=FIXED_TODAY)
        self.assertEqual(result["today"], "2026-12-23")
        counts = result["counts"]
        self.assertEqual(
            counts,
            {
                "overdue": 3,
                "due_today": 2,
                "next_7_days": 2,
                "unscheduled": 2,
                "open_total": 10,
                "in_progress": 2,
                "blocked": 1,
                "done_this_week": 2,
            },
        )
        buckets = result["buckets"]
        self.assertEqual(
            [item["id"] for item in buckets["overdue"]],
            [
                self.items["overdue_progress"],
                self.items["overdue_blocked"],
                self.items["overdue_open"],
            ],
        )
        self.assertEqual(
            {item["id"] for item in buckets["due_today"]},
            {self.items["today_open"], self.items["today_progress"]},
        )
        self.assertEqual(
            [item["id"] for item in buckets["next_7_days"]],
            [self.items["week_start"], self.items["week_end"]],
        )
        self.assertEqual(
            {item["id"] for item in buckets["unscheduled"]},
            {self.items["unscheduled_user1"], self.items["unscheduled_user2"]},
        )
        # Overdue is not repeated in next 7 days; later and closed are absent.
        next_ids = {item["id"] for item in buckets["next_7_days"]}
        self.assertNotIn(self.items["overdue_open"], next_ids)
        all_bucket_ids = {
            item["id"]
            for name in ("overdue", "due_today", "next_7_days", "unscheduled")
            for item in buckets[name]
        }
        for excluded in ("later", "done_today", "done_6d", "done_7d", "cancelled_today"):
            self.assertNotIn(self.items[excluded], all_bucket_ids)
        self.assertEqual(len(all_bucket_ids), 9)

    def test_overview_owner_filter(self) -> None:
        user1 = work.overview(self.conn, today=FIXED_TODAY, owner_id=self.user1)
        self.assertEqual(
            user1["counts"],
            {
                "overdue": 2,
                "due_today": 1,
                "next_7_days": 1,
                "unscheduled": 1,
                "open_total": 6,
                "in_progress": 0,
                "blocked": 1,
                "done_this_week": 1,
            },
        )
        self.assertEqual(
            [item["id"] for item in user1["buckets"]["overdue"]],
            [self.items["overdue_blocked"], self.items["overdue_open"]],
        )
        self.assertTrue(
            all(
                item["owner_id"] == self.user1
                for bucket in user1["buckets"].values()
                for item in bucket
            )
        )

        user2 = work.overview(self.conn, today=FIXED_TODAY, owner_id=self.user2)
        self.assertEqual(
            user2["counts"],
            {
                "overdue": 1,
                "due_today": 1,
                "next_7_days": 1,
                "unscheduled": 1,
                "open_total": 4,
                "in_progress": 2,
                "blocked": 0,
                "done_this_week": 1,
            },
        )
        self.assertEqual(
            {item["id"] for item in user2["buckets"]["unscheduled"]},
            {self.items["unscheduled_user2"]},
        )

    def test_overview_priority_filter(self) -> None:
        high = work.overview(self.conn, today=FIXED_TODAY, priority="high")
        self.assertEqual(
            high["counts"],
            {
                "overdue": 1,
                "due_today": 0,
                "next_7_days": 0,
                "unscheduled": 0,
                "open_total": 1,
                "in_progress": 0,
                "blocked": 0,
                "done_this_week": 0,
            },
        )
        self.assertEqual(
            [item["id"] for item in high["buckets"]["overdue"]],
            [self.items["overdue_open"]],
        )
        low = work.overview(self.conn, today=FIXED_TODAY, priority="low")
        self.assertEqual(low["counts"]["open_total"], 1)
        self.assertEqual(low["counts"]["blocked"], 1)
        self.assertEqual(
            [item["id"] for item in low["buckets"]["overdue"]],
            [self.items["overdue_blocked"]],
        )
        normal = work.overview(self.conn, today=FIXED_TODAY, priority="normal")
        self.assertEqual(
            normal["counts"],
            {
                "overdue": 1,
                "due_today": 2,
                "next_7_days": 2,
                "unscheduled": 2,
                "open_total": 8,
                "in_progress": 2,
                "blocked": 0,
                "done_this_week": 2,
            },
        )
        combined = work.overview(
            self.conn, today=FIXED_TODAY, owner_id=self.user1, priority="high"
        )
        self.assertEqual(combined["counts"]["open_total"], 1)
        both = work.overview(
            self.conn, today=FIXED_TODAY, owner_id=self.user2, priority="high"
        )
        self.assertEqual(both["counts"]["open_total"], 0)
        with self.assertRaises(work.WorkError) as ctx:
            work.overview(self.conn, today=FIXED_TODAY, priority="urgent")
        self.assertEqual(ctx.exception.status_code, 400)

    def test_overview_owner_without_items_is_zero(self) -> None:
        nobody = self.add_person("nobody", "No Body")
        result = work.overview(self.conn, today=FIXED_TODAY, owner_id=nobody)
        self.assertEqual(
            result["counts"],
            {
                "overdue": 0,
                "due_today": 0,
                "next_7_days": 0,
                "unscheduled": 0,
                "open_total": 0,
                "in_progress": 0,
                "blocked": 0,
                "done_this_week": 0,
            },
        )
        for bucket in result["buckets"].values():
            self.assertEqual(bucket, [])
