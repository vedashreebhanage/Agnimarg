"""Download helpers: selection, path safety, checksum handling (no network)."""
import hashlib
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import fetch_era5 as E  # noqa: E402
import fetch_raw as F  # noqa: E402


def test_default_selection_matches_what_the_pipeline_reads():
    rows = F.select(F.read_manifest(), F.DEFAULT_SOURCES)
    srcs = {F.source_of(r["file"]) for r in rows}
    assert srcs == set(F.DEFAULT_SOURCES)
    assert not any(r["file"].endswith(".md5") for r in rows)
    assert len(rows) >= 30 and all(r["url"].startswith("https://") for r in rows)


def test_big_unneeded_sources_are_not_in_the_default_set():
    for s in ("global_fire_atlas_zenodo_v20250411", "sentinel2_l2a", "imd_gridded", "era5_land"):
        assert s not in F.DEFAULT_SOURCES


def test_target_path_blocks_escapes(tmp_path):
    assert F.target_path(str(tmp_path), "data/raw/x/a.tif") == str(tmp_path / "x" / "a.tif")
    for bad in ("data/raw/../../etc/passwd", "/etc/passwd", "data/other/a", "data/raw/x/../../../y"):
        with pytest.raises(ValueError):
            F.target_path(str(tmp_path), bad)


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "wb").write(data)


def row(tmp_path, name, content, src="copernicus_dem_glo30", sha=None):
    return {"file": f"data/raw/{src}/{name}", "url": "https://example.org/x", "sha256": sha or hashlib.sha256(content).hexdigest()}


def test_existing_valid_file_is_skipped_not_redownloaded(tmp_path, monkeypatch):
    r = row(tmp_path, "a.tif", b"hello")
    p = F.target_path(str(tmp_path), r["file"]); os.makedirs(os.path.dirname(p)); open(p, "wb").write(b"hello")
    monkeypatch.setattr(F, "download", lambda *a, **k: pytest.fail("should not download"))
    assert F.fetch([r], str(tmp_path), say=lambda m: None)["skipped"] == 1


def test_checksum_mismatch_deletes_file_and_raises(tmp_path, monkeypatch):
    r = row(tmp_path, "a.tif", b"hello", sha="0" * 64)
    monkeypatch.setattr(F, "download", lambda url, path, **k: _write(path, b"tampered"))
    with pytest.raises(RuntimeError, match="checksum"):
        F.fetch([r], str(tmp_path), say=lambda m: None)
    assert not os.path.exists(F.target_path(str(tmp_path), r["file"]))


def test_moving_osm_snapshot_only_warns(tmp_path, monkeypatch):
    r = row(tmp_path, "x.osm.pbf", b"new", src="osm_geofabrik", sha="0" * 64)
    monkeypatch.setattr(F, "download", lambda url, path, **k: _write(path, b"new"))
    res = F.fetch([r], str(tmp_path), say=lambda m: None)
    assert res["downloaded"] == 1 and "newer snapshot" in res["warnings"][0]


# ---- ERA5
def test_era5_months_cover_the_training_period_and_request_is_complete():
    months = E.months_from_manifest()
    assert months[0] == "2016-01" and "2018-04" in months and "2024-12" in months and len(months) >= 120
    req = E.request_for("2023-02")
    assert req["year"] == "2023" and req["month"] == "02" and len(req["time"]) == 24 and len(req["day"]) == 31
    assert len(req["variable"]) == 6 and req["area"] == [31.6, 77.4, 28.5, 81.2]


def test_era5_file_validity_check(tmp_path):
    good, bad, tiny = tmp_path / "g.nc", tmp_path / "b.nc", tmp_path / "t.nc"
    good.write_bytes(b"CDF\x01" + b"0" * 200_000)
    bad.write_bytes(b"<html>" + b"0" * 200_000)
    tiny.write_bytes(b"CDF\x01")
    assert E.is_good(str(good)) and not E.is_good(str(bad)) and not E.is_good(str(tiny)) and not E.is_good(str(tmp_path / "none"))


def test_era5_requires_a_key(monkeypatch, tmp_path):
    pytest.importorskip("cdsapi")
    monkeypatch.delenv("CDSAPI_KEY", raising=False)
    with pytest.raises(SystemExit, match="CDSAPI_KEY"):
        E.main(["--dest", str(tmp_path)])
