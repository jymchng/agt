import Link from "next/link";
import { currentVersion, getDocGroups, getVersions, hasDoc } from "@/lib/docs";

export function VersionSwitch({ version, slug }: { version: string; slug?: string }) {
  const current = currentVersion();
  return (
    <nav className="version-switch" aria-label="Documentation version">
      <span className="version-switch__label">Version</span>
      {getVersions().map((v) => {
        const target = slug && hasDoc(v, slug) ? `/docs/${v}/${slug}/` : `/docs/${v}/`;
        return (
          <Link prefetch={false} key={v} href={target} aria-current={v === version ? "true" : undefined}>
            {v}
            {v === current ? " · current" : ""}
          </Link>
        );
      })}
    </nav>
  );
}

export function DocsNav({ version, active }: { version: string; active?: string }) {
  return (
    <nav className="docs-nav" aria-label="Documentation">
      <Link prefetch={false} className="docs-nav__home" href="/docs/" aria-current={!active ? "page" : undefined}>
        Index <span aria-hidden="true">↗</span>
      </Link>
      {getDocGroups(version).map(({ group, docs }) => (
        <div className="docs-nav__group" key={group}>
          <p className="docs-nav__label">{group}</p>
          <ul>
            {docs.map((doc) => (
              <li key={doc.slug}>
                <Link prefetch={false} href={`/docs/${version}/${doc.slug}/`} aria-current={active === doc.slug ? "page" : undefined}>
                  {doc.title}
                </Link>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </nav>
  );
}
