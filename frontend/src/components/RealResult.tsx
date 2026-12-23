import { useEffect, useRef } from "react";
import type { ConvertResult } from "../api";
import { formatOdds, plural } from "../format";
import { CopyButton } from "./CopyButton";
import { WarningIcon } from "./icons";

/** Only show links to normal web pages (never javascript: or other schemes). */
function safeUrl(url: string | null): string | null {
  if (!url) return null;
  try {
    const u = new URL(url);
    return u.protocol === "https:" || u.protocol === "http:" ? u.href : null;
  } catch {
    return null;
  }
}

/** Result of a REAL code converted by an outside service (BetRelay / ManageBetCodes). */
export function RealResult({ result }: { result: ConvertResult }) {
  const headingRef = useRef<HTMLHeadingElement>(null);
  useEffect(() => headingRef.current?.focus(), []);

  const real = result.real!;
  const source = result.source.display_name;
  const target = result.target.display_name;
  const missing = real.missing ?? [];
  const skipped = Math.max(real.skipped ?? 0, missing.length);
  const isDifferent = real.partial || skipped > 0;
  // BetRelay doesn't say whether it left picks out; never claim nothing is missing.
  const unknownIfComplete = !isDifferent && real.skipped == null;
  const link = safeUrl(real.share_url);
  const tile = "rounded-2xl bg-white p-4 ring-1 ring-stone-200 dark:bg-stone-900 dark:ring-stone-800";

  return (
    <section aria-labelledby="result-heading" className="mt-6 space-y-4">
      <h2 id="result-heading" ref={headingRef} tabIndex={-1} className="text-lg font-bold outline-none">
        {source} → {target}
      </h2>

      <p className="flex items-start gap-2 rounded-xl bg-emerald-50 px-3 py-2 text-sm font-medium text-emerald-950 dark:bg-emerald-950/60 dark:text-emerald-100">
        <span className="shrink-0 rounded-md bg-emerald-100 px-1.5 py-0.5 text-[11px] font-bold tracking-wide text-emerald-900 uppercase dark:bg-emerald-950 dark:text-emerald-300">
          Real code
        </span>
        <span>A real {target} code, converted by {real.provider_name}. It works on {target}&rsquo;s own site.</span>
      </p>

      {isDifferent && (
        <div role="alert" className="flex gap-3 rounded-2xl border-2 border-red-600 bg-red-50 p-4 text-red-950 dark:border-red-500 dark:bg-red-950/60 dark:text-red-100">
          <WarningIcon className="mt-0.5 h-6 w-6 shrink-0" />
          <div>
            <p className="font-bold">This slip is NOT the same as the original.</p>
            <p className="mt-1 text-sm">
              {skipped > 0
                ? `${plural(skipped, "pick")} couldn’t be converted and ${skipped === 1 ? "was" : "were"} left out` +
                  (missing.length > 0 ? ":" : ".")
                : "Some picks couldn’t be converted and were left out."}
            </p>
            {missing.length > 0 ? (
              <ul className="mt-2 list-disc space-y-1 pl-5 text-sm">
                {missing.map((m, i) => <li key={i}>{m}</li>)}
              </ul>
            ) : (
              <p className="mt-1 text-sm">
                {real.provider_name} didn&rsquo;t say which ones. Check the slip on {target} before betting.
              </p>
            )}
          </div>
        </div>
      )}
      {unknownIfComplete && (
        <p className="rounded-2xl bg-amber-50 px-4 py-3 text-sm text-amber-950 dark:bg-amber-950/50 dark:text-amber-100">
          {real.provider_name} doesn&rsquo;t report whether any picks were left out. Compare the slip
          on {target} with your original before betting.
        </p>
      )}

      <div className="grid grid-cols-2 gap-3">
        <div className={tile}>
          <p className="text-sm text-stone-500 dark:text-stone-400">Original total odds</p>
          <p className="mt-1 font-mono text-3xl font-bold">{formatOdds(result.old_total_odds)}</p>
          <p className="mt-1 text-sm text-stone-500 dark:text-stone-400">on {source}</p>
        </div>
        <div className={tile}>
          <p className="text-sm text-stone-500 dark:text-stone-400">New total odds</p>
          <p className="mt-1 font-mono text-3xl font-bold">{formatOdds(result.new_total_odds)}</p>
          <p className="mt-1 text-sm text-stone-500 dark:text-stone-400">
            {real.converted != null ? `${plural(real.converted, "pick")} on ${target}` : `on ${target}`}
          </p>
        </div>
      </div>

      <div className="rounded-2xl bg-indigo-800 p-4 text-white dark:bg-indigo-900">
        <p className="text-sm text-indigo-200">New code for {target}</p>
        <div className="mt-2 flex flex-wrap items-center justify-between gap-3">
          <p className="font-mono text-3xl font-bold tracking-widest break-all">{result.new_code}</p>
          <CopyButton text={result.new_code ?? ""} />
        </div>
        {link && (
          <a href={link} target="_blank" rel="noopener noreferrer"
            className="mt-3 inline-block text-sm font-semibold text-indigo-100 underline underline-offset-2 hover:text-white">
            Open this slip on {target} ↗
          </a>
        )}
      </div>

      {real.selections.length > 0 ? (
        <ul className="space-y-3">
          {real.selections.map((s, i) => (
            <li key={i} className={tile}>
              <h3 className="text-base font-bold">{s.home} v {s.away}</h3>
              <dl className="mt-3 grid grid-cols-2 gap-x-3 gap-y-2 text-sm">
                <div>
                  <dt className="text-stone-500 dark:text-stone-400">Market</dt>
                  <dd className="font-medium">{s.market || "–"}</dd>
                </div>
                <div>
                  <dt className="text-stone-500 dark:text-stone-400">Pick</dt>
                  <dd className="font-medium">{s.pick || "–"}</dd>
                </div>
                <div>
                  <dt className="text-stone-500 dark:text-stone-400">Old odds</dt>
                  <dd className="font-mono text-base font-semibold">{formatOdds(s.source_odds)}</dd>
                </div>
                <div>
                  <dt className="text-stone-500 dark:text-stone-400">New odds</dt>
                  <dd className="font-mono text-base font-semibold">{formatOdds(s.target_odds)}</dd>
                </div>
              </dl>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-stone-600 dark:text-stone-400">
          {real.provider_name} doesn&rsquo;t list the individual games for a conversion. Open the code
          on {target} to see them.
        </p>
      )}
    </section>
  );
}
