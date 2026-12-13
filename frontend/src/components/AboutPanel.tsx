"use client";

/**
 * The info panel: who made this, what it is, how to use it, how to read it.
 * Same structure as SmartCine's, drawn in VeriGraph's own world. A native <dialog> gives focus
 * trapping, Esc-to-close and the inert backdrop for free.
 */

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef } from "react";
import { AspectGlyph } from "./AspectGlyph";

export const ASK_EVENT = "verigraph:ask";

const TRY = [
  "Which consensus algorithm does the datastore behind Kubernetes use, and who designed it?",
  "What replaced ZooKeeper in Kafka, and which consensus algorithm is it based on?",
  "What hardware backs the clock API that Spanner uses for external consistency?",
  "Who invented the protocol behind Google's Chubby lock service, and which award did he receive in 2013?",
  "Who won the 2022 FIFA World Cup?",
];


export function AboutPanel({ open, onClose }: { open: boolean; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const router = useRouter();
  const path = usePathname();

  // on the console, ask in place; elsewhere, open the console with the question
  const ask = (q: string) => {
    if (path === "/") window.dispatchEvent(new CustomEvent(ASK_EVENT, { detail: q }));
    else router.push(`/?ask=${encodeURIComponent(q)}`);
  };

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);

  return (
    <dialog
      ref={ref}
      className="about"
      aria-labelledby="about-title"
      onClose={onClose}
      onClick={(e) => {
        if (e.target === ref.current) onClose(); // click on the backdrop
      }}
    >
      <div className="about__inner">
        <div className="about__bar">
          <button type="button" className="about__close btn btn--icon" onClick={onClose} aria-label="Close">
            <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
              <path d="M2 2l10 10M12 2L2 12" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            </svg>
          </button>
        </div>

        <header className="about__hero">
          <AspectGlyph verdict="entailed" size={44} />
          <span className="plate plate--quiet">About VeriGraph</span>
          <h2 id="about-title">Hi, I&apos;m Arindham 👋</h2>
          <p>
            VeriGraph is a project about one question: can you trust what an AI tells
            you? Here, an answer isn&apos;t shown until every sentence of it is proven.
          </p>
        </header>

        <section>
          <h3>What it is</h3>
          <p>
            An agentic Graph-RAG system over a small library of distributed-systems documents. Agents split your question into steps, walk a
            knowledge graph alongside vector and keyword search, and draft an answer with citations. Then a DeBERTa language-inference model checks
            every sentence against the passages it cites. A sentence that isn&apos;t backed by the evidence is struck and re-searched; if nothing
            can be proven, VeriGraph refuses instead of guessing.
          </p>
        </section>

        <section>
          <h3>How to use it</h3>
          <ol className="about__steps">
            <li>
              <b>Ask</b>
              <span>
                A question about Raft, Paxos, etcd, Kubernetes, Kafka, ZooKeeper, Spanner, CockroachDB, clocks, gossip or CRDTs. The good ones need
                two or three hops: <i>which datastore… and who designed its algorithm?</i>
              </span>
            </li>
            <li>
              <b>Watch the panel</b>
              <span>The knowledge graph on the right lights up as the agents walk it. When the answer is proven, its route sets lamp by lamp.</span>
            </li>
            <li>
              <b>Check the proof</b>
              <span>Every sentence shows its verdict and score. Hover a citation like c_719b62 to read the exact passage behind it.</span>
            </li>
            <li>
              <b>Follow up, or start over</b>
              <span>
                Ask a follow-up like <i>and who designed it?</i> and VeriGraph reads it in context, showing the full question it answered. Every
                conversation is kept under <i>History</i>; <i>New</i> starts a fresh one.
              </span>
            </li>
            <li>
              <b>Bring your own documents</b>
              <span>
                On <Link href="/corpus#yours">Documents</Link>, drop in Markdown, text or PDF files. They go into a private workspace only your browser
                can reach, and the console can answer from them with the same proof.
              </span>
            </li>
            <li>
              <b>Try to break it</b>
              <span>
                Switch on <i>Inject a false claim</i> to plant a plausible lie in the draft and watch the verifier strike it, or ask something the
                library doesn&apos;t cover.
              </span>
            </li>
          </ol>
        </section>

        <section>
          <h3>Try asking</h3>
          <ul className="about__try">
            {TRY.map((q) => (
              <li key={q}>
                <button
                  type="button"
                  className="cite about__chip"
                  onClick={() => {
                    onClose();
                    ask(q);
                  }}
                >
                  <span>{q}</span>
                  <span aria-hidden="true">↗</span>
                </button>
              </li>
            ))}
          </ul>
        </section>

        <section>
          <h3>Reading the signals</h3>
          <p>Each sentence carries a railway position-light signal. The angle of the lamps tells you the verdict, so it reads without colour.</p>
          <dl className="about__legend">
            <div>
              <dt>
                <AspectGlyph verdict="entailed" size={30} />
              </dt>
              <dd>
                <b>Clear.</b> The evidence entails it (p ≥ 0.85). Shown in the answer.
              </dd>
            </div>
            <div>
              <dt>
                <AspectGlyph verdict="neutral" size={30} />
              </dt>
              <dd>
                <b>Caution.</b> The evidence doesn&apos;t say it. Struck.
              </dd>
            </div>
            <div>
              <dt>
                <AspectGlyph verdict="contradicted" size={30} />
              </dt>
              <dd>
                <b>Stop.</b> The evidence says otherwise. Struck.
              </dd>
            </div>
            <div>
              <dt>
                <AspectGlyph verdict="pending" size={30} />
              </dt>
              <dd>
                <b>Proving.</b> The verifier is still checking it.
              </dd>
            </div>
          </dl>
          <p className="about__note">
            On the panel: white lamps mark the proven route, a square marks an entity named in your question, red marks an entity from a struck
            sentence. The train graph below it is the run&apos;s timeline; a self-heal shows as the line climbing back to Retrieve.
          </p>
        </section>

        <section>
          <h3>Three systems, one switch</h3>
          <p>The switch under the question box runs the same question through three systems built from the same parts.</p>
          <div className="about__modes">
            <div className="card">
              <b>VeriGraph</b>
              <p>Graph and vector search, then sentence-by-sentence verification, self-healing and refusal. The default.</p>
            </div>
            <div className="card">
              <b>Graph-RAG</b>
              <p>Plans and walks the graph, but nothing checks the answer.</p>
            </div>
            <div className="card">
              <b>Vector RAG</b>
              <p>The standard baseline: similarity search and an answer, no graph, no checks.</p>
            </div>
          </div>
          <p className="about__note">
            The <Link href="/evals">Inspection</Link> page shows how they compare on 30 test questions: VeriGraph refused 6 of 6 questions the library
            can&apos;t answer, where the baselines refused 2, and struck 23 of 24 planted false claims.
          </p>
        </section>

        <section>
          <h3>Good to know</h3>
          <dl className="about__facts">
            <div>
              <dt>Headcode</dt>
              <dd>Each run gets a train number, like 1A07, shown top right and on the timeline.</dd>
            </div>
            <div>
              <dt>Models</dt>
              <dd>
                Each step can use a different free model (DeepSeek, gpt-oss, Qwen, Gemini). The line under the question says which one answered and
                if it had to fail over. Without keys, a built-in extractive model quotes the sources directly.
              </dd>
            </div>
            <div>
              <dt>Documents</dt>
              <dd>
                The <Link href="/corpus">13 demo documents</Link> it knows, how it merged names like “Raft consensus algorithm” into “Raft”, and where to
                add your own. Your uploads stay on your machine and are deleted 30 days after last use.
              </dd>
            </div>
            <div>
              <dt>History</dt>
              <dd>Conversations are saved in this browser only, never on the server. Rename, delete or clear them from the History panel.</dd>
            </div>
            <div>
              <dt>Runs locally</dt>
              <dd>
                The API and this site run on your own machine. If the API isn&apos;t running, the example questions play recordings of real runs, labelled
                as replays.
              </dd>
            </div>
            <div>
              <dt>Enamel / Night turn</dt>
              <dd>The button at the top right switches between the day and night panel. It starts from your system setting.</dd>
            </div>
            <div>
              <dt>Shortcuts</dt>
              <dd>
                <kbd>Enter</kbd> ask · <kbd>Shift</kbd>+<kbd>Enter</kbd> new line · <kbd>Esc</kbd> stop a run or close this panel
              </dd>
            </div>
          </dl>
        </section>

        <footer className="about__foot">
          <p>
            Made by Arindham Srinivasan · B.Tech CSE, VIT ·{" "}
            <a href="https://arinsrini.github.io" target="_blank" rel="noreferrer">
              arinsrini.github.io
            </a>{" "}
            ·{" "}
            <a href="https://github.com/ArinSrini/VeriGraph" target="_blank" rel="noreferrer">
              source on GitHub
            </a>
          </p>
          <p>The demo corpus was written for this project. Everything runs on your machine; no keys or GPU needed.</p>
        </footer>
      </div>
    </dialog>
  );
}
