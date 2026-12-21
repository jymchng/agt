import Link from "next/link";

export default function NotFound() {
  return (
    <main className="not-found">
      <span className="pill pill--sun">404</span>
      <h1>No such route.</h1>
      <p>This path does not exist in the agt website. The runtime is still on its socket.</p>
      <Link className="button button--primary" href="/">
        Return to agt <span className="button__arrow" aria-hidden="true">↗</span>
      </Link>
    </main>
  );
}
