import Link from "next/link";
import { getDocGroups, getDocs } from "@/lib/docs";
import { VersionSwitch } from "./_docs-ui";

const fills = ["doc-card--lav", "doc-card--mint", "doc-card--sky", "doc-card--sun", "", "doc-card--mist"];

export function VersionIndex({ version }: { version: string }) {
  const groups = getDocGroups(version);
  const all = getDocs(version);
  return (
    <main id="top">
      <section className="docs-hero" aria-labelledby="docs-title">
        <svg className="docs-hero__ribbon" viewBox="0 0 900 320" aria-hidden="true" focusable="false">
          <path className="ribbon__body" d="M -40 240 C 120 80 280 300 450 170 C 590 60 720 70 940 160" />
          <path className="ribbon__light" d="M -40 214 C 120 54 280 274 450 144 C 590 34 720 44 940 134" />
          <path className="ribbon__shade" d="M -40 266 C 120 106 280 326 450 196 C 590 86 720 96 940 186" />
        </svg>
        <div className="wrap docs-hero__inner">
          <div className="docs-hero__kicker">
            <span className="pill pill--sun">From the repository</span>
            <span className="pill pill--white">{all.length} documents · {version}</span>
          </div>
          <h1 className="display docs-hero__title" id="docs-title">Docs.</h1>
          <p className="lead docs-hero__lead">The agt documentation, version by version. Each release is a frozen snapshot of the repository&apos;s docs.</p>
          <VersionSwitch version={version} />
          <span className="sticker docs-hero__sticker" aria-hidden="true">Rendered at build time</span>
        </div>
      </section>

      <section className="docs-list" aria-label={`Documents in agt ${version}`}>
        <div className="wrap">
          {groups.map(({ group, docs }) => (
            <div className="docs-group" key={group}>
              <h2 className="docs-group__title">
                {group}
                <span>{String(docs.length).padStart(2, "0")}</span>
              </h2>
              <ul className="docs-cards">
                {docs.map((doc) => {
                  const n = all.findIndex((d) => d.slug === doc.slug);
                  return (
                    <li key={doc.slug}>
                      <Link prefetch={false} className={`doc-card ${fills[n % fills.length]}`} href={`/docs/${version}/${doc.slug}/`}>
                        <span className="doc-card__top">
                          <span className="doc-card__index">{String(n + 1).padStart(2, "0")}</span>
                          <span className="doc-card__tag">docs/{doc.file}</span>
                        </span>
                        <span className="doc-card__title">{doc.title}</span>
                        {doc.summary ? <span className="doc-card__summary">{doc.summary}</span> : null}
                        <span className="doc-card__read">Read the doc <span aria-hidden="true">→</span></span>
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </div>
      </section>
    </main>
  );
}
