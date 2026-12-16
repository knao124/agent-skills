# /// script
# dependencies = ["pyyaml", "jsonschema"]
# ///
"""既存の問いの雛形を、未調査の台帳に展開する（compose_design.py の後方互換ラッパー）。"""

import argparse
from pathlib import Path

import yaml
from compose_design import PACKS_DIR, compose
from contract import need, read


def _bm_choices() -> list[str]:
    bm_dir = PACKS_DIR / "overlays/bm"
    return sorted(f.stem for f in bm_dir.glob("*.yaml"))


def design(doc, models):
    a = doc["data"]
    need(a["mode"] == "設計" and not a.get("prior"), "MODE", "初回設計専用")
    if a.get("analysis") == "一般" and not a.get("domain_pack"):
        need(not models, "MODE", "事業モデルは企業分析で指定してください")
    overlays = [f"bm/{m}" for m in models]
    return compose(
        doc,
        overlays=overlays,
        schema_version=doc["schema_version"],
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("input", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument(
        "--model",
        action="append",
        choices=_bm_choices(),
        default=[],
    )
    args = p.parse_args()
    result = design(read(args.input), args.model)
    with args.output.open("x") as f:
        yaml.safe_dump(result, f, allow_unicode=True, sort_keys=False)
