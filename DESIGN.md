# Design language: VeriGraph

> Written by the design director. Agents: read this before building or changing UI.

## Idea
**Nothing leaves the box until every claim is proven.** VeriGraph is drawn as a railway
interlocking: a question is a route request, the knowledge graph is the track, the agents are the
train working its way through it, and the NLI verifier is the interlocking that refuses to clear a
route it cannot prove. Formal verification's best-known industrial home is railway interlocking
(Paris Métro Line 14, the B method), so the metaphor is the field's own lineage, not decoration.

What stays quiet: chrome, colour and motion. Colour appears only when the machine reports a state.

## Source
- **The world comes from**: the mechanism (claim-level verification, multi-hop graph traversal,
  self-healing retries), drawn in the language of the place it was first made safe.
- **Lineage**: entrance–exit (NX) signal-box panels, where a route sets only when it is valid and
  white route lights run to the destination; position-light signals, whose aspect is read from the
  *angle* of a lamp row, not only its colour; Marey/Ibry time–distance train graphs.
- **Tension**: a written proof on paper (the answer) against a lit enamel panel (the machine).

| Token family | Derived from |
|---|---|
| Display + plate face | DIN-Engschrift railway lettering → Sofia Sans Extra Condensed (OFL), engraved-plate caps for live state |
| Text face | unambiguous reading (verification) → Atkinson Hyperlegible Next: I/l/1 and 0/O never collide |
| Data face | the same family's mono → Atkinson Hyperlegible Mono for scores, IDs, ms, tokens |
| Ground | grey-green enamel of a signal-box panel (Enamel) and the same panel at night (Night turn) |
| Accents | NLI has three classes and a signal has three aspects: entailed = clear (green), neutral = caution (amber), contradicted = danger (red). Interaction accent = panel ink |
| Icon style | the position-light aspect: three lamps at 90° (clear), 45° (caution), 0° (stop) — readable without colour |
| Signature motion | route setting: lamps light segment by segment along the proven path, driven by real events |
| Run ID | a train-describer headcode in a black berth (e.g. `1Q07`) |

## Divergence check
| Compared with | Shared traits | Verdict |
|---|---|---|
| Portfolio | none (Instrument Sans / warm paper / electric blue / embedding field) | pass (0) |
| SmartCine | interaction accent is the ink | pass (1, a utility convention) |
| Remote Bites | none (amber is a verdict state here, never a fill accent; ground is green-grey, not space ink) | pass (0) |
| Model defaults | no Inter/Geist, no indigo, no cream + tomato | pass (0) |
| Strongest reference (Cerebrium SOTD) | sharp 5–7 px radii | pass (1) |
Runner-up world considered: *"The galley proof"* — answers as type on a printer's proof with
proofreader's marks and a "pass for press" stamp. Rejected: it explains editing, not traversal.

## World
- **Archetype**: C, answer engine (+ E console for the trace and evals; + B: the product UI *is*
  the hero) · **Platform**: web, run locally (Next.js console, FastAPI service)
- **Dials**: Ambition 4 · Density 4 · Motion 2 · Colour 2 · Type voice 3 · Material flat enamel + engraved plates + tactile push buttons
- **Scenes**: *Enamel* (light-first) and *Night turn* (dark twin). Reviewers read this at a desk in
  daylight; the night panel exists because a lit route is most legible in the dark.
- **Colour source**: the mechanism. Chrome is ink on enamel; only machine states carry colour.

## Type
| Role | Family | Job | Settings |
|---|---|---|---|
| Display / plate | Sofia Sans Extra Condensed (var) | the question as heading, plate labels with live state, big numbers | 650, -0.01em, leading 0.92; plates 600 caps +0.05em |
| Text | Atkinson Hyperlegible Next (var) | claims, evidence, UI | 17/1.55 body, 15/1.45 dense |
| Data | Atkinson Hyperlegible Mono (var) | scores, chunk IDs, ms, tokens, ₹/$ cost, headcodes | 13/1.3, tabular |

Scale: 12 · 13 · 15 · 17 · 21 · 28 · clamp(40–72) display. `tnum` wherever numbers change.

## Colour
| Token | Enamel | Night turn | Role / where allowed |
|---|---|---|---|
| bg | #E3E6DD | #141916 | the panel |
| surface | #ECEEE7 | #1B211D | plates, panels |
| paper | #F6F6F1 | #20271F | the proof sheet (answer column) |
| line / line-strong | #BFC5B8 / #737C70 | #2F3832 / #6E796F | rules; inputs use line-strong (≥3:1) |
| text / soft | #141814 / #2E352E | #E7EBE2 / #C9D0C6 | |
| muted / faint | #4A534A / #5A635A | #A4AEA3 / #8F998E | faint ≥4.9:1 on every surface |
| ink (accent) | #141814 | #F1EEDC | send, focus, selection, lit route lamps (night) |
| clear | #1F9D5A fill · #11683F text | #4BD08A | entailed claims only |
| caution | #E3A21A fill · #7E5400 text | #F0B544 | neutral / insufficient evidence; "proving" |
| danger | #D23A2A fill · #A12A1C text | #F2705E | contradicted / struck claims, failed steps |
| berth | #0E110F + #F0B544 digits | same | the headcode only |

## Shape, material, icons
Radius 3 / 6 / 10; lamps are circles. Elevation: flat enamel; plates have a 1 px engraved inset
line; push buttons are tactile (inset bottom edge). No glass except the ⌘K menu. Icons: one
stroke set at 1.5 px for UI glyphs; the aspect glyph is our own.

## Motion
- Defaults: ease-out `cubic-bezier(.16,1,.3,1)`, press 100 ms `scale(.97)`, panels 320 ms, firm.
- **Authored moment 1 — Route setting**: as retrieval events arrive, the path's track lamps light
  one segment at a time (45 ms apart); on a proven answer the entrance plate turns steady and reads
  `ROUTE SET`. A struck claim turns its section red and the healer's detour lights next to it.
  Reduced motion: the final state appears at once.
- **Authored moment 2 — Train graph**: the run drawn as a Marey diagram (time → stages); a
  self-heal is a line climbing back to *Retrieve*. Drawn from real timestamps, never timers.
- Loops: the caution lamp flashes at 1 Hz only while a claim is being proved; nothing moves at idle.

## Screens
| # | Screen | World/utility | One idea | Visual | State shown | Moment |
|---|---|---|---|---|---|---|
| 1 | Console `/` | world | ask, watch it proven | proof sheet + mimic panel + train graph | live run | route setting |
| 2 | Empty console | world | four real route requests | starters as plates, unlit panel | idle | — |
| 3 | Waiting screen | world | the box is not yet switched in | health poll + how to start the API | API not running | — |
| 4 | Inspection `/evals` | utility+ | proof the pipeline beats baselines | ablation table, SLA gate, case list | last CI run | — |
| 5 | Corpus `/corpus` | utility | what it knows, and what it merged | documents, entity merges, ingest | idempotent ingest | — |

## Voice
Plain, specific, numbers with their source. Buttons are verbs. Examples: "Ask the interlocking",
"6 of 6 claims proven · 1.84 s · ₹0.00", "Struck: contradicts c_0119 (0.91). Re-routing via Raft."

## References
| Ref | Move taken | Why it fits | Not taken |
|---|---|---|---|
| NX panel (PSB manuals) | route sets only when valid; white lamps to destination | it *is* verification before release | the hardware's literal beige |
| Position-light signals | aspect read from lamp angle | a colour-blind-safe verdict glyph | — |
| Marey's train graph | time–distance diagram | the trace becomes legible at a glance | the period engraving style |
| Cerebrium (Awwwards SOTD 2026) | huge tight display over small, precise body; 5–7 px radii | engineering precision | its pink-on-navy, its font |

## Bans (this product)
- No force-directed "hairball" glow graph; the graph is a lit track diagram.
- No sparkle, brain or robot for AI; no "thinking…" dots — only real stages.
- No colour that isn't a machine state; no gradient anywhere.
- No chat bubbles or avatars; the answer is a proof sheet.
- No progress that ticks on timers; every lamp follows an SSE event.
- No eyebrow that only names a section; plates carry live state or don't exist.
- No percentage without its denominator ("6 of 6", not "100%").

## Learned rules
<!-- Added by the Learn step: rule, why, date + quote. -->
