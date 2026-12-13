"use client";

import { useId, useLayoutEffect, useRef, useState } from "react";
import type { Evidence } from "@/lib/types";

/** A chunk id; hover or focus shows the passage it points to. */
export function CitationChip({ id, evidence }: { id: string; evidence?: Evidence }) {
  const [open, setOpen] = useState(false);
  const pid = useId();
  const ref = useRef<HTMLButtonElement>(null);
  const pop = useRef<HTMLSpanElement>(null);
  // open downward unless the card would run under the composer (or off screen) and there is
  // more room above; measured on the real card, before paint, so it never flickers
  useLayoutEffect(() => {
    const el = pop.current;
    const chip = ref.current;
    if (!open || !el || !chip) return;
    const floor = document.querySelector(".composer")?.getBoundingClientRect().top ?? window.innerHeight;
    const c = chip.getBoundingClientRect();
    const h = el.offsetHeight;
    const below = floor - c.bottom - 8;
    const above = c.top - 72; // under the top bar
    const up = h > below && above > below;
    el.style.top = up ? "auto" : "30px";
    el.style.bottom = up ? "30px" : "auto";
  }, [open]);
  const excerpt = evidence?.text.replace(/\*\*|`/g, "") ?? "";
  return (
    <span style={{ position: "relative" }} onMouseEnter={() => setOpen(true)} onMouseLeave={() => setOpen(false)}>
      <button
        ref={ref}
        type="button"
        className="cite"
        aria-expanded={open}
        aria-describedby={open ? pid : undefined}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onClick={() => setOpen((o) => !o)}
        onKeyDown={(e) => e.key === "Escape" && setOpen(false)}
      >
        {id}
      </button>
      {open && (
        <span ref={pop} id={pid} role="tooltip" className="evidence-pop" style={{ left: 0, top: 30 }}>
          <header>
            <span className="plate plate--quiet">{evidence ? evidence.doc_title : "Source"}</span>
            {evidence ? <span className="mono">{evidence.sources.join(" + ")}</span> : null}
          </header>
          <p>{evidence ? (excerpt.length > 420 ? `${excerpt.slice(0, 420)}…` : excerpt) : "The passage arrives with the final answer."}</p>
        </span>
      )}
    </span>
  );
}
