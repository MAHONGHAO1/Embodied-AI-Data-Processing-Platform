"""Cleanly sync built frontend assets into robodata/_frontend_dist without stale chunks."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "frontend" / "dist"
DST = ROOT / "robodata" / "_frontend_dist"


def sync_frontend_dist(src: Path = SRC, dst: Path = DST) -> dict[str, int]:
    if not (src / "index.html").is_file():
        raise FileNotFoundError(
            f"Missing built frontend at {src / 'index.html'}. Run `npm run build` inside frontend/ first."
        )
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    files = [p for p in dst.rglob("*") if p.is_file()]
    total_bytes = sum(p.stat().st_size for p in files)
    return {"files": len(files), "bytes": total_bytes}


def main() -> int:
    stats = sync_frontend_dist()
    print(
        f"Synced {stats['files']} files ({stats['bytes'] / 1024:.1f} KB) "
        f"from {SRC} -> {DST} (stale artifacts wiped)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
