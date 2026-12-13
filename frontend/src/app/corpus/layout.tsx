import type { Metadata } from "next";

export const metadata: Metadata = { title: "Corpus", description: "Documents, knowledge graph and entity-resolution merges behind VeriGraph." };

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
