import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";

/** A company the user may pick. Only supported companies are ever passed in. */
export type CompanyOption = { id: string; display_name: string; tested?: boolean };

/** "Db-bet" -> "dbbet", "Piga Bet" -> "pigabet": typing either spelling finds it. */
function squash(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9]/g, "");
}

type Props = {
  label: string;
  companies: CompanyOption[];
  value: string;
  onChange: (id: string) => void;
  disabled?: boolean;
  otherValue?: string;  // the company picked on the other side, marked in the list
  otherLabel?: string;  // "From" / "To"
  statusText?: string;  // e.g. "Loading…" or "Unavailable" instead of a company name
};

export function CompanyPicker({ label, companies, value, onChange, disabled, otherValue, otherLabel, statusText }: Props) {
  const uid = useId();
  const buttonId = `${uid}-button`;
  const listId = `${uid}-list`;
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const popoverRef = useRef<HTMLDivElement>(null);

  const selected = companies.find((c) => c.id === value);
  const matches = useMemo(() => {
    const q = squash(query);
    return q ? companies.filter((c) => squash(c.display_name).includes(q) || c.id.includes(q)) : companies;
  }, [companies, query]);

  function openList() {
    setQuery("");
    setActive(Math.max(0, companies.findIndex((c) => c.id === value)));
    setOpen(true);
  }

  function close(returnFocus = true) {
    setOpen(false);
    if (returnFocus) buttonRef.current?.focus();
  }

  function choose(c: CompanyOption) {
    onChange(c.id);
    close();
  }

  // Close when the user taps or clicks anywhere else on the page.
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) close(false);
    };
    document.addEventListener("pointerdown", onDown);
    return () => document.removeEventListener("pointerdown", onDown);
  }, [open]);

  // Make sure the whole open list is on screen (phones) and the highlighted row is visible.
  useEffect(() => {
    if (!open) return;
    // Wait one frame so this runs after the search box's own focus-scroll.
    const frame = requestAnimationFrame(() => popoverRef.current?.scrollIntoView({ block: "nearest" }));
    return () => cancelAnimationFrame(frame);
  }, [open]);
  useEffect(() => {
    listRef.current?.querySelector(`[data-index="${active}"]`)?.scrollIntoView({ block: "nearest" });
  }, [active, open]);

  function onSearchKey(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive((i) => Math.min(i + 1, matches.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((i) => Math.max(i - 1, 0));
    } else if (e.key === "Enter") {
      e.preventDefault(); // don't submit the form
      if (matches[active]) choose(matches[active]);
    } else if (e.key === "Escape") {
      e.preventDefault();
      close();
    } else if (e.key === "Tab") {
      close(false);
    }
  }

  const count = companies.length;

  return (
    <div ref={rootRef} className="relative">
      <label htmlFor={buttonId} className="mb-1.5 block text-sm font-semibold">{label}</label>
      <button
        ref={buttonRef}
        id={buttonId}
        type="button"
        disabled={disabled}
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={() => (open ? close() : openList())}
        className="flex w-full items-center gap-2 rounded-xl border border-stone-300 bg-white px-3 py-3 text-left text-base font-medium focus:border-indigo-600 focus:outline-2 focus:outline-indigo-600/30 disabled:opacity-60 dark:border-stone-700 dark:bg-stone-900"
      >
        <span className="min-w-0 flex-1 truncate">
          {statusText ?? (selected ? selected.display_name : "Choose a company")}
        </span>
        <svg viewBox="0 0 20 20" className={`h-4 w-4 shrink-0 text-stone-500 transition-transform ${open ? "rotate-180" : ""}`} aria-hidden>
          <path d="M5 7.5l5 5 5-5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>

      {open && (
        <div ref={popoverRef} className="absolute inset-x-0 top-full z-20 mt-1 scroll-mb-4 overflow-hidden rounded-xl border border-stone-300 bg-white shadow-lg dark:border-stone-700 dark:bg-stone-900">
          <input
            autoFocus
            type="search"
            role="combobox"
            aria-label={`Search companies for ${label}`}
            aria-expanded="true"
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={matches[active] ? `${uid}-opt-${matches[active].id}` : undefined}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActive(0);
            }}
            onKeyDown={onSearchKey}
            placeholder={`Search ${count} supported ${count === 1 ? "company" : "companies"}…`}
            autoComplete="off"
            autoCorrect="off"
            spellCheck={false}
            className="w-full border-b border-stone-200 bg-stone-50 px-3 py-3 text-base outline-none placeholder:text-stone-400 dark:border-stone-800 dark:bg-stone-950"
          />
          <ul ref={listRef} id={listId} role="listbox" aria-label={label} className="max-h-64 overflow-y-auto py-1">
            {matches.length === 0 && (
              <li className="px-3 py-3 text-sm text-stone-500 dark:text-stone-400">
                No supported company matches &ldquo;{query}&rdquo;
              </li>
            )}
            {matches.map((c, i) => (
              <li
                key={c.id}
                id={`${uid}-opt-${c.id}`}
                data-index={i}
                role="option"
                aria-selected={c.id === value}
                onPointerEnter={() => setActive(i)}
                onClick={() => choose(c)}
                className={`flex cursor-pointer items-center gap-2 px-3 py-2 ${
                  i === active ? "bg-indigo-50 dark:bg-indigo-950" : ""
                } ${c.id === value ? "font-semibold" : ""}`}
              >
                <span className="min-w-0 flex-1">
                  <span className="block truncate">{c.display_name}</span>
                  {c.tested === false ? (
                    <span className="block text-xs font-medium text-amber-700 dark:text-amber-400">Not yet tested</span>
                  ) : (
                    <span className="block text-xs font-medium text-emerald-700 dark:text-emerald-400">Supported</span>
                  )}
                </span>
                {c.id === otherValue && otherLabel && (
                  <span className="text-xs text-stone-500 dark:text-stone-400">{otherLabel}</span>
                )}
                {c.id === value && (
                  <svg viewBox="0 0 20 20" className="h-4 w-4 shrink-0 text-indigo-600 dark:text-indigo-400" aria-hidden>
                    <path d="M4 10.5l4 4 8-9" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
