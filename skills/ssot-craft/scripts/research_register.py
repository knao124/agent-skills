"""Build a fact-only register and its coverage report from a v2 ledger and a research tree."""

import argparse
import json
import re
import unicodedata
from collections import Counter
from datetime import date
from graphlib import TopologicalSorter
from pathlib import Path

import yaml
from render_views import WEAK_SOURCE_RE, check_atomic, load_yaml

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "assets/templates/research-trees"
STATUS = {
    "fact": "事実",
    "unverified_claim": "未検証",
    "open_question": "疑問",
    "calculation": "事実",
}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def fields(row, *keys):
    for key in keys:
        require(
            isinstance(row.get(key), str) and row[key].strip(),
            f"{row.get('id', row.get('code', ''))}: {key} が必要",
        )


def unique(rows, key):
    result = {}
    for row in rows:
        fields(row, key)
        require(row[key] not in result, f"{key} 重複 {row[key]}")
        result[row[key]] = row
    return result


def init(project, template, title, as_of):
    date.fromisoformat(as_of)
    doc = load_yaml(template)
    folder = project / "ssot"
    folder.mkdir(parents=True, exist_ok=True)
    facts = {
        "meta": {
            "epistemic_legend": load_yaml(TEMPLATES.parent / "facts.yaml")["meta"][
                "epistemic_legend"
            ],
            "schema_version": 2,
            "project_name": title,
            "as_of": as_of,
        },
        "domains": [{"id": s["code"], "title": s["title"]} for s in doc["sections"]],
        "facts": [],
    }
    require(
        not any(
            (folder / filename).exists()
            for filename in ("research_tree.yaml", "facts.yaml")
        ),
        "既存台帳は上書きしません",
    )
    for name, obj in [("research_tree", doc), ("facts", facts)]:
        (folder / (name + ".yaml")).write_text(
            yaml.safe_dump(obj, allow_unicode=True, sort_keys=False, width=160),
            encoding="utf-8",
        )


def make_item(key, label, status, text, as_of, **kwargs):
    fields({"id": key, "label": label, "text": text}, "label", "text")
    require("…" not in label and "..." not in label, f"{key}: 項目名を省略せず短く書く")
    return dict(
        {
            "source": "",
            "locator": "",
            "url": "",
            "note": "",
            "purpose": "",
            "checked": "",
            "request": "",
            "questions": [],
            "visual": {},
        },
        id=key,
        label=label,
        status=status,
        text=text,
        as_of=str(as_of),
        **kwargs,
    )


def compile_register(tree, doc, project):
    meta = doc["meta"]
    fields(meta, "project_name")
    date.fromisoformat(str(meta["as_of"]))
    require(meta["schema_version"] == 2, "facts.yaml は schema_version: 2 を使う")
    chapters = unique(tree["sections"], "code")
    branches = unique([b for s in chapters.values() for b in s["branches"]], "code")
    require(
        branches and all(s["branches"] for s in chapters.values()), "空の分野があります"
    )
    domains = {
        b["code"]: s.get("domain", s["code"])
        for s in chapters.values()
        for b in s["branches"]
    }
    rows = unique(doc["facts"], "id")
    unique(doc["facts"], "slide_id")
    issues = check_atomic(rows, [])
    require(not issues, " / ".join(i.message for i in issues))
    order = TopologicalSorter(
        {k: r.get("input_refs", []) for k, r in rows.items()}
    ).static_order()
    eligible = {}
    internal = set()
    for key in order:
        r = rows[key]
        refs = r.get("input_refs", [])
        kind = r["epistemic"]
        if r.get("restricted") or internal.intersection(refs):
            internal.add(key)
        eligible[key] = (
            key not in internal
            and kind in STATUS
            and (
                kind in ("open_question", "unverified_claim")
                or all(
                    eligible[i] and rows[i]["epistemic"] in ("fact", "calculation")
                    for i in refs
                )
            )
        )
        if eligible[key]:
            fields(r, "label", "value")
            if kind != "open_question":
                fields(r, "source", "locator")
            if kind in ("fact", "calculation"):
                require(
                    all(
                        not WEAK_SOURCE_RE.fullmatch(r[f].strip())
                        for f in ("source", "locator")
                    ),
                    f"{key}: 出典が不明",
                )
            if kind == "calculation":
                prose = (
                    unicodedata.normalize("NFKC", r["value"])
                    .replace(",", "")
                    .replace("−", "-")
                    .replace("△", "-")
                )
                numbers = re.findall(r"[-+]?\d+(?:\.\d+)?", prose)
                require(
                    any(float(n) == r["number"] for n in numbers),
                    f"{key}: 再計算した数値が本文にありません",
                )
            require(not key.startswith(("GAP-", "PL-")), f"予約ID {key}")
    active = {k for k in rows if eligible[k]}
    source_map, owners, pages = {}, {}, {}
    omitted = {}
    for s in chapters.values():
        fields(s, "title")
        for b in s["branches"]:
            code = b["code"]
            fields(b, "title")
            if s.get("exclude_reason") or b.get("exclude_reason"):
                fields(b if b.get("exclude_reason") else s, "exclude_reason")
                omitted[code] = b.get("exclude_reason") or s["exclude_reason"]
            pages[code] = []
    for k in active:
        b = rows[k].get("branch")
        require(
            b in branches and b not in omitted, f"{k}: 分類が未指定、未定義または対象外"
        )
        require(
            rows[k].get("domain") == domains[b], f"{k}: domainとbranchの分野が不一致"
        )
        owners[k] = b

    def inputs(refs):
        require(
            isinstance(refs, list) and refs and set(refs) <= active,
            "参照先が不明、制限情報、または推論",
        )
        data = [rows[k] for k in refs]
        require(
            all(
                r["epistemic"] in ("fact", "calculation") and "number" in r
                for r in data
            ),
            "検証した数値だけを使用",
        )
        require(len({r["unit"] for r in data}) == 1, "単位が不一致")
        return [r["number"] for r in data], data[0]["unit"]

    for code, branch in branches.items():
        if code in omitted:
            continue
        pl = branch.get("pl")
        if not pl:
            continue
        years = pl["years"]
        require(
            len(years) == len(set(years)) == 3
            and all(isinstance(y, str) for y in years),
            "3期の期間名が必要",
        )
        groups = pl["refs"]
        require(len(groups) == 3 and all(len(g) == 5 for g in groups), "PLは3期×5項目")
        refs = [k for group in groups for k in group]
        values, unit = inputs(refs)
        require(
            len(set(refs)) == 15 and all(owners[k] == code for k in refs),
            "PLのIDが重複または分類外",
        )
        data = [values[j : j + 5] for j in (0, 5, 10)]
        for sale, cost, gross, sga, op in data:
            require(
                sale > 0
                and abs(sale - cost - gross) < 1e-7
                and abs(gross - sga - op) < 1e-7,
                "売上高が非正または損益の差引不一致。原典の丸め差を点検し、必要なら個別表示",
            )
        require(len(pl["headlines"]) == 4, "検算した見出しが4件必要")
        labels = [
            "通期損益の3期比較",
            f"{years[0]}から{years[1]}の増減",
            f"{years[1]}から{years[2]}の増減",
            "実額と売上高比率の推移",
        ]
        for i, label in enumerate(labels, 1):
            selected = {
                1: refs,
                2: refs[:10],
                3: refs[5:],
                4: [k for j, k in enumerate(refs) if j % 5 != 1],
            }[i]
            key = f"PL-{code}-{i}"
            source_map[key] = selected
            sources = list(
                dict.fromkeys(
                    rows[k]["source"] + " " + rows[k]["locator"] for k in selected
                )
            )
            pages[code].append(
                make_item(
                    key,
                    label,
                    "事実",
                    pl["headlines"][i - 1],
                    meta["as_of"],
                    source="、".join(sources),
                    locator="連結損益計算書",
                    note=pl.get("note", ""),
                    visual={
                        "type": "pl",
                        "page": i,
                        "years": years,
                        "rows": data,
                        "unit": unit,
                    },
                )
            )
    grouped = {k for refs in source_map.values() for k in refs}
    for key, r in rows.items():
        if key not in active or key in grouped:
            continue
        code = owners[key]
        status = STATUS[r["epistemic"]]
        note = r.get("note", r.get("detail", ""))
        if r["epistemic"] == "calculation":
            expression = r["formula"]
            for ref in r["input_refs"]:
                value = rows[ref]["number"]
                expression = expression.replace(
                    "{" + ref + "}", f"({value})" if value < 0 else str(value)
                )
            note = f"算式　{expression} ＝ {r['number']}{r['unit']}　{note}"
        if status == "疑問":
            fields(r, "decision_impact", "verification", "checked")
        visual = {}
        spec = r.get("visual", {})
        if spec:
            require(status == "事実", "未検証データは比較系列に含めない")
            if spec["type"] == "excerpt":
                path = (project / spec["path"]).resolve()
                require(
                    path.is_relative_to(project.resolve())
                    and path.is_file()
                    and spec.get("reviewed") is True,
                    "原資料抜粋の出所と掲載範囲を目視確認する",
                )
                visual = {"type": "excerpt", "path": str(path)}
            else:
                vals, unit = inputs(spec["refs"])
                require(
                    spec["type"] in ("bar", "line")
                    and len(vals) == len(spec["labels"]) >= 2
                    and key in spec["refs"],
                    "図の系列が不正",
                )
                visual = {
                    "type": spec["type"],
                    "values": vals,
                    "unit": unit,
                    "labels": spec["labels"],
                }
        pages[code].append(
            make_item(
                key,
                r["label"],
                status,
                r["value"],
                r["as_of"],
                source=r.get("source", ""),
                locator=r["locator"],
                url=r.get("source_url") or "",
                note=note,
                purpose=r.get("decision_impact", ""),
                checked=r.get("checked", ""),
                request=r.get("verification", ""),
                questions=r.get("questions", []),
                visual=visual,
            )
        )
        source_map[key] = list(
            dict.fromkeys(
                [key]
                + spec.get("refs", [])
                + [i for i in r.get("input_refs", []) if i in active]
            )
        )

    sections = []
    for s in chapters.values():
        out = []
        for b in s["branches"]:
            code = b["code"]
            if code in omitted:
                continue
            items = pages[code]
            for ref in b.get("related", []):
                require(
                    ref in active and owners[ref] != code, f"{code}: 関連参照が不正"
                )
            unique(b.get("checks", []), "id")
            # A reviewed scope requires both a recorded reason and confirmed evidence.
            reviewed = isinstance(b.get("review_note"), str) and bool(
                b["review_note"].strip()
            )
            for check in b.get("checks", []):
                fields(check, "id", "label", "question", "purpose", "request")
                refs = check.get("refs", [])
                require(
                    all(k in active and owners[k] == code for k in refs),
                    "確認項目の根拠が分類外",
                )
                if refs and all(
                    rows[k]["epistemic"] in ("fact", "calculation") for k in refs
                ):
                    continue
                key = "GAP-" + code + "-" + check["id"]
                require(key not in source_map, "確認項目のIDが重複")
                items.append(
                    make_item(
                        key,
                        check["label"],
                        "疑問",
                        check["question"],
                        meta["as_of"],
                        purpose=check["purpose"],
                        checked=check.get("checked", "調査範囲の記録なし"),
                        request=check["request"],
                    )
                )
                source_map[key] = []
            confirmed = any(it["status"] == "事実" for it in items)
            has_question = any(it["status"] == "疑問" for it in items)
            complete = (
                reviewed and confirmed and all(it["status"] == "事実" for it in items)
            )
            if not complete and not has_question:
                fields(b, "question", "purpose", "request")
                key = "GAP-" + code
                items.append(
                    make_item(
                        key,
                        b.get("gap_label", b["title"] + "の確認"),
                        "疑問",
                        b["question"],
                        meta["as_of"],
                        purpose=b["purpose"],
                        checked=b.get("checked", "調査範囲の記録なし"),
                        request=b["request"],
                    )
                )
                source_map[key] = []
            unique(items, "label")
            out.append(
                {
                    "code": code,
                    "title": b["title"],
                    "coverage": "確認済"
                    if complete
                    else "一部確認"
                    if confirmed
                    else "未確認",
                    "items": items,
                    "related": b.get("related", []),
                }
            )
        if out:
            sections.append({"code": s["code"], "title": s["title"], "branches": out})
    require(
        sections and {k for refs in source_map.values() for k in refs} == active,
        "調査範囲またはIDの対応を確認",
    )
    return (
        {
            "title": meta["project_name"],
            "as_of": str(meta["as_of"]),
            "notice": "社内限り・第三者開示禁止",
            "sections": sections,
        },
        source_map,
        omitted,
    )


def publish(project, register, mapping, omitted):
    dest = project / "views"
    dest.mkdir(exist_ok=True)
    lines = [
        "# " + register["title"],
        "",
        register["notice"] + "　" + register["as_of"],
        "",
    ]
    for s in register["sections"]:
        lines.append("## " + s["title"])
        for b in s["branches"]:
            items = b["items"]
            lines.append(f"### {b['code']} {b['title']}　{b['coverage']}")
            if b.get("related"):
                lines.append("関連する元ID　" + "、".join(b["related"]))
            for j, it in enumerate(items, 1):
                lines.append(
                    f"- {j}/{len(items)}　{it['status']}　{it['label']}（{it['id']}）　{it['text']}"
                )
                for name, key in [
                    ("確認の目的", "purpose"),
                    ("調査済み", "checked"),
                    ("確認資料", "request"),
                    ("出典", "source"),
                    ("該当箇所", "locator"),
                    ("注記", "note"),
                ]:
                    if it[key]:
                        lines.append("  - " + name + "　" + it[key])
    for k, v in omitted.items():
        lines.append(f"- 対象外　{k}　{v}")
    for name, data in [("register", register), ("source_map", mapping)]:
        (dest / (name + ".json")).write_text(
            json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False),
            encoding="utf-8",
        )
    (dest / "coverage.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(
        dict(
            Counter(b["coverage"] for s in register["sections"] for b in s["branches"])
        ),
        len(mapping),
        "本文",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--init", type=Path)
    parser.add_argument("--title")
    parser.add_argument("--as-of")
    args = parser.parse_args()
    p = args.project
    if args.init:
        require(args.title and args.as_of, "--title と --as-of が必要")
        init(p, args.init, args.title, args.as_of)
    publish(
        p,
        *compile_register(
            load_yaml(p / "ssot/research_tree.yaml"),
            load_yaml(p / "ssot/facts.yaml"),
            p,
        ),
    )
