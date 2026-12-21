# agt brand mark

The mark is a rounded square with an **agent tree** cut out of it: one root
agent branching to two leaves, the shape the runtime builds and the Agent tree
page draws. The silhouette is the app-icon squircle; the interior is the
runtime's own hierarchy.

## Colour and light/dark

The mark never assumes a background:

| File | Use |
| --- | --- |
| `agt-mark.svg` | **Primary.** Adaptive ink: near-black on light, white on dark via `prefers-color-scheme`, with Electric Blue (`#4da2ff`) as the fallback for renderers that drop `<style>`. README, favicon. |
| `agt-mark-mono.svg` | `fill="currentColor"`: inline use in a themed page. The website's React `Mark` follows its light/dark toggle this way. |
| `agt-mark-color.svg` | Brand gradient, `#7aa2f7` → `#bb9af7`. Colour surfaces and raster icons. |
| `agt-mark-solid.svg` | Compact geometry (chunkier tree, wider square) for favicons and anything under 32px. |
| `agt-mark.png` | 512×512 raster of the colour mark. |
| `agt-mark-24.png` | 24×24 raster of the compact colour mark. |

## Rules

- Never ship a fixed dark ink on an unknown ground: use the adaptive, mono or
  colour variant, in that order of preference.
- The tree clears the square's edge by at least 18 units at the 128 viewBox
  scale, which is what keeps the mark legible at 16px.
- Below 32px use the solid variant; the detailed tree otherwise fills in.
- Do not recolour outside the palette, add a background plate, or outline it.
- The TUI keeps its compact `◆` marker (`agt.tui.theme` glyphs) as the
  terminal's stand-in for the mark; it is a text glyph, not the logo file.

## Regenerating

The SVGs are hand-written vector source. The PNGs are rasterised from the SVG
with headless Chrome (no image library is required):

```bash
chrome --headless --default-background-color=00000000 \
  --screenshot=brand/agt-mark.png --window-size=512,512 render-512.html
chrome --headless --default-background-color=00000000 \
  --screenshot=brand/agt-mark-24.png --window-size=24,24 render-24.html
```

where each render page embeds the SVG at the requested size. The website keeps
its own copy at `website/public/brand/agt-mark.svg` (the favicon); its inline
mark lives in `website/app/brand.tsx`.
