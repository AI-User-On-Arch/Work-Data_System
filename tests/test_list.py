"""Item list filters, search and pagination."""

from __future__ import annotations

from datetime import timedelta

from backend.app import work

from .support import FIXED_TODAY, DBTestCase


class ListItemsTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.user1 = self.add_person("user1", "User 1", "Site Manager")
        self.user2 = self.add_person("user2", "User 2", "Maintenance Lead")
        self.inspection = self.add_type("Inspection")["id"]
        self.task = self.add_type("Task")["id"]
        self.permit = self.add_type("Permit check")["id"]
        self.ids: dict[str, str] = {}
        self._build()

    def _add(
        self, key: str, type_id: str, owner_id: str, offset: int | None, **fields
    ) -> str:
        due = None if offset is None else FIXED_TODAY + timedelta(days=offset)
        item = self.make_item(
            type_id, key, owner_id=owner_id, due_on=due, **fields
        )
        self.ids[key] = item["id"]
        return item["id"]

    def _build(self) -> None:
        self._add(
            "Fix pump leak",
            self.inspection,
            self.user1,
            -1,
            subject="Bay 2",
            details="urgent drip",
            priority="high",
        )
        self._add("Inspect racking", self.inspection, self.user2, 0)
        self._add("Order PPE", self.task, self.user1, 3, priority="low")
        self._add("Permit review", self.permit, self.user2, 7)
        self._add("Later job", self.task, self.user1, 10)
        self._add("No due task", self.task, self.user2, None)
        done = self._add("Completed job", self.task, self.user1, -2)
        work.transition(self.conn, done, "complete")
        cancelled = self._add("Cancelled job", self.task, self.user2, 1)
        work.transition(self.conn, cancelled, "cancel")

    def _result(self, **kwargs) -> dict:
        return work.list_items(self.conn, today=FIXED_TODAY, **kwargs)

    def _ids(self, **kwargs) -> list[str]:
        return [item["id"] for item in self._result(**kwargs)["items"]]

    def test_views_filter_correctly(self) -> None:
        self.assertEqual(
            self._ids(),
            [
                self.ids["Fix pump leak"],
                self.ids["Inspect racking"],
                self.ids["Order PPE"],
                self.ids["Permit review"],
                self.ids["Later job"],
                self.ids["No due task"],
            ],
        )
        self.assertEqual(self._ids(view="overdue"), [self.ids["Fix pump leak"]])
        self.assertEqual(self._ids(view="today"), [self.ids["Inspect racking"]])
        self.assertEqual(
            self._ids(view="week"),
            [self.ids["Order PPE"], self.ids["Permit review"]],
        )
        self.assertEqual(self._ids(view="unscheduled"), [self.ids["No due task"]])
        self.assertEqual(self._ids(view="done"), [self.ids["Completed job"]])
        self.assertEqual(self._ids(view="cancelled"), [self.ids["Cancelled job"]])
        self.assertEqual(
            set(self._ids(view="closed")),
            {self.ids["Completed job"], self.ids["Cancelled job"]},
        )
        self.assertEqual(self._result(view="all")["total"], 8)
        self.assertEqual(
            self._ids(state="open"),
            self._ids(),
        )
        self.assertEqual(self._ids(state="cancelled"), [self.ids["Cancelled job"]])

    def test_combined_filters_and_search(self) -> None:
        self.assertEqual(
            self._ids(type_id=self.inspection),
            [self.ids["Fix pump leak"], self.ids["Inspect racking"]],
        )
        self.assertEqual(
            self._ids(owner_id=self.user1),
            [
                self.ids["Fix pump leak"],
                self.ids["Order PPE"],
                self.ids["Later job"],
            ],
        )
        self.assertEqual(
            self._ids(owner_id=self.user1, type_id=self.task),
            [self.ids["Order PPE"], self.ids["Later job"]],
        )
        # Search is case-insensitive across title, subject and details.
        self.assertEqual(self._ids(q="PUMP"), [self.ids["Fix pump leak"]])
        self.assertEqual(self._ids(q="bay 2"), [self.ids["Fix pump leak"]])
        self.assertEqual(self._ids(q="DRIP"), [self.ids["Fix pump leak"]])
        self.assertEqual(self._ids(q="pump", owner_id=self.user2), [])
        self.assertEqual(self._ids(q="   "), self._ids())

    def test_pagination(self) -> None:
        first = self._result(view="all", limit=3, offset=0)
        self.assertEqual(first["total"], 8)
        self.assertEqual(first["limit"], 3)
        self.assertEqual(first["offset"], 0)
        self.assertEqual(
            [item["id"] for item in first["items"]],
            [
                self.ids["Completed job"],
                self.ids["Fix pump leak"],
                self.ids["Inspect racking"],
            ],
        )
        second = self._result(view="all", limit=3, offset=3)
        self.assertEqual(second["total"], 8)
        self.assertEqual(
            [item["id"] for item in second["items"]],
            [
                self.ids["Cancelled job"],
                self.ids["Order PPE"],
                self.ids["Permit review"],
            ],
        )
        last = self._result(view="all", limit=3, offset=6)
        self.assertEqual(
            [item["id"] for item in last["items"]],
            [self.ids["Later job"], self.ids["No due task"]],
        )
        beyond = self._result(view="all", limit=3, offset=20)
        self.assertEqual(beyond["items"], [])
        self.assertEqual(beyond["total"], 8)

    def test_priority_filter(self) -> None:
        self.assertEqual(self._ids(priority="high"), [self.ids["Fix pump leak"]])
        self.assertEqual(self._ids(priority="low"), [self.ids["Order PPE"]])
        self.assertEqual(
            set(self._ids(priority="normal")),
            {
                self.ids["Inspect racking"],
                self.ids["Permit review"],
                self.ids["Later job"],
                self.ids["No due task"],
            },
        )
        self.assertEqual(self._ids(priority="high", type_id=self.task), [])
        self.assertEqual(
            self._ids(priority="low", owner_id=self.user1, q="ppe"),
            [self.ids["Order PPE"]],
        )
        self.assertEqual(
            self._ids(view="all", priority="high"),
            [self.ids["Fix pump leak"]],
        )
        with self.assertRaises(work.WorkError) as ctx:
            self._result(priority="urgent")
        self.assertEqual(ctx.exception.status_code, 400)

    def test_order_param(self) -> None:
        self.assertEqual(
            self._ids(order="due"),
            [
                self.ids["Fix pump leak"],
                self.ids["Inspect racking"],
                self.ids["Order PPE"],
                self.ids["Permit review"],
                self.ids["Later job"],
                self.ids["No due task"],
            ],
        )
        self.assertEqual(
            self._ids(order="priority"),
            [
                self.ids["Fix pump leak"],
                self.ids["Inspect racking"],
                self.ids["Permit review"],
                self.ids["Later job"],
                self.ids["No due task"],
                self.ids["Order PPE"],
            ],
        )
        self.assertEqual(
            self._ids(order="priority", priority="normal"),
            [
                self.ids["Inspect racking"],
                self.ids["Permit review"],
                self.ids["Later job"],
                self.ids["No due task"],
            ],
        )
        with self.assertRaises(work.WorkError) as ctx:
            self._result(order="random")
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(str(ctx.exception), "invalid order: random")

    def test_invalid_view_and_state_rejected(self) -> None:
        with self.assertRaises(work.WorkError) as ctx:
            self._result(view="nonsense")
        self.assertEqual(ctx.exception.status_code, 400)
        with self.assertRaises(work.WorkError) as ctx:
            self._result(state="frozen")
        self.assertEqual(ctx.exception.status_code, 400)
