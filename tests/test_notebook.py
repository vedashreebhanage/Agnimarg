import json, os, ast
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def test_colab_notebook_is_valid_and_its_code_parses():
    nb = json.load(open(os.path.join(ROOT, "notebooks", "colab_train.ipynb"), encoding="utf-8"))
    assert nb["nbformat"] == 4 and nb["metadata"]["accelerator"] == "GPU"
    for c in nb["cells"]:
        if c["cell_type"] == "code":
            src = "".join(l for l in c["source"] if not l.lstrip().startswith(("!", "%")))
            ast.parse(src)
