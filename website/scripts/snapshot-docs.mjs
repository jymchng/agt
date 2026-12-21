#!/usr/bin/env node
/*
  Freeze the repository's docs/ into docs-versions/<version>/.

    node scripts/snapshot-docs.mjs 0.1.1

  Run it from website/ at release time, once per version. A version folder that
  already holds documents is frozen: the script refuses to overwrite it, so an
  old version can never change under a reader. Bump the package version first
  (src/agt/__init__.py), then snapshot.
*/
import fs from "node:fs";
import path from "node:path";

const here = process.cwd();
const version = process.argv[2];
if (!version || !/^\d+\.\d+\.\d+$/.test(version)) {
  console.error("usage: node scripts/snapshot-docs.mjs <x.y.z>");
  process.exit(2);
}
const src = path.resolve(here, "..", "docs");
const dest = path.join(here, "docs-versions", version);
if (!fs.existsSync(src)) {
  console.error(`no docs folder at ${src}`);
  process.exit(2);
}
if (fs.existsSync(dest) && fs.readdirSync(dest).some((f) => f.endsWith(".md"))) {
  console.error(`docs-versions/${version} already holds documents and is frozen; snapshot a new version instead`);
  process.exit(1);
}
fs.mkdirSync(dest, { recursive: true });
let n = 0;
for (const file of fs.readdirSync(src)) {
  const from = path.join(src, file);
  if (!file.endsWith(".md") || !fs.statSync(from).isFile()) continue;
  fs.copyFileSync(from, path.join(dest, file));
  n++;
}
console.log(`snapshotted ${n} documents into docs-versions/${version}`);
