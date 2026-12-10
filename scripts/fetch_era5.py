"""Download ERA5-Land monthly files (hourly t2m, d2m, u10, v10, tp, swvl1 over Uttarakhand) from the Copernicus Climate Data Store.

Needs a FREE Copernicus account (you create it; I cannot): https://cds.climate.copernicus.eu , accept the ERA5-Land licence on the dataset page,
then copy your key from your profile page. The key is read from the CDSAPI_KEY environment variable (never write it into code or git).

    python scripts/fetch_era5.py --dest /content/drive/MyDrive/agnimarg/era5_land
Re-running continues where it stopped: files that already open correctly are skipped. Requests queue on Copernicus's side and can take a
while; a few run in parallel."""
from __future__ import annotations

import argparse
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.path.insert(0, os.path.dirname(__file__))
import fetch_raw  # noqa: E402

AREA = [31.6, 77.4, 28.5, 81.2]        # N, W, S, E: the same box the teammate used (manifest notes)
VARIABLES = ["2m_temperature", "2m_dewpoint_temperature", "10m_u_component_of_wind", "10m_v_component_of_wind",
             "total_precipitation", "volumetric_soil_water_layer_1"]
URL = "https://cds.climate.copernicus.eu/api"


def months_from_manifest() -> list[str]:
    out = []
    for r in fetch_raw.read_manifest():
        m = re.search(r"era5land_uttarakhand_(\d{4}-\d{2})\.nc$", r["file"])
        if m:
            out.append(m.group(1))
    return sorted(out)


def request_for(month: str) -> dict:
    y, m = month.split("-")
    return {"variable": VARIABLES, "year": y, "month": m, "day": [f"{d:02d}" for d in range(1, 32)],
            "time": [f"{h:02d}:00" for h in range(24)], "area": AREA, "data_format": "netcdf", "download_format": "unarchived"}


def is_good(path: str) -> bool:
    """A finished file is either a netCDF (starts with CDF/HDF magic) or a zip of netCDFs (features_weather.py reads both)."""
    try:
        with open(path, "rb") as f:
            head = f.read(4)
        return os.path.getsize(path) > 100_000 and (head[:3] == b"CDF" or head == b"\x89HDF" or head[:2] == b"PK")
    except OSError:
        return False


def fetch_month(client, month: str, dest: str) -> str:
    out = os.path.join(dest, f"era5land_uttarakhand_{month}.nc")
    if is_good(out):
        return "skipped"
    client.retrieve("reanalysis-era5-land", request_for(month), out + ".part")
    os.replace(out + ".part", out)
    if not is_good(out):
        os.remove(out)
        raise RuntimeError(f"{month}: downloaded file is not a valid netCDF")
    return "downloaded"


def main(argv=None) -> None:
    import cdsapi
    p = argparse.ArgumentParser()
    p.add_argument("--dest", required=True)
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--months", nargs="*", default=None)
    a = p.parse_args(argv)
    key = os.environ.get("CDSAPI_KEY")
    if not key:
        raise SystemExit("Set CDSAPI_KEY first (your Copernicus CDS personal access token).")
    os.makedirs(a.dest, exist_ok=True)
    client = cdsapi.Client(url=URL, key=key, quiet=True)
    months = a.months or months_from_manifest()
    done = failed = 0
    with ThreadPoolExecutor(a.workers) as ex:
        futs = {ex.submit(fetch_month, client, m, a.dest): m for m in months}
        for f in as_completed(futs):
            try:
                f.result()
                done += 1
            except Exception as e:                      # keep going; a re-run picks up the failures
                failed += 1
                print("FAILED", futs[f], str(e)[:200])
            print(f"{done + failed}/{len(months)} (failed: {failed})", flush=True)
    if failed:
        raise SystemExit(f"{failed} month(s) failed. Run the same command again to retry them.")


if __name__ == "__main__":
    main(sys.argv[1:])
