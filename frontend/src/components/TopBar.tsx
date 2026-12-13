"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { AspectGlyph } from "./AspectGlyph";
import { ThemeToggle } from "./ThemeToggle";

const LINKS = [
  { href: "/", label: "Console" },
  { href: "/evals", label: "Inspection" },
  { href: "/corpus", label: "Corpus" },
];

export function TopBar({ headcode, machine }: { headcode?: string; machine?: string }) {
  const path = usePathname();
  return (
    <header className="bar">
      <Link href="/" className="wordmark" aria-label="VeriGraph home">
        <AspectGlyph verdict="entailed" size={24} />
        VeriGraph
        <small>proof before answer</small>
      </Link>
      <nav className="nav" aria-label="Primary">
        {LINKS.map((l) => (
          <Link key={l.href} href={l.href} aria-current={path === l.href ? "page" : undefined}>
            {l.label}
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
      </div>
    </header>
  );
}
