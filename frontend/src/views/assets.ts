import { api, query } from "../api.js";
import { clear, el, errorBox } from "../dom.js";
import { plural } from "../format.js";
import { qrSvg } from "../qr.js";
import { loadAssets, state } from "../state.js";
import type { Asset, AssetList } from "../types.js";

interface EditDraft {
  name: string;
  kind: string;
  parentId: string;
}

function assetName(asset: Asset): string {
  return asset.path || asset.name || asset.id;
}

function isDescendant(assets: Asset[], candidateId: string, ancestorId: string): boolean {
  const seen = new Set<string>();
  let id: string | null | undefined = assets.find((asset) => asset.id === candidateId)?.parent_id;
  while (id) {
    if (id === ancestorId) return true;
    if (seen.has(id)) return false;
    seen.add(id);
    id = assets.find((asset) => asset.id === id)?.parent_id ?? null;
  }
  return false;
}

export function renderAssets(container: HTMLElement): void {
  const role = state.user?.role ?? "";
  const canEdit = role === "admin" || role === "manager";
  let assets: Asset[] = [];
  let loading = true;
  let loadError = "";
  let includeInactive = false;
  let requestId = 0;

  let creating = false;
  let createError = "";
  const newDraft = { name: "", kind: "", parentId: "" };

  let editingId: string | null = null;
  let editDraft: EditDraft | null = null;
  let editError = "";
  let savingEdit = false;
  const toggling: Record<string, boolean> = {};
  const toggleErrors: Record<string, string> = {};

  const listRouteActive = (): boolean => {
    const raw = window.location.hash.replace(/^#/, "") || "/";
    const path = raw.split("?")[0] || "/";
    return path === "/assets";
  };

  async function load(): Promise<void> {
    const id = ++requestId;
    loading = true;
    loadError = "";
    render();
    try {
      const data = await api<AssetList>(
        "GET",
        `/api/assets${query({
          include_inactive: canEdit && includeInactive ? 1 : undefined,
        })}`,
      );
      if (id !== requestId) return;
      const list = Array.isArray(data?.assets) ? data.assets : [];
      assets = list
        .slice()
        .sort((a, b) => assetName(a).localeCompare(assetName(b)) || a.id.localeCompare(b.id));
    } catch (err) {
      if (id !== requestId) return;
      assets = [];
      loadError = err instanceof Error ? err.message : String(err);
    } finally {
      if (id === requestId) {
        loading = false;
        render();
      }
    }
  }

  function parentOptions(selectedId: string, excludeId: string | null): HTMLElement[] {
    const options: HTMLElement[] = [
      el("option", { value: "", selected: selectedId === "" }, "No parent"),
    ];
    const eligible = assets.filter(
      (asset) =>
        asset.id !== excludeId &&
        (excludeId === null || !isDescendant(assets, asset.id, excludeId)),
    );
    for (const asset of eligible) {
      options.push(
        el(
          "option",
          { value: asset.id, selected: asset.id === selectedId },
          assetName(asset),
        ),
      );
    }
    if (selectedId && !eligible.some((asset) => asset.id === selectedId)) {
      const known = assets.find((asset) => asset.id === selectedId);
      options.push(
        el(
          "option",
          { value: selectedId, selected: true },
          known ? assetName(known) : selectedId,
        ),
      );
    }
    return options;
  }

  async function createAsset(): Promise<void> {
    if (creating) return;
    const name = newDraft.name.trim();
    if (!name) {
      createError = "Name is required.";
      render();
      return;
    }
    creating = true;
    createError = "";
    render();
    try {
      await api<unknown>("POST", "/api/assets", {
        name,
        kind: newDraft.kind.trim() || null,
        parent_id: newDraft.parentId || null,
      });
      newDraft.name = "";
      newDraft.kind = "";
      newDraft.parentId = "";
      await load();
      void loadAssets();
    } catch (err) {
      createError = err instanceof Error ? err.message : String(err);
    } finally {
      creating = false;
      render();
    }
  }

  async function saveEdit(assetId: string): Promise<void> {
    if (savingEdit || !editDraft) return;
    const name = editDraft.name.trim();
    if (!name) {
      editError = "Name is required.";
      render();
      return;
    }
    savingEdit = true;
    editError = "";
    render();
    try {
      await api<unknown>("PATCH", `/api/assets/${encodeURIComponent(assetId)}`, {
        name,
        kind: editDraft.kind.trim() || null,
        parent_id: editDraft.parentId || null,
      });
      editingId = null;
      editDraft = null;
      editError = "";
      await load();
      void loadAssets();
    } catch (err) {
      editError = err instanceof Error ? err.message : String(err);
    } finally {
      savingEdit = false;
      render();
    }
  }

  async function toggleActive(asset: Asset): Promise<void> {
    if (toggling[asset.id]) return;
    toggling[asset.id] = true;
    toggleErrors[asset.id] = "";
    render();
    try {
      const next = asset.active === false;
      await api<unknown>("PATCH", `/api/assets/${encodeURIComponent(asset.id)}`, {
        active: next,
      });
      await load();
      void loadAssets();
    } catch (err) {
      toggleErrors[asset.id] = err instanceof Error ? err.message : String(err);
    } finally {
      delete toggling[asset.id];
      render();
    }
  }

  function renderEditForm(asset: Asset): HTMLElement {
    if (!editDraft) return el("div");
    const nameInput = el("input", {
      class: "input",
      type: "text",
      maxLength: 100,
      "aria-label": "Asset name",
      value: editDraft.name,
      disabled: savingEdit,
      oninput: (event: Event) => {
        if (editDraft) editDraft.name = (event.target as HTMLInputElement).value;
      },
    });
    const kindInput = el("input", {
      class: "input",
      type: "text",
      maxLength: 50,
      "aria-label": "Asset kind",
      placeholder: "e.g. Machine, Building, Vehicle",
      value: editDraft.kind,
      disabled: savingEdit,
      oninput: (event: Event) => {
        if (editDraft) editDraft.kind = (event.target as HTMLInputElement).value;
      },
    });
    const parentSelect = el(
      "select",
      {
        class: "select",
        "aria-label": "Parent asset",
        disabled: savingEdit,
        onchange: (event: Event) => {
          if (editDraft) editDraft.parentId = (event.target as HTMLSelectElement).value;
        },
      },
      parentOptions(editDraft.parentId, asset.id),
    );
    return el(
      "form",
      {
        class: "asset-edit-form",
        onsubmit: (event: Event) => {
          event.preventDefault();
          void saveEdit(asset.id);
        },
      },
      editError ? errorBox(editError) : null,
      el(
        "div",
        { class: "asset-form-grid" },
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label" }, "Name ", el("span", { class: "req" }, "*")),
          nameInput,
        ),
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label" }, "Kind"),
          kindInput,
        ),
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label" }, "Parent"),
          parentSelect,
        ),
      ),
      el(
        "div",
        { class: "form-actions" },
        el(
          "button",
          { class: "btn btn-primary", type: "submit", disabled: savingEdit },
          savingEdit ? "Saving…" : "Save changes",
        ),
        el(
          "button",
          {
            class: "btn btn-quiet",
            type: "button",
            disabled: savingEdit,
            onclick: () => {
              editingId = null;
              editDraft = null;
              editError = "";
              render();
            },
          },
          "Cancel",
        ),
      ),
    );
  }

  function renderRow(asset: Asset): HTMLElement {
    const active = asset.active !== false;
    const open = typeof asset.open_count === "number" ? asset.open_count : null;
    const overdue = typeof asset.overdue_count === "number" ? asset.overdue_count : null;
    const path = asset.path || "";
    const busy = !!toggling[asset.id];
    const row = el(
      "li",
      { class: `card asset-row${active ? "" : " inactive"}` },
      el(
        "div",
        { class: "asset-main" },
        el(
          "div",
          { class: "asset-head" },
          el(
            "a",
            {
              class: "asset-name",
              href: `#/work?asset_id=${encodeURIComponent(asset.id)}`,
              title: `Open work for ${asset.name}`,
            },
            asset.name,
          ),
          asset.kind
            ? el("span", { class: "badge asset-kind-badge" }, asset.kind)
            : null,
          !active
            ? el("span", { class: "badge asset-inactive-badge" }, "Inactive")
            : null,
        ),
        path && path !== asset.name
          ? el("p", { class: "asset-path muted small" }, path)
          : null,
        el(
          "div",
          { class: "asset-counts" },
          el(
            "span",
            { class: "asset-count" },
            open === null ? "— open" : plural(open, "open item"),
          ),
          el(
            "span",
            { class: `asset-count${overdue !== null && overdue > 0 ? " overdue" : ""}` },
            overdue === null ? "— overdue" : `${overdue} overdue`,
          ),
        ),
      ),
      el(
        "div",
        { class: "asset-actions" },
        el(
          "a",
          {
            class: "btn btn-ghost asset-label-link",
            href: `#/assets/${encodeURIComponent(asset.id)}/label`,
          },
          "QR label",
        ),
        canEdit
          ? el(
              "button",
              {
                class: "btn",
                type: "button",
                onclick: () => {
                  editingId = asset.id;
                  editDraft = {
                    name: asset.name ?? "",
                    kind: asset.kind ?? "",
                    parentId: asset.parent_id ?? "",
                  };
                  editError = "";
                  render();
                },
              },
              "Edit",
            )
          : null,
        canEdit
          ? el(
              "button",
              {
                class: "btn btn-quiet asset-toggle-btn",
                type: "button",
                disabled: busy,
                onclick: () => {
                  void toggleActive(asset);
                },
              },
              busy ? "Saving…" : active ? "Deactivate" : "Activate",
            )
          : null,
      ),
    );
    if (toggleErrors[asset.id]) {
      row.appendChild(
        el("div", { class: "asset-row-error" }, errorBox(toggleErrors[asset.id])),
      );
    }
    if (canEdit && editingId === asset.id && editDraft) {
      row.appendChild(renderEditForm(asset));
    }
    return row;
  }

  function renderCreateForm(): HTMLElement | null {
    if (!canEdit) return null;
    const nameInput = el("input", {
      class: "input",
      type: "text",
      maxLength: 100,
      "aria-label": "New asset name",
      placeholder: "e.g. Warehouse A",
      value: newDraft.name,
      disabled: creating,
      oninput: (event: Event) => {
        newDraft.name = (event.target as HTMLInputElement).value;
      },
    });
    const kindInput = el("input", {
      class: "input",
      type: "text",
      maxLength: 50,
      "aria-label": "New asset kind",
      placeholder: "e.g. Machine, Building, Vehicle",
      value: newDraft.kind,
      disabled: creating,
      oninput: (event: Event) => {
        newDraft.kind = (event.target as HTMLInputElement).value;
      },
    });
    const parentSelect = el(
      "select",
      {
        class: "select",
        "aria-label": "Parent asset",
        disabled: creating,
        onchange: (event: Event) => {
          newDraft.parentId = (event.target as HTMLSelectElement).value;
        },
      },
      parentOptions(newDraft.parentId, null),
    );
    return el(
      "form",
      {
        class: "card form-card asset-create-card",
        onsubmit: (event: Event) => {
          event.preventDefault();
          void createAsset();
        },
      },
      el("h2", null, "New asset"),
      createError ? errorBox(createError) : null,
      el(
        "div",
        { class: "asset-form-grid" },
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label" }, "Name ", el("span", { class: "req" }, "*")),
          nameInput,
        ),
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label" }, "Kind"),
          kindInput,
        ),
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label" }, "Parent"),
          parentSelect,
        ),
      ),
      el(
        "div",
        { class: "form-actions" },
        el(
          "button",
          { class: "btn btn-primary", type: "submit", disabled: creating },
          creating ? "Creating…" : "Add asset",
        ),
      ),
    );
  }

  function render(): void {
    if (!listRouteActive()) return;
    clear(container);
    const page = el("div", { class: "page assets-page" });

    page.appendChild(
      el(
        "header",
        { class: "page-header" },
        el("h1", null, "Assets"),
        el(
          "p",
          { class: "page-sub" },
          "Locations, equipment and other assets work can be attached to.",
        ),
      ),
    );

    if (canEdit) {
      const checkbox = el("input", {
        type: "checkbox",
        checked: includeInactive,
        onchange: (event: Event) => {
          includeInactive = (event.target as HTMLInputElement).checked;
          void load();
        },
      });
      page.appendChild(
        el(
          "div",
          { class: "assets-toolbar" },
          el("label", { class: "check-label" }, checkbox, " Show inactive"),
        ),
      );
    }

    if (loadError) {
      page.appendChild(
        el(
          "div",
          { class: "card asset-error-card" },
          errorBox(loadError),
          el(
            "div",
            { class: "form-actions" },
            el(
              "button",
              {
                class: "btn",
                type: "button",
                onclick: () => {
                  void load();
                },
              },
              "Retry",
            ),
          ),
        ),
      );
    } else if (loading && assets.length === 0) {
      page.appendChild(el("div", { class: "card loading-card" }, "Loading assets…"));
    } else if (assets.length === 0) {
      page.appendChild(
        el(
          "div",
          { class: "card empty-card" },
          el(
            "p",
            { class: "empty-state" },
            canEdit
              ? "No assets yet. Create one below."
              : "No assets yet.",
          ),
        ),
      );
    } else {
      page.appendChild(
        el(
          "ul",
          { class: "asset-list", "aria-label": "Assets" },
          assets.map(renderRow),
        ),
      );
    }

    const createForm = renderCreateForm();
    if (createForm) page.appendChild(createForm);
    container.appendChild(page);
  }

  render();
  void load();
}

export function renderAssetLabel(container: HTMLElement, assetId: string): void {
  let asset: Asset | null = null;
  let loading = true;
  let error = "";

  const labelRouteActive = (): boolean => {
    const raw = window.location.hash.replace(/^#/, "") || "/";
    const parts = raw.split("?")[0].split("/").filter((part) => part.length > 0);
    return (
      parts.length === 3 &&
      parts[0] === "assets" &&
      parts[2] === "label" &&
      decodeURIComponent(parts[1]) === assetId
    );
  };

  async function fetchAsset(): Promise<Asset> {
    try {
      const raw = await api<Asset | { asset?: Asset }>(
        "GET",
        `/api/assets/${encodeURIComponent(assetId)}`,
      );
      const found =
        raw && typeof raw === "object" && "asset" in raw && raw.asset
          ? raw.asset
          : (raw as Asset);
      if (found && found.id) return found;
    } catch {
      // Fall back to the list endpoint below.
    }
    try {
      const list = await api<AssetList>("GET", "/api/assets?include_inactive=1");
      const found = (list.assets ?? []).find((entry) => entry.id === assetId);
      if (found) return found;
    } catch {
      const list = await api<AssetList>("GET", "/api/assets");
      const found = (list.assets ?? []).find((entry) => entry.id === assetId);
      if (found) return found;
    }
    throw new Error(`Asset not found: ${assetId}`);
  }

  async function load(): Promise<void> {
    loading = true;
    error = "";
    asset = null;
    render();
    try {
      asset = await fetchAsset();
      if (labelRouteActive() && asset) {
        document.title = `${asset.name} · QR label · Work Data`;
      }
    } catch (err) {
      error = err instanceof Error ? err.message : String(err);
    } finally {
      loading = false;
      render();
    }
  }

  function render(): void {
    if (!labelRouteActive()) return;
    clear(container);
    const page = el("div", { class: "page asset-label-page" });
    page.appendChild(
      el(
        "header",
        { class: "page-header" },
        el("a", { class: "back-link", href: "#/assets" }, "← Assets"),
        el("h1", null, "QR label"),
      ),
    );

    if (loading) {
      page.appendChild(el("div", { class: "card loading-card" }, "Loading label…"));
      container.appendChild(page);
      return;
    }
    if (error || !asset) {
      page.appendChild(
        el(
          "div",
          { class: "card asset-error-card" },
          errorBox(error || "Asset not found."),
          el(
            "div",
            { class: "form-actions" },
            el(
              "button",
              {
                class: "btn",
                type: "button",
                onclick: () => {
                  void load();
                },
              },
              "Retry",
            ),
            el("a", { class: "btn btn-quiet", href: "#/assets" }, "Back to assets"),
          ),
        ),
      );
      container.appendChild(page);
      return;
    }

    const current = asset;
    const url = `${window.location.origin}/#/assets/${encodeURIComponent(current.id)}`;
    const svgHost = el("div", { class: "asset-label-svg" });
    try {
      svgHost.innerHTML = qrSvg(url);
    } catch (err) {
      svgHost.appendChild(
        errorBox(err instanceof Error ? err.message : "Could not generate QR code."),
      );
    }
    page.appendChild(
      el(
        "section",
        { class: "card asset-label-card" },
        el("h2", { class: "asset-label-name" }, current.name),
        current.path && current.path !== current.name
          ? el("p", { class: "asset-label-path muted" }, current.path)
          : null,
        current.kind
          ? el("span", { class: "badge asset-kind-badge" }, current.kind)
          : null,
        svgHost,
        el("p", { class: "asset-label-caption muted small" }, "Scan to open this asset"),
        el("p", { class: "asset-label-url mono" }, url),
        el(
          "div",
          { class: "asset-label-actions" },
          el(
            "button",
            { class: "btn btn-primary", type: "button", onclick: () => window.print() },
            "Print label",
          ),
          el("a", { class: "btn btn-quiet", href: "#/assets" }, "Back to assets"),
        ),
      ),
    );
    container.appendChild(page);
  }

  render();
  void load();
}
