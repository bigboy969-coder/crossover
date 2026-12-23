import { useState } from "react";
import { MoonIcon, SunIcon } from "./icons";

export function ThemeToggle() {
  const [dark, setDark] = useState(() => document.documentElement.classList.contains("dark"));

  function toggle() {
    const next = !dark;
    document.documentElement.classList.toggle("dark", next);
    localStorage.setItem("crossover-theme", next ? "dark" : "light");
    setDark(next);
  }

  return (
    <button
      type="button"
      onClick={toggle}
      aria-label={dark ? "Switch to light mode" : "Switch to dark mode"}
      className="rounded-full p-2.5 text-stone-600 hover:bg-stone-200 focus-visible:outline-2 focus-visible:outline-indigo-600 dark:text-stone-300 dark:hover:bg-stone-800"
    >
      {dark ? <SunIcon /> : <MoonIcon />}
    </button>
  );
}
