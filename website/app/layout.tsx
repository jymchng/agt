import type { Metadata } from "next";
import { MomentsLoader } from "./components";
import "./globals.css";

export const metadata: Metadata = {
  title: "agt: Python agent runtime and multi-session TUI",
  description:
    "A Python agent runtime whose daemon owns sessions, subagents, permissions and state, with a Textual TUI that attaches over a Unix socket.",
  icons: { icon: "/brand/agt-mark.svg" },
  openGraph: {
    title: "agt: Python agent runtime",
    description: "Run coding agents across sessions. The daemon keeps their state when the terminal closes.",
    type: "website",
  },
  twitter: {
    card: "summary_large_image",
    title: "agt: Python agent runtime",
    description: "A daemon-owned Python runtime for coding agents, with a Textual TUI.",
  },
  other: { "page-type": "software", "site-kind": "software" },
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" data-type="software">
      <head>
        <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
        <meta name="color-scheme" content="light dark" />
        <meta name="theme-color" media="(prefers-color-scheme: light)" content="#dceeff" />
        <meta name="theme-color" media="(prefers-color-scheme: dark)" content="#000000" />
        <script
          dangerouslySetInnerHTML={{
            __html:
              "(function(){try{var t=localStorage.getItem('agt-theme');if(t!=='dark'&&t!=='light'){t=window.matchMedia&&window.matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light'}document.documentElement.dataset.theme=t}catch(e){document.documentElement.dataset.theme='light'}})();document.documentElement.classList.add('m-enter');document.documentElement.classList.add('mo-js');setTimeout(()=>{document.documentElement.classList.add('m-enter-done');document.documentElement.classList.add('mo-safe')},1500)",
          }}
        />
      </head>
      <body>
        {children}
        <MomentsLoader />
      </body>
    </html>
  );
}
