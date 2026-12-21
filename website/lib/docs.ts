import fs from "node:fs";
import path from "node:path";
import { marked } from "marked";

/**
 * The documentation is versioned by frozen snapshots: docs-versions/<version>/
 * holds the repository's docs/*.md as they stood at that release. A snapshot is
 * never edited (scripts/snapshot-docs.mjs refuses to overwrite one); a new
 * release adds a new folder. The current version is the package version in
 * src/agt/__init__.py, and only versions with documents are listed.
 */

const VERSIONS_DIR = path.resolve(process.cwd(), "docs-versions");
const PACKAGE_INIT = path.resolve(process.cwd(), "..", "src", "agt", "__init__.py");
const REPO = "https://github.com/jymchng/agt";

export type DocGroup = "Runtime" | "Build" | "TUI" | "Context" | "Deploy" | "More";

export type Doc = {
  slug: string;
  file: string;
  title: string;
  summary: string;
  group: DocGroup;
  order: number;
};

export type RenderedDoc = { html: string; toc: { id: string; text: string; level: number }[] };

const GROUPS: { group: DocGroup; slugs: string[] }[] = [
  { group: "Runtime", slugs: ["architecture", "ipc-protocol", "broker", "persistence", "session-api"] },
  { group: "Build", slugs: ["agent-sdk", "headless-cli"] },
  { group: "TUI", slugs: ["keyboard-shortcuts", "tui-style-guide"] },
  { group: "Context", slugs: ["chatgpt-signin", "differences-from-cc", "claude-cloud-agents"] },
  { group: "Deploy", slugs: ["wasmer-deployment-guide", "wasmer-deployment", "wasmer-experiment"] },
];

const GROUP_OF = new Map<string, { group: DocGroup; order: number }>();
let groupOrder = 0;
for (const { group, slugs } of GROUPS) {
  for (const slug of slugs) GROUP_OF.set(slug, { group, order: groupOrder++ });
}

const plain = (s: string) =>
  s
    .replace(/<[^>]+>/g, " ")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/[`*_>#]/g, "")
    .replace(/&amp;/g, "&")
    .replace(/\s+/g, " ")
    .trim();

function snapshotVersions(): string[] {
  if (!fs.existsSync(VERSIONS_DIR)) return [];
  return fs
    .readdirSync(VERSIONS_DIR)
    .filter((name) => {
      if (!/^\d+\.\d+\.\d+$/.test(name)) return false;
      const dir = path.join(VERSIONS_DIR, name);
      return fs.statSync(dir).isDirectory() && fs.readdirSync(dir).some((f) => f.endsWith(".md"));
    })
    .sort((a, b) => {
      const pa = a.split(".").map(Number);
      const pb = b.split(".").map(Number);
      return pb[0] - pa[0] || pb[1] - pa[1] || pb[2] - pa[2];
    });
}

let currentCache: string | null = null;

/** The package version, when it has a snapshot; else the newest snapshot. */
export function currentVersion(): string {
  if (currentCache) return currentCache;
  const versions = snapshotVersions();
  let pkg = "";
  try {
    pkg = fs.readFileSync(PACKAGE_INIT, "utf8").match(/__version__\s*=\s*["']([^"']+)["']/)?.[1] ?? "";
  } catch {
    /* the snapshot list is the fallback */
  }
  currentCache = versions.includes(pkg) ? pkg : versions[0] ?? "0.0.0";
  return currentCache;
}

export function getVersions(): string[] {
  return snapshotVersions();
}

/** "latest" and the empty string read as the current version. */
export function resolveVersion(param: string): string | undefined {
  if (!param || param === "latest") return currentVersion();
  return snapshotVersions().includes(param) ? param : undefined;
}

const cache = new Map<string, Doc[]>();

export function getDocs(version: string): Doc[] {
  const hit = cache.get(version);
  if (hit) return hit;
  const dir = path.join(VERSIONS_DIR, version);
  if (!fs.existsSync(dir)) return [];
  const docs = fs
    .readdirSync(dir)
    .filter((f) => f.endsWith(".md"))
    .sort()
    .map((file) => readDoc(dir, file))
    .filter((d): d is Doc => d !== null)
    .sort((a, b) => a.order - b.order || a.title.localeCompare(b.title));
  cache.set(version, docs);
  return docs;
}

function readDoc(dir: string, file: string): Doc | null {
  const slug = file.replace(/\.md$/, "");
  const raw = fs.readFileSync(path.join(dir, file), "utf8");
  const titleMatch = raw.match(/^#\s+(.+)$/m);
  const title = titleMatch ? plain(titleMatch[1]) : slug;
  const body = titleMatch ? raw.slice(titleMatch.index! + titleMatch[0].length) : raw;
  const para = body
    .split(/\n\s*\n/)
    .map((p) => p.trim())
    .find((p) => p && !/^(```|~~~|#|\||[-*]\s|>|<)/.test(p));
  const text = para ? plain(para) : "";
  const summary = text.length <= 160 ? text : `${text.slice(0, text.lastIndexOf(" ", 157)).replace(/[,;:.]+$/, "")}…`;
  const meta = GROUP_OF.get(slug) ?? { group: "More" as DocGroup, order: 1000 };
  return { slug, file, title, summary, group: meta.group, order: meta.order };
}

export function getDoc(version: string, slug: string): Doc | undefined {
  return getDocs(version).find((d) => d.slug === slug);
}

export function hasDoc(version: string, slug: string): boolean {
  return getDocs(version).some((d) => d.slug === slug);
}

export function getDocGroups(version: string): { group: DocGroup; docs: Doc[] }[] {
  const docs = getDocs(version);
  const names: DocGroup[] = ["Runtime", "Build", "TUI", "Context", "Deploy", "More"];
  return names
    .map((group) => ({ group, docs: docs.filter((d) => d.group === group) }))
    .filter((g) => g.docs.length > 0);
}

export function getDocNeighbours(version: string, slug: string): { prev?: Doc; next?: Doc } {
  const docs = getDocs(version);
  const i = docs.findIndex((d) => d.slug === slug);
  return { prev: i > 0 ? docs[i - 1] : undefined, next: i >= 0 && i < docs.length - 1 ? docs[i + 1] : undefined };
}

export function slugify(text: string): string {
  return text
    .toLowerCase()
    .replace(/&[a-z]+;/g, " ")
    .replace(/<[^>]+>/g, "")
    .replace(/[^\p{L}\p{N}]+/gu, "-")
    .replace(/^-+|-+$/g, "");
}

/** Rewrite a link found in a doc: another doc becomes a docs route, anything else in the repo a GitHub link. */
function rewriteHref(href: string, known: Set<string>, version: string): string {
  if (/^(https?:|mailto:|tel:|#|data:)/i.test(href) || href === "") return href;
  const [rawPath, hash] = href.split("#");
  const clean = rawPath.replace(/^\.\//, "");
  const normalized = path.posix.normalize(path.posix.join("docs", clean));
  const suffix = hash ? `#${hash}` : "";
  if (normalized.startsWith("docs/") && normalized.endsWith(".md")) {
    const slug = path.posix.basename(normalized, ".md");
    if (known.has(slug)) return `/docs/${version}/${slug}/${suffix}`;
  }
  return `${REPO}/blob/main/${normalized}${suffix}`;
}

export function renderDoc(version: string, slug: string): RenderedDoc {
  const doc = getDoc(version, slug);
  if (!doc) return { html: "", toc: [] };
  const raw = fs.readFileSync(path.join(VERSIONS_DIR, version, doc.file), "utf8");
  // the page shows the title itself; the body starts after the document's h1
  const body = raw.replace(/^#\s+.+\n?/, "");
  // the header already shows the opening paragraph as the summary: do not print it twice
  const blocks = body.split(/\n\s*\n/);
  const intro = blocks.findIndex((b) => {
    const t = b.trim();
    return t.length > 0 && !/^(```|~~~|#|\||[-*]\s|>|<|\d+\.\s)/.test(t);
  });
  if (intro >= 0 && doc.summary && plain(blocks[intro]).startsWith(doc.summary.slice(0, 60))) blocks.splice(intro, 1);
  const known = new Set(getDocs(version).map((d) => d.slug));
  let html = marked.parse(blocks.join("\n\n"), { gfm: true, async: false }) as string;

  const toc: { id: string; text: string; level: number }[] = [];
  const used = new Set<string>();
  html = html.replace(/<h([2-4])>([\s\S]*?)<\/h\1>/g, (_m, level: string, inner: string) => {
    let id = slugify(inner) || `section-${toc.length + 1}`;
    let n = 2;
    const base = id;
    while (used.has(id)) id = `${base}-${n++}`;
    used.add(id);
    toc.push({ id, text: plain(inner), level: Number(level) });
    return `<h${level} id="${id}">${inner}</h${level}>`;
  });

  html = html.replace(/href="([^"]*)"/g, (_m, href: string) => `href="${rewriteHref(href, known, version)}"`);

  // external links open in a new tab; in-page anchors do not
  html = html.replace(/<a href="(https?:[^"]+)"/g, '<a href="$1" target="_blank" rel="noreferrer"');

  // wide tables scroll inside their own frame instead of pushing the article
  html = html.replace(/<table>/g, '<div class="table-wrap"><table>').replace(/<\/table>/g, "</table></div>");

  return { html, toc };
}
