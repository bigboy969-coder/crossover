import type { Pick } from "../api";
import { formatKickoff, formatOdds, marketLabel, outcomeLabel } from "../format";
import { CloseIcon } from "./icons";

export type CardStatus = "matched" | "odds_changed" | "not_offered";

type Props = {
  original: Pick;
  converted: Pick | null;
  status: CardStatus;
  reasonText?: string;
  targetName: string;
  removed: boolean;
  onRemove?: () => void;
  onUndo?: () => void;
};

const BADGES: Record<CardStatus | "removed", { text: string; className: string }> = {
  matched: {
    text: "Matched",
    className: "bg-emerald-100 text-emerald-900 dark:bg-emerald-950 dark:text-emerald-300",
  },
  odds_changed: {
    text: "Odds changed",
    className: "bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-300",
  },
  not_offered: {
    text: "Not offered",
    className: "bg-red-100 text-red-900 dark:bg-red-950 dark:text-red-300",
  },
  removed: {
    text: "Removed",
    className: "bg-stone-200 text-stone-700 dark:bg-stone-800 dark:text-stone-300",
  },
};

export function PickCard({ original, converted, status, reasonText, targetName, removed, onRemove, onUndo }: Props) {
  const badge = BADGES[removed ? "removed" : status];
  const dimmed = removed || status === "not_offered";
  const renamed =
    converted && (converted.home !== original.home || converted.away !== original.away);
  const match = `${original.home} v ${original.away}`;

  return (
    <li
      className={`rounded-2xl bg-white p-4 ring-1 ring-stone-200 dark:bg-stone-900 dark:ring-stone-800 ${
        dimmed ? "opacity-75" : ""
      }`}
    >
      <div className="flex items-start justify-between gap-3">
        <span className={`rounded-full px-2.5 py-1 text-xs font-bold ${badge.className}`}>{badge.text}</span>
        {converted && !removed && onRemove && (
          <button
            type="button"
            onClick={onRemove}
            aria-label={`Remove ${match} from the slip`}
            className="-m-1 flex items-center gap-1 rounded-lg p-1.5 text-sm text-stone-500 hover:bg-stone-100 hover:text-stone-900 dark:hover:bg-stone-800 dark:hover:text-stone-100"
          >
            <CloseIcon /> Remove
          </button>
        )}
        {removed && onUndo && (
          <button
            type="button"
            onClick={onUndo}
            className="-m-1 rounded-lg p-1.5 text-sm font-semibold text-indigo-700 hover:bg-indigo-50 dark:text-indigo-300 dark:hover:bg-indigo-950"
          >
            Undo
          </button>
        )}
      </div>

      <h3 className={`mt-2 text-base font-bold ${removed ? "line-through" : ""}`}>{match}</h3>
      <p className="text-sm text-stone-600 dark:text-stone-400">{formatKickoff(original.kickoff)}</p>
      {renamed && (
        <p className="text-sm text-stone-600 dark:text-stone-400">
          On {targetName}: {converted.home} v {converted.away}
        </p>
      )}

      <dl className="mt-3 grid grid-cols-2 gap-x-3 gap-y-2 text-sm">
        <div>
          <dt className="text-stone-500 dark:text-stone-400">Market</dt>
          <dd className="font-medium">{marketLabel(original.market)}</dd>
        </div>
        <div>
          <dt className="text-stone-500 dark:text-stone-400">Pick</dt>
          <dd className="font-medium">{outcomeLabel(original)}</dd>
        </div>
        <div>
          <dt className="text-stone-500 dark:text-stone-400">Old odds</dt>
          <dd className="font-mono text-base font-semibold">{formatOdds(original.odds)}</dd>
        </div>
        <div>
          <dt className="text-stone-500 dark:text-stone-400">New odds</dt>
          <dd className="font-mono text-base font-semibold">{formatOdds(converted?.odds ?? null)}</dd>
        </div>
      </dl>

      {status === "not_offered" && reasonText && (
        <p className="mt-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-900 dark:bg-red-950/50 dark:text-red-200">
          {reasonText} on {targetName}. This pick is left out of the new slip.
        </p>
      )}
    </li>
  );
}
