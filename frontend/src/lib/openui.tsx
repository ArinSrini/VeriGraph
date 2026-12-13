"use client";

/**
 * The proof sheet is generative UI, rendered with OpenUI — but the *verifier* writes the UI
 * program, not the model. An unverified model choosing what to show would undo the point of the
 * product; here the program is composed from verdicts as they stream in, and OpenUI's streaming
 * Renderer draws it (forward references render as soon as their statement arrives).
 */

import { createLibrary, defineComponent, Renderer } from "@openuidev/react-lang";
import { createContext, useContext } from "react";
import { z } from "zod/v4";
import type { Claim as ClaimT, Evidence } from "./types";
import { AspectGlyph } from "@/components/AspectGlyph";
import { CitationChip } from "@/components/CitationChip";

export const EvidenceContext = createContext<Map<string, Evidence>>(new Map());

const ClaimRow = defineComponent({
  name: "Claim",
  description: "One verified sentence of an answer with its NLI verdict and citations.",
  props: z.object({
    text: z.string(),
    status: z.enum(["draft", "proven", "struck"]),
    verdict: z.enum(["pending", "entailed", "neutral", "contradicted", "unverified"]),
    entailment: z.number().nullable().optional(),
    citations: z.array(z.string()),
    note: z.string().optional(),
    injected: z.boolean().optional(),
  }),
  component: ({ props }) => <ClaimView {...props} />,
});

function ClaimView(props: {
  text: string;
  status: "draft" | "proven" | "struck";
  verdict: "pending" | "entailed" | "neutral" | "contradicted" | "unverified";
  entailment?: number | null;
  citations: string[];
  note?: string;
  injected?: boolean;
}) {
    const evidence = useContext(EvidenceContext);
    const score = props.entailment;
    return (
      <li className="claim" data-status={props.status}>
        <AspectGlyph verdict={props.verdict} />
        <p className="claim__text">{props.text}</p>
        <span className="claim__score mono" aria-label={score == null ? "not scored" : `entailment ${score.toFixed(2)}`}>
          {score == null ? (props.verdict === "pending" ? "proving" : "—") : `p ${score.toFixed(2)}`}
        </span>
        {(props.citations.length > 0 || props.injected) && (
          <div className="claim__meta">
            {props.citations.map((c) => (
              <CitationChip key={c} id={c} evidence={evidence.get(c)} />
            ))}
            {props.injected && <span className="plate plate--danger">Fabricated for the demo</span>}
          </div>
        )}
        {props.note ? <p className="claim__note">Struck: {props.note}.</p> : null}
      </li>
    );
}

const Refusal = defineComponent({
  name: "Refusal",
  description: "The interlocking refused to clear a route: nothing could be proven.",
  props: z.object({ reason: z.string() }),
  component: ({ props }) => (
    <div className="refusal" role="status">
      <h2>No route set</h2>
      <p>{props.reason} VeriGraph shows nothing rather than guess.</p>
    </div>
  ),
});

const Proof = defineComponent({
  name: "Proof",
  description: "A proof sheet: ordered claims, then an optional refusal.",
  props: z.object({
    claims: z.array(ClaimRow.ref),
    refusal: z.optional(Refusal.ref),
  }),
  component: ({ props, renderNode }) => (
    <>
      <ol className="claims" aria-label="Claims and their verdicts">
        {renderNode(props.claims)}
      </ol>
      {props.refusal ? renderNode(props.refusal) : null}
    </>
  ),
});

export const proofLibrary = createLibrary({ components: [Proof, ClaimRow, Refusal], root: "Proof" });

const lit = (v: unknown) => JSON.stringify(v);

/** Compose the OpenUI Lang program for the current sheet. */
export function toProgram(claims: ClaimT[], opts: { verified: boolean; refusal?: string }): string {
  const ids = claims.map((_, i) => `c${i + 1}`);
  const lines = [`root = Proof([${ids.join(", ")}]${opts.refusal ? ", refusal" : ""})`];
  claims.forEach((c, i) => {
    const verdict = c.verdict ?? (opts.verified ? "pending" : "unverified");
    const args = [
      lit(c.text),
      lit(c.status),
      lit(verdict),
      c.entailment === null ? "null" : lit(Number(c.entailment.toFixed(4))),
      lit(c.citations),
      lit(c.note || ""),
      c.injected ? "true" : "false",
    ];
    lines.push(`${ids[i]} = Claim(${args.join(", ")})`);
  });
  if (opts.refusal) lines.push(`refusal = Refusal(${lit(opts.refusal)})`);
  return lines.join("\n");
}

export function ProofRenderer({ program, streaming }: { program: string; streaming: boolean }) {
  return <Renderer response={program} library={proofLibrary} isStreaming={streaming} />;
}
