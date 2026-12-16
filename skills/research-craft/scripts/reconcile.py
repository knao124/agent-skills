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
    effective_pack,
    index,
    local,
    need,
    protected,
    read,
    verify_design_lineage,
    verify_files,
    verify_gaps,
)


def impact(project, changes):
    runs = project["data"]["runs"]
    known = {r["id"] for r in runs}
    unknown = [c for c in changes if c not in known]
    need(not unknown, "FK", f"存在しない --changed ランIDが指定されています: {unknown}")
    affected = set(changes)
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
    inputs, outputs, input_envs, output_envs, latest = {}, {}, {}, {}, {}

    def run_lane(run_key):
        r_obj = runs[run_key]
        if r_obj["kind"] == "research" and inputs.get(run_key, {}).get("mode") == "設計":
            return "research:design", ""
        return lane(r_obj)
    pending = []
    attachments = {}
    for key, r in runs.items():
        base = local(root, r["directory"])
        i = read(local(base, "input.yaml"))
        o = read(local(base, "output.yaml"))
        input_envs[key] = i
        output_envs[key] = o
        kind = r["kind"]
        attachments[key] = o["files"]
        need(i["kind"] == kind + ".input" and o["kind"] == kind + ".output", "KIND", key)
        need(
            i["schema_version"] == o["schema_version"],
            "VERSION",
            f"{key} の入出力 schema_version が一致しません",
        )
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
        previous = latest.get(run_lane(key))
        if previous:
            before = runs[previous]["output_revision"]
            after = r["output_revision"]
            if all(re.fullmatch(r"r\d+", v) for v in (before, after)):
                need(int(after[1:]) > int(before[1:]), "STALE", key)
        latest[run_lane(key)] = key
        evidence = out if kind == "research" else src.get("evidence") or out.get("evidence")
        ev_ver = o["schema_version"] if kind == "research" else i["schema_version"]
        look = check_evidence(evidence, schema_version=ev_ver) if evidence else None
        if kind in ("research", "story"):
            need(out["revision"] == o["revision"], "VERSION", key)
        if kind == "research":
            need(
                src["as_of"] == out["as_of"] and effective_pack(src) == effective_pack(out),
                "SCOPE",
                key,
            )
            if src.get("analysis") is not None and out.get("analysis") is not None:
                need(src["analysis"] == out["analysis"], "SCOPE", key)
            if o["schema_version"] == "2.0" and src.get("mode") == "実査":
                need(
                    bool(src.get("design_ref"))
                    and bool(out.get("design_ref"))
                    and src.get("design_ref") == out.get("design_ref"),
                    "DESIGN_REF",
                    f"{key} の v2.0 実査には入出力一致の design_ref が必要です",
                )
                need(
                    bool(r.get("design_run_id")),
                    "DESIGN_REF",
                    f"{key} の v2.0 実査ランには design_run_id が必要です",
                )
            if previous and src.get("mode") != "掲載先更新":
                need(src.get("prior") == outputs[previous], "PRIOR", key)
            verify_gaps(
                src.get("gaps", []),
                look[3],
                out.get("scope_decisions", ()),
                out.get("tree_changes", ()),
            )
            if a["extra_research"] or src.get("prior"):
                verify_gaps(
                    pending,
                    look[3],
                    out.get("scope_decisions", ()),
                    out.get("tree_changes", ()),
                )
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
            if kind == "explanation":
                for p in out["pages"]:
                    if p.get("role") == "表紙":
                        need(p["page"] == 1, "ORDER", f"{key}: 表紙は1ページ目のみ指定できます")
                        need(
                            not p.get("claim_ids"),
                            "CLAIM",
                            f"{key}: 表紙に claim_ids は指定できません",
                        )
                    else:
                        need(
                            len(p.get("claim_ids", [])) == 1,
                            "CLAIM",
                            f"{key}: p.{p['page']} は1枚1主張である必要があります",
                        )
            if kind == "explanation" and src["stage"] == "本編":
                need(
                    not out["issues"]
                    and all(claims[k]["decision"] == "採用" for k in story["order"]),
                    "APPROVAL",
                    key,
                )
                from itertools import groupby

                need(
                    [
                        k
                        for k, _ in groupby(
                            k for p in out["pages"] for k in p.get("claim_ids", ())
                        )
                    ]
                    == story["order"],
                    "ORDER",
                    key,
                )
    checked_design_runs: set[str] = set()
    for key, r in runs.items():
        src = inputs[key]
        if r.get("design_run_id"):
            did = r["design_run_id"]
            need(did in runs, "DESIGN_REF", f"{key} の design_run_id {did} が存在しません")
            design_run = runs[did]
            need(
                design_run["kind"] == "research" and inputs[did].get("mode") == "設計",
                "DESIGN_REF",
                f"{key} の design_run_id {did} は mode=設計 の research ランである必要があります",
            )
            ref = src.get("design_ref")
            valid_refs = {
                design_run["output_id"],
                design_run["directory"],
                f"{design_run['directory']}/output.yaml",
                f"../{design_run['directory']}/output.yaml",
                f"{design_run['directory']}/design.yaml",
                f"../{design_run['directory']}/design.yaml",
            }
            need(
                bool(ref) and ref in valid_refs,
                "DESIGN_REF",
                f"{key} の design_ref ({ref}) が設計ラン {did} と一致しません",
            )
            if did not in checked_design_runs:
                checked_design_runs.add(did)
                design_out = outputs[did]
                need(bool(design_out), "DESIGN_REF", f"設計ラン {did} に data がありません")
                check_evidence(design_out, schema_version=output_envs[did]["schema_version"])
                need(
                    all(q["coverage"] == "未調査" for q in design_out["questions"]),
                    "DESIGN",
                    f"設計ラン {did} には未調査の問いのみ置けます",
                )
            if (
                outputs[key]
                and output_envs[key].get("schema_version") == "2.0"
                and src.get("mode") == "実査"
            ):
                verify_design_lineage(
                    src,
                    outputs[key],
                    outputs[did],
                    base=local(root, r["directory"]),
                    design_dir=local(root, design_run["directory"]),
                )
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
                    and (key != latest.get(run_lane(key)) or k == latest.get(run_lane(k)))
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
        need(key == latest.get(run_lane(key)), "STALE", key)
        did = runs[key].get("design_run_id")
        if did and project["state"] == "完了":
            need(
                runs[did]["review"] == "確認済" and runs[did]["state"] == "完了",
                "DESIGN_REF",
                f"{key} が参照する設計ラン {did} が完了・確認済のまま納品されていません",
            )
        if did and run_lane(did) in latest:
            need(
                did == latest.get(run_lane(did)),
                "STALE",
                f"{key} が参照する設計ラン {did} は最新の設計ランではありません",
            )
        stack.extend(u["id"] for u in runs[key]["uses"])
    for key, r in runs.items():
        if r["review"] == "確認済" and latest.get(run_lane(key)) == key:
            for u in r["uses"]:
                need(latest.get(run_lane(u["id"])) == u["id"], "STALE", key)
            did = r.get("design_run_id")
            if did and run_lane(did) in latest:
                need(latest.get(run_lane(did)) == did, "STALE", key)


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
