"""Allow ``python -m agt`` to launch the CLI."""

from agt.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
