"use client";

import { useEffect, useId, useState } from "react";

export type NavLink = { href: string; label: string };

export function SiteHeader({
  links,
  cta,
  homeHref = "/#top",
}: {
  links: NavLink[];
  cta: { href: string; label: string };
  homeHref?: string;
}) {
  return (
    <header className="nav">
      <div className="wrap nav__bar">
        <a className="skip-link" href="#top">Skip to content</a>
        <a className="nav__logo" href={homeHref} aria-label="agt home">
          <img src="/brand/agt-mark.svg" width={26} height={26} alt="" aria-hidden="true" />
          agt
        </a>
        <SiteNavigation links={links} cta={cta} />
      </div>
    </header>
  );
}

export function ThemeToggle() {
  const [dark, setDark] = useState(false);
  useEffect(() => {
    setDark(document.documentElement.dataset.theme === "dark");
  }, []);
  function toggle() {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem("agt-theme", next);
    } catch {
      /* a browser with no storage keeps the choice for this page only */
    }
    setDark(next === "dark");
  }
  return (
    <button className="theme-toggle" type="button" onClick={toggle} aria-label="Toggle dark mode" aria-pressed={dark}>
      <svg className="theme-toggle__sun" viewBox="0 0 20 20" aria-hidden="true">
        <circle cx="10" cy="10" r="3.6" />
        <path d="M10 1.5v2M10 16.5v2M1.5 10h2M16.5 10h2M4 4l1.4 1.4M14.6 14.6 16 16M16 4l-1.4 1.4M5.4 14.6 4 16" />
      </svg>
      <svg className="theme-toggle__moon" viewBox="0 0 20 20" aria-hidden="true">
        <path d="M16.5 12.4A7 7 0 0 1 7.6 3.5a7 7 0 1 0 8.9 8.9Z" />
      </svg>
    </button>
  );
}

function SiteNavigation({ links, cta }: { links: NavLink[]; cta: { href: string; label: string } }) {
  const [open, setOpen] = useState(false);
  const menuId = useId();
  return (
    <>
      <nav className="nav__links" aria-label="Main navigation">
        {links.map(({ href, label }) => (
          <a className="nav__link" href={href} key={href}>{label}</a>
        ))}
      </nav>
      <div className="nav__actions">
        <a className="button button--primary button--small" href={cta.href}>{cta.label}</a>
        <button
          className="nav__toggle"
          type="button"
          aria-expanded={open}
          aria-controls={menuId}
          aria-label={open ? "Close navigation" : "Open navigation"}
          onClick={() => setOpen((value) => !value)}
        >
          <svg aria-hidden="true" viewBox="0 0 20 20">
            {open ? <path d="M4 4l12 12M16 4 4 16" /> : <path d="M3 6h14M3 10h14M3 14h14" />}
          </svg>
        </button>
        <ThemeToggle />
      </div>
      <nav id={menuId} className="nav__sheet" aria-label="Mobile navigation" hidden={!open}>
        {links.map(({ href, label }) => (
          <a href={href} key={href} onClick={() => setOpen(false)}>{label}</a>
        ))}
        <a href={cta.href} onClick={() => setOpen(false)}>{cta.label}</a>
      </nav>
    </>
  );
}

export function MomentsLoader() {
  // The moment's loader rewrites the statement's words, so it starts after React has
  // hydrated the page (a mutation before hydration is a mismatch).
  useEffect(() => {
    if (document.querySelector("script[data-moments-loader]")) return;
    const script = document.createElement("script");
    script.type = "module";
    script.src = "/assets/moments/moments.js";
    script.dataset.momentsLoader = "1";
    document.body.appendChild(script);
  }, []);
  return null;
}

export function CopyButton({ value, label = "Copy command" }: { value: string; label?: string }) {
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
    <>
      <button className="copy-button" type="button" onClick={copy} aria-label={label}>
        <svg aria-hidden="true" viewBox="0 0 16 16">
          {copied ? <path d="m3 8 3 3 7-7" /> : <path d="M5 5h8v9H5zM3 11H2V2h8v1" />}
        </svg>
        <span>{copied ? "Copied" : "Copy command"}</span>
      </button>
      <span className="copy-status" role="status" aria-live="polite">
        {failed ? "Clipboard unavailable" : copied ? "Copied to clipboard" : ""}
      </span>
    </>
  );
}
