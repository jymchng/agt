"use client";

import { useId, useState } from "react";

const links = [
  { href: "#runtime", label: "Runtime" },
  { href: "#capabilities", label: "Capabilities" },
  { href: "#quickstart", label: "Quickstart" },
  { href: "#architecture", label: "Architecture" },
];

export function SiteNavigation() {
  const [open, setOpen] = useState(false);
  const menuId = useId();
  return (
    <>
      <nav className="nav-links" aria-label="Main navigation">
        {links.map(({ href, label }) => <a className="nav-link" href={href} key={href}>{label}</a>)}
      </nav>
      <div className="nav-actions">
        <a className="github-link" href="https://github.com/jymchng/agt" target="_blank" rel="noreferrer" aria-label="agt on GitHub">
          <svg aria-hidden="true" viewBox="0 0 16 16" focusable="false"><path d="M8 .7a7.3 7.3 0 0 0-2.31 14.23c.37.07.5-.16.5-.36v-1.4c-2.04.45-2.47-.87-2.47-.87-.33-.85-.81-1.08-.81-1.08-.67-.46.05-.45.05-.45.74.05 1.13.76 1.13.76.66 1.13 1.73.8 2.15.61.07-.48.26-.8.47-.99-1.63-.19-3.34-.82-3.34-3.63 0-.8.29-1.45.76-1.96-.08-.19-.33-.93.07-1.94 0 0 .62-.2 2.01.75A7 7 0 0 1 8 4.12c.62 0 1.24.08 1.82.25 1.4-.95 2.01-.75 2.01-.75.4 1.01.15 1.75.07 1.94.48.51.76 1.16.76 1.96 0 2.82-1.71 3.44-3.35 3.62.27.23.5.68.5 1.37v2.03c0 .2.13.43.5.36A7.3 7.3 0 0 0 8 .7Z" /></svg>
        </a>
        <button
          className="menu-toggle"
          type="button"
          aria-expanded={open}
          aria-controls={menuId}
          aria-label={open ? "Close navigation" : "Open navigation"}
          onClick={() => setOpen(value => !value)}
        >
          <svg aria-hidden="true" viewBox="0 0 20 20"><path d={open ? "M4 4l12 12M16 4 4 16" : "M3 5h14M3 10h14M3 15h14"} /></svg>
        </button>
      </div>
      <nav id={menuId} className="mobile-nav" aria-label="Mobile navigation" hidden={!open}>
        {links.map(({ href, label }) => (
          <a href={href} key={href} onClick={() => setOpen(false)}>{label}</a>
        ))}
        <a className="github-icon-link" href="https://github.com/jymchng/agt" target="_blank" rel="noreferrer" aria-label="agt source on GitHub">
          <svg aria-hidden="true" viewBox="0 0 16 16" focusable="false"><path d="M8 .7a7.3 7.3 0 0 0-2.31 14.23c.37.07.5-.16.5-.36v-1.4c-2.04.45-2.47-.87-2.47-.87-.33-.85-.81-1.08-.81-1.08-.67-.46.05-.45.05-.45.74.05 1.13.76 1.13.76.66 1.13 1.73.8 2.15.61.07-.48.26-.8.47-.99-1.63-.19-3.34-.82-3.34-3.63 0-.8.29-1.45.76-1.96-.08-.19-.33-.93.07-1.94 0 0 .62-.2 2.01.75A7 7 0 0 1 8 4.12c.62 0 1.24.08 1.82.25 1.4-.95 2.01-.75 2.01-.75.4 1.01.15 1.75.07 1.94.48.51.76 1.16.76 1.96 0 2.82-1.71 3.44-3.35 3.62.27.23.5.68.5 1.37v2.03c0 .2.13.43.5.36A7.3 7.3 0 0 0 8 .7Z" /></svg>
        </a>
      </nav>
    </>
  );
}

export function CodeCopyButton({ value, label = "Copy command" }: { value: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  const [failed, setFailed] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      setFailed(false);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setFailed(true);
      setCopied(false);
    }
  }
  return (
    <span className="copy-control">
      <button className="copy-button" type="button" onClick={copy} aria-label={label}>
        <svg aria-hidden="true" viewBox="0 0 16 16">
          {copied ? <path d="m3 8 3 3 7-7" /> : <path d="M5 5h8v9H5zM3 11H2V2h8v1" />}
        </svg>
        <span>{copied ? "Copied" : "Copy"}</span>
      </button>
      <span className="copy-status" role="status" aria-live="polite">{failed ? "Clipboard unavailable" : copied ? "Copied to clipboard" : ""}</span>
    </span>
  );
}
