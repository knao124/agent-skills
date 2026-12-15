# /// script
# dependencies = ["pyyaml", "jsonschema", "pymupdf>=1.24,<2","python-pptx>=1.0"]
# ///
"""進行表を起点に各作業の公開入出力を照合する。"""

import argparse
import re
from pathlib import Path

from check_requirements import check
from contract import (
    access,
    check_evidence,
    check_story,
    check_visual,
    index,
    local,
    need,
    protected,
    read,
    verify_files,
    verify_gaps,
)


def impact(project, changes):
    affected = set(changes)
    runs = project["data"]["runs"]
    for _ in runs:
        for r in runs:
            if affected.intersection(u["id"] for u in r["uses"]):
                affected.add(r["id"])
    return [r["id"] for r in runs if r["id"] in affected]


def lane(run):
    return run["kind"], run.get("audience", "")


def verify_runs(request, project, root, check_files):
    a, d = request["data"], project["data"]
    if "baseline" in a or "requirements" in d:
        old = read(local(root, a["baseline"]))
        revised = local(root, d["requirements"])
        errors = check(old, read(revised), revised.parent)
        need(not errors, "REQUIREMENTS", " / ".join(errors))
    runs = index(d["runs"])
    inputs, outputs, latest = {}, {}, {}
    pending = []
    attachments = {}
    for key, r in runs.items():
        base = local(root, r["directory"])
        i = read(local(base, "input.yaml"))
        o = read(local(base, "output.yaml"))
        kind = r["kind"]
        attachments[key] = o["files"]
        need(i["kind"] == kind + ".input" and o["kind"] == kind + ".output", "KIND", key)
        for field in ("id", "revision"):
            need(
                i[field] == r["input_" + field] == o["input_" + field]
                and o[field] == r["output_" + field],
                "VERSION",
                key,
            )
        need(
            i["example"] == o["example"] == project["example"]
            and o["state"] == r["state"]
            and o["access"] == r["access"],
            "META",
            key,
        )
        access(i, o["access"])
        access(o, project["access"])
        if check_files:
            verify_files(i, o, base, base)
        src = inputs[key] = i.get("data", {})
        out = outputs[key] = o.get("data", {})
        if kind in ("story", "explanation") and src:
            need(src["audience"] == r.get("audience"), "AUDIENCE", key)
        elif kind not in ("story", "explanation"):
            need(not r.get("audience"), "AUDIENCE", key)
        if r["state"] != "完了":
            continue
        need(
            o["checks"]
            and all(c["result"] in ("合格", "対象外") for c in o["checks"])
            and any(c["result"] == "合格" for c in o["checks"]),
            "CHECK",
            key,
        )
        previous = latest.get(lane(r))
        if previous:
            before = runs[previous]["output_revision"]
            after = r["output_revision"]
            if all(re.fullmatch(r"r\d+", v) for v in (before, after)):
                need(int(after[1:]) > int(before[1:]), "STALE", key)
        latest[lane(r)] = key
        evidence = out if kind == "research" else src.get("evidence") or out.get("evidence")
        look = check_evidence(evidence) if evidence else None
        if kind in ("research", "story"):
            need(out["revision"] == o["revision"], "VERSION", key)
        if kind == "research":
            need(src["as_of"] == out["as_of"] and src["analysis"] == out["analysis"], "SCOPE", key)
            if previous and src.get("mode") != "掲載先更新":
                need(src.get("prior") == outputs[previous], "PRIOR", key)
            verify_gaps(src.get("gaps", []), look[3])
            if a["extra_research"] or src.get("prior"):
                verify_gaps(pending, look[3])
            pending.clear()
            for link in src.get("page_links", []):
                need(
                    (link["evidence_id"], link["evidence_revision"]) == (out["id"], out["revision"])
                    and look[3][link["question_id"]]["label"] == link["label"],
                    "NAV",
                    key,
                )
        elif kind in ("story", "understanding"):
            pending.extend(out["gaps"])
        if kind in ("understanding", "explanation"):
            if src["stage"] != "構成案":
                formats = {"pptx", "pdf"} | ({"md"} if kind == "understanding" else set())
                need(formats <= {f["format"] for f in o["files"]}, "FILES", key)
            protected(src, out["pages"])
            for page in out["pages"]:
                check_visual(page["visual"], look)
        if kind in ("story", "explanation"):
            story = out if kind == "story" else src.get("story") or out["story"]
            need(
                story["audience"] == src["audience"] and story["purpose"] == src["purpose"],
                "AUDIENCE",
                key,
            )
            claims = check_story(story, evidence)
            if kind == "explanation" and src["stage"] == "本編":
                need(
                    not out["issues"]
                    and all(claims[k]["decision"] == "採用" for k in story["order"]),
                    "APPROVAL",
                    key,
                )
                from itertools import groupby

                need(
                    [k for k, _ in groupby(k for p in out["pages"] for k in p["claim_ids"])]
                    == story["order"],
                    "ORDER",
                    key,
                )
    for key, r in runs.items():
        src = inputs[key]
        for field, kind in [("evidence", "research"), ("story", "story")]:
            deps = [u["id"] for u in r["uses"] if runs[u["id"]]["kind"] == kind]
            if deps or (
                field in src and (kind, r.get("audience", "") if kind == "story" else "") in latest
            ):
                need(len(deps) == 1 and src.get(field) == outputs[deps[0]], "HANDOFF", key)
    for key, r in runs.items():
        src = inputs[key]
        if r["kind"] == "research":
            if src.get("mode") == "掲載先更新":
                need(src.get("prior") == outputs[key], "VERSION", key)
            for link in src.get("page_links", []):
                linked = [
                    k
                    for k, t in runs.items()
                    if t["kind"] == "understanding"
                    and t["output_revision"] == link["revision"]
                    and t["state"] == "完了"
                    and (key != latest[lane(r)] or k == latest.get(lane(t)))
                    and inputs[k].get("evidence") == outputs[key]
                ]
                linked = [
                    k
                    for k in linked
                    if any(
                        f["format"] == "pdf"
                        and local(root, runs[k]["directory"]) / f["path"]
                        == (local(root, r["directory"]) / link["document"]).resolve()
                        for f in attachments[k]
                    )
                ]
                need(
                    any(
                        any(
                            p["page"] == link["page"]
                            and link["question_id"] in p.get("question_ids", [])
                            for p in outputs[k]["pages"]
                        )
                        for k in linked
                    ),
                    "NAV",
                    key,
                )
    stack = list(d["deliveries"])
    if project["state"] != "完了":
        need(not stack, "STATE", "確認前の納品")
    for kind in ("story", "explanation"):
        if kind in a["requested"] and project["state"] == "完了":
            wanted = a.get("audiences") or ([a["reader"]] if a.get("reader") else [])
            if wanted:
                need(
                    {runs[k]["audience"] for k in stack if runs[k]["kind"] == kind} == set(wanted),
                    "AUDIENCE",
                    kind,
                )
    seen = set()
    while stack:
        key = stack.pop()
        if key in seen:
            continue
        seen.add(key)
        need(key == latest.get(lane(runs[key])), "STALE", key)
        stack.extend(u["id"] for u in runs[key]["uses"])
    for key, r in runs.items():
        if r["review"] == "確認済" and latest.get(lane(r)) == key:
            for u in r["uses"]:
                need(latest.get(lane(runs[u["id"]])) == u["id"], "STALE", key)


if __name__ == "__main__":
    from validate import load_pair

    parser = argparse.ArgumentParser()
    parser.add_argument("project", type=Path)
    parser.add_argument("--check-files", action="store_true")
    parser.add_argument("--changed", nargs="+", default=[])
    args = parser.parse_args()
    base = args.project
    if (base / "project/input.yaml").exists():
        base = base / "project"
    _, project = load_pair(base / "input.yaml", base / "output.yaml", args.check_files)
    print("OK", *impact(project, args.changed))
