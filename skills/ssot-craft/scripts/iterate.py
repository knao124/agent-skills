"""Trace a working story, research questions and evidence in any order.

This is a working copy for internal review. It never decides what is true.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

import yaml
from company_scope import load_design as load
from render_views import STATUS_BADGE, check_private_text, check_restricted
from research_register import compile_register, fields, require, unique, validate_ledger
from research_review import digest


def strings(row, name):
    items = row.get(name, [])
    require(
        isinstance(items, list)
        and all(isinstance(i, str) and i.strip() for i in items)
        and len(set(items)) == len(items),
        f"{name} は重複のない文字列の配列で指定",
    )
    return items


def responses(register):
    """Use the same IDs as evidence_audit. Related questions are not premises."""
    answers = {}
    aliases = defaultdict(list)
    for section in register.get("sections", []):
        for b in section["branches"]:
            entries = list(b.get("checks", []))
            if "response" in b:
                entries.append(dict(b["response"], id="@"))
            for q in entries:
                key = b["code"] + "/" + q["id"]
                require(key not in answers and not key.startswith("@"), "問いIDが重複または予約済み")
                answers[key] = dict(q, section=section["title"], branch=b["title"])
                for field in ("applicability", "group", "perspectives", "links"):
                    if field in b:
                        answers[key]["branch_" + field] = b[field]
                if q["id"] != "@":
                    aliases[section["code"] + "/" + q["id"]].append(key)
    # A scoped plan also has legacy subject/question links. Resolve only unambiguous ones.
    for key, q in answers.items():
        if "see_also" in q:
            names = strings(q, "see_also")
            q["see_also"] = [aliases[n][0] if n not in answers and len(aliases[n]) == 1 else n for n in names]
    return answers


def input_order(graph):
    try:
        return list(TopologicalSorter(graph).static_order())
    except CycleError as exc:
        raise ValueError("回答の根拠が循環 " + " → ".join(exc.args[1])) from exc


def expand(roots, graph):
    seen = {}
    pending = list(reversed(roots))
    while pending:
        k = pending.pop()
        if k not in seen:
            seen[k] = True
            pending.extend(reversed(graph[k]))
    return list(seen)


def add_pages(project, docs, register, by_id, graph, nodes):
    # Layout items are outputs. A chart can reuse several records without proving any answer.
    items = {}
    for section in register.get("sections", []):
        for branch in section["branches"]:
            for item in branch["items"]:
                iid = item["id"]
                node = "P/" + iid
                items[iid] = {field: item[field] for field in ("record_ids", "question_id") if field in item}
                graph[node] = ["F/" + k for k in item["record_ids"]]
                if "question_id" in item:
                    graph[node].append("Q/" + item["question_id"])
                nodes[node] = digest([branch["code"], branch["title"], item])
    require(
        graph.keys() == nodes.keys() and all(x in graph for deps in graph.values() for x in deps),
        "根拠の参照切れ",
    )
    story = docs.get("thesis", {})
    if story.get("meta", {}).get("page_map"):
        path = (project / story["meta"]["page_map"]).resolve()
        require(path.is_relative_to(project.resolve()), "ページ対応表は案件内に置く")
        pages = json.loads(path.read_text(encoding="utf-8"))
        require(isinstance(pages, list), "ページ対応表は配列で指定")
        page_ids = {}
        for n, page in enumerate(pages, 1):
            require(page["page"] == n, "ページ対応表の順序が不正")
            for key in strings(page, "ids"):
                require(key not in page_ids, "ページ対応表のIDが重複")
                page_ids[key] = page
        for key, beat in by_id.items():
            refs = strings(beat, "slide_refs")
            require(set(refs) <= page_ids.keys(), f"{key} の引用ページが不明")
            for ref in refs:
                page = page_ids[ref]
                require(
                    ref in items
                    and all(page.get(f) == items[ref].get(f) for f in ("record_ids", "question_id")),
                    f"{key} の引用ページと調査用の項目が不一致",
                )
                graph["B/" + key].append("P/" + ref)
                nodes["B/" + key] = digest([nodes["B/" + key], ref, page["page"]])
        docs["page_map"] = pages
    return items


def changes(folder, graph, nodes, items, public, private, topo):
    base = folder / "iteration.json"
    old = json.loads(base.read_text(encoding="utf-8")) if base.exists() else None
    previous = old["nodes"] if old else {}
    changed = [k for k in graph if old and nodes[k] != previous.get(k)]
    removed = [k for k in previous if k not in graph and k[2:] not in private]
    # Recheck users of a group when another plotted point changes. Do not treat
    # neighbouring data points as additional direct evidence for the lead record.
    affected_inputs = set(changed)
    for key, item in items.items():
        if key in public and public[key].get("visual"):
            peers = item["record_ids"]
            if any("F/" + i in changed for i in peers if i != key):
                affected_inputs.add("F/" + key)
    touched = set(affected_inputs)
    for k in topo:
        if any(i in touched for i in graph[k]):
            touched.add(k)
    return old, changed, removed, [k for k in topo if k in touched and k not in changed]


def story_links(story, graph, answers, eligible, public):
    links = {}
    for b in story.get("beats", []):
        # A slide citation locates a visual but does not make its evidence a direct premise.
        walk = expand([k for k in graph["B/" + b["id"]] if not k.startswith("P/")], graph)
        questions = [k[2:] for k in walk if k.startswith("Q/")]
        problems = list(b.get("needs", []))
        if b.get("slide_refs") and not story.get("meta", {}).get("page_map"):
            problems.append("元スライドの版とページ対応表を照合する")
        if not b.get("question_refs"):
            problems.append("主張が成り立つ条件と反証を問いに分ける")
        for qid in questions:
            q = answers[qid]
            if q["status"] not in ("確認済", "要点") or q.get("missing") or q.get("conflict"):
                problems.append(qid + "　" + (q.get("conflict") or q.get("missing") or q["status"]))
        for k in b.get("fact_refs", []):
            if not eligible[k] or public[k]["epistemic"] not in ("fact", "calculation"):
                problems.append(k + "　実績の裏付けには使えない")
        if b.get("counter_refs"):
            problems.append("反証と説明の整合を再検討する")
        links[b["id"]] = {
            "questions": questions,
            "records": [k[2:] for k in walk if k.startswith("F/")],
            "review": [] if b.get("withdrawn_reason") else problems,
        }
    return links


def inspect(project):
    folder = project / "ssot"
    docs = {
        k: load(folder / (k + ".yaml"))
        for k in ("facts", "research_tree", "thesis")
        if (folder / (k + ".yaml")).is_file()
    }
    require(docs, "facts.yaml、research_tree.yaml、thesis.yaml のどれかを用意してください")
    tree = docs.get("research_tree", {})
    story = docs.get("thesis", {})
    ledger = docs.get("facts")
    if ledger is None and tree:
        fields(tree, "title")
        ledger = {
            "meta": {"schema_version": 2, "project_name": tree["title"], "as_of": tree["as_of"]},
            "facts": [],
        }
    if tree and ledger is not None and "as_of" in tree:
        for key, field in (("title", "project_name"), ("as_of", "as_of")):
            if key in tree:
                require(
                    str(tree[key]) == str(ledger["meta"][field]), "調査設計と台帳の案件名または基準日が不一致"
                )
    rows, eligible, private = validate_ledger(ledger) if ledger is not None else ({}, {}, set())
    register = compile_register(tree, ledger, project)[0] if tree else {}
    answers = responses(register)
    require(isinstance(story.get("meta", {}), dict), "meta は辞書で指定")
    beats = story.get("beats", [])
    require(isinstance(beats, list) and (beats or "thesis" not in docs), "beats に仮の説明を一つ以上置く")
    require(not check_restricted(rows, beats), "閲覧制限のある記録を説明から外してください")
    public = {k: v for k, v in rows.items() if k not in private}
    # Only the edges carry roles. Do not reclassify an entire record as support.
    graph = {"F/" + k: ["F/" + i for i in v.get("input_refs", [])] for k, v in public.items()}
    nodes = {"F/" + k: digest([r, tree.get("source_annotations", {}).get(k)]) for k, r in public.items()}
    sections = tree.get("synthesis", [])
    require(isinstance(sections, list), "synthesis は配列で指定")
    for key, s in unique(sections, "id").items():
        fields(s, "question", "finding")
        require(strings(s, "question_refs"), f"@{key} には下位回答が必要")
        require(
            not any(k in s for k in ("status", "answer", "refs", "fact_refs", "context", "counter_refs")),
            "要点の根拠は下位回答で指定。確認状態を転記しない",
        )
        answers["@" + key] = {**s, "status": "要点"}
    for key, q in answers.items():
        name = "Q/" + key
        nodes[name] = digest(q)
        parents = strings(q, "question_refs")
        require(
            all(k in answers and answers[k]["status"] != "対象外" for k in parents),
            f"{key} の下位回答が未定義または対象外",
        )
        graph[name] = ["Q/" + k for k in parents] + [
            "F/" + k for field in ("refs", "context", "counter_refs") for k in strings(q, field)
        ]
    by_id = unique(beats, "id")
    for key, q in answers.items():
        require(all(i in answers for i in strings(q, "see_also")), f"{key} の関連する問いが未定義")
    order = {}
    for n, (key, beat) in enumerate(by_id.items(), 1):
        for field in ("revision_note", "withdrawn_reason"):
            if field in beat:
                fields(beat, field)
        require("_answer_lines" not in beat, "回答の表示行は自動生成")
        fields(beat, "core_message")
        position = beat.get("order", n)
        require(type(position) is int and position not in order, "説明順は重複のない整数で指定")
        order[position] = key
        require(beat.get("status", "draft_by_ai") in STATUS_BADGE, "説明の練習状態が不正")
        require(not beat.get("restricted"), "制限付きの説明は通常版から分離してください")
        qids = strings(beat, "question_refs")
        require(
            all(k in answers and answers[k]["status"] != "対象外" for k in qids),
            f"{key} の問いが未定義または対象外。新しい問いは needs に仮置き",
        )
        strings(beat, "needs")
        ids = [k for field in ("fact_refs", "context", "counter_refs") for k in strings(beat, field)]
        require(
            set(ids) <= public.keys() and len(set(ids)) == len(ids),
            f"{key} の記録が未定義、制限付き、または役割が重複",
        )
        name = "B/" + key
        graph[name] = ["Q/" + k for k in qids] + ["F/" + k for k in ids]
        nodes[name] = digest([position, beat, story.get("meta")])
    items = add_pages(project, docs, register, by_id, graph, nodes)
    topo = input_order(graph)
    current = {"inputs": digest(docs), "nodes": nodes}
    if register:
        current["register"] = digest({k: v for k, v in register.items() if k != "deferred"})
    old, changed, removed, affected = changes(folder, graph, nodes, items, public, private, topo)
    # A new claim can invalidate the choice of questions without changing any evidence.
    # Keep this review path separate from the acyclic graph of supporting evidence.
    current["claims"] = {
        "B/" + k: digest(
            [
                b["core_message"],
                b.get("question_refs"),
                b.get("fact_refs"),
                b.get("context"),
                b.get("counter_refs"),
            ]
        )
        for k, b in by_id.items()
        if not b.get("withdrawn_reason")
    }
    recheck = {}
    for node in changed:
        if node.startswith("B/"):
            if node not in current["claims"] or current["claims"][node] == old.get("claims", {}).get(node):
                continue
        elif not node.startswith("Q/"):
            continue
        recheck[node] = expand([k for k in graph[node] if not k.startswith("P/")], graph)
    cited = {
        ref[2:]
        for k in graph
        if k.startswith(("Q/", "B/"))
        for ref in expand([i for i in graph[k] if not i.startswith("P/")], graph)
        if ref.startswith("F/")
    }
    displayed = {k for item in items.values() for k in item["record_ids"]}
    uncited = sorted(public.keys() - cited)
    links = story_links(story, graph, answers, eligible, public)
    report = {
        "notice": "社内検討用。仮の説明を含む。出典と解釈を別途照合する。",
        "inputs": current["inputs"],
        "baseline": old["inputs"] if old else None,
        "changed": changed,
        "removed": removed,
        "affected": affected,
        "recheck": recheck,
        "unused": uncited,
        "display_only": sorted(displayed - cited),
        "questions": answers,
        "links": links,
        "items": items,
        "beats": [by_id[order[n]] for n in sorted(order)],
        "meta": story.get("meta", {}),
        "withdrawn": [b["id"] for b in beats if b.get("withdrawn_reason")],
        "evidence": {
            k: {
                field: r[field]
                for field in (
                    "label",
                    "value",
                    "as_of",
                    "scope",
                    "source",
                    "source_url",
                    "locator",
                    "note",
                    "detail",
                    "epistemic",
                    "number",
                    "unit",
                    "input_refs",
                    "formula",
                    "source_check",
                    "verified_by",
                    "subject",
                    "dimensions",
                    "other_sources",
                    "precision",
                    "metric",
                )
                if field in r
            }
            for k, r in public.items()
            if k in cited
        },
    }
    report = json.loads(json.dumps(report, ensure_ascii=False, default=str, allow_nan=False))
    check_private_text(rows, report)
    return current, report


def answer_lines(key, q):
    lines = [f"- {key}　{q['status']}　{q['question']}"]
    for field, title in (
        ("branch_applicability", "分類の適用条件"),
        ("purpose", "目的"),
        ("finding", "回答"),
        ("checked", "調査範囲"),
        ("reason", "対象外の理由"),
        ("see_also", "関連する問い"),
        ("question_refs", "下位回答"),
        ("refs", "直接"),
        ("context", "参考"),
        ("counter_refs", "反証"),
        ("conflict", "矛盾"),
        ("missing", "不足"),
        ("request", "必要資料"),
    ):
        value = q.get(field)
        if value:
            lines.append(
                "  - " + title + "　" + ("、".join(value) if isinstance(value, list) else str(value))
            )
    return lines


def markdown(report):
    out = ["# 説明と調査の見直し", "", report["notice"], ""]
    if report["baseline"] is None:
        out.append("初回。比較する版はまだありません。")
    elif report["baseline"] != report["inputs"]:
        out.append("前回から入力が変わりました。新たな反証と未採用記録も確認してください。")
    for field, label in (
        ("changed", "追加・変更"),
        ("removed", "削除"),
        ("affected", "影響を受ける記録・回答・説明・表示項目"),
    ):
        if report[field]:
            out.append("- " + label + "　" + "、".join(report[field]))
    for node, inputs in report["recheck"].items():
        prompt = "必要な問いと反証を再検討" if node.startswith("B/") else "回答と根拠を再照合"
        out.append(f"- {node}　{prompt}　" + ("、".join(inputs) or "参照先なし"))
    out += ["", "## 仮の説明から確かめること"]
    for beat in report["beats"]:
        key = beat["id"]
        label = "撤回済み　" if key in report["withdrawn"] else ""
        out.append(f"\n### {label}{key}　{beat['core_message']}")
        for field, title in (("withdrawn_reason", "撤回理由"), ("revision_note", "変更理由")):
            if beat.get(field):
                out.append("- " + title + "　" + beat[field])
        out.extend("- 要検討　" + v for v in report["links"][key]["review"])
        for role, label in (("fact_refs", "引用"), ("context", "参考"), ("counter_refs", "反証")):
            if beat.get(role):
                out.append("- " + label + "　" + "、".join(beat[role]))
        for qid in report["links"][key]["questions"]:
            out.extend(answer_lines(qid, report["questions"][qid]))
    out += ["", "## 説明に使っていない問いと要点"]
    selected = {k for v in report["links"].values() for k in v["questions"]}
    for k, q in report["questions"].items():
        if k not in selected:
            out.extend(answer_lines(k, q))
    out += ["", "## 原資料と留保"]
    for key, row in report["evidence"].items():
        out.append(
            "- "
            + "　".join(
                str(i)
                for i in [
                    key,
                    row["epistemic"],
                    row["value"],
                    row.get("as_of"),
                    row.get("source"),
                    row["locator"],
                    row.get("verified_by"),
                    row.get("source_check"),
                    row.get("formula"),
                    row.get("note"),
                    row.get("detail"),
                ]
                if i
            )
        )
    out += [
        "",
        "## 回答と説明に未使用の記録から反証や問い漏れを探す",
        "、".join(report["unused"]) or "該当なし",
    ]
    if report["display_only"]:
        out.append("うち、事実確認用の資料には掲載　" + "、".join(report["display_only"]))
    return "\n".join(out) + "\n"


def file_versions(project, current, paths):
    versions = {}
    for name in paths:
        path = (project / name).resolve()
        require(path.is_relative_to(project.resolve()) and path.is_file(), "案件内の出力ファイルを指定")
        rel = path.relative_to(project.resolve()).as_posix()
        require(
            not rel.startswith("ssot/") and rel not in versions, "出力ファイルの指定が重複または入力を指定"
        )
        if rel == "views/register.json":
            reg = json.loads(path.read_text(encoding="utf-8"))
            require(
                digest({k: v for k, v in reg.items() if k != "deferred"}) == current.get("register"),
                "調査結果を現在の台帳とツリーから再生成してください",
            )
        h = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                h.update(block)
        versions[rel] = h.hexdigest()
    return versions


def run(project, *, checkpoint=False, check=False, files=None):
    folder = project / "views"
    # On a failed regeneration leave no usable stale preview, especially after a restriction.
    try:
        current, report = inspect(project)
    except (ValueError, KeyError, TypeError, AttributeError, OSError, yaml.YAMLError):
        if not check:
            for name in ("iteration.json", "iteration.md"):
                (folder / name).unlink(missing_ok=True)
        raise
    base = project / "ssot/iteration.json"
    if checkpoint:
        # This is a comparison point, never an approval or an upgrade of a claim.
        base.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
        _, report = inspect(project)
    outputs = {
        "iteration.json": json.dumps(report, ensure_ascii=False, indent=2),
        "iteration.md": markdown(report),
    }
    if check or files:
        require(report["inputs"] == report["baseline"], "未点検の変更あり。差分を確認して比較版を更新")
        for name, text in outputs.items():
            path = folder / name
            require(path.is_file() and path.read_text(encoding="utf-8") == text, f"{name} は再生成が必要")
        # Recording the exact files inspected is distinct from recording an input checkpoint.
        locked = base.with_name("outputs.json")
        if files:
            artifact = {"inputs": current["inputs"], "files": file_versions(project, current, files)}
            locked.write_text(json.dumps(artifact, ensure_ascii=False, indent=2), encoding="utf-8")
        elif locked.exists():
            old = json.loads(locked.read_text(encoding="utf-8"))
            require(
                old["inputs"] == current["inputs"]
                and old["files"]
                and old["files"] == file_versions(project, current, old["files"]),
                "点検済みの出力と版が違います。内容を再確認してください",
            )
    else:
        folder.mkdir(exist_ok=True)
        for name, text in outputs.items():
            (folder / name).write_text(text, encoding="utf-8")
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("project", type=Path)
    options = cli.add_mutually_exclusive_group()
    options.add_argument("--checkpoint", action="store_true", help="点検後に差分の比較元を更新")
    options.add_argument("--check", action="store_true", help="比較版と出力が最新かを検査")
    options.add_argument(
        "--record-files", nargs="+", metavar="PATH", help="点検した出力の版を案件からの相対パスで記録"
    )
    options.add_argument("--start-story", metavar="TEXT", help="仮の説明だけで開始")
    args = cli.parse_args()
    try:
        if args.start_story is not None:
            require(args.start_story.strip(), "仮の説明が空です")
            folder = args.project / "ssot"
            folder.mkdir(parents=True, exist_ok=True)
            with (folder / "thesis.yaml").open("x", encoding="utf-8") as f:
                yaml.safe_dump(
                    {"beats": [{"id": "B1", "core_message": args.start_story, "status": "draft_by_ai"}]},
                    f,
                    allow_unicode=True,
                    sort_keys=False,
                )
        result = run(args.project, checkpoint=args.checkpoint, check=args.check, files=args.record_files)
        pending = sum(len(link["review"]) for link in result["links"].values())
        print(
            f"説明{len(result['beats'])}件、問い・要点{len(result['questions'])}件。"
            f"追加・変更{len(result['changed'])}件、削除{len(result['removed'])}件、"
            f"波及{len(result['affected'])}件、再照合{len(result['recheck'])}件、要検討{pending}件。内容の正しさは別途確認。"
        )
    except (ValueError, KeyError, TypeError, OSError, yaml.YAMLError) as exc:
        cli.error(str(exc))
