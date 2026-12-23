import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, convertCode, getConverters, type CompanySupport, type ConvertResult } from "./api";
import { ConvertForm, type SupportState } from "./components/ConvertForm";
import { Footer } from "./components/Footer";
import { RealResult } from "./components/RealResult";
import { Result } from "./components/Result";
import { ThemeToggle } from "./components/ThemeToggle";
import { LogoMark, WarningIcon } from "./components/icons";

const PAIR_KEY = "crossover-pair-v3";

function readJson<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    return fallback;
  }
}

export default function App() {
  // Companies come ONLY from ManageBetCodes' support list (GET /api/converters). Nothing is
  // cached on the phone and nothing else is shown, so an unsupported company never appears.
  const [support, setSupport] = useState<CompanySupport[]>([]);
  const [supportState, setSupportState] = useState<SupportState>("loading");

  const savedPair = readJson<{ source?: string; target?: string }>(PAIR_KEY, {});
  const [source, setSource] = useState(savedPair.source ?? "");
  const [target, setTarget] = useState(savedPair.target ?? "");
  const [code, setCode] = useState("");

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ConvertResult | null>(null);
  const [resultId, setResultId] = useState(0);
  const errorRef = useRef<HTMLDivElement>(null);

  // On a phone the error box can land below the screen: bring it into view.
  useEffect(() => {
    if (error && !loading) errorRef.current?.focus();
  }, [error, loading]);

  const loadSupport = useCallback(() => {
    setSupportState("loading");
    getConverters()
      .then((r) => {
        setSupport(r.companies);
        setSupportState("ready");
      })
      .catch(() => {
        setSupport([]);
        setSupportState("error"); // Convert stays disabled; no fallback list
      });
  }, []);

  useEffect(loadSupport, [loadSupport]);

  const fromOptions = useMemo(() => support.filter((c) => c.can_convert_from), [support]);
  const toOptions = useMemo(() => support.filter((c) => c.can_convert_to), [support]);

  // Keep the choices on supported companies, and on two different ones when possible.
  useEffect(() => {
    if (supportState !== "ready") return;
    const fromIds = fromOptions.map((c) => c.id);
    const toIds = toOptions.map((c) => c.id);
    const s = fromIds.includes(source) ? source : fromIds[0] ?? "";
    const t = toIds.includes(target) && target !== s ? target : toIds.find((id) => id !== s) ?? "";
    if (s !== source) setSource(s);
    if (t !== target) setTarget(t);
  }, [supportState, fromOptions, toOptions, source, target]);

  useEffect(() => {
    if (source && target) localStorage.setItem(PAIR_KEY, JSON.stringify({ source, target }));
  }, [source, target]);

  async function convert() {
    setLoading(true);
    setError(null);
    try {
      const r = await convertCode(code.trim(), source, target);
      setResult(r);
      setResultId((n) => n + 1); // fresh result view
    } catch (err) {
      setResult(null);
      setError(err instanceof ApiError ? err.message : "Something went wrong. Please try again.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="flex min-h-dvh flex-col">
      <header className="mx-auto flex w-full max-w-xl items-center justify-between px-4 pt-4">
        <div className="flex items-center gap-2.5">
          <LogoMark />
          <span className="text-xl font-extrabold tracking-tight">Crossover</span>
        </div>
        <ThemeToggle />
      </header>

      <main className="mx-auto w-full max-w-xl flex-1 px-4">
        <div className="mt-6 mb-5">
          <h1 className="text-2xl leading-tight font-extrabold sm:text-3xl">
            Move your slip to another betting company
          </h1>
          <p className="mt-2 text-stone-600 dark:text-stone-400">
            Paste a booking code, choose where it&rsquo;s from and where you want it. We rebuild the
            slip and give you a new code, so you don&rsquo;t have to re-enter every pick by hand.
          </p>
        </div>

        <ConvertForm
          fromOptions={fromOptions}
          toOptions={toOptions}
          supportState={supportState}
          onRetrySupport={loadSupport}
          code={code}
          source={source}
          target={target}
          loading={loading}
          onCode={setCode}
          onSource={setSource}
          onTarget={setTarget}
          onSubmit={convert}
        />

        {loading && (
          <div className="mt-6 space-y-3" aria-hidden>
            {[0, 1, 2].map((i) => (
              <div key={i} className="h-36 animate-pulse rounded-2xl bg-stone-200 dark:bg-stone-800" />
            ))}
          </div>
        )}

        {error && !loading && (
          <div ref={errorRef} tabIndex={-1} role="alert" className="mt-6 flex scroll-mt-4 gap-3 rounded-2xl border border-red-300 outline-none bg-red-50 p-4 text-red-900 dark:border-red-800 dark:bg-red-950/60 dark:text-red-100">
            <WarningIcon className="mt-0.5 h-5 w-5 shrink-0" />
            <div>
              <p className="font-semibold">Couldn&rsquo;t convert this code</p>
              <p className="mt-1 text-sm">{error}</p>
            </div>
          </div>
        )}

        {result && !loading && (result.real
          ? <RealResult key={resultId} result={result} />
          : <Result key={resultId} result={result} />)}
      </main>

      <Footer />
    </div>
  );
}
