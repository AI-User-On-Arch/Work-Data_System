import { api, query } from "../api.js";
import { itemCard } from "../card.js";
import { clear, el, errorBox } from "../dom.js";
import { formatDate, todayStr } from "../format.js";
import {
  memberScopedView,
  myTeamId,
  scopedTeams,
  state,
} from "../state.js";
import type { Overview, Person } from "../types.js";

const PENDING_LIST_SCROLL_KEY = "workdata.pendingListScroll";

function restorePendingListScroll(): void {
  let raw: string | null = null;
  try {
    raw = window.sessionStorage.getItem(PENDING_LIST_SCROLL_KEY);
  } catch {
    return;
  }
  if (!raw) return;
  try {
    window.sessionStorage.removeItem(PENDING_LIST_SCROLL_KEY);
  } catch {
    // Ignore storage failures; scroll restore is best-effort.
  }
  try {
    const parsed = JSON.parse(raw) as { hash?: unknown; scrollY?: unknown };
    if (parsed.hash !== window.location.hash) return;
    if (typeof parsed.scrollY !== "number" || !Number.isFinite(parsed.scrollY)) return;
    window.scrollTo(0, Math.max(0, parsed.scrollY));
  } catch {
    // Malformed stored value; stay at the top.
  }
}

type BucketKey = "overdue" | "due_today" | "next_7_days" | "unscheduled";

const BUCKETS: { key: BucketKey; view: string; title: string; empty: string; tone: string }[] = [
  { key: "overdue", view: "overdue", title: "Overdue", empty: "Nothing is overdue.", tone: "red" },
  { key: "due_today", view: "today", title: "Due today", empty: "Nothing is due today.", tone: "orange" },
  { key: "next_7_days", view: "week", title: "Next 7 days", empty: "Nothing is due in the next 7 days.", tone: "yellow" },
  { key: "unscheduled", view: "unscheduled", title: "Unscheduled", empty: "No open work without a due date.", tone: "muted" },
];

const PRIORITY_VALUES = new Set(["low", "normal", "high"]);

function readHashFilters(): {
  owner: string;
  priority: string;
  order: string;
  teamId: string;
  teamQueue: boolean;
} {
  const raw = window.location.hash.replace(/^#/, "");
  const qIndex = raw.indexOf("?");
  const params = new URLSearchParams(qIndex >= 0 ? raw.slice(qIndex + 1) : "");
  const teamQueue = params.get("queue") === "team";
  const teamRaw = params.get("team_id");
  const teamDefault = state.user?.role === "member" ? myTeamId() : "";
  const teamId = teamRaw !== null ? teamRaw : teamQueue ? "" : teamDefault;
  const ownerRaw = params.get("owner_id");
  const selfPersonId =
    state.user?.role === "member" && !teamQueue ? (state.user.person_id ?? "") : "";
  const owner = ownerRaw !== null ? ownerRaw : selfPersonId;
  const priorityParam = params.get("priority") ?? "";
  const orderParam = params.get("order") ?? "";
  return {
    owner,
    priority: PRIORITY_VALUES.has(priorityParam) ? priorityParam : "",
    order: orderParam === "priority" ? "priority" : "due",
    teamId,
    teamQueue,
  };
}

export function renderNow(container: HTMLElement): void {
  const selfPersonId = state.user?.person_id ?? "";
  const scoped = memberScopedView();
  const myTeam = myTeamId();
  const teams = scopedTeams();
  const showTeamQueue = !scoped || myTeam !== "" || readHashFilters().teamQueue;
  const initial = readHashFilters();
  let ownerFilter = initial.owner;
  let priorityFilter = initial.priority;
  let orderFilter = initial.order;
  let teamId = initial.teamId;
  let teamQueue = initial.teamQueue;
  let overview: Overview | null = null;
  let loading = true;
  let error = "";
  let requestId = 0;

  function workHref(view?: string): string {
    const params = new URLSearchParams();
    if (view) params.set("view", view);
    if (ownerFilter && !teamQueue) params.set("owner_id", ownerFilter);
    if (teamId) params.set("team_id", teamId);
    if (teamQueue) params.set("queue", "team");
    if (priorityFilter) params.set("priority", priorityFilter);
    if (orderFilter === "priority") params.set("order", "priority");
    const qs = params.toString();
    return `#/work${qs ? `?${qs}` : ""}`;
  }

  function syncHash(): void {
    const params = new URLSearchParams();
    if (ownerFilter && !teamQueue) params.set("owner_id", ownerFilter);
    if (teamId) params.set("team_id", teamId);
    if (teamQueue) params.set("queue", "team");
    if (priorityFilter) params.set("priority", priorityFilter);
    if (orderFilter === "priority") params.set("order", "priority");
    const qs = params.toString();
    const next = `#/${qs ? `?${qs}` : ""}`;
    if (window.location.hash !== next) {
      window.history.replaceState(null, "", next);
    }
  }

  function scrollToBucket(key: BucketKey): void {
    const heading = container.querySelector<HTMLElement>(`#bucket-${key} h2`);
    if (!heading) return;
    const reduce =
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    heading.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
    heading.focus({ preventScroll: true });
  }

  function render(): void {
    clear(container);
    const today = todayStr();
    const page = el("div", { class: "page" });

    page.appendChild(
      el(
        "header",
        { class: "page-header" },
        el("div", null,
          el("h1", null, "Now"),
          el("p", { class: "page-sub" }, "Today is ", el("span", { class: "mono", title: today }, formatDate(today)), "."),
        ),
      ),
    );

    const filterSelect = el(
      "select",
      {
        class: "select",
        "aria-label": "Filter by owner",
        onchange: (event: Event) => {
          ownerFilter = (event.target as HTMLSelectElement).value;
          void load();
        },
      },
      selfPersonId
        ? el(
            "option",
            { value: selfPersonId, selected: selfPersonId === ownerFilter },
            "My work",
          )
        : null,
      el("option", { value: "", selected: ownerFilter === "" }, "Everyone"),
      state.people.map((person: Person) =>
        el(
          "option",
          {
            value: person.id,
            selected: person.id === ownerFilter && person.id !== selfPersonId,
          },
          person.name,
        ),
      ),
    );
    const prioritySelect = el(
      "select",
      {
        class: "select",
        "aria-label": "Filter by priority",
        onchange: (event: Event) => {
          priorityFilter = (event.target as HTMLSelectElement).value;
          void load();
        },
      },
      el("option", { value: "", selected: priorityFilter === "" }, "Any priority"),
      el("option", { value: "high", selected: priorityFilter === "high" }, "High"),
      el("option", { value: "normal", selected: priorityFilter === "normal" }, "Normal"),
      el("option", { value: "low", selected: priorityFilter === "low" }, "Low"),
    );
    const orderSelect = el(
      "select",
      {
        class: "select",
        "aria-label": "Order work",
        onchange: (event: Event) => {
          orderFilter = (event.target as HTMLSelectElement).value === "priority" ? "priority" : "due";
          void load();
        },
      },
      el("option", { value: "due", selected: orderFilter === "due" }, "Due date"),
      el("option", { value: "priority", selected: orderFilter === "priority" }, "Priority"),
    );
    const teamValue = teamQueue
      ? teamId
        ? `queue:${teamId}`
        : "queue"
      : !teamId
        ? "all"
        : myTeam && teamId === myTeam
          ? "my"
          : `team:${teamId}`;
    const teamSelect = el(
      "select",
      {
        class: "select",
        "aria-label": "Filter by team",
        onchange: (event: Event) => {
          const value = (event.target as HTMLSelectElement).value;
          if (value === "queue" || value.startsWith("queue:")) {
            teamQueue = true;
            teamId = value.startsWith("queue:") ? value.slice(6) : "";
            ownerFilter = "";
          } else {
            teamQueue = false;
            if (value === "all") teamId = "";
            else if (value === "my") teamId = myTeam;
            else if (value.startsWith("team:")) teamId = value.slice(5);
            else teamId = "";
          }
          void load();
        },
      },
      el("option", { value: "all", selected: teamValue === "all" }, "All teams"),
      myTeam
        ? el("option", { value: "my", selected: teamValue === "my" }, "My team")
        : null,
      teams.map((team) =>
        el(
          "option",
          { value: `team:${team.id}`, selected: teamValue === `team:${team.id}` },
          team.name,
        ),
      ),
      showTeamQueue
        ? el(
            "option",
            {
              value: teamQueue && teamId ? `queue:${teamId}` : "queue",
              selected: teamValue === (teamQueue && teamId ? `queue:${teamId}` : "queue"),
            },
            "Team queue",
          )
        : null,
    );
    page.appendChild(
      el(
        "div",
        { class: "filter-bar now-filter" },
        el("div", { class: "select-row" },
          el("label", { class: "field-inline" },
            el("span", { class: "field-label" }, "Owner"),
            filterSelect,
          ),
          el("label", { class: "field-inline" },
            el("span", { class: "field-label" }, "Team"),
            teamSelect,
          ),
          el("label", { class: "field-inline" },
            el("span", { class: "field-label" }, "Priority"),
            prioritySelect,
          ),
          el("label", { class: "field-inline" },
            el("span", { class: "field-label" }, "Order"),
            orderSelect,
          ),
        ),
      ),
    );

    if (loading && !overview) {
      page.appendChild(el("div", { class: "card loading-card" }, "Loading overview…"));
      container.appendChild(page);
      return;
    }
    if (error && !overview) {
      page.appendChild(el("div", { class: "card" }, errorBox(error)));
      container.appendChild(page);
      return;
    }
    if (!overview) return;

    const counts = overview.counts;
    const stats: {
      label: string;
      value: number;
      caption: string;
      tone: string;
      href?: string;
      bucket?: BucketKey;
    }[] = [
      { label: "Overdue", value: counts.overdue, caption: "Past due and still open", tone: "red", bucket: "overdue" },
      { label: "Due today", value: counts.due_today, caption: "Needs doing today", tone: "orange", bucket: "due_today" },
      { label: "Next 7 days", value: counts.next_7_days, caption: "Due in the next week", tone: "yellow", bucket: "next_7_days" },
      { label: "Open work", value: counts.open_total, caption: `${counts.in_progress} in progress · ${counts.blocked} blocked`, tone: "text", href: workHref() },
    ];
    page.appendChild(
      el(
        "section",
        { class: "stat-strip", "aria-label": "Overview counts" },
        stats.map((stat) => {
          const content = [
            el("div", { class: "stat-label" }, stat.label),
            el("div", { class: "stat-value" }, String(stat.value)),
            el("div", { class: "stat-caption" }, stat.caption),
          ];
          const bucketKey = stat.bucket;
          if (!bucketKey) {
            return el("a", { class: `stat-card tone-${stat.tone}`, href: stat.href }, content);
          }
          return el(
            "a",
            {
              class: `stat-card tone-${stat.tone}`,
              href: "#/",
              role: "button",
              "aria-controls": `bucket-${bucketKey}`,
              onclick: (event: MouseEvent) => {
                event.preventDefault();
                scrollToBucket(bucketKey);
              },
              onkeydown: (event: KeyboardEvent) => {
                if (event.key === " ") {
                  event.preventDefault();
                  scrollToBucket(bucketKey);
                }
              },
            },
            content,
          );
        }),
      ),
    );

    if (error) page.appendChild(el("div", { class: "card" }, errorBox(error)));

    const todayDate = overview.today || today;
    for (const bucket of BUCKETS) {
      const items = overview.buckets[bucket.key] ?? [];
      const section = el(
        "section",
        { class: `bucket bucket-${bucket.tone}`, id: `bucket-${bucket.key}` },
        el(
          "a",
          { class: "bucket-head", href: workHref(bucket.view) },
          el("span", { class: "bucket-accent", "aria-hidden": "true" }),
          el("h2", { tabIndex: -1 }, bucket.title),
          el("span", { class: `count-badge bucket-count-${bucket.tone}` }, String(items.length)),
        ),
      );
      if (items.length === 0) {
        section.appendChild(el("p", { class: "empty-state" }, bucket.empty));
      } else {
        section.appendChild(
          el("div", { class: "item-list" }, items.map((item) => itemCard(item, todayDate))),
        );
      }
      page.appendChild(section);
    }

    container.appendChild(page);
  }

  async function load(): Promise<void> {
    const id = ++requestId;
    loading = true;
    error = "";
    syncHash();
    render();
    try {
      const today = todayStr();
      const data = await api<Overview>(
        "GET",
        `/api/overview${query({
          today,
          owner_id: teamQueue ? undefined : ownerFilter || undefined,
          team_id: teamId || undefined,
          priority: priorityFilter || undefined,
          order: orderFilter === "priority" ? "priority" : undefined,
        })}`,
      );
      if (id !== requestId) return;
      overview = data;
      error = "";
    } catch (err) {
      if (id !== requestId) return;
      error = err instanceof Error ? err.message : String(err);
    } finally {
      if (id === requestId) {
        loading = false;
        render();
        restorePendingListScroll();
      }
    }
  }

  render();
  void load();
}
