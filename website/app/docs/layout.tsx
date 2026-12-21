import type { Metadata } from "next";
import Link from "next/link";
import { SiteHeader } from "../components";

export const metadata: Metadata = {
  title: "Documentation · agt",
  description: "The agt documentation: architecture, IPC protocol, broker, persistence, SDK, TUI and deployment.",
};

const docsLinks = [
  { href: "/docs/", label: "Docs" },
  { href: "/docs/latest/architecture/", label: "Architecture" },
  { href: "/docs/latest/ipc-protocol/", label: "IPC" },
  { href: "/docs/latest/agent-sdk/", label: "SDK" },
];

export default function DocsLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <>
      <SiteHeader links={docsLinks} cta={{ href: "/#quickstart", label: "Run agt" }} homeHref="/#top" />
      {children}
      <footer className="docs-footer">
        <div className="wrap docs-footer__bar">
          <Link prefetch={false} className="nav__logo" href="/#top" aria-label="agt home">
            <img src="/brand/agt-mark.svg" width={20} height={20} alt="" aria-hidden="true" />
            agt
          </Link>
          <p>Docs are rendered from the repository&apos;s own docs/*.md at build time · MIT License</p>
          <Link prefetch={false} className="link" href="/#top">Back to the runtime <span aria-hidden="true">↗</span></Link>
        </div>
      </footer>
    </>
  );
}
