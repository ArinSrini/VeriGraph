import type { Metadata } from "next";

export const metadata: Metadata = { title: "Documents", description: "Add your own documents privately, and see the demo corpus, knowledge graph and entity-resolution merges behind VeriGraph." };

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
