# /// script
# dependencies = ["pyyaml", "jsonschema"]
# ///
"""既存の問いの雛形を、未調査の台帳に展開する。"""

import argparse
from pathlib import Path

import yaml
from contract import HERE, need, read
from validate import pair

templates = HERE / "assets/templates"


def design(doc, models):
    a = doc["data"]
    need(a["mode"] == "設計" and not a.get("prior"), "MODE", "初回設計専用")
    branches = []
    questions = []

    def add(tree, title, rows):
        b = "B" + str(len(branches) + 1)
        branches.append(
            dict(
                id=b,
                tree=tree,
                parent_id=None,
                label=title,
                axis="確認対象",
                grain=tree + "別の論点",
                granularity_level=tree,
                stop_when="根拠の所在または不足資料を特定する。",
            )
        )
        for row in rows:
            questions.append(
                dict(
                    id="Q" + str(len(questions) + 1),
                    branch_id=b,
                    label=row.get("title") or row["path"],
                    question=row["question"],
                    period=a["scope"],
                    purpose=row["purpose"],
                    coverage="未調査",
                    checked="原資料の確認前",
                    request=row["request"],
                    granularity_level=tree,
                    refs=[],
                    context=[],
                    counter_refs=[],
                    caveats=[],
                )
            )

    if a["analysis"] == "一般":
        need(not models, "MODE", "事業モデルは企業分析で指定してください")
        for sec in read(templates / "research-trees/general.yaml")["sections"]:
            add(a["subject"], sec["title"], sec["branches"])
    else:
        from tempfile import TemporaryDirectory

        from research_register import design as prepare

        with TemporaryDirectory() as folder:
            prepare(
                Path(folder),
                templates / "research-trees/company-core.yaml",
                a["subject"],
                a["as_of"],
                models,
            )
            for file, tree in [("company", "全社"), ("business", "個別事業")]:
                data = read(Path(folder) / "design" / f"{file}.yaml")
                lookup = {b["code"]: b for sec in data["sections"] for b in sec["branches"]}
                for lens in data["lenses"]:
                    add(tree, lens["title"], [lookup[k] for k in lens["primary"]])
                for model in data.get("models", []):
                    add(tree, model["title"], model["checks"])
        events = read(templates / "research-trees/company-analysis.yaml")
        add(
            "個別事象",
            "重要な個別事象",
            next(s["branches"] for s in events["sections"] if s["title"] == "重要な個別事象"),
        )
    data = dict(
        id="Evidence",
        revision="r1",
        analysis=a["analysis"],
        as_of=a["as_of"],
        scope=a["subject"] + "　" + a["scope"],
        sources=[],
        facts=[],
        branches=branches,
        questions=questions,
        reading_order=[q["id"] for q in questions],
        highlights=[],
    )
    out = dict(
        schema_version=doc["schema_version"],
        example=doc["example"],
        access=doc["access"],
        kind="research.output",
        id="Design",
        revision="r1",
        input_id=doc["id"],
        input_revision=doc["revision"],
        state="確認待ち",
        data=data,
        checks=[],
        files=[dict(format="html", path="research.html")] if a["web"] else [],
        remaining=["調査範囲の確認"],
        usable="調査設計案",
        resume_when="対象と期間の確認後",
    )
    pair(doc, out)
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("input", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument(
        "--model",
        action="append",
        choices=[f.stem for f in (templates / "business-models").glob("*.yaml")],
        default=[],
    )
    args = p.parse_args()
    result = design(read(args.input), args.model)
    with args.output.open("x") as f:
        yaml.safe_dump(result, f, allow_unicode=True, sort_keys=False)
