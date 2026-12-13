"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import { AboutPanel } from "./AboutPanel";
import { AspectGlyph } from "./AspectGlyph";
import { ThemeToggle } from "./ThemeToggle";

const LINKS = [
  { href: "/", label: "Console", short: "Console" },
  { href: "/evals", label: "Inspection", short: "Inspect" },
  { href: "/corpus", label: "Documents", short: "Docs" },
];

export function TopBar({ headcode, machine }: { headcode?: string; machine?: string }) {
  const path = usePathname();
  const [about, setAbout] = useState(false);
  return (
    <header className="bar">
      <Link href="/" className="wordmark" aria-label="VeriGraph home">
        <AspectGlyph verdict="entailed" size={24} />
        <span className="wordmark__name">VeriGraph</span>
        <small>proof before answer</small>
      </Link>
      <nav className="nav" aria-label="Primary">
        {LINKS.map((l) => (
          <Link key={l.href} href={l.href} aria-current={path === l.href ? "page" : undefined} aria-label={l.label}>
            <span className="long">{l.label}</span>
            <span className="short" aria-hidden="true">
              {l.short}
            </span>
          </Link>
        ))}
      </nav>
      <div className="bar__right">
        {machine ? <span className="plate plate--quiet machine" title="What is answering right now">{machine}</span> : null}
        {headcode !== undefined ? (
          <span className={`berth${headcode ? "" : " berth--empty"}`} aria-label={headcode ? `Train ${headcode}` : "No train"}>
            {headcode || "0000"}
          </span>
        ) : null}
        <ThemeToggle />
        <button
          type="button"
          className="btn btn--icon info-btn"
          onClick={() => setAbout(true)}
          aria-label="About VeriGraph and how it works"
          aria-haspopup="dialog"
          title="About VeriGraph"
        >
          <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
            <circle cx="9" cy="9" r="7.6" fill="none" stroke="currentColor" strokeWidth="1.5" />
            <path d="M9 8v4.6" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            <circle cx="9" cy="5.4" r="1" fill="currentColor" />
          </svg>
        </button>
      </div>
      <AboutPanel open={about} onClose={() => setAbout(false)} />
    </header>
  );
}
