"""Deterministic generated demo data for Work Data.

No other product is involved: fake people, work types, work items across all
states and recurrence rules are generated so the product can be tested alone.
"""

from __future__ import annotations

import json
import random
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from .ids import stable_id

PEOPLE = [
    ("worker1", "Worker 1", "Site Manager"),
    ("worker2", "Worker 2", "Maintenance Lead"),
    ("worker3", "Worker 3", "Technician"),
    ("worker4", "Worker 4", "Technician"),
    ("worker5", "Worker 5", "Compliance Officer"),
    ("worker6", "Worker 6", "Warehouse Supervisor"),
    ("worker7", "Worker 7", "Electrician"),
    ("worker8", "Worker 8", "Facilities"),
]

# One team per person (people.team_id); kind: (key, name, lead, members).
TEAMS = [
    ("maintenance", "Maintenance", "worker2", ["worker2", "worker3", "worker7"]),
    ("compliance", "Compliance", "worker5", ["worker5", "worker4", "worker1"]),
    ("warehouse", "Warehouse", "worker6", ["worker6", "worker8"]),
]
PERSON_TEAM = {
    member: key for key, _name, _lead, members in TEAMS for member in members
}
TEAM_BY_TYPE = {
    "inspection": "warehouse",
    "maintenance": "maintenance",
    "task": "warehouse",
    "permit": "compliance",
}
TITLE_TEAM: dict[str, str | None] = {
    "Weekly fire exit check": "compliance",
    "Forklift pre-use check": "warehouse",
    "Eyewash station check": "compliance",
    "Racking damage inspection": "warehouse",
    "Emergency lighting test": "warehouse",
    "Van 12 safety check": "warehouse",
    "Chiller temperature check": "warehouse",
    "PPE stock inspection": "warehouse",
    "Service air handling unit": "maintenance",
    "Replace filter set": "maintenance",
    "Generator oil service": "maintenance",
    "Repair loading dock door": "maintenance",
    "Calibrate pressure gauge": "maintenance",
    "Replace worn conveyor belt": "maintenance",
    "Annual boiler inspection prep": "maintenance",
    "Fix leak on wash line": "maintenance",
    "Update supplier contact sheet": None,
    "Order replacement PPE": "warehouse",
    "Book training room for induction": None,
    "Collect signed delivery note": "warehouse",
    "Label new shelving": "warehouse",
    "Return calibration kit": None,
    "Archive old paper logbooks": None,
    "Prepare visitor badges": "warehouse",
    "Hot work permit check": "compliance",
    "Confined space entry permit": "compliance",
    "Electrical isolation permit": "compliance",
    "Working at height permit": "compliance",
    "Digging permit": "compliance",
    "Contractor site access permit": "compliance",
}
TEAM_QUEUE_TITLES = {
    "Replace filter set",
    "Calibrate pressure gauge",
    "Hot work permit check",
    "Working at height permit",
    "Collect signed delivery note",
    "Label new shelving",
}

TYPES = [
    (
        "inspection",
        "Inspection",
        "Scheduled checks with readings and defect notes",
        ["Check condition", "Record readings", "Note defects"],
        14,
    ),
    (
        "maintenance",
        "Maintenance",
        "Planned service and repair work",
        ["Isolate area", "Carry out service", "Test operation", "Sign off"],
        30,
    ),
    (
        "task",
        "Task",
        "One-off job or errand",
        [],
        None,
    ),
    (
        "permit",
        "Permit check",
        "Verify documents and site conditions before work",
        ["Verify documents", "Confirm site conditions", "Record approval"],
        14,
    ),
]

TITLES: dict[str, list[tuple[str, str]]] = {
    "inspection": [
        ("Weekly fire exit check", "Warehouse A"),
        ("Forklift pre-use check", "Forklift 3"),
        ("Eyewash station check", "Lab 2"),
        ("Racking damage inspection", "Aisle 4"),
        ("Emergency lighting test", "Block B"),
        ("Van 12 safety check", "Van 12"),
        ("Chiller temperature check", "Cold Room 1"),
        ("PPE stock inspection", "Store 2"),
    ],
    "maintenance": [
        ("Service air handling unit", "North Plant"),
        ("Replace filter set", "Unit 4"),
        ("Generator oil service", "Backup Generator"),
        ("Repair loading dock door", "Bay 2"),
        ("Calibrate pressure gauge", "Boiler Room"),
        ("Replace worn conveyor belt", "Line 1"),
        ("Annual boiler inspection prep", "Boiler Room"),
        ("Fix leak on wash line", "Wash Bay"),
    ],
    "task": [
        ("Update supplier contact sheet", "Office"),
        ("Order replacement PPE", "Store 2"),
        ("Book training room for induction", "Office"),
        ("Collect signed delivery note", "Bay 1"),
        ("Label new shelving", "Warehouse A"),
        ("Return calibration kit", "Lab 2"),
        ("Archive old paper logbooks", "Office"),
        ("Prepare visitor badges", "Reception"),
    ],
    "permit": [
        ("Hot work permit check", "Workshop 1"),
        ("Confined space entry permit", "Tank 7"),
        ("Electrical isolation permit", "Substation"),
        ("Working at height permit", "Roof access"),
        ("Digging permit", "Yard east"),
        ("Contractor site access permit", "Gate 2"),
    ],
}

PROOF_NOTES = [
    "All checks passed; no defects found.",
    "Service completed and test run OK.",
    "Signed off by the area supervisor.",
    "Readings recorded and within limits.",
    "Job done; area left clean and safe.",
]

DETAILS = [
    "Raise defects as a follow-up task if anything is out of spec.",
    "Follow the standard method statement for this area.",
    "Check spare parts on the shelf before starting.",
    "Confirm with the supervisor when the work is finished.",
]


def _at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=UTC)


def _insert_item(
    conn: Any,
    *,
    item_id: str,
    type_id: str,
    title: str,
    subject: str,
    details: str,
    owner_id: str | None,
    team_id: str | None = None,
    priority: str,
    state: str,
    due_on: date | None,
    created_at: datetime,
    started_at: datetime | None = None,
    completed_at: datetime | None = None,
    completed_by: str | None = None,
    proof_note: str = "",
    blocked_reason: str = "",
    checklist: list[str],
    steps_done: int = 0,
    actor_label: str = "Demo seed",
    events: list[tuple[datetime, str, str | None, str, dict[str, Any]]] | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO work_items
            (id, type_id, title, subject, details, owner_id, team_id, priority,
             state, due_on, created_at, created_by, started_at, completed_at,
             completed_by, proof_note, blocked_reason, updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            item_id,
            type_id,
            title,
            subject,
            details,
            owner_id,
            team_id,
            priority,
            state,
            due_on,
            created_at,
            owner_id,
            started_at,
            completed_at,
            completed_by,
            proof_note,
            blocked_reason,
            completed_at or started_at or created_at,
        ),
    )
    for position, label in enumerate(checklist, start=1):
        done = position <= steps_done
        conn.execute(
            """
            INSERT INTO checklist_steps
                (id, item_id, position, label, done, done_at, done_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                stable_id("stp", f"{item_id}:{position}"),
                item_id,
                position,
                label,
                done,
                (started_at or created_at) + timedelta(minutes=10 * position)
                if done
                else None,
                owner_id if done else None,
            ),
        )
    for at, action, actor_id, label, detail in events or []:
        conn.execute(
            """
            INSERT INTO item_events
                (id, item_id, at, actor_id, actor_label, action, detail)
            VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
            """,
            (
                stable_id("evt", f"{item_id}:{action}:{at.isoformat()}"),
                item_id,
                at,
                actor_id,
                label,
                action,
                json.dumps(detail, default=str),
            ),
        )


def seed_demo(
    conn: Any, *, today: date | None = None, reset: bool = False
) -> dict[str, Any]:
    """Generate demo data. Returns a summary; skips if data already exists."""
    today = today or date.today()
    counts = conn.execute(
        """
        SELECT (SELECT count(*) FROM people) AS people,
               (SELECT count(*) FROM teams) AS teams,
               (SELECT count(*) FROM work_types) AS types,
               (SELECT count(*) FROM work_items) AS items
        """
    ).fetchone()
    if not reset and counts and (
        counts["people"] or counts["teams"] or counts["types"] or counts["items"]
    ):
        return {
            "seeded": False,
            "reason": "database already has data (use --reset to regenerate)",
            "counts": {key: int(value) for key, value in counts.items()},
        }

    rng = random.Random(20261223)

    person_ids: dict[str, str] = {}
    team_ids: dict[str, str] = {}
    type_ids: dict[str, str] = {}
    type_checklists: dict[str, list[str]] = {}
    people_rows = []
    for key, name, title in PEOPLE:
        person_id = stable_id("per", key)
        person_ids[key] = person_id
        email = key + "@example.com"
        people_rows.append((person_id, name, title, email))
    for key, *_rest in TEAMS:
        team_ids[key] = stable_id("tm", key)
    person_teams = [
        (team_ids[PERSON_TEAM[key]], person_ids[key]) for key, *_ in PEOPLE
    ]
    types_rows = []
    for key, name, description, checklist, recurrence_days in TYPES:
        type_id = stable_id("typ", key)
        type_ids[key] = type_id
        type_checklists[key] = checklist
        types_rows.append(
            (type_id, name, description, json.dumps(checklist), recurrence_days)
        )

    item_count = 0
    team_item_count = 0
    team_queue_count = 0

    def teams_queue_eligible(title: str, state: str) -> bool:
        return state in ("open", "in_progress", "blocked") and (
            title in TEAM_QUEUE_TITLES
        )

    with conn.transaction():
        if reset:
            conn.execute(
                """
                TRUNCATE attachments, sessions, users, item_events,
                         checklist_steps, work_items, recurrence_rules,
                         work_types, people, teams
                RESTART IDENTITY CASCADE
                """
            )
        for row in people_rows:
            conn.execute(
                "INSERT INTO people (id, name, title, email) VALUES (%s, %s, %s, %s)",
                row,
            )
        for key, name, lead_key, _members in TEAMS:
            conn.execute(
                """
                INSERT INTO teams (id, name, lead_id, active)
                VALUES (%s, %s, %s, TRUE)
                """,
                (team_ids[key], name, person_ids[lead_key]),
            )
        for team_id, person_id in person_teams:
            conn.execute(
                "UPDATE people SET team_id = %s WHERE id = %s",
                (team_id, person_id),
            )
        for row in types_rows:
            conn.execute(
                """
                INSERT INTO work_types
                    (id, name, description, default_checklist, default_recurrence_days)
                VALUES (%s, %s, %s, %s::jsonb, %s)
                """,
                row,
            )

        cursor: dict[str, int] = {key: 0 for key in TITLES}

        def next_title(type_key: str) -> tuple[str, str]:
            options = TITLES[type_key]
            title, subject = options[cursor[type_key] % len(options)]
            cursor[type_key] += 1
            return title, subject

        def owner_for(type_key: str) -> str:
            preferred = {
                "inspection": ["worker5", "worker1", "worker6"],
                "maintenance": ["worker2", "worker3", "worker4", "worker7", "worker8"],
                "task": ["worker8", "worker6", "worker3", "worker1"],
                "permit": ["worker5", "worker1", "worker7"],
            }[type_key]
            return person_ids[rng.choice(preferred)]

        def priority() -> str:
            roll = rng.random()
            if roll < 0.15:
                return "high"
            if roll < 0.3:
                return "low"
            return "normal"

        def add(
            type_key: str,
            due_offset: int | None,
            state: str,
            *,
            created_days_ago: int | None = None,
            blocked_reason: str = "",
            cancel_reason: str = "",
        ) -> None:
            nonlocal item_count, team_item_count, team_queue_count
            item_count += 1
            title, subject = next_title(type_key)
            item_id = stable_id("wrk", f"demo:{item_count}:{title}")
            owner_id = owner_for(type_key)
            team_key = TITLE_TEAM.get(title, TEAM_BY_TYPE.get(type_key))
            team_id = team_ids[team_key] if team_key else None
            if team_key:
                team_item_count += 1
            if (
                team_key
                and teams_queue_eligible(title, state)
            ):
                owner_id = None
                team_queue_count += 1
            priority_value = priority()
            if due_offset is None:
                due = None
                created_at = _at(today - timedelta(days=created_days_ago or 2), 8)
            else:
                due = today + timedelta(days=due_offset)
                days_before = created_days_ago or max(3, abs(due_offset) + 2)
                created_at = _at(due - timedelta(days=days_before), 8, rng.randint(0, 40))
            checklist = type_checklists[type_key]
            details = rng.choice(DETAILS)
            events: list[tuple[datetime, str, str | None, str, dict[str, Any]]] = [
                (
                    created_at,
                    "created",
                    None,
                    "Demo seed",
                    {"due_on": due.isoformat()} if due else {},
                )
            ]
            started_at = completed_at = None
            steps_done = 0
            proof_note = ""
            if state == "done":
                assert due is not None
                started_at = _at(due, 9, 5)
                completed_at = _at(due, 15, 30)
                steps_done = len(checklist)
                proof_note = rng.choice(PROOF_NOTES)
                events.append(
                    (
                        started_at,
                        "started",
                        owner_id,
                        "Demo seed",
                        {"from": "open", "to": "in_progress"},
                    )
                )
                for position, label in enumerate(checklist, start=1):
                    events.append(
                        (
                            started_at + timedelta(minutes=10 * position),
                            "step_checked",
                            owner_id,
                            "Demo seed",
                            {"step": label},
                        )
                    )
                events.append(
                    (
                        completed_at,
                        "completed",
                        owner_id,
                        "Demo seed",
                        {"from": "in_progress", "to": "done", "proof_note": proof_note},
                    )
                )
            elif state == "in_progress":
                started_at = created_at + timedelta(days=1)
                steps_done = min(len(checklist), rng.randint(1, max(1, len(checklist) - 1)))
                events.append(
                    (
                        started_at,
                        "started",
                        owner_id,
                        "Demo seed",
                        {"from": "open", "to": "in_progress"},
                    )
                )
                for position, label in enumerate(checklist[:steps_done], start=1):
                    events.append(
                        (
                            started_at + timedelta(minutes=10 * position),
                            "step_checked",
                            owner_id,
                            "Demo seed",
                            {"step": label},
                        )
                    )
            elif state == "blocked":
                started_at = created_at + timedelta(days=1)
                steps_done = min(1, len(checklist))
                events.append(
                    (
                        started_at,
                        "started",
                        owner_id,
                        "Demo seed",
                        {"from": "open", "to": "in_progress"},
                    )
                )
                events.append(
                    (
                        started_at + timedelta(hours=3),
                        "blocked",
                        owner_id,
                        "Demo seed",
                        {"from": "in_progress", "to": "blocked", "reason": blocked_reason},
                    )
                )
            elif state == "cancelled":
                events.append(
                    (
                        created_at + timedelta(days=1),
                        "cancelled",
                        owner_id,
                        "Demo seed",
                        {"from": "open", "to": "cancelled", "reason": cancel_reason},
                    )
                )
            _insert_item(
                conn,
                item_id=item_id,
                type_id=type_ids[type_key],
                title=title,
                subject=subject,
                details=details,
                owner_id=owner_id,
                team_id=team_id,
                priority=priority_value,
                state=state,
                due_on=due,
                created_at=created_at,
                started_at=started_at,
                completed_at=completed_at,
                completed_by=owner_id if state == "done" else None,
                proof_note=proof_note,
                blocked_reason=blocked_reason,
                checklist=checklist,
                steps_done=steps_done,
                events=events,
            )

        # Done in the last two weeks.
        done_plan = [-12, -11, -10, -9, -8, -7, -6, -5, -4, -3, -2, -1, -8, -4]
        done_types = [
            "inspection",
            "maintenance",
            "inspection",
            "task",
            "permit",
            "inspection",
            "maintenance",
            "inspection",
            "task",
            "permit",
            "inspection",
            "maintenance",
            "inspection",
            "task",
        ]
        for offset, type_key in zip(done_plan, done_types, strict=True):
            add(type_key, offset, "done")

        # Overdue open work.
        overdue_plan = [
            ("inspection", -9, "open", ""),
            ("maintenance", -7, "in_progress", ""),
            ("task", -6, "open", ""),
            ("permit", -4, "blocked", "Waiting for the signed contractor form"),
            ("inspection", -3, "in_progress", ""),
            ("maintenance", -2, "open", ""),
            ("task", -1, "open", ""),
        ]
        for type_key, offset, state, reason in overdue_plan:
            add(type_key, offset, state, blocked_reason=reason)

        # Due today.
        for type_key, state in [
            ("inspection", "open"),
            ("maintenance", "in_progress"),
            ("task", "open"),
            ("permit", "open"),
            ("inspection", "open"),
        ]:
            add(type_key, 0, state)

        # Next seven days.
        week_plan = [
            ("inspection", 1, "open"),
            ("maintenance", 1, "open"),
            ("task", 2, "open"),
            ("permit", 3, "open"),
            ("inspection", 4, "open"),
            ("maintenance", 5, "open"),
            ("inspection", 5, "in_progress"),
            ("task", 6, "open"),
            ("permit", 7, "open"),
            ("inspection", 7, "open"),
        ]
        for type_key, offset, state in week_plan:
            add(type_key, offset, state)

        # Later.
        for type_key, offset in [
            ("maintenance", 9),
            ("inspection", 11),
            ("task", 14),
            ("permit", 16),
            ("maintenance", 18),
            ("inspection", 21),
            ("task", 25),
        ]:
            add(type_key, offset, "open")

        # Unscheduled.
        for index, type_key in enumerate(["task", "inspection", "maintenance", "task", "permit"]):
            add(type_key, None, "open", created_days_ago=8 - index)

        # Cancelled.
        add("task", 2, "cancelled", cancel_reason="Duplicate request")
        add("maintenance", 6, "cancelled", cancel_reason="No longer needed")

        # Recurrence rules. Two are already due to spawn so "Run schedule" shows work.
        rules = [
            (
                "weekly-fire-exit",
                "inspection",
                "Weekly fire exit check",
                "Warehouse A",
                "worker5",
                7,
                today - timedelta(days=1),
                "Check all fire exits are clear and doors open freely.",
            ),
            (
                "monthly-generator-service",
                "maintenance",
                "Monthly generator service",
                "Backup Generator",
                "worker2",
                30,
                today + timedelta(days=2),
                "Follow the generator service checklist and record hours.",
            ),
            (
                "van-12-safety",
                "inspection",
                "Van 12 safety check",
                "Van 12",
                "worker7",
                14,
                today,
                "Tyres, lights, fluids and first aid kit.",
            ),
        ]
        for key, type_key, title, subject, owner_key, interval, next_due, details in rules:
            conn.execute(
                """
                INSERT INTO recurrence_rules
                    (id, type_id, title, subject, details, owner_id, checklist,
                     interval_days, next_due_on)
                VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
                """,
                (
                    stable_id("rec", key),
                    type_ids[type_key],
                    title,
                    subject,
                    details,
                    person_ids[owner_key],
                    json.dumps(type_checklists[type_key]),
                    interval,
                    next_due,
                ),
            )

    summary = {
        "seeded": True,
        "today": today.isoformat(),
        "people": len(people_rows),
        "teams": len(TEAMS),
        "types": len(types_rows),
        "items": item_count,
        "rules": 3,
        "team_items": team_item_count,
        "team_queue": team_queue_count,
        "buckets": {
            "done": len(done_plan),
            "overdue": len(overdue_plan),
            "due_today": 5,
            "next_7_days": len(week_plan),
            "later": 7,
            "unscheduled": 5,
            "cancelled": 2,
        },
    }
    return summary
