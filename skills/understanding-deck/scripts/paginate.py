# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml", "jsonschema", "python-pptx>=1.0", "pymupdf>=1.24,<2", "pillow", "fonttools"]
# ///
"""承認前に本文と他分類への参照から目次を組み立てる。"""

import argparse
from collections import Counter
from copy import deepcopy
from pathlib import Path

import yaml
from contract import need, read
from render_fact_deck import _plan_slides


def sections(evidence, pages):
    trees = {}
    branches = {}
    for branch in evidence["branches"]:
        key = branch["id"]
        tree = trees.setdefault(
            branch["tree"], dict(code=str(len(trees) + 1), title=branch["tree"], branches=[])
        )
        counts = Counter(p["role"] for p in pages if p.get("branch_id") == key)
        coverage = {q["coverage"] for q in evidence["questions"] if q["branch_id"] == key}
        status = (
            next(iter(coverage)) if len(coverage) == 1 else "一部確認" if coverage else "未調査"
        )
        group = dict(
            code=tree["code"] + "." + str(len(tree["branches"]) + 1),
            title=branch["label"],
            coverage=status,
            count_fact=counts["事実"],
            count_unverified=counts["未検証"],
            count_question=counts["疑問"],
            items=[],
            related=[],
            id=key,
        )
        branches[key] = group
        tree["branches"].append(group)
    return list(trees.values()), branches


def paginate(evidence, body, related=None):
    """本文は元の順に並べ、目次で他分類から参照しても重複掲載しない。"""
    tree, groups = sections(evidence, body)
    for n, p in enumerate(body, 1):
        need(p["role"] != "目次", "NAV", "本文だけを指定してください")
        groups[p["branch_id"]]["items"].append(
            dict(id=str(n), display_label=p["title"], page_data=p)
        )
    for key, nums in (related or {}).items():
        groups[key]["related"] = [str(n) for n in nums]
    plans, _, _ = _plan_slides(tree)
    pages = []
    for item in plans:
        br = item["br"]
        for number, entries in item["nav_chunks"]:
            need(entries, "NAV", "空の分類には未調査の問いか関連項目を置いてください")
            pages.append(
                dict(
                    page=number,
                    role="目次",
                    branch_id=br["id"],
                    title=br["title"],
                    message=br["title"] + "の確認状況は「" + br["coverage"] + "」です。",
                    bullets=[],
                    visual=dict(type="ツリー", reason="同じ分類で事実と疑問をたどる。"),
                    caveats=[],
                    links=[dict(page=n, label=it["page_data"]["title"]) for it, n in entries],
                )
            )
        for j, (it, n) in enumerate(item["item_pages"], 1):
            p = deepcopy(it["page_data"])
            p.update(
                page=n,
                position=f"{j}/{len(item['item_pages'])}",
                badge="事実" if p["role"] == "事実" else "未検証",
            )
            pages.append(p)
    return pages


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for key in ("input", "draft", "output"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    a = read(args.input)["data"]
    out = read(args.draft)
    d = out["data"]
    need("approved_pages" not in a, "COPY", "承認済みの構成は変更できません")
    d["pages"] = paginate(a.get("evidence") or d["evidence"], d["pages"], d.pop("related", {}))
    with args.output.open("x") as f:
        yaml.safe_dump(out, f, allow_unicode=True, sort_keys=False)
