import { state } from "./state.js";
import type { FieldDef, ItemEvent, Person } from "./types.js";

const MONTHS = [
  "Jan", "Feb", "Mar", "Apr", "May", "Jun",
  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];

export function todayStr(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const part = iso.slice(0, 10);
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(part);
  if (!m) return iso;
  const month = MONTHS[Number(m[2]) - 1] ?? m[2];
  return `${Number(m[3])} ${month} ${m[1]}`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const datePart = d.toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
  const timePart = d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  return `${datePart}, ${timePart}`;
}

export function daysDiff(fromIso: string, toIso: string): number {
  const a = Date.parse(`${fromIso.slice(0, 10)}T00:00:00Z`);
  const b = Date.parse(`${toIso.slice(0, 10)}T00:00:00Z`);
  return Math.round((b - a) / 86400000);
}

export type DueTone = "overdue" | "today" | "future" | "none";

export interface DueInfo {
  text: string;
  tone: DueTone;
  dateText: string;
}

export function dueInfo(due_on: string | null, today: string): DueInfo {
  if (!due_on) return { text: "No due date", tone: "none", dateText: "No due date" };
  const delta = daysDiff(today, due_on);
  const dateText = formatDate(due_on);
  if (delta < 0) {
    const n = -delta;
    return {
      text: `Overdue by ${n} ${n === 1 ? "day" : "days"}`,
      tone: "overdue",
      dateText,
    };
  }
  if (delta === 0) return { text: "Due today", tone: "today", dateText };
  return {
    text: `Due in ${delta} ${delta === 1 ? "day" : "days"}`,
    tone: "future",
    dateText,
  };
}

export const STATE_LABELS: Record<string, string> = {
  open: "Open",
  in_progress: "In progress",
  blocked: "Blocked",
  done: "Done",
  cancelled: "Cancelled",
};

export function stateLabel(state: string): string {
  return STATE_LABELS[state] ?? state;
}

export const PRIORITY_LABELS: Record<string, string> = {
  low: "Low",
  normal: "Normal",
  high: "High",
};

export function priorityLabel(priority: string): string {
  return PRIORITY_LABELS[priority] ?? priority;
}

export const ACTION_LABELS: Record<string, string> = {
  created: "Created",
  started: "Started",
  completed: "Completed",
  verified: "Verified",
  blocked: "Blocked",
  resumed: "Resumed",
  reopened: "Reopened",
  cancelled: "Cancelled",
  assigned: "Assigned",
  updated: "Updated",
  step_checked: "Checked step",
  step_unchecked: "Unchecked step",
};

export function actionLabel(action: string): string {
  return ACTION_LABELS[action] ?? action;
}

function changeValue(field: string, value: unknown, people: Map<string, Person>): string {
  if (value === null || value === undefined || value === "") return "—";
  const text = String(value);
  if (field === "owner_id") return people.get(text)?.name ?? text;
  if (field === "team_id") return state.teams.find((team) => team.id === text)?.name ?? text;
  if (field === "due_on") return formatDate(text);
  if (field === "priority") return priorityLabel(text);
  if (text.length > 60) return `${text.slice(0, 57)}…`;
  return text;
}

const COLUMN_KEYS = new Set(["title", "subject", "details", "owner_id", "team_id", "due_on", "priority"]);

function fieldChangeValue(def: FieldDef, value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  const unit = def.kind === "number" && def.unit ? ` ${def.unit}` : "";
  const text = `${String(value)}${unit}`;
  if (text.length > 60) return `${text.slice(0, 57)}…`;
  return text;
}

export function eventDetailLines(
  event: ItemEvent,
  people: Map<string, Person>,
  fields?: FieldDef[],
): string[] {
  const d = event.detail ?? {};
  const lines: string[] = [];
  switch (event.action) {
    case "created": {
      if (typeof d.origin === "string" && d.origin) lines.push(String(d.origin));
      if (typeof d.due_on === "string" && d.due_on) lines.push(`Due ${formatDate(d.due_on)}`);
      break;
    }
    case "completed": {
      if (typeof d.proof_note === "string" && d.proof_note) {
        lines.push(`Proof: ${d.proof_note}`);
      }
      break;
    }
    case "verified": {
      const raw =
        typeof d.verified_by_name === "string" && d.verified_by_name
          ? d.verified_by_name
          : typeof d.verifier === "string"
            ? d.verifier
            : typeof d.verified_by === "string"
              ? d.verified_by
              : "";
      if (raw) lines.push(`Verified by ${people.get(raw)?.name ?? raw}`);
      if (typeof d.note === "string" && d.note) lines.push(`Note: ${d.note}`);
      break;
    }
    case "blocked":
    case "cancelled": {
      if (typeof d.reason === "string" && d.reason) lines.push(`Reason: ${d.reason}`);
      break;
    }
    case "step_checked":
    case "step_unchecked": {
      if (typeof d.step === "string") lines.push(d.step);
      break;
    }
    case "updated":
    case "assigned": {
      const changes = d.changes;
      if (changes && typeof changes === "object") {
        for (const [field, raw] of Object.entries(changes as Record<string, unknown>)) {
          const pair = raw as { from?: unknown; to?: unknown } | null;
          if (!pair) continue;
          if (fields && !COLUMN_KEYS.has(field)) {
            const def = fields.find((entry) => entry.key === field);
            const label = def?.label ?? field;
            const from = def ? fieldChangeValue(def, pair.from) : String(pair.from ?? "—");
            const to = def ? fieldChangeValue(def, pair.to) : String(pair.to ?? "—");
            lines.push(`${label}: ${from} → ${to}`);
            continue;
          }
          lines.push(
            `${field}: ${changeValue(field, pair.from, people)} → ${changeValue(field, pair.to, people)}`,
          );
        }
      }
      break;
    }
    default:
      break;
  }
  return lines;
}

export function plural(n: number, singular: string, pluralForm?: string): string {
  return `${n} ${n === 1 ? singular : (pluralForm ?? `${singular}s`)}`;
}
