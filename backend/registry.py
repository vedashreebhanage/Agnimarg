"""Region registry: which states exist, which are ready, and their districts."""
import os

import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
STATUSES = ("planned", "building", "ready")


def _path() -> str:
    return os.environ.get("AGNIMARG_REGIONS_FILE", os.path.join(ROOT, "config", "regions.yaml"))


def regions() -> list[dict]:
    with open(_path(), encoding="utf-8") as f:
        items = yaml.safe_load(f)["regions"]
    seen = set()
    for r in items:
        if r["status"] not in STATUSES:
            raise ValueError(f"region {r['code']}: unknown status {r['status']!r}")
        if r["code"] in seen:
            raise ValueError(f"duplicate region code {r['code']}")
        seen.add(r["code"])
    return items


def get(code: str) -> dict | None:
    return next((r for r in regions() if r["code"] == code), None)


def is_ready(code: str) -> bool:
    r = get(code)
    return bool(r and r["status"] == "ready")
