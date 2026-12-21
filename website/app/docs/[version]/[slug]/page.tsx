import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { currentVersion, getDoc, getDocNeighbours, getDocs, getVersions, hasDoc, renderDoc, resolveVersion } from "@/lib/docs";
import { DocsNav, VersionSwitch } from "../../_docs-ui";

type Props = { params: Promise<{ version: string; slug: string }> };

export function generateStaticParams() {
  const params: { version: string; slug: string }[] = [];
  for (const version of getVersions()) {
    for (const doc of getDocs(version)) params.push({ version, slug: doc.slug });
  }
  for (const doc of getDocs(currentVersion())) params.push({ version: "latest", slug: doc.slug });
  return params;
}

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { version, slug } = await params;
  const real = resolveVersion(version);
  const doc = real ? getDoc(real, slug) : undefined;
  if (!real || !doc) return { title: "Not found · agt docs" };
  return { title: `${doc.title} · agt ${real} docs`, description: doc.summary || undefined };
}

export default async function DocPage({ params }: Props) {
  const { version, slug } = await params;
  const real = resolveVersion(version);
  if (!real || !hasDoc(real, slug)) notFound();
  const doc = getDoc(real, slug)!;
  const { html, toc } = renderDoc(real, slug);
  const { prev, next } = getDocNeighbours(real, slug);
  const latest = real === currentVersion();
  return (
    <main id="top" className="docs-main">
      <div className="wrap docs-shell">
        <aside className="docs-side">
          <details className="docs-side__mobile">
            <summary>All documents · {real}</summary>
            <DocsNav version={real} active={slug} />
          </details>
          <div className="docs-side__desktop">
            <DocsNav version={real} active={slug} />
          </div>
        </aside>

        <article className="docs-article">
          <nav className="docs-crumbs" aria-label="Breadcrumb">
            <Link prefetch={false} href="/#top">agt</Link>
            <span aria-hidden="true">/</span>
            <Link prefetch={false} href="/docs/">docs</Link>
            <span aria-hidden="true">/</span>
            <Link prefetch={false} href={`/docs/${real}/`}>{real}{latest ? " · current" : ""}</Link>
            <span aria-hidden="true">/</span>
            <span aria-current="page">{doc.title}</span>
          </nav>
          <VersionSwitch version={real} slug={slug} />
          <header className="docs-head">
            <span className="pill pill--sun">{doc.group}</span>
            <h1 className="docs-title">{doc.title}</h1>
            {doc.summary ? <p className="docs-summary">{doc.summary}</p> : null}
            <p className="docs-source">docs-versions/{real}/{doc.file} · frozen snapshot</p>
          </header>
          <div className="docs-prose" dangerouslySetInnerHTML={{ __html: html }} />
          <nav className="docs-pager" aria-label="Previous and next document">
            {prev ? (
              <Link prefetch={false} className="docs-pager__link" href={`/docs/${real}/${prev.slug}/`}>
                <span>Previous</span>
                <strong>← {prev.title}</strong>
              </Link>
            ) : <span />}
            {next ? (
              <Link prefetch={false} className="docs-pager__link docs-pager__link--next" href={`/docs/${real}/${next.slug}/`}>
                <span>Next</span>
                <strong>{next.title} →</strong>
              </Link>
            ) : null}
          </nav>
        </article>

        {toc.length ? (
          <aside className="docs-toc" aria-label="On this page">
            <p className="docs-toc__title">On this page</p>
            <ul>
              {toc.map((item) => (
                <li key={item.id} className={item.level === 3 ? "is-sub" : item.level === 4 ? "is-sub2" : undefined}>
                  <a href={`#${item.id}`}>{item.text}</a>
                </li>
              ))}
            </ul>
          </aside>
        ) : <div />}
      </div>
    </main>
  );
}
