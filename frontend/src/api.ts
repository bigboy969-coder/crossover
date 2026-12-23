// Talking to the backend. Types mirror backend/app/schemas.py.

export type CompanyStatus = "live" | "demo" | "planned";

export type Company = {
  id: string;
  display_name: string;
  country: string;
  status: CompanyStatus;
  has_real_odds: boolean; // odds come from a real feed (OddsPapi); codes may still be Crossover-only
  demo_codes: string[];
};

export type FixtureOdds = { market: string; outcome: string; odds: number };

export type Fixture = {
  fixture_id: string;
  home: string;
  away: string;
  kickoff: string; // ISO date-time, UTC
  tournament: string | null;
  category: string | null;
  odds: FixtureOdds[];
};

export type FixturesResult = {
  bookmaker: string;
  source: "oddspapi" | "demo";
  fixtures: Fixture[];
};

export type Pick = {
  home: string;
  away: string;
  kickoff: string; // ISO date-time, UTC
  market: string;
  outcome: string;
  odds: number;
};

export type MatchedPick = {
  index: number;
  status: "matched" | "odds_changed";
  original: Pick;
  converted: Pick;
};

export type UnmatchedPick = {
  index: number;
  reason: "match_not_offered" | "market_not_offered";
  reason_text: string;
  pick: Pick;
};

export type ConvertResult = {
  code: string;
  source: Company;
  target: Company;
  matched: MatchedPick[];
  unmatched: UnmatchedPick[];
  old_total_odds: number | null;
  new_total_odds: number | null;
  new_code: string | null;
  real?: RealConversion | null; // set when BetRelay / ManageBetCodes converted a real code
};

export type RealSelection = {
  home: string;
  away: string;
  market: string; // the service's own wording, e.g. "1X2"
  pick: string;
  source_odds: number | null;
  target_odds: number | null;
};

export type RealConversion = {
  provider: string;
  provider_name: string; // "BetRelay" | "ManageBetCodes"
  share_url: string | null;
  converted: number | null; // picks on the new code (null = not reported)
  skipped: number | null; // picks that couldn't be converted (null = not reported)
  partial: boolean;
  selections: RealSelection[]; // empty when the service doesn't list games
  missing: string[]; // picks left out, when the service says which
};

export type RebuildResult = { new_code: string; new_total_odds: number };

/** Where the backend lives. Empty = same origin (Vite forwards /api to the backend in
 *  development). On Render it's the API service's URL; a bare host gets https:// added. */
export function apiBase(raw: string | undefined): string {
  let value = (raw ?? "").trim().replace(/\/+$/, "");
  if (value && !/^https?:\/\//.test(value)) value = `https://${value}`;
  return value;
}

const BASE = apiBase(import.meta.env.VITE_API_BASE_URL);
const TIMEOUT_MS = 20_000;
// Real-code conversions ask outside services (up to ~30 s each, with a fallback).
const CONVERT_TIMEOUT_MS = 75_000;
// A sleeping Render free web service takes about a minute to wake up.
const WAKE_UP_TIMEOUT_MS = 90_000;

export class ApiError extends Error {}

async function request<T>(path: string, init?: RequestInit, signal?: AbortSignal,
  timeoutMs: number = TIMEOUT_MS): Promise<T> {
  // One controller for both "too slow" and "caller cancelled" (works on older phones too).
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);
  const onCancel = () => controller.abort();
  signal?.addEventListener("abort", onCancel);

  let res: Response;
  try {
    res = await fetch(BASE + path, {
      ...init,
      headers: { "Content-Type": "application/json" },
      signal: controller.signal,
    });
  } catch (err) {
    if (signal?.aborted) throw err; // cancelled on purpose: let the caller ignore it
    if (timedOut) {
      throw new ApiError("This is taking too long. Check your connection and try again.");
    }
    throw new ApiError("Can't reach Crossover. Check your internet connection and try again.");
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", onCancel);
  }
  if (!res.ok) {
    let message = `Something went wrong (error ${res.status}). Please try again.`;
    try {
      const body = await res.json();
      if (typeof body?.detail === "string") message = body.detail;
    } catch {
      /* not JSON: keep the generic message */
    }
    throw new ApiError(message);
  }
  return res.json() as Promise<T>;
}

export function getCompanies(): Promise<Company[]> {
  return request("/api/companies");
}

/** Upcoming fixtures and odds for one company: real (OddsPapi) or made up (demo). */
export function getFixtures(companyId: string): Promise<FixturesResult> {
  return request(`/api/fixtures/${encodeURIComponent(companyId)}`);
}

export function convertCode(code: string, source: string, target: string): Promise<ConvertResult> {
  return request("/api/convert", { method: "POST", body: JSON.stringify({ code, source, target }) },
    undefined, CONVERT_TIMEOUT_MS);
}

export function rebuildCode(target: string, picks: Pick[], signal?: AbortSignal): Promise<RebuildResult> {
  return request("/api/rebuild", { method: "POST", body: JSON.stringify({ target, picks }) }, signal);
}

export type CompanySupport = {
  id: string;
  display_name: string;
  supported: boolean; // ManageBetCodes can convert from or to this company
  can_convert_from: boolean;
  can_convert_to: boolean;
  provider_key: string | null; // e.g. "onexbet_tz"
  provider_name: string | null;
  tested: boolean; // false = "Not yet tested" with a real code from this country
};

export type ConvertersResult = {
  provider: "managebetcodes";
  country: string;
  fetched_at: string;
  stale: boolean;
  companies: CompanySupport[];
};

/** Which companies ManageBetCodes can convert from / to (public list, cached 1 h by the server). */
export function getConverters(): Promise<ConvertersResult> {
  // The first request after the server has been asleep can take about a minute.
  return request("/api/converters", undefined, undefined, WAKE_UP_TIMEOUT_MS);
}
