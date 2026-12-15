import Link from "next/link";

export default function NotFound() {
  return (
    <main className="not-found">
      <h1>404 / no route</h1>
      <p>This path does not exist in the agt website.</p>
      <Link className="primary-action" href="/">
        Return to agt <span className="action-arrow" aria-hidden="true">↗</span>
      </Link>
    </main>
  );
}
