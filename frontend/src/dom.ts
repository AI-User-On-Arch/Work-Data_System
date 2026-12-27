export type Child = Node | string | number | null | undefined | false;
export type Attrs = Record<string, unknown>;

function append(node: Node, child: Child | Child[]): void {
  if (Array.isArray(child)) {
    for (const item of child) append(node, item);
    return;
  }
  if (child === null || child === undefined || child === false) return;
  if (child instanceof Node) node.appendChild(child);
  else node.appendChild(document.createTextNode(String(child)));
}

export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attrs?: Attrs | null,
  ...children: (Child | Child[])[]
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (attrs) {
    for (const [key, value] of Object.entries(attrs)) {
      if (value === undefined || value === null || value === false) continue;
      if (key === "class") {
        node.className = String(value);
      } else if (key === "text") {
        node.textContent = String(value);
      } else if (key === "dataset" && typeof value === "object") {
        for (const [dk, dv] of Object.entries(value as Record<string, unknown>)) {
          if (dv !== undefined && dv !== null) node.dataset[dk] = String(dv);
        }
      } else if (key.startsWith("on") && typeof value === "function") {
        node.addEventListener(key.slice(2).toLowerCase(), value as EventListener);
      } else if (key in node) {
        (node as unknown as Record<string, unknown>)[key] = value;
      } else {
        node.setAttribute(key, String(value));
      }
    }
  }
  for (const child of children) append(node, child);
  return node;
}

export function clear(node: Node): void {
  while (node.firstChild) node.removeChild(node.firstChild);
}

export function replaceChildren(node: Node, ...children: (Child | Child[])[]): void {
  clear(node);
  for (const child of children) append(node, child);
}

export function errorBox(message: string, kind: "error" | "warn" = "error"): HTMLElement {
  return el("div", { class: `inline-message inline-${kind}`, role: "alert" }, message);
}
