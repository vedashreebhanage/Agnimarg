"""Writes notebooks/colab_full_pipeline.ipynb. Run: python scripts/build_colab_notebook.py  (the notebook is generated so its code stays reviewable here)."""
import json
import os

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def md(t):
    return {"cell_type": "markdown", "metadata": {}, "source": t.strip("\n").splitlines(True)}


def code(t):
    return {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [], "source": t.strip("\n").splitlines(True)}


CELLS = [
md("""
# AGNIMARG: rebuild the data and retrain the model on Colab

Run the cells **top to bottom**. It rebuilds the teammate's pipeline from public sources, trains the fire-risk models, and saves everything to your Google Drive folder `MyDrive/agnimarg/`.

**Before you start**
1. Runtime > Change runtime type > pick **High-RAM** (a T4 GPU is fine but this tabular model runs on the CPU; the RAM is what matters).
2. Have the two NASA fire files ready on your laptop (`DL_FIRE_SV-C2_811649.zip` and `DL_FIRE_J1V-C2_811647.zip`). The first cell shows an upload button for them and saves them into a Drive folder it creates.
3. Create a **free** Copernicus account at https://cds.climate.copernicus.eu , open the ERA5-Land dataset page and accept its licence, then copy your personal access token from your profile page. In Colab, click the key icon (Secrets) on the left, add a secret named `CDSAPI_KEY` with that token, and switch on "Notebook access". Never paste the token into a cell.

**It can be stopped and restarted**: finished stages are saved to Drive and skipped next time. First run takes a few hours, mostly the weather download queue at Copernicus.
"""),
code("""
import os, subprocess, sys, time, shutil, glob, json
from google.colab import drive
drive.mount('/content/drive')
DRIVE = '/content/drive/MyDrive/agnimarg'
os.makedirs(DRIVE, exist_ok=True)
REPO = '/content/agnimarg_backend'
NEEDED = ('DL_FIRE_SV-C2_811649.zip', 'DL_FIRE_J1V-C2_811647.zip')
missing = [z for z in NEEDED if not os.path.exists(f'{DRIVE}/{z}')]
if missing:
    from google.colab import files
    print('Click "Choose files" and select these from C:\\Soham\\college work\\agnimarg_colab_upload\\ :', missing)
    for name, data in files.upload().items():          # saved straight into your Drive folder, so this happens only once
        if name in NEEDED:
            open(f'{DRIVE}/{name}', 'wb').write(data)
    still = [z for z in NEEDED if not os.path.exists(f'{DRIVE}/{z}')]
    assert not still, f'Still missing: {still}. Run this cell again and pick both files.'

def run(cmd, cwd=REPO, env=None):
    print('$', cmd, flush=True)
    t = time.time()
    p = subprocess.Popen(cmd, shell=True, cwd=cwd, env={**os.environ, **(env or {})}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in p.stdout:
        print(line, end='')
    if p.wait() != 0:
        raise RuntimeError(f'FAILED ({p.returncode}): {cmd}')
    print(f'-- done in {time.time() - t:.0f}s\\n')

!nvidia-smi -L || echo "no GPU (fine for this step)"
!free -g | head -2
!df -h /content | tail -1
"""),
md("## 1. Get the code and install libraries"),
code("""
if not os.path.exists(REPO):
    run('git clone --depth 1 -b backend/ml-tuning https://github.com/SlothDevelopers/agniMarg.git ' + REPO, cwd='/content', env={'GIT_LFS_SKIP_SMUDGE': '1'})
run('git log --oneline | head -3')
# The teammate pinned exact versions; try those first and fall back to current ones if Colab's Python cannot install them.
try:
    run('pip install -q -r requirements-ml.txt -r requirements.txt')
except RuntimeError:
    run("grep -v '^#' requirements-ml.txt | sed 's/==.*//' > /tmp/ml_unpinned.txt && pip install -q -r /tmp/ml_unpinned.txt -r requirements.txt")
run('python -c "import geopandas, rasterio, lightgbm, osmium, cdsapi, xarray; print(\\'libraries ok\\')"')
"""),
md("## 2. Fire archive (from the zips you uploaded)"),
code("""
os.makedirs(f'{REPO}/dataset', exist_ok=True)
import zipfile
for z in ('DL_FIRE_SV-C2_811649.zip', 'DL_FIRE_J1V-C2_811647.zip'):
    with zipfile.ZipFile(f'{DRIVE}/{z}') as zf:
        for name in zf.namelist():
            if name.startswith('fire_archive_') and name.endswith('.csv'):
                with zf.open(name) as src, open(f'{REPO}/dataset/{os.path.basename(name)}', 'wb') as dst:   # fixed file name, nothing taken from the zip's own paths
                    shutil.copyfileobj(src, dst)
run('ls -la dataset | head; head -c 400 dataset/fire_archive_SV-C2_811649.csv; echo')
"""),
md("## 3. Terrain, land cover, population, roads, boundaries (public downloads, checksums verified)"),
code("""
run('python scripts/fetch_raw.py --dest data/raw')
run('du -sh data/raw/*')
"""),
md("""
## 4. Weather (ERA5-Land from Copernicus)
Uses your `CDSAPI_KEY` secret. Files are cached in Drive, so a later run only fetches what is missing. If some months fail, just run this cell again.
"""),
code("""
from google.colab import userdata
os.environ['CDSAPI_KEY'] = userdata.get('CDSAPI_KEY')      # raises if the secret is missing or notebook access is off
run(f'python scripts/fetch_era5.py --dest {DRIVE}/era5_land --workers 3')
os.makedirs(f'{REPO}/data/raw/era5_land', exist_ok=True)
for f in glob.glob(f'{DRIVE}/era5_land/era5land_uttarakhand_*.nc'):
    dst = f'{REPO}/data/raw/era5_land/' + os.path.basename(f)
    if not os.path.exists(dst):
        shutil.copy(f, dst)
print(len(glob.glob(f'{REPO}/data/raw/era5_land/*.nc')), 'weather files ready')
"""),
md("## 5. Build the table (each step is saved to Drive; finished steps are skipped on a re-run)"),
code("""
OUT = f'{REPO}/data/processed/uttarakhand'
SAVE = f'{DRIVE}/processed_uttarakhand'
if os.path.exists(SAVE) and not os.path.exists(OUT):
    shutil.copytree(SAVE, OUT); print('restored earlier progress from Drive')
STEPS = [('grid', 'python -m imagery.grid config/uttarakhand.yaml', 'grid.parquet'),
         ('terrain', 'python -m imagery.terrain config/uttarakhand.yaml', 'terrain.parquet'),
         ('districts', 'python -m imagery.districts config/uttarakhand.yaml', 'districts.parquet'),
         ('static features', 'python -m ml.features_static config/uttarakhand.yaml', 'static.parquet'),
         ('fire labels', 'python -m ml.labels config/uttarakhand.yaml', 'fire_cell_days.parquet'),
         ('weather features', 'python -m ml.features_weather config/uttarakhand.yaml', 'weather_cell_map.parquet'),
         ('training table', 'python -m ml.build_table config/uttarakhand.yaml', 'table')]
for name, cmd, marker in STEPS:
    if os.path.exists(f'{OUT}/{marker}') and (marker != 'table' or glob.glob(f'{OUT}/table/*.parquet')):
        print('skip (already done):', name); continue
    print('=== ', name)
    run(cmd)
    shutil.copytree(OUT, SAVE, dirs_exist_ok=True)       # checkpoint to Drive after each step
print(sorted(os.listdir(f'{OUT}/table')))
"""),
md("""
## 6. Train and test the models
This reproduces the teammate's recipe (train 2018-2022, calibrate 2023, test 2024-2026) on the table you just built. Compare the numbers with her run: PR-AUC about 0.028, about 30% of fires in the top 5% of cells. A large difference means something in the rebuild differs and needs a look before trusting it.
"""),
code("""
run('python -m ml.train config/uttarakhand.yaml')
VERSION = sorted(os.listdir(f'{OUT}/models'))[-1]
shutil.copytree(f'{OUT}/models/{VERSION}', f'{DRIVE}/models/{VERSION}', dirs_exist_ok=True)
print('saved to Drive:', f'{DRIVE}/models/{VERSION}')
print(open(f'{OUT}/models/{VERSION}/report.md', encoding='utf-8').read()[:6000])
"""),
md("""
## 7. Ablation and calibration check (never run on real data before)
Answers two questions: how much of the model's skill is just "a fire burned nearby last week", and whether calibrating on several seasons beats calibrating on 2023 only.
"""),
code("""
run(f'python -m ml.ablation config/uttarakhand.yaml {OUT}/models/{VERSION}')
shutil.copytree(f'{OUT}/models/{VERSION}', f'{DRIVE}/models/{VERSION}', dirs_exist_ok=True)
print(open(f'{OUT}/models/{VERSION}/ablation.md', encoding='utf-8').read())
"""),
md("""
## 8. Finished
Everything is in Drive under `agnimarg/models/<version>/` (reports, metrics, calibrators) and `agnimarg/processed_uttarakhand/` (the table). Tell Claude the folder name of the new version and paste `report.md` and `ablation.md`; the next step is publishing the real risk map into the backend.
"""),
]

nb = {"cells": CELLS, "metadata": {"accelerator": "GPU", "colab": {"gpuType": "T4"}, "kernelspec": {"name": "python3", "display_name": "Python 3"}}, "nbformat": 4, "nbformat_minor": 5}

if __name__ == "__main__":
    path = os.path.join(ROOT, "notebooks", "colab_full_pipeline.ipynb")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(nb, f, indent=1)
    print("wrote", path)
