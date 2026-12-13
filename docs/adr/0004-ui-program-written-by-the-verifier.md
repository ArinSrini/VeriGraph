# ADR 0004 — Generative UI, but the verifier writes the program

**Status:** accepted · 2026-12-13

## Context
Generative UI lets a model choose how to present an answer. In a verification product, letting an
unverified model decide what is shown would undo the guarantee.

## Decision
The proof sheet is rendered with OpenUI's streaming `Renderer`, from an OpenUI Lang program the
client composes from *verdict events*: `Proof([c1, c2…])`, `Claim(text, status, verdict, p, cites)`,
`Refusal(reason)`. The model never emits UI.

## Consequences
The sheet streams claim by claim as verdicts land, struck claims stay visible as struck, and a new
component type is a schema change, not a free-form model output.
