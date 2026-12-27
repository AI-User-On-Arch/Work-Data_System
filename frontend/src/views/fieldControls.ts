import { el } from "../dom.js";
import type { FieldDef, FieldKind, FieldValue } from "../types.js";

export const FIELD_KIND_LABELS: Record<FieldKind, string> = {
  text: "Text",
  textarea: "Long text",
  number: "Number",
  select: "Select",
};

export function passRangeText(def: Pick<FieldDef, "min" | "max" | "unit">): string {
  const unit = def.unit ? ` ${def.unit}` : "";
  if (def.min != null && def.max != null) return `Pass: ${def.min}–${def.max}${unit}`;
  if (def.min != null) return `Min ${def.min}${unit}`;
  if (def.max != null) return `Max ${def.max}${unit}`;
  return "";
}

function valueText(value: FieldValue | undefined): string {
  return value === null || value === undefined ? "" : String(value);
}

export interface FieldControl {
  wrap: HTMLElement;
  input: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement;
  getValue: () => FieldValue;
}

export function fieldControl(
  def: FieldDef,
  value?: FieldValue,
  opts?: { id?: string },
): FieldControl {
  const id = opts?.id ?? `field-${def.key}`;
  const ariaRequired = def.required ? "true" : undefined;
  let input: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement;
  let control: HTMLElement;
  let getValue: () => FieldValue;

  if (def.kind === "textarea") {
    const node = el("textarea", {
      class: "textarea",
      id,
      rows: 3,
      "aria-required": ariaRequired,
    });
    node.value = valueText(value);
    input = node;
    control = node;
    getValue = () => node.value;
  } else if (def.kind === "number") {
    const node = el("input", {
      class: "input",
      id,
      type: "number",
      step: "any",
      inputmode: "decimal",
      "aria-required": ariaRequired,
    });
    node.value = valueText(value);
    input = node;
    control = def.unit
      ? el(
          "div",
          { class: "field-inline" },
          node,
          el("span", { class: "muted small" }, def.unit),
        )
      : node;
    getValue = () => {
      const raw = node.value.trim();
      if (raw === "") return null;
      const num = Number(raw);
      return Number.isFinite(num) ? num : null;
    };
  } else if (def.kind === "select") {
    const selected = valueText(value);
    const node = el(
      "select",
      { class: "select", id, "aria-required": ariaRequired },
      el("option", { value: "", selected: selected === "" }, "—"),
      (def.options ?? []).map((option) =>
        el("option", { value: option, selected: option === selected }, option),
      ),
    );
    input = node;
    control = node;
    getValue = () => (node.value === "" ? null : node.value);
  } else {
    const node = el("input", {
      class: "input",
      id,
      type: "text",
      "aria-required": ariaRequired,
    });
    node.value = valueText(value);
    input = node;
    control = node;
    getValue = () => node.value;
  }

  const hint =
    def.kind === "number"
      ? passRangeText(def)
      : def.kind === "select" && def.options?.length
        ? `Options: ${def.options.join(", ")}`
        : "";

  const wrap = el(
    "div",
    { class: "field field-control", dataset: { fieldKey: def.key } },
    el(
      "label",
      { class: "field-label", for: id },
      def.label,
      def.required ? el("span", { class: "req", title: "required" }, " *") : null,
      def.required ? el("span", { class: "muted small" }, " required") : null,
    ),
    control,
    hint ? el("p", { class: "muted small field-hint" }, hint) : null,
  );

  return { wrap, input, getValue };
}

export function fieldChips(defs: FieldDef[]): HTMLElement[] {
  return defs.map((def) => {
    const unit = def.kind === "number" && def.unit ? ` (${def.unit})` : "";
    const range = def.kind === "number" ? passRangeText(def) : "";
    const parts = [
      `${def.label} · ${def.kind}${unit}`,
      def.required ? "* required" : "",
      range,
    ].filter((part) => part !== "");
    const text = parts.join(" · ");
    return el("span", { class: "badge type-badge field-chip", title: text }, text);
  });
}
