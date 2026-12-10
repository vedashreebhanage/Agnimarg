import json, os, ast
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def test_colab_notebook_is_valid_and_its_code_parses():
    nb = json.load(open(os.path.join(ROOT, "notebooks", "colab_train.ipynb"), encoding="utf-8"))
    assert nb["nbformat"] == 4 and nb["metadata"]["accelerator"] == "GPU"
    for c in nb["cells"]:
        if c["cell_type"] == "code":
            src = "".join(l for l in c["source"] if not l.lstrip().startswith(("!", "%")))
            ast.parse(src)


def test_full_pipeline_notebook_is_valid_and_matches_the_real_modules():
    nb = json.load(open(os.path.join(ROOT, "notebooks", "colab_full_pipeline.ipynb"), encoding="utf-8"))
    src = ""
    for c in nb["cells"]:
        if c["cell_type"] == "code":
            body = "".join(c["source"])
            ast.parse("".join(l for l in body.splitlines(True) if not l.lstrip().startswith(("!", "%"))))
            src += body
    for mod in ("imagery.grid", "imagery.terrain", "imagery.districts", "ml.features_static", "ml.labels", "ml.features_weather",
                "ml.build_table", "ml.train", "ml.ablation"):
        assert f"python -m {mod} " in src and os.path.exists(os.path.join(ROOT, mod.replace(".", os.sep) + ".py")), mod
    for script in ("fetch_raw.py", "fetch_era5.py"):
        assert f"scripts/{script}" in src and os.path.exists(os.path.join(ROOT, "scripts", script))
    assert "CDSAPI_KEY" in src and "sk-" not in src and "token =" not in src.lower()      # key comes from Colab Secrets, never inline


def test_generated_notebook_is_up_to_date():
    import importlib.util
    spec = importlib.util.spec_from_file_location("b", os.path.join(ROOT, "scripts", "build_colab_notebook.py"))
    b = importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
    assert json.load(open(os.path.join(ROOT, "notebooks", "colab_full_pipeline.ipynb"), encoding="utf-8")) == json.loads(json.dumps(b.nb))
