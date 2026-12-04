"""Entry point for `python -m robodata.business` supervised stage workers."""

from __future__ import annotations

from .coordinator import main

if __name__ == "__main__":
    raise SystemExit(main())
