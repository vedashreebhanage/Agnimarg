"""Download the raw inputs listed in data/manifest.csv, verify their checksums, and skip what is already there.

Used on Google Colab (notebooks/colab_full_pipeline.ipynb) so the training table can be rebuilt without the teammate's laptop.
By default it fetches only what the training pipeline reads: DEM, WorldCover, WorldPop, OSM, district and state boundaries.
(ERA5-Land weather comes from scripts/fetch_era5.py; FIRMS fire archives come from the zips you upload.)

    python scripts/fetch_raw.py --dest data/raw            # the default set
    python scripts/fetch_raw.py --dest data/raw --list     # show what would be downloaded, change nothing

A checksum mismatch is an error, except for sources whose URL always serves the newest snapshot (OpenStreetMap): there it is a warning,
because the file is expected to have moved on since the manifest was written. Never executes anything it downloads."""
from __future__ import annotations

import argparse
import csv
import hashlib
import os
import sys
import time

import requests

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_SOURCES = ["copernicus_dem_glo30", "esa_worldcover_2021_v200", "worldpop_2020_constrained", "osm_geofabrik",
                   "geoboundaries_ind_adm1", "geoboundaries_ind_adm2"]
MOVING = ("osm_geofabrik",)          # "latest" snapshots: a different checksum later is normal


def read_manifest(path: str | None = None) -> list[dict]:
    with open(path or os.path.join(ROOT, "data", "manifest.csv"), encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def source_of(rel_file: str) -> str | None:
    parts = rel_file.replace("\\", "/").split("/")
    return parts[2] if len(parts) > 3 and parts[:2] == ["data", "raw"] else None


def select(rows: list[dict], sources: list[str]) -> list[dict]:
    """Manifest rows from the wanted sources. Checksum side-files (.md5) are not needed."""
    out = []
    for r in rows:
        if source_of(r["file"]) in sources and r["url"].startswith("https://") and not r["file"].endswith(".md5"):
            out.append(r)
    return out


def sha256_of(path: str, block: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(block):
            h.update(chunk)
    return h.hexdigest()


def target_path(dest: str, rel_file: str) -> str:
    """data/raw/<source>/<name> -> <dest>/<source>/<name>. Refuses anything that would leave dest."""
    rel = rel_file.replace("\\", "/")
    if not rel.startswith("data/raw/") or ".." in rel.split("/"):
        raise ValueError(f"unsafe manifest path: {rel_file}")
    out = os.path.abspath(os.path.join(dest, rel[len("data/raw/"):]))
    if not out.startswith(os.path.abspath(dest) + os.sep):
        raise ValueError(f"unsafe manifest path: {rel_file}")
    return out


def download(url: str, path: str, tries: int = 4) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    for attempt in range(tries):
        try:
            with requests.get(url, stream=True, timeout=60) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
            os.replace(tmp, path)
            return
        except requests.RequestException as e:
            if attempt == tries - 1:
                raise
            print(f"  retry {attempt + 1} after: {e}")
            time.sleep(5 * (attempt + 1))


def fetch(rows: list[dict], dest: str, say=print) -> dict:
    result = {"downloaded": 0, "skipped": 0, "warnings": []}
    for i, r in enumerate(rows, 1):
        path = target_path(dest, r["file"])
        want = r["sha256"].strip().lower()
        if os.path.exists(path) and (sha256_of(path) == want or source_of(r["file"]) in MOVING):
            result["skipped"] += 1
            continue
        say(f"[{i}/{len(rows)}] {os.path.basename(path)}")
        download(r["url"], path)
        got = sha256_of(path)
        if got != want:
            if source_of(r["file"]) in MOVING:
                result["warnings"].append(f"{os.path.basename(path)}: newer snapshot than the manifest (expected for 'latest' files)")
            else:
                os.remove(path)
                raise RuntimeError(f"checksum mismatch for {r['file']}: expected {want[:12]}..., got {got[:12]}...")
        result["downloaded"] += 1
    return result


def main(argv=None) -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--dest", default=os.path.join(ROOT, "data", "raw"))
    p.add_argument("--sources", nargs="*", default=DEFAULT_SOURCES)
    p.add_argument("--list", action="store_true")
    a = p.parse_args(argv)
    rows = select(read_manifest(), a.sources)
    if a.list:
        for r in rows:
            print(r["file"], r["url"])
        print(len(rows), "files")
        return
    print(fetch(rows, a.dest))


if __name__ == "__main__":
    main(sys.argv[1:])
