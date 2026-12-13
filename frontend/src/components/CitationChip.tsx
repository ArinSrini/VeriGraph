"use client";

import { useId, useRef, useState } from "react";
import type { Evidence } from "@/lib/types";

/** A chunk id; hover or focus shows the passage it points to. */
export function CitationChip({ id, evidence }: { id: string; evidence?: Evidence }) {
  const [open, setOpen] = useState(false);
  const pid = useId();
  const ref = useRef<HTMLButtonElement>(null);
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
        <span id={pid} role="tooltip" className="evidence-pop" style={{ left: 0, top: 30 }}>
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
