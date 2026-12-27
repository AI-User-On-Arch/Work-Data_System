import { el } from "./dom.js";
import { dueInfo, priorityLabel, stateLabel } from "./format.js";
import type { WorkItem } from "./types.js";

export function stateBadge(state: string): HTMLElement {
  return el("span", { class: `badge state-badge state-${state}` }, stateLabel(state));
}

export function typeBadge(name: string): HTMLElement {
  return el("span", { class: "badge type-badge" }, name);
}

export function assetBadge(name: string, path?: string | null): HTMLElement {
  return el(
    "span",
    {
      class: "badge asset-badge",
      title: path ? `Asset: ${path}` : `Asset: ${name}`,
    },
    name,
  );
}

function goToTag(name: string): void {
  window.location.hash = `#/work?tag=${encodeURIComponent(name)}`;
}

export function tagChip(name: string): HTMLElement {
  return el(
    "span",
    {
      class: "tag-chip tag-chip-link",
      role: "link",
      tabindex: 0,
      title: `Filter work by tag: ${name}`,
      onclick: (event: Event) => {
        event.preventDefault();
        event.stopPropagation();
        goToTag(name);
      },
      onkeydown: (event: Event) => {
        const key = (event as KeyboardEvent).key;
        if (key === "Enter" || key === " ") {
          event.preventDefault();
          event.stopPropagation();
          goToTag(name);
        }
      },
    },
    name,
  );
}

export function tagLink(name: string): HTMLAnchorElement {
  return el(
    "a",
    {
      class: "tag-chip tag-chip-link",
      href: `#/work?tag=${encodeURIComponent(name)}`,
      title: `Filter work by tag: ${name}`,
    },
    name,
  );
}

export function teamBadge(name: string): HTMLElement {
  return el(
    "span",
    { class: "badge team-badge", title: `Team: ${name}` },
    `Team · ${name}`,
  );
}

export function dueChip(due_on: string | null, today: string): HTMLElement {
  const info = dueInfo(due_on, today);
  return el(
    "span",
    {
      class: `due-chip due-${info.tone}`,
      title: due_on ? `Due date: ${info.dateText}` : "No due date",
    },
    info.text,
  );
}

export function itemCard(item: WorkItem, today: string): HTMLElement {
  const meta: HTMLElement[] = [];
  if (item.subject) meta.push(el("span", { class: "meta-subject" }, item.subject));
  if (item.priority && item.priority !== "normal") {
    meta.push(
      el(
        "span",
        { class: `meta-priority priority-${item.priority}` },
        `${priorityLabel(item.priority)} priority`,
      ),
    );
  }
  if (item.steps_total > 0) {
    meta.push(
      el(
        "span",
        {
          class: "meta-steps",
          title: `${item.steps_done} of ${item.steps_total} checklist steps done`,
        },
        `${item.steps_done}/${item.steps_total} steps`,
      ),
    );
  }
  const partsTotal = typeof item.parts_total === "number" ? item.parts_total : 0;
  if (partsTotal > 0) {
    const partsDone = typeof item.parts_done === "number" ? item.parts_done : 0;
    const partsOverdue = typeof item.parts_overdue === "number" ? item.parts_overdue : 0;
    const rollupOverdue = item.rollup_overdue === true || partsOverdue > 0;
    meta.push(
      el(
        "span",
        {
          class: "meta-parts",
          title: `${partsDone} of ${partsTotal} parts done`,
        },
        `parts ${partsDone}/${partsTotal}`,
      ),
    );
    if (rollupOverdue) {
      meta.push(
        el(
          "span",
          {
            class: "meta-parts-overdue",
            title:
              partsOverdue > 0
                ? `${partsOverdue} part${partsOverdue === 1 ? "" : "s"} overdue`
                : "Parts overdue",
          },
          partsOverdue > 0 ? `${partsOverdue} overdue` : "Overdue",
        ),
      );
    }
  }
  if (item.team_name) {
    const team = teamBadge(item.team_name);
    team.classList.add("meta-team");
    meta.push(team);
  }
  if (item.asset_name || item.asset_path) {
    const asset = assetBadge(item.asset_name || item.asset_path || "Asset", item.asset_path);
    asset.classList.add("meta-asset");
    meta.push(asset);
  }
  if (item.tags && item.tags.length > 0) {
    meta.push(
      el(
        "span",
        { class: "item-tags" },
        item.tags.map((tag) => tagChip(tag.name)),
      ),
    );
  }
  if (item.archived_at) {
    meta.push(el("span", { class: "badge archive-badge" }, "Archived"));
  }

  const info = dueInfo(item.due_on, today);
  return el(
    "a",
    {
      class: `item-card state-${item.state}`,
      href: `#/work/${encodeURIComponent(item.id)}`,
    },
    el("span", { class: "state-accent", "aria-hidden": "true" }),
    el(
      "div",
      { class: "item-main" },
      el(
        "div",
        { class: "item-top" },
        typeBadge(item.type_name),
        el("span", { class: "item-title" }, item.title),
      ),
      meta.length ? el("div", { class: "item-meta" }, meta) : null,
    ),
    el(
      "div",
      { class: "item-side" },
      stateBadge(item.state),
      dueChip(item.due_on, today),
      el("span", { class: "item-owner" }, item.owner_name ?? "Unassigned"),
    ),
    el(
      "span",
      {
        class: "sr-only",
        title: item.due_on ? `Due ${info.dateText}` : "No due date",
      },
      "",
    ),
  );
}
