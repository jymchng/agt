# agt brand mark

The mark is the TUI's own agent marker: the `◆` diamond
(`agt.tui.theme.UNICODE_GLYPHS.diamond`), with a three-node agent tree knocked
out of it — one root agent branching to two leaf agents, the same shape the
runtime builds and the Agent tree page draws.

Colours are lifted from `agt.tui.theme` `_DARK`:
`accent` `#7aa2f7` → `agent` `#bb9af7`, i.e. a UI accent gradient into the
colour the TUI reserves for agents.

## Files

| File | Use |
| --- | --- |
| `agt-mark.svg` | Primary. Gradient diamond, tree knocked out, transparent background. |
| `agt-mark-mono.svg` | Single colour, `fill="currentColor"` — docs, badges, print. |
| `agt-mark-solid.svg` | Undetailed diamond. Favicons and anything under 32px. |
| `agt-mark.png` | 512×512 raster fallback. |
| `agt-mark-24.png` | 24×24 favicon-size raster. |

## Rules

- Mind the safety margin: the tree clears the diamond edge by 7.4px at the
  128-unit viewBox scale, which is what keeps the mark legible at 16px.
- Below 32px use the solid variant. The tree fills in and the mark reads as a
  blob otherwise.
- Do not recolour outside the palette, add a background plate, or outline it.

## Regenerating

The SVGs are hand-written vector source; the PNGs are rasterised from the same
geometry by `.scratch/render_mark.py` (stdlib only, no Pillow), and
`.scratch/check_mark.py` asserts the knockouts stay inside the diamond and the
branches stay attached to their nodes.

```bash
.venv/bin/python .scratch/check_mark.py
.venv/bin/python .scratch/render_mark.py 512 brand/agt-mark.png
.venv/bin/python .scratch/render_mark.py 24 brand/agt-mark-24.png
```
