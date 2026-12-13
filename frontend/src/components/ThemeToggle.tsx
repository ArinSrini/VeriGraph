"use client";

import { useSyncExternalStore } from "react";

type Theme = "light" | "dark";
const NAME: Record<Theme, string> = { light: "Enamel", dark: "Night turn" };

/** Two designed scenes, named after the world. The switch wipes outward from the button. */
export function ThemeToggle() {
  // the theme lives on <html data-theme> (set before paint); subscribe to it rather than copy it
  const theme = useSyncExternalStore<Theme | null>(
    (cb) => {
      const mo = new MutationObserver(cb);
      mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
      return () => mo.disconnect();
    },
    () => (document.documentElement.dataset.theme as Theme) || "light",
    () => null,
  );

  function toggle(e: React.MouseEvent<HTMLButtonElement>) {
    const next: Theme = theme === "dark" ? "light" : "dark";
    const apply = () => {
      document.documentElement.dataset.theme = next;
      try {
        localStorage.setItem("theme", next);
      } catch {}
      document.querySelector('meta[name="theme-color"]')?.setAttribute("content", next === "dark" ? "#141916" : "#e3e6dd");
    };
    const doc = document as Document & { startViewTransition?: (cb: () => void) => { ready: Promise<void> } };
    if (!doc.startViewTransition || matchMedia("(prefers-reduced-motion: reduce)").matches) return apply();
    const { clientX: x, clientY: y } = e;
    const r = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    doc.startViewTransition(apply).ready.then(() =>
      document.documentElement.animate(
        { clipPath: [`circle(0 at ${x}px ${y}px)`, `circle(${r}px at ${x}px ${y}px)`] },
        { duration: 640, easing: "cubic-bezier(0.65,0,0.35,1)", pseudoElement: "::view-transition-new(root)" },
      ),
    );
  }

  const next: Theme = theme === "dark" ? "light" : "dark";
  return (
    <button type="button" className="btn" style={{ minHeight: 36, minWidth: 36, padding: "0 11px" }} onClick={toggle} aria-label={`Switch to ${NAME[next]}`}>
      <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
        <circle cx="6" cy="6" r="5" fill={theme === "dark" ? "var(--lamp-on)" : "var(--track)"} />
      </svg>
      <span className="theme-name" suppressHydrationWarning>{theme ? NAME[theme] : "Theme"}</span>
    </button>
  );
}
