---
name: agt Website
description: A developer-tool homepage and versioned documentation for a Python agent runtime, in the Slush design language.
colors:
  light:
    carbon: "#000000"
    paper: "#ffffff"
    sky-wash: "#dceeff"
    concrete: "#cccccc"
    soft-mist: "#e9e9e9"
    electric-blue: "#4da2ff"
    mint-pop: "#55db9c"
    lavender: "#e9ccff"
    ember: "#fb4903"
    sunburst: "#ffd731"
    voltage-violet: "#5c4ade"
  dark:
    ground: "#000000"
    ink: "#ffffff"
    sky-ground: "#0b1824"
    concrete-ground: "#171717"
    surface-mist: "#151515"
typography:
  display:
    family: "Archivo (Expanded 125%, 800)"
    role: "display headlines only"
    lineHeight: "0.78 to 0.92, crushed"
  body:
    family: "Inter (variable)"
    role: "all UI, body, nav, buttons, docs prose"
    measure: "68ch in documentation, 52ch for leads"
rounded:
  nav: "1600px"
  buttons: "1600px"
  cards: "24-36px"
  stickers: "16px"
spacing:
  nav-height: "68px"
  page-max: "1440px"
  section-gap: "48px"
  card-padding: "24px"
---

# Design System: agt Website

## Direction

The client asked for the **Slush** design language (spec: `/tmp/opencode/slush-design.md`):
"inflatable sticker universe on pastel paper". The page is a type-led collage, not a
screenshot page: oversized crushed display type, an electric-blue inflatable ribbon drawn in
CSS/SVG, pastel sticker badges with 1px Carbon outlines, and full-bleed colour bands.

The trade is a developer tool (site kind `software`). The page sells agt as a Python agent
runtime for developers; the main action is **Run agt**, which lands on the quickstart.

Nothing on the page is invented. Every claim is from the repository README or `docs/`: Python
3.14.5+, the daemon-owned SQLite state, the Textual TUI over Unix-socket IPC, nested subagents,
per-agent Git worktrees, the MPMC broker, allow/deny/ask permissions, the model picker, the
Python SDK and the headless CLI.

## Type substitution

Slush specifies **Lateral** (display) and **Aeonik Pro** (UI). Both are commercial and are
not in this environment, so:

| Slush face | Substitution | Why |
| --- | --- | --- |
| Lateral 800, wide | **Archivo 800, Expanded 125%** (`public/fonts/archivo-800-expanded-*.woff2`) | a wide, heavy grotesk with the same sculptural weight at crushed leading |
| Aeonik Pro 500/700 | **Inter variable** (`public/fonts/inter-var-*.woff2`) | the first substitute the Slush spec names; a neutral grotesk for UI and body |

Both are self-hosted, so no build depends on a font CDN. The old Barlow Condensed files in
`public/fonts` are no longer referenced.

## Tokens

The Slush palette lives as CSS custom properties in `app/globals.css`. `--carbon` (ink and
the 1px outline) and `--paper` (the surface) flip in dark mode; the sticker colours
(`--electric`, `--mint`, `--lavender`, `--ember`, `--sunburst`, `--violet`) keep their values in
both themes and always carry black text where they are a fill.

- Grounds: Paper White, Sky Wash and Concrete Gray alternate as full-bleed bands. In dark:
  Carbon, a deep sky `#0b1824` and `#171717`.
- Every card, pill, window and sticker is outlined `1px solid` (no shadows anywhere).
- Radii: pills and buttons 1600px, cards 24–36px, stickers 16px.
- Layout: `--wrap` 1440px, `--side` 80px (20px on a phone), 12 columns with a 24px gutter.

## Dark theme

`<html data-theme="light|dark">` drives every token. An inline head script sets the theme
before the first paint: the stored choice (`localStorage["agt-theme"]`) wins, else
`prefers-color-scheme`. The header's toggle (`aria-label="Toggle dark mode"`,
`aria-pressed`) flips the attribute and stores the choice. Both themes are designed, not
filtered: dark is Carbon ground with Paper White ink, white 1px outlines, the pastel stickers
kept bright with black text on them, and the documentation's prose, code blocks, tables and
rules all re-toned for the dark ground.

## Page plan (landing, `app/page.tsx`)

One section per screen, each exactly one or two screens tall at 1440x900 and 390x844:

1. **Hero** (Sky Wash, 1 screen): the ticker line, `Python 3.14.5+` / Textual TUI / Unix socket
   labels, the display h1 "Agent runtime for Python developers", the lead, Run agt and Read the
   architecture, the install pill, the blue ribbon and five stickers.
2. **Every agent has a window** (Paper White, 1 screen): the TUI mock (a sessions rail, a session
   list, a running turn with a pending permission) as live HTML.
3. **One daemon owns every agent** (Concrete Gray, 1 screen): the client → daemon → SQLite and
   agent-process diagram.
4. **The runtime's promise** (Sky Wash, 1 screen): the dealt `word-highlight` moment over the
   statement "Close the terminal. The agents keep working…".
5. **What the runtime handles** (Paper White, 2 screens): a wide drawn runtime strip, then four
   outlined feature cards.
6. **Install the agent runtime** (Sky Wash, 1 screen): the terminal commands, the `uvx agt`
   warning, and the docs pills.
7. **Run agt** (`footer.closing`, 1 screen): the close and the footer directory.

The hero enters once on load via `html.m-enter` and the hero's own CSS. Hover states step
buttons, draw nav underlines, lift cards and slide the word band only while the pointer is on
it. No scroll-triggered reveals outside the one dealt moment.

## Documentation section

### Sources and versioning

Docs come from frozen snapshots, never from the living `docs/` folder at request time:

```
docs-versions/
  0.1.0/   five documents, the earlier snapshot
  0.1.1/   fifteen documents, snapshotted from the repo's docs/
```

- The version list is the folders in `docs-versions/` that hold at least one `.md`; the current
  version is the package version in `src/agt/__init__.py` (0.1.1), or the newest snapshot when
  that version has no folder.
- Old snapshots are frozen. `scripts/snapshot-docs.mjs <x.y.z>` copies `../docs/*.md` into a new
  version folder and refuses to overwrite one that already holds documents. See `README.md`.
- Every page's title, summary and body are read from the snapshot at build time. Nothing in the
  docs is retyped by hand. Intra-doc links are rewritten to the matching versioned route;
  links to other repo files point at GitHub.

### Routes (all statically generated)

| Route | What it is |
| --- | --- |
| `/docs/` | index of the current version |
| `/docs/latest/` | alias index for the current version |
| `/docs/<version>/` | index for one frozen version |
| `/docs/<version>/<slug>/` | one document |
| `/docs/latest/<slug>/` | alias for a current document |

`app/docs/[version]/page.tsx` and `app/docs/[version]/[slug]/page.tsx` use
`generateStaticParams`, so `output: "export"` writes every version/page pair. `latest` is
resolved to the current version at build time.

### Design

The index keeps the Slush play (Sky Wash poster, ribbon, display DOCS., pastel doc cards,
version switcher). The article pages are legibility first: a 210px sidebar of all documents,
a breadcrumb, the display title, and prose at a 68ch measure with display h2s, mono code
blocks, bordered tables, a right-hand "On this page" rail (desktop), and previous/next links.
The sidebar collapses into a `<details>` on small screens. No stickers sit inside the prose.
Dark mode re-tones the article's ground, code, tables and rules.

## Interaction notes

- The mobile menu reports `aria-expanded`; the theme toggle reports `aria-pressed`.
- Copy controls announce their result in a polite status region.
- Focus rings are 2px Carbon, 3px off the control.
- `prefers-reduced-motion` removes the entrance, hover travel and the word band.

## What the site does not claim

No benchmarks, prices, customers, testimonials, download counts or ratings. The documentation
is the repository's own. The TUI on the page is a drawn interface, not a live service.
