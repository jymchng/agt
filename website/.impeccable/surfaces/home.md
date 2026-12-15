# agt website — home

## Scope

New public website at `/`, implemented in `website/` with the user-requested Next.js and Tailwind CSS. Do not change the root Python product or app UI.

## Mode

Persuade.

## Audience and job

Developers evaluating or adopting agt. Help them understand the runtime/TUI distinction, see a truthful demonstration of how a client talks to the daemon, then follow repository Quickstart commands to try it.

## Success and proof

The visitor can explain that agt is a durable multi-session Python agent runtime plus a Textual terminal control center, and can begin with `uv run agt`. Show verified project facts from README/docs and a terminal illustration clearly labeled as illustrative. Explain that `uvx agt` currently resolves to an unrelated PyPI package, as README warns.

## Constraints and open decisions

Use Next.js and Tailwind CSS per user's explicit preference. Product mark: `brand/agt-mark.svg`. Do not invent pricing, service availability, performance, users, benchmarks or capabilities. Links to GitHub must use repo metadata discovered from actual project files; current README badge uses an `example` URL and is not authoritative. No real API key, account form, or unverified deployment URL.

## Direction contract

### THESIS
A runtime should be understood as a process that outlives its interface. Refuse the default landing-page promise plus feature-card grid.

### OWN-WORLD
Build a single wide, annotated process ledger: warm white stock over deep ink, with the brand's blue and violet used for agent identity and selected state. Use compact grotesk for reading, monospace only for live command/data. The core visual is one continuous runtime trace: TUI client → Unix socket → daemon → independent agent processes, with persistent state visibly owned by the daemon. Components are ruled and aligned like an engineering plate, not floating cards.

### STORY
Understand the ownership boundary, inspect one honest illustrative prompt/data path, then run `uv run agt` from checkout. Secondary route: inspect architecture or build an agent. Never imply that the demo is live.

### FIRST VIEWPORT
At 1440×900, narrow top navigation sits on the stock field; one large sentence (“The interface can close. The agents keep running.”) and a single install action share the opening with an oversized labeled process trace. The trace takes the right/center field and names the actual socket/daemon/client boundaries. A terminal strip anchored along the lower edge shows the truthful `uv run agt` checkout command. The first scroll begins with install prerequisites and the unrelated `uvx agt` warning.

### FORM
Build candidate 6 of the seven grounded directions, assigned by `seed:a98b8895b0a4a34e`. Translate its center-rail reference-setting grammar into a wide annotation margin: navigation, labels, and process ownership become hairline keys; core product content remains easy to scan. The reading rail must adapt to one column on mobile; no text may depend on the canvas layer.

### FINISH
"unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance"
