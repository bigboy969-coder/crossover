import type { Pick } from "./api";

const MARKET_LABELS: Record<string, string> = {
  "1X2": "Match result",
  "OU_2.5": "Total goals",
  BTTS: "Both teams to score",
};

export function marketLabel(market: string): string {
  return MARKET_LABELS[market] ?? market;
}

export function outcomeLabel(p: Pick): string {
  switch (`${p.market}:${p.outcome}`) {
    case "1X2:HOME": return `${p.home} to win`;
    case "1X2:AWAY": return `${p.away} to win`;
    case "1X2:DRAW": return "Draw";
    case "OU_2.5:OVER": return "Over 2.5 goals";
    case "OU_2.5:UNDER": return "Under 2.5 goals";
    case "BTTS:YES": return "Yes";
    case "BTTS:NO": return "No";
    default: return p.outcome;
  }
}

export function formatOdds(odds: number | null): string {
  return odds == null ? "–" : odds.toFixed(2);
}

const kickoffFormat = new Intl.DateTimeFormat(undefined, {
  weekday: "short",
  day: "numeric",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
});

export function formatKickoff(iso: string): string {
  return kickoffFormat.format(new Date(iso));
}

/** Multiply the odds of every pick, rounded like the backend does. */
export function totalOdds(picks: Pick[]): number | null {
  if (picks.length === 0) return null;
  const total = picks.reduce((acc, p) => acc * p.odds, 1);
  return Math.round(total * 100) / 100;
}

export function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}
