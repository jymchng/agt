"""Nox sessions for agt (PRD section 24)."""

import nox

nox.options.default_venv_backend = "venv"
nox.options.sessions = ["lint", "tests"]


@nox.session(python="3.14")
def lint(session):
    session.install("-e", ".[dev]")
    session.run("ruff", "check", "src", "tests")


@nox.session(python="3.14")
def tests(session):
    session.install("-e", ".[dev]")
    session.run(
        "pytest",
        "tests",
        "-q",
        "--cov=src/agt",
        "--cov-report=term-missing",
        # Ratchet at the measured floor; the PRD target is 90%. Raise as tests
        # land, never lower (see the CI workflow).
        "--cov-fail-under=83",
        env={"XDG_RUNTIME_DIR": session.create_tmp()},
    )


@nox.session(python="3.14", name="tests-fast")
def tests_fast(session):
    """Run the suite without the coverage gate during development."""
    session.install("-e", ".[dev]")
    session.run("pytest", "tests", "-q", env={"XDG_RUNTIME_DIR": session.create_tmp()})
