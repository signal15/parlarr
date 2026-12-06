"""``python -m parlarr``: the same entry point as the ``parlarr`` console script."""

from parlarr.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
