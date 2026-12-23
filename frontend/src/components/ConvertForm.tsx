import type { FormEvent } from "react";
import { CompanyPicker, type CompanyOption } from "./CompanyPicker";
import { Spinner, SwapIcon } from "./icons";

export type SupportState = "loading" | "ready" | "error";

type Props = {
  // Only companies ManageBetCodes supports (from GET /api/converters); everything else is hidden.
  fromOptions: CompanyOption[];  // can be converted FROM
  toOptions: CompanyOption[];    // can be converted TO
  supportState: SupportState;
  onRetrySupport: () => void;
  code: string;
  source: string;
  target: string;
  loading: boolean;
  onCode: (v: string) => void;
  onSource: (v: string) => void;
  onTarget: (v: string) => void;
  onSubmit: () => void;
};

export function ConvertForm(p: Props) {
  const ready = p.supportState === "ready";
  const statusText = p.supportState === "loading" ? "Loading…" : p.supportState === "error" ? "Unavailable" : undefined;
  const sourceOk = p.fromOptions.some((c) => c.id === p.source);
  const targetOk = p.toOptions.some((c) => c.id === p.target);
  const sameCompany = p.source !== "" && p.source === p.target;
  const untested = [p.fromOptions.find((c) => c.id === p.source), p.toOptions.find((c) => c.id === p.target)]
    .filter((c): c is CompanyOption => !!c && c.tested === false);
  const noneSupported = ready && (p.fromOptions.length === 0 || p.toOptions.length === 0);
  const canSubmit = ready && !p.loading && p.code.trim() !== "" && sourceOk && targetOk && !sameCompany;
  // Swapping only makes sense if each company also works in the other direction.
  const canSwap = ready && p.toOptions.some((c) => c.id === p.source) &&
    p.fromOptions.some((c) => c.id === p.target);

  function submit(e: FormEvent) {
    e.preventDefault();
    if (canSubmit) p.onSubmit();
  }

  function swap() {
    if (!canSwap) return;
    p.onSource(p.target);
    p.onTarget(p.source);
  }

  return (
    <form onSubmit={submit} className="space-y-5 rounded-3xl bg-white p-5 shadow-sm ring-1 ring-stone-200 dark:bg-stone-900 dark:ring-stone-800">
      <div>
        <label htmlFor="code" className="mb-1.5 block text-sm font-semibold">
          Booking code
        </label>
        <input
          id="code"
          value={p.code}
          onChange={(e) => p.onCode(e.target.value)}
          placeholder="Paste your booking code"
          autoComplete="off"
          autoCapitalize="characters"
          autoCorrect="off"
          spellCheck={false}
          maxLength={40}
          className="w-full rounded-xl border border-stone-300 bg-stone-50 px-4 py-3.5 font-mono text-xl tracking-widest uppercase placeholder:font-sans placeholder:text-base placeholder:tracking-normal placeholder:normal-case focus:border-indigo-600 focus:outline-2 focus:outline-indigo-600/30 dark:border-stone-700 dark:bg-stone-950"
        />
      </div>

      {/* Phones: From / swap / To stacked. Wider screens: side by side. */}
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-[1fr_auto_1fr] sm:items-end">
        <CompanyPicker label="From" companies={p.fromOptions} value={p.source} onChange={p.onSource}
          disabled={!ready || p.fromOptions.length === 0} statusText={statusText}
          otherValue={p.target} otherLabel="To" />
        <button
          type="button"
          onClick={swap}
          disabled={!canSwap}
          aria-label="Swap from and to"
          className="-my-1 justify-self-center rounded-full p-2.5 sm:my-0 sm:mb-1 sm:rotate-90 text-indigo-700 hover:bg-indigo-50 focus-visible:outline-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:opacity-40 dark:text-indigo-300 dark:hover:bg-indigo-950"
        >
          <SwapIcon />
        </button>
        <CompanyPicker label="To" companies={p.toOptions} value={p.target} onChange={p.onTarget}
          disabled={!ready || p.toOptions.length === 0} statusText={statusText}
          otherValue={p.source} otherLabel="From" />
      </div>

      {untested.length > 0 && (
        <p className="-mt-2 rounded-xl bg-amber-50 px-3 py-2 text-sm text-amber-950 dark:bg-amber-950/50 dark:text-amber-100">
          Not yet tested: {untested.map((c) => c.display_name).join(" and ")}. Conversions with Tanzanian
          codes haven&rsquo;t been confirmed yet, so check the new slip before betting.
        </p>
      )}
      {p.supportState === "loading" && (
        <p className="-mt-2 text-sm text-stone-600 dark:text-stone-400" aria-live="polite">
          Loading bookmakers… If the server was asleep, this can take up to a minute.
        </p>
      )}
      {p.supportState === "error" && (
        <div role="alert" className="-mt-1 flex items-center justify-between gap-3 rounded-xl bg-red-50 px-3 py-2 text-sm text-red-900 dark:bg-red-950/60 dark:text-red-100">
          <span>Couldn&rsquo;t load the supported bookmakers. Try again later.</span>
          <button type="button" onClick={p.onRetrySupport}
            className="shrink-0 rounded-lg bg-red-700 px-3 py-1.5 font-semibold text-white hover:bg-red-600">
            Retry
          </button>
        </div>
      )}
      {noneSupported && (
        <p role="alert" className="-mt-2 text-sm text-red-700 dark:text-red-400">
          No bookmakers can be converted right now. Try again later.
        </p>
      )}
      {sameCompany && (
        <p className="-mt-2 text-sm text-red-700 dark:text-red-400">Choose two different companies.</p>
      )}

      <button
        type="submit"
        disabled={!canSubmit}
        className="flex w-full items-center justify-center gap-2 rounded-xl bg-indigo-700 px-4 py-4 text-lg font-bold text-white hover:bg-indigo-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:bg-stone-300 disabled:text-stone-500 dark:bg-indigo-500 dark:hover:bg-indigo-400 dark:disabled:bg-stone-800 dark:disabled:text-stone-500"
      >
        {p.loading ? <><Spinner /> Converting…</> : "Convert"}
      </button>
    </form>
  );
}
