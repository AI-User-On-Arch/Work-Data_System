import { api } from "./api.js";
import type { AppConfig, Asset, AuthUser, Person, Team, WorkType } from "./types.js";

export interface AppState {
  config: AppConfig | null;
  people: Person[];
  types: WorkType[];
  teams: Team[];
  assets: Asset[];
  user: AuthUser | null;
  loaded: boolean;
  loadError: string;
}

export const state: AppState = {
  config: null,
  people: [],
  types: [],
  teams: [],
  assets: [],
  user: null,
  loaded: false,
  loadError: "",
};

const USER_CACHE_KEY = "workdata.user";
const ROLES = new Set(["admin", "manager", "member", "viewer"]);

function removeCachedUser(): void {
  try {
    window.localStorage.removeItem(USER_CACHE_KEY);
  } catch {
    // Storage unavailable; nothing to clear.
  }
}

export function readCachedUser(): AuthUser | null {
  try {
    const raw = window.localStorage.getItem(USER_CACHE_KEY);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return null;
    const record = parsed as Record<string, unknown>;
    if (
      typeof record.id !== "string" ||
      typeof record.email !== "string" ||
      typeof record.name !== "string" ||
      typeof record.role !== "string" ||
      !ROLES.has(record.role)
    ) {
      return null;
    }
    return {
      ...(record as unknown as AuthUser),
      person_id: typeof record.person_id === "string" ? record.person_id : null,
      active: record.active !== false,
    };
  } catch {
    return null;
  }
}

export function setUser(user: AuthUser | null): void {
  const previous = state.user;
  const changed =
    !previous ||
    !user ||
    previous.id !== user.id ||
    (previous.person_id ?? null) !== (user.person_id ?? null);
  state.user = user;
  if (changed) {
    // Never carry the previous user's scoped lists/config into a new session.
    state.teams = [];
    state.assets = [];
    state.people = [];
    state.types = [];
    state.config = null;
  }
  try {
    if (user) window.localStorage.setItem(USER_CACHE_KEY, JSON.stringify(user));
    else window.localStorage.removeItem(USER_CACHE_KEY);
  } catch {
    // Storage unavailable; the session still works online.
  }
}

export function clearUser(): void {
  state.user = null;
  state.teams = [];
  state.assets = [];
  state.people = [];
  state.types = [];
  state.config = null;
  state.loaded = false;
  state.loadError = "";
  removeCachedUser();
}

export function personName(id: string | null | undefined): string {
  if (!id) return "Unassigned";
  return state.people.find((p) => p.id === id)?.name ?? id;
}

export function peopleMap(): Map<string, Person> {
  return new Map(state.people.map((p) => [p.id, p]));
}

export function typeById(id: string): WorkType | undefined {
  return state.types.find((t) => t.id === id);
}

export async function loadAssets(): Promise<void> {
  try {
    const data = await api<{ assets?: Asset[] }>("GET", "/api/assets");
    state.assets = Array.isArray(data.assets)
      ? data.assets.filter((asset) => asset.active !== false)
      : [];
  } catch {
    state.assets = [];
  }
}

export async function loadTeams(): Promise<void> {
  try {
    const data = await api<{ teams: Team[] }>("GET", "/api/admin/teams");
    state.teams = Array.isArray(data.teams) ? data.teams : [];
  } catch {
    state.teams = [];
  }
}

export function activeTeams(): Team[] {
  return state.teams.filter((team) => team.active !== false);
}

export function myTeamId(): string {
  const personId = state.user?.person_id;
  if (!personId) return "";
  return state.people.find((person) => person.id === personId)?.team_id ?? "";
}

function rawWorkersSeeAll(): boolean | undefined {
  const cfg = state.config;
  if (!cfg) return undefined;
  if (typeof cfg.workers_see_all === "boolean") return cfg.workers_see_all;
  const nested = cfg.visibility?.workers_see_all;
  return typeof nested === "boolean" ? nested : undefined;
}

/** True when members are scoped to their own + team's work by the server. */
export function memberScopedView(): boolean {
  return state.user?.role === "member" && rawWorkersSeeAll() === false;
}

export function memberScopeHint(page: "work" | "workers" | "teams" = "work"): string {
  if (!memberScopedView()) return "";
  const hasTeam = myTeamId() !== "";
  if (!hasTeam) return "Showing your work.";
  if (page === "workers") return "Showing your team and teammates.";
  if (page === "teams") return "Showing your team.";
  return "Showing your work and your team's work.";
}

/** Teams available to the current user; scoped members only see their own team. */
export function scopedTeams(): Team[] {
  const teams = activeTeams();
  if (!memberScopedView()) return teams;
  const teamId = myTeamId();
  return teamId ? teams.filter((team) => team.id === teamId) : [];
}

export async function loadBootstrap(): Promise<void> {
  try {
    const [config, people, types] = await Promise.all([
      api<AppConfig>("GET", "/api/config"),
      api<{ people: Person[] }>("GET", "/api/people"),
      api<{ types: WorkType[] }>("GET", "/api/types"),
      loadTeams(),
      loadAssets(),
    ]);
    state.config = config;
    state.people = people.people;
    state.types = types.types;
    state.loaded = true;
    state.loadError = "";
  } catch (err) {
    state.loaded = true;
    state.loadError = err instanceof Error ? err.message : String(err);
  }
}

export async function refreshTypes(): Promise<void> {
  const types = await api<{ types: WorkType[] }>("GET", "/api/types");
  state.types = types.types;
}
