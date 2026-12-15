---
name: agt Website
description: A developer-tool homepage for a Python agent runtime whose daemon owns durable session state.
colors:
  background: "#0a0d14"
  surface: "#131824"
  ink: "#e9edf3"
  muted: "#a3adbd"
  accent: "#5ab9fc"
  rule: "#303846"
typography:
  display:
    fontFamily: "Geist, Arial, sans-serif"
    fontSize: "clamp(54px, 6vw, 78px)"
    fontWeight: 500
    lineHeight: 0.99
    letterSpacing: "-0.065em"
  body:
    fontFamily: "Geist, Arial, sans-serif"
    fontSize: "16px"
    lineHeight: 1.55
  label:
    fontFamily: "Geist Mono, monospace"
    fontSize: "10px"
rounded:
  controls: "4px"
  windows: "10px"
spacing:
  nav-height: "72px"
  content-max: "1280px"
  section-y: "112px"
components:
  primary-action:
    background: "#5ab9fc"
    text: "#07111a"
    height: "48px"
  runtime-window:
    background: "#0c1119"
    border: "#354153"
---

# Design System: agt Website

## Direction
Developer tool / software. The page sells agt as a Python coding-agent runtime for developers; the primary action is “Run agt”. A blue-black-cornflower palette and Geist-style sans/mono pairing fit an engineering tool. The visual system emphasizes daemon ownership, concurrent sessions and practical checkout instructions.

## Page plan
1. Hero: “Agent runtime for coding agents.” Python 3.12+ as a hard fact; a runtime trace connects terminal clients, daemon and supervised processes.
2. Quickstart: editable install and `uv run agt`; warn that `uvx agt` resolves to an unrelated package.
3. Runtime UI: illustrative session list and active turn, not a live service.
4. Runtime capabilities: durable sessions, process supervision, broker messaging and isolated worktrees.
5. Close: checkout action and links to the project documentation.

## Interaction
The mobile menu reports expanded state. Copy controls provide an announced status. Primary action, links, focus and press states use the site stylesheet. Reduced motion keeps the hero fully visible. No testimonials, customer counts, pricing or benchmarks are claimed.
