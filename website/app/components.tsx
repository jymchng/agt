"use client";

import { useId, useState } from "react";

const links = [
  { href: "#runtime", label: "Runtime" },
  { href: "#quickstart", label: "Quickstart" },
  { href: "#architecture", label: "Architecture" },
  { href: "/docs/0.1.0/agent-sdk.md", label: "Agent SDK" },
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
        <a className="github-link" href="https://github.com/jymchng/agt" target="_blank" rel="noreferrer">
          GitHub <span className="action-arrow" aria-hidden="true">↗</span>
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
        <a href="https://github.com/jymchng/agt" target="_blank" rel="noreferrer">Source on GitHub</a>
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
