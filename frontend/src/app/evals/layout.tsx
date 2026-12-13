import type { Metadata } from "next";

export const metadata: Metadata = { title: "Inspection report", description: "Ablation of vector RAG, Graph-RAG and VeriGraph on a 30-question golden set." };

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
