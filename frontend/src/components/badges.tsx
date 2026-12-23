import type { Company } from "../api";

/** How "real" a company's data is in Crossover:
 *  live - connected to the company (real odds and real codes)
 *  real - real odds from a feed, but codes still only work on Crossover
 *  demo - made-up odds and codes */
export type CompanyKind = "live" | "real" | "demo";

export function companyKind(c: Pick<Company, "status" | "has_real_odds">): CompanyKind {
  if (c.status === "live") return "live";
  return c.has_real_odds ? "real" : "demo";
}

const base = "shrink-0 rounded-md px-1.5 py-0.5 text-[11px] font-bold tracking-wide uppercase";

export function RealOddsBadge() {
  return (
    <span className={`${base} bg-emerald-100 text-emerald-900 dark:bg-emerald-950 dark:text-emerald-300`}>
      Real Odds
    </span>
  );
}
