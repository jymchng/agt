# agt website

The agt marketing page and the versioned documentation, built with Next.js 15 and Tailwind CSS 4
as a static export (`output: "export"`, `trailingSlash: true`).

```bash
npm install
npm run dev      # http://localhost:3000
npm run build    # static export into out/
```

## Documentation snapshots

The docs are versioned by frozen snapshots in `docs-versions/<version>/`, one folder per release.
The current version is the package version in `../src/agt/__init__.py`; only folders that hold
documents are listed.

At release time, from this folder:

```bash
node scripts/snapshot-docs.mjs 0.1.1
```

It copies the repository's `../docs/*.md` into `docs-versions/0.1.1/`. A folder that already holds
documents is frozen and the script refuses to touch it, so an older version never changes under a
reader. Bump the package version first, then snapshot.

Routes are generated from the snapshots at build time:

- `/docs/` and `/docs/latest/` - the current version's index
- `/docs/<version>/` - one version's index
- `/docs/<version>/<slug>/` - one document
- `/docs/latest/<slug>/` - the current version's document

## Checking the page

The landing page is checked with the design-taste-frontend skill's checker and gate
(`node <skill>/scripts/gate.mjs out/index.html`). The docs pages and both themes are checked with
Playwright screenshots and a contrast audit, since the skill's checker runs the landing page in
the light theme only.
