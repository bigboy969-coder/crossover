import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, rebuildCode, type Company, type ConvertResult, type Pick } from "../api";
import { formatOdds, plural, totalOdds } from "../format";
import { RealOddsBadge, companyKind } from "./badges";
import { CopyButton } from "./CopyButton";
import { PickCard, type CardStatus } from "./PickCard";
import { Spinner, WarningIcon } from "./icons";

type Row = {
  index: number;
  original: Pick;
  converted: Pick | null;
  status: CardStatus;
  reasonText?: string;
};

type CodeState =
  | { kind: "ready"; code: string | null }
  | { kind: "updating" }
  | { kind: "error"; message: string };

export function Result({ result }: { result: ConvertResult }) {
  const headingRef = useRef<HTMLHeadingElement>(null);
  const [removed, setRemoved] = useState<Set<number>>(new Set());
  const [codeState, setCodeState] = useState<CodeState>({ kind: "ready", code: result.new_code });
  const [retry, setRetry] = useState(0);

  // One row per original pick, in the original order.
  const rows: Row[] = useMemo(() => {
    const all: Row[] = [
      ...result.matched.map((m) => ({
        index: m.index, original: m.original, converted: m.converted, status: m.status as CardStatus,
      })),
      ...result.unmatched.map((u) => ({
        index: u.index, original: u.pick, converted: null, status: "not_offered" as const,
        reasonText: u.reason_text,
      })),
    ];
    return all.sort((a, b) => a.index - b.index);
  }, [result]);

  const kept = result.matched.filter((m) => !removed.has(m.index)).map((m) => m.converted);
  const newTotal = totalOdds(kept); // updates instantly when a pick is removed
  const oddsChanged = result.matched.filter((m) => m.status === "odds_changed").length;
  const dropped = result.unmatched.length;
  const isDifferent = dropped > 0 || removed.size > 0;

  // Move keyboard/screen-reader focus to the result when it appears.
  useEffect(() => headingRef.current?.focus(), []);

  // When the user removes or restores picks, ask the backend for a new code.
  useEffect(() => {
    if (removed.size === 0) {
      setCodeState({ kind: "ready", code: result.new_code });
      return;
    }
    const keptPicks = result.matched.filter((m) => !removed.has(m.index)).map((m) => m.converted);
    if (keptPicks.length === 0) {
      setCodeState({ kind: "ready", code: null });
      return;
    }
    setCodeState({ kind: "updating" });
    const controller = new AbortController();
    // Wait a moment so removing several picks quickly sends one request, not many.
    const timer = setTimeout(() => {
      rebuildCode(result.target.id, keptPicks, controller.signal)
        .then((r) => setCodeState({ kind: "ready", code: r.new_code }))
        .catch((err) => {
          if (controller.signal.aborted) return;
          setCodeState({
            kind: "error",
            message: err instanceof ApiError ? err.message : "Couldn't update the code.",
          });
        });
    }, 400);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [removed, retry, result]);

  function toggle(index: number) {
    setRemoved((prev) => {
      const next = new Set(prev);
      if (next.has(index)) next.delete(index);
      else next.add(index);
      return next;
    });
  }

  const target = result.target.display_name;

  return (
    <section aria-labelledby="result-heading" className="mt-6 space-y-4">
      <h2 id="result-heading" ref={headingRef} tabIndex={-1} className="text-lg font-bold outline-none">
        {result.source.display_name} → {target}
      </h2>

      <DataSourceBanner source={result.source} target={result.target} />

      {/* Old vs new total odds */}
      <div className="grid grid-cols-2 gap-3">
        <div className="rounded-2xl bg-white p-4 ring-1 ring-stone-200 dark:bg-stone-900 dark:ring-stone-800">
          <p className="text-sm text-stone-500 dark:text-stone-400">Original total odds</p>
          <p className="mt-1 font-mono text-3xl font-bold">{formatOdds(result.old_total_odds)}</p>
          <p className="mt-1 text-sm text-stone-500 dark:text-stone-400">
            {plural(rows.length, "pick")} on {result.source.display_name}
          </p>
        </div>
        <div className="rounded-2xl bg-white p-4 ring-1 ring-stone-200 dark:bg-stone-900 dark:ring-stone-800">
          <p className="text-sm text-stone-500 dark:text-stone-400">New total odds</p>
          <p className="mt-1 font-mono text-3xl font-bold" aria-live="polite">{formatOdds(newTotal)}</p>
          <p className="mt-1 text-sm text-stone-500 dark:text-stone-400">
            {plural(kept.length, "pick")} on {target}
          </p>
        </div>
      </div>

      {isDifferent && (
        <div role="alert" className="flex gap-3 rounded-2xl border-2 border-red-600 bg-red-50 p-4 text-red-950 dark:border-red-500 dark:bg-red-950/60 dark:text-red-100">
          <WarningIcon className="mt-0.5 h-6 w-6 shrink-0" />
          <div>
            <p className="font-bold">This slip is NOT the same as the original.</p>
            <ul className="mt-1 list-disc pl-5 text-sm">
              {dropped > 0 && (
                <li>{plural(dropped, "pick")} not offered on {target} {dropped === 1 ? "was" : "were"} left out.</li>
              )}
              {removed.size > 0 && <li>You removed {plural(removed.size, "pick")}.</li>}
            </ul>
          </div>
        </div>
      )}
      {oddsChanged > 0 && (
        <p className="rounded-2xl bg-amber-50 px-4 py-3 text-sm text-amber-950 dark:bg-amber-950/50 dark:text-amber-100">
          Odds are different on {plural(oddsChanged, "pick")}. New totals use {target}&rsquo;s odds.
        </p>
      )}

      {/* The new booking code */}
      <div className="rounded-2xl bg-indigo-800 p-4 text-white dark:bg-indigo-900">
        <p className="text-sm text-indigo-200">New code for {target}</p>
        {codeState.kind === "ready" && codeState.code && (
          <div className="mt-2 flex flex-wrap items-center justify-between gap-3">
            <p className="font-mono text-3xl font-bold tracking-widest break-all">{codeState.code}</p>
            <CopyButton text={codeState.code} />
          </div>
        )}
        {codeState.kind === "ready" && !codeState.code && (
          <p className="mt-2 font-semibold">
            No code: there are no picks left that {target} offers.
          </p>
        )}
        {codeState.kind === "updating" && (
          <p className="mt-2 flex items-center gap-2 font-semibold" aria-live="polite">
            <Spinner /> Updating code…
          </p>
        )}
        {codeState.kind === "error" && (
          <div className="mt-2 flex flex-wrap items-center justify-between gap-3">
            <p className="font-semibold" role="alert">{codeState.message}</p>
            <button
              type="button"
              onClick={() => setRetry((n) => n + 1)}
              className="rounded-xl bg-white px-4 py-2 font-semibold text-indigo-900 hover:bg-indigo-50"
            >
              Try again
            </button>
          </div>
        )}
      </div>

      <ul className="space-y-3">
        {rows.map((r) => (
          <PickCard
            key={r.index}
            original={r.original}
            converted={r.converted}
            status={r.status}
            reasonText={r.reasonText}
            targetName={target}
            removed={removed.has(r.index)}
            onRemove={() => toggle(r.index)}
            onUndo={() => toggle(r.index)}
          />
        ))}
      </ul>
    </section>
  );
}

function names(companies: Company[]): string {
  return companies.map((c) => c.display_name).join(" and ");
}

/** One line saying where this result's data comes from: real odds, demo data, or a mix. */
function DataSourceBanner({ source, target }: { source: Company; target: Company }) {
  const both = [source, target];
  const kinds = both.map(companyKind);
  if (kinds.every((k) => k === "live")) return null;

  const withRealOdds = both.filter((c) => companyKind(c) !== "demo"); // real odds or live
  const demo = both.filter((c) => companyKind(c) === "demo");
  // A company with real odds but not live still only makes Crossover codes.
  const codesNote = companyKind(target) === "real"
    ? ` The new code works only on Crossover for now, not on ${target.display_name}’s site.`
    : "";

  if (demo.length === 0) {
    return (
      <p className="flex items-start gap-2 rounded-xl bg-emerald-50 px-3 py-2 text-sm font-medium text-emerald-950 dark:bg-emerald-950/60 dark:text-emerald-100">
        <RealOddsBadge />
        <span>Using real odds from {names(withRealOdds)}.{codesNote}</span>
      </p>
    );
  }
  if (withRealOdds.length === 0) {
    return (
      <p className="flex items-center gap-2 rounded-xl bg-amber-100 px-3 py-2 text-sm font-medium text-amber-950 dark:bg-amber-950/60 dark:text-amber-100">
        Development data — made up, not from this company.
      </p>
    );
  }
  return (
    <p className="flex items-start gap-2 rounded-xl bg-amber-100 px-3 py-2 text-sm font-medium text-amber-950 dark:bg-amber-950/60 dark:text-amber-100">
      <span>
        Real odds from {names(withRealOdds)}. {names(demo)} uses made-up development data.
        {codesNote}
      </span>
    </p>
  );
}
