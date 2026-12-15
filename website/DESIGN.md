---
name: agt Website
description: An annotated process ledger for a runtime that outlives its interface.
colors:
  paper: "#f0eee7"
  paper-bright: "#f8f7f2"
  ink: "#20242c"
  muted: "#626872"
  line: "#c8c6bd"
  line-dark: "#565b62"
  blue: "#3159c7"
  violet: "#7663c4"
  soft-blue: "#e3e7f2"
  warning: "#a74435"
typography:
  display:
    fontFamily: "Barlow Condensed, Arial, sans-serif"
    fontSize: "clamp(46px, 4.2vw, 60px)"
    fontWeight: 600
    lineHeight: 0.96
    letterSpacing: "-0.02em"
  body:
    fontFamily: "Arial, Helvetica Neue, sans-serif"
    fontSize: "16px"
    fontWeight: 400
    lineHeight: 1.55
  label:
    fontFamily: "SFMono-Regular, Consolas, Liberation Mono, monospace"
    fontSize: "11px"
    fontWeight: 400
    lineHeight: 1.5
rounded:
  mark: "4px"
spacing:
  nav-height: "74px"
  section-y: "87px"
  section-x: "6.1vw"
  column-gap: "35px"
components:
  action-primary:
    backgroundColor: "{colors.blue}"
    textColor: "#ffffff"
    typography: "{typography.label}"
    padding: "14px 18px"
  daemon-owner:
    backgroundColor: "{colors.soft-blue}"
    textColor: "{colors.ink}"
    padding: "14px 15px"
---

# Design System: agt Website

## Overview
**Creative North Star: "The Runtime Ledger"**

agt is a Python agent runtime and terminal control center. This website makes its central product truth legible: clients are disposable, but the daemon owns the work. The visual system uses a measured, wide-margin process ledger rather than a standard marketing hero and feature-card grid. A single illustrated trace shows how client and agent processes relate to the runtime; its label makes clear that it is explanatory, not live.

The page is an invitation to try the checkout and then inspect how the runtime is assembled. It preserves the existing agt diamond mark and its blue-to-violet identity while translating the rest of the site into a light engineering plate. Blue is a working signal for navigation, process ownership and actions; it is not decoration. The dark terminal panel is reserved for literal shell commands and illustrative terminal output.

**Key Characteristics:**
- Wide annotation margin, paired reading fields, and fine rules
- Warm stock background with ink typography and focused blue signal
- Daemon ownership and process boundaries shown as actual content
- Terminal typography reserved for commands, labels, and data

## Colors
A light stock-and-ink field uses the existing agt blue/violet identity for interaction and agent structure; warning color is reserved for the PyPI mismatch.

### Primary
- **Runtime blue** (#3159c7): Main action, links, ownership markers, active references.
- **Agent violet** (#7663c4): Agent identity, inherited from the project mark.

### Neutral
- **Paper stock** (#f0eee7): Main page ground.
- **Bright stock** (#f8f7f2): Quiet secondary surfaces.
- **Deep ink** (#20242c): Primary text and terminal surface.
- **Quiet ink** (#626872): Supporting copy, never the sole carrier of state.
- **Rule** (#c8c6bd): Structural dividers and annotation lines.
- **Owner tint** (#e3e7f2): The daemon-owned state band.
- **Warning red** (#a74435): Caution copy only.

**The Ownership Rule.** Blue marks who owns an action or state; it never replaces a textual label.

## Typography
**Display / Body / Label-Mono Fonts:** Self-hosted Barlow Condensed for display headlines; Arial/Helvetica Neue for readable body prose and the platform monospace stack for commands, measurements, and annotation.

### Hierarchy
- **Display** (Barlow Condensed 600, clamp 54–76px, 0.96 line height, -0.025em tracking): Opening thesis and closing line.
- **Headline** (550, clamp 32–52px, 1.02 line height, -0.045em tracking): Section titles.
- **Body** (400, 14–17px, 1.5–1.6 line height): Explanations and cautions.
- **Label** (400, 8–12px, 1.5 line height): Navigation, section coordinates, process and terminal metadata.

## Layout
Desktop sections use a 145px annotation column, a 35px gutter, and a flexible central content field. Outer horizontal inset is 6.1vw, reducing to 4vw at medium widths and 20px on mobile. Main sections use approximately 87px vertical padding on desktop and 53px on mobile. The first viewport places opening copy and its primary action beside a process diagram; a checkout command anchors the lower edge. The diagram is laid out as paired client rows, a socket rail, one daemon owner band, and a branching set of independent agents. At 760px and below, the annotation column disappears and content becomes one column. Setup columns stack by 900px to prevent tablet overflow. There is no horizontal page scroll at tested widths from 360 to 2560px.

## Elevation & Depth
The site relies on flat, tonal fields and full rules. It uses no drop shadows or decorative glow. The daemon ownership band and dark terminal are structural contrast, not floating cards.

## Shapes
The interface is mostly square and ruled. The brand mark retains its authored geometry. The small terminal indicators and process markers are CSS shapes, not glyph stand-ins. Lines are 1px and run across full components rather than being used as isolated accent stripes.

## Components
**Primary action.** A compact rectangular blue link with action text and a small CSS-drawn directional icon; hover darkens the blue and lifts one pixel. Keyboard focus receives a visible 2px outline with offset. The accessible focus and variant pattern is informed by the CPNUI React/Tailwind `button` component; its default rounded control style was not used.

**Process trace.** A semantic figure with a caption and labeled entities, connected by rules. Daemon ownership has a tinted full-width band; each process has a readable name and role. The trace is explicitly labeled illustrative.

**Terminal example.** Deep-ink panel with a top label, literal prompt and copy, and a clear illustrative note outside the panel. It is not interactive. The setup command strip follows CPNUI `code-block-panel` in providing a labeled copy action and an announced copied/error state, customized to the flat engineering-plate material and agt colors.

**Navigation.** Text links are always underlined by interaction or show a full focus outline; desktop links share one row, mobile reveals a collapsible labeled navigation panel. The menu state (`aria-expanded`, `aria-controls`) and separate mobile landmark follow the CPNUI React/Tailwind `navigation-header` pattern, adapted to the site grid.

## Do's and Don'ts
### Do:
- **Do** use the daemon as the owner in diagrams and copy.
- **Do** label explanatory terminal content as illustrative.
- **Do** keep actual commands in monospace and verify them against repository docs.
- **Do** adapt the reading measure and setup columns to available width.

### Don't:
- **Don't** claim a live hosted service, user adoption, pricing, or benchmarks.
- **Don't** recommend `uvx agt`; README says it installs an unrelated PyPI package.
- **Don't** use the existing placeholder/example GitHub badge URL.
- **Don't** style the whole page as a terminal or a generic row of feature cards.
