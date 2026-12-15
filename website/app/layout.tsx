import type { Metadata } from "next";
import "./globals.css";
import Script from "next/script";

export const metadata: Metadata = {
  title: "agt — Python agent runtime for developers",
  description:
    "A Python coding-agent runtime for concurrent sessions, supervised agents and daemon-owned state. Requires Python 3.12+.",
  icons: { icon: "/brand/agt-mark.svg" },
  openGraph: { title: "agt: Python agent runtime", description: "Run coding agents across sessions. The daemon keeps their state when the interface closes.", type: "website" },
  twitter: { card: "summary_large_image", title: "agt: Python agent runtime", description: "A daemon-owned Python runtime for coding agents." },
  other: { "page-type": "software", "site-kind": "software" },
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" data-type="software" data-radius="sharp" data-buttons="solid" data-motion="live">
      <body>{children}<Script src="/assets/moments/moments.js" type="module" strategy="afterInteractive" /></body>
    </html>
  );
}
