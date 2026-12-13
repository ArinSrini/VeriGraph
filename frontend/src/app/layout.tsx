import type { Metadata, Viewport } from "next";
import "./globals.css";

const SITE = process.env.NEXT_PUBLIC_SITE_URL ?? "https://verigraph.vercel.app";

export const metadata: Metadata = {
  metadataBase: new URL(SITE),
  title: { default: "VeriGraph · proof before answer", template: "%s · VeriGraph" },
  description:
    "Agentic Graph-RAG that proves every sentence with NLI before it shows it: LangGraph agents walk a knowledge graph, a DeBERTa verifier strikes unsupported claims, and the run is drawn as a lit signal-box route.",
  alternates: { canonical: "/" },
  openGraph: {
    type: "website",
    title: "VeriGraph · proof before answer",
    description: "Self-healing, NLI-verified agentic Graph-RAG with a glass-box reasoning trace.",
    images: [{ url: "/og.png", width: 1200, height: 630, alt: "VeriGraph console: a proven three-hop answer beside its lit route on the knowledge-graph panel" }],
  },
  twitter: { card: "summary_large_image", images: ["/og.png"] },
  icons: { icon: [{ url: "/icon.svg", type: "image/svg+xml" }] },
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#e3e6dd" },
    { media: "(prefers-color-scheme: dark)", color: "#141916" },
  ],
};

const THEME_SCRIPT = `(()=>{try{var t=localStorage.getItem("theme")||(matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light");document.documentElement.dataset.theme=t}catch(e){document.documentElement.dataset.theme="light"}})()`;

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" data-theme="light" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body>
        <a className="skip" href="#main">
          Skip to content
        </a>
        {children}
      </body>
    </html>
  );
}
