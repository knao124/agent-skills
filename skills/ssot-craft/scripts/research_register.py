"""Build a fact-only register and its coverage report from a v2 ledger and a research tree."""

import argparse
import ast
import json
import re
import unicodedata
from collections import Counter
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from graphlib import TopologicalSorter
from pathlib import Path

import yaml

from company_scope import load_design as load_yaml, signature, subjects, validate_plan
from evidence_scope import annotated_rows, audit_questions, coverage, divergent_parts, match_evidence
from render_views import WEAK_SOURCE_RE, check_atomic, check_private_text

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "assets/templates/research-trees"
MODELS = ("sms", "lease", "projects", "manufacturing", "restaurant", "deli")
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


def design(project, template, title, as_of, models=(), event=None):
    """Export independent scopes, with links but no findings or generated ledger."""
    date.fromisoformat(as_of)
    require(template.resolve() == (TEMPLATES / "company-core.yaml").resolve(),
            "設計には company-core.yaml を指定")
    require(len(set(models)) == len(models), "事業モデルの重複")
    core = load_yaml(template)
    unique(core["sections"], "code")
    all_rows = unique([b for s in core["sections"] for b in s["branches"]], "code")
    guide = load_yaml(TEMPLATES / "company-lenses.yaml")
    lenses = unique(guide["lenses"], "code")
    assigned = []
    for code, lens in lenses.items():
        fields(lens, "title", "question", "boundary", "output")
        require(lens["anchors"] and set(lens["anchors"]) <= set(lens["primary"]),
                f"{code} の照合候補が観点外")
        require(code.startswith(("C", "B")), "観点の区分が不正")
        scope = "company" if code.startswith("C") else "business"
        require(lens["primary"] and all(
            k in all_rows and all_rows[k].get("scope", "company") == scope
            for k in lens["primary"]), f"{code} の主項目の範囲が不正")
        assigned.extend(lens["primary"])
        require(set(lens["related"]) <= all_rows.keys() - set(lens["primary"]),
                f"{code} の関連参照が不正")
    require(Counter(assigned) == Counter(all_rows.keys()), "観点の主項目に重複または漏れ")
    owner = {k: code for code, lens in lenses.items() for k in lens["primary"]}
    company, shared, details = [], [], []
    for s in core["sections"]:
        for scope, target in (("company", company), ("business", shared)):
            rows = [b for b in s["branches"] if b.get("scope", "company") == scope]
            if rows:
                target.append(dict(s, branches=rows))
    require(sum(len(s["branches"]) for s in company + shared) == len(all_rows),
            "共通分類の階層を確認")
    for name in models:
        require(name in MODELS, "事業モデルが不正")
        model = load_yaml(TEMPLATES.parent / "business-models" / (name + ".yaml"))
        fields(model, "title", "rule")
        unique(model["checks"], "path")
        unique(model["checks"], "id")
        for check in model["checks"]:
            require(check["base"] in all_rows, "モデルの照合先が不正")
            lens = check.setdefault("lens", owner[check["base"]])
            require(lens in lenses and lens.startswith("B"), f"{name} の事業観点が不正")
            require(check["base"] in lenses[lens]["primary"] + lenses[lens]["related"],
                    f"{name} の照合先が観点にない")
            require(check["id"].startswith(name + "-"), "事業モデルのIDを確認")
        details.append(dict(model, id=name))
    events = load_yaml(event) if event else {"title": "個別事象", "branches": []}
    if event:
        fields(events, "title")
        require(set(events) <= {"code", "title", "branches"}, "事象は定義のみ指定")
        require(events["branches"], "固有事象の分類が必要")
        codes = unique(events["branches"], "code")
        require(not codes.keys() & all_rows.keys(), "固有事象のコードが共通分類と重複")
        for b in events["branches"]:
            fields(b, "title", "group")
            require(set(b) <= {"code", "title", "group", "question", "purpose", "request",
                               "cross_checks", "models", "transaction", "targets", "perspectives"}, "設計には事象の定義だけを指定")
            for key, allowed in (("cross_checks", all_rows), ("models", models)):
                links = b.get(key, [])
                require(isinstance(links, list) and all(
                        isinstance(k, str) and (k in allowed or (
                            key == "cross_checks" and re.fullmatch(r"[A-Za-z][\w-]*/[\w.-]+", k)))
                        for k in links),
                        f"{b['code']} の照合先が不正")
            require(type(b.get("transaction", False)) is bool, "取引の有無は真偽値")
            require(b.get("cross_checks"), "照合先を指定")
    for item in [*all_rows.values(), *(c for m in details for c in m["checks"]), *events["branches"]]:
        fields(item, "question", "purpose", "request")
        require(not any(item.get(k) for k in ("refs", "related", "review_note", "facts", "answers"))
                and item.get("checked", "未調査") == "未調査", "設計に調査結果を含めない")
        item.pop("checked", None)
    for name, code in (("company", "C"), ("business", "B")):
        guide[name] = [v for k, v in lenses.items() if k.startswith(code)]
    folder = project / "design"
    require(not folder.exists(), "既存設計は上書きしません")
    folder.mkdir(parents=True)
    for name, data in (("company", dict(sections=company, lenses=guide["company"])),
                       ("business", dict(sections=shared, models=details, lenses=guide["business"])),
                       ("events", dict(events, perspectives=guide["events"],
                                       transaction=guide["transaction"]))):
        (folder / f"{name}.yaml").write_text(yaml.safe_dump(
            dict(project=title, as_of=as_of, **data), allow_unicode=True, sort_keys=False,
            width=160), encoding="utf-8")


def init(project, template, title, as_of, models=(), *, reuse_facts=False):
    date.fromisoformat(as_of)
    doc = load_yaml(template)
    doc.update(title=title, as_of=as_of)
    if models:
        require(template.resolve() == (TEMPLATES / "company-core.yaml").resolve(),
                "--model は company-core.yaml と組み合わせる")
        require(len(set(models)) == len(models), "事業モデルの重複")
        by_code = {b["code"]: b for s in doc["sections"] for b in s["branches"]}
        for name in models:
            require(name in MODELS, "事業モデルが不正")
            model = load_yaml(TEMPLATES.parent / "business-models" / (name + ".yaml"))
            for check in model["checks"]:
                branch = by_code[check["base"]]
                branch.setdefault("checks", []).append(dict(
                    id=check["id"], label=model["title"] + " " + check["path"],
                    question=check["question"], request=check["request"],
                    purpose=check.get("purpose", branch["purpose"]), checked="未調査", refs=[]))
    save_new(project, doc, title, as_of, "models" if models else None, reuse_facts=reuse_facts)


def save_new(project, doc, title, as_of, source, *, reuse_facts=False):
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
            for filename in ("research_tree.yaml", "questions.yaml", "facts.yaml")
            if not (reuse_facts and filename == "facts.yaml")
        ),
        "既存台帳は上書きしません",
    )
    if reuse_facts:
        facts = load_yaml(folder / "facts.yaml")
        require((facts["meta"]["project_name"], str(facts["meta"]["as_of"])) == (title, str(as_of)),
                "既存台帳の案件名または基準日が不一致")
        doc["selection"] = []
    if source:
        doc["scoped"] = True
        if source == "design":
            doc["selection"] = []
        compile_register(doc, facts, project, initializing=True)
        from research_review import digest
        plan = dict(source=source, questions=signature(doc))
        doc["question_digest"] = digest(plan["questions"])
        (folder / "questions.yaml").write_text(yaml.safe_dump(plan, allow_unicode=True))
    elif reuse_facts:
        compile_register(doc, facts, project, initializing=True)
    for name, obj in [("research_tree", doc), ("facts", facts)]:
        if name == "facts" and reuse_facts:
            continue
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


def validate_value(row, rows):
    """Check the actual quantity with its unit, not a matching year or item count."""
    key = row["id"]
    unit = row["unit"]
    fields(row, "unit")
    prose = (
        unicodedata.normalize("NFKC", row["value"])
        .replace(",", "")
        .replace("−", "-")
        .replace("△", "-")
    )
    suffix = re.escape(unicodedata.normalize("NFKC", unit))
    quantities = re.findall(r"([-+]?\d+(?:\.\d+)?)\s*" + suffix, prose)
    require(
        any(float(n) == row["number"] for n in quantities),
        f"{key}: 本文と数量・単位が不一致",
    )
    if row["epistemic"] != "calculation":
        return
    refs = {}

    def bind(m):
        name = f"x{len(refs)}"
        refs[name] = rows[m[1]]["unit"]
        return name

    expr = re.sub(r"\{([A-Za-z0-9_.-]+)\}", bind, row["formula"])

    def dimension(node):
        if isinstance(node, ast.Name):
            return refs[node.id]
        if isinstance(node, ast.Constant):
            return ""
        if isinstance(node, ast.UnaryOp):
            return dimension(node.operand)
        left, right = dimension(node.left), dimension(node.right)
        if isinstance(node.op, (ast.Add, ast.Sub)):
            require(left == right, f"{key}: 加減算の単位が不一致")
            return left
        if isinstance(node.op, ast.Div) and left == right:
            return ""
        if not right:
            return left
        if not left and isinstance(node.op, ast.Mult):
            return right
        return left + ("/" if isinstance(node.op, ast.Div) else "×") + right

    body = ast.parse(expr, mode="eval").body
    result = dimension(body)
    if not result and unit in ("%", "％") and not row.get("unit_conversion"):
        require(
            any(
                isinstance(n, ast.BinOp)
                and isinstance(n.op, ast.Mult)
                and any(
                    isinstance(side, ast.Constant) and side.value == 100
                    for side in (n.left, n.right)
                )
                for n in ast.walk(body)
            ),
            f"{key}: 百分率には100倍の換算が必要",
        )
    require(
        result == unit
        or (not result and unit in ("%", "％", "倍", "比率", "pt", "ポイント"))
        or (
            isinstance(row.get("unit_conversion"), str)
            and row["unit_conversion"].strip()
        ),
        f"{key}: 算式と出力単位が不一致。換算した場合はunit_conversionに根拠を記録",
    )


def pl_titles(years, data, unit):
    def amount(v):
        return f"{v:,}{unit}"

    def delta(i):
        d = data[i][4] - data[i - 1][4]
        old, now = data[i - 1][4], data[i][4]
        if old < 0 and now > 0:
            return f"{years[i]}は営業黒字に転じ、営業利益は{amount(now)}だった。"
        if old >= 0 and now < 0:
            return f"{years[i]}は営業赤字に転じ、営業損失は{amount(-now)}だった。"
        if old < 0 and now < 0:
            if d == 0:
                return f"{years[i]}の営業損失は前年と同額の{amount(-now)}だった。"
            return f"{years[i]}の営業損失は前年より{amount(abs(round(d, 10)))}{'縮小した' if d > 0 else '拡大した'}。"
        if d == 0:
            return f"{years[i]}の営業利益は前年と同額の{amount(data[i][4])}だった。"
        return f"{years[i]}の営業利益は前年より{amount(abs(round(d, 10)))}{'増えた' if d > 0 else '減った'}。"

    rates = [
        "算出不可"
        if not row[0]
        else str(
            (Decimal(str(row[4])) * 100 / Decimal(str(row[0]))).quantize(
                Decimal("0.1"), rounding=ROUND_HALF_UP
            )
        )
        + "%"
        for row in data
    ]
    return [
        f"{years[-1]}の売上高は{amount(data[-1][0])}、営業{'利益' if data[-1][4] >= 0 else '損失'}は{amount(abs(data[-1][4]))}だった。",
        delta(1),
        delta(2),
        f"営業利益率の推移（{years[0]}から順に{'、'.join(rates)}）",
    ]


def checked_note(item):
    parts = [item.get("checked","調査範囲の記録なし")]
    for key, label in (("missing", "未確認"), ("conflict", "矛盾")):
        if item.get(key):
            parts.append(label + "　" + item[key])
    return "　".join(parts)


def answer_status(item, rows, active, owners, code, explicit=False):
    refs = item.get("refs", [])
    require(isinstance(refs, list) and all(isinstance(k, str) and k in active and
            owners[k] == code for k in refs), f"{code} の直接根拠が分類外")
    evidence = bool(refs) and all(rows[k]["epistemic"] in ("fact", "calculation") for k in refs)
    incomplete = item.get("conflict") or item.get("missing")
    if "requirements" in item:
        matched = match_evidence(item["requirements"], refs, rows)
        differences = divergent_parts(matched, rows)
        if differences and not item.get("conflict"):
            raise ValueError(f"{code} の同じ内訳に異なる根拠があります。差を conflict に記録 " + "、".join(differences))
        absent = [name for name, ids in matched.items() if not ids]
        if absent and item.get("answer") == "確認済":
            raise ValueError(f"{code} の直接根拠が不足 " + "、".join(absent))
        incomplete = incomplete or absent
    if refs:
        fields(item, "checked")
        require(item["checked"].strip() != "未調査", f"{code} の直接根拠に調査記録が必要")
    if not explicit and "answer" not in item:
        if evidence:
            return "一部確認" if incomplete else "確認済"
        return "未調査" if item.get("checked") == "未調査" and not refs else "未確認"
    answer = item.get("answer")
    require(answer in ("未調査", "未確認", "一部確認", "確認済"), "回答状態が不正")
    require((answer in ("一部確認", "確認済")) == evidence, f"{code} の回答と直接の根拠が不一致")
    fields(item, "checked")
    require((answer == "未調査" and not refs and item["checked"] == "未調査")
            or (answer != "未調査" and item["checked"].strip() != "未調査"),
            f"{code} の調査記録と回答が不一致")
    if answer == "確認済":
        require(not incomplete, "矛盾や不足が残る問いは確認済にできません")
    if answer == "一部確認":
        fields(item, "conflict" if item.get("conflict") else "missing")
    return answer


def validate_ledger(doc):
    """Validate evidence without requiring a presentation or a research tree."""
    meta = doc["meta"]
    fields(meta, "project_name")
    date.fromisoformat(str(meta["as_of"]))
    require(meta["schema_version"] == 2, "facts.yaml は schema_version: 2 を使う")
    rows = unique(doc["facts"], "id")
    unique([r for r in rows.values() if "slide_id" in r], "slide_id")
    issues = check_atomic(rows, [])
    require(not issues, " / ".join(i.message for i in issues))
    for key, row in rows.items():
        require(
            type(row.get("restricted", False)) is bool, f"{key}: restricted は真偽値"
        )
        require(isinstance(row.get("visual", {}), dict), f"{key}: visual は辞書")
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
        if key not in internal:
            fields(r, "label", "value")
        if "verified_by" in r:
            fields(r, "verified_by", "source_check")
        if eligible[key]:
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
            if kind == "fact":
                check = r.get("source_check", "")
                require(
                    isinstance(check, str)
                    and not re.search(
                        "未入手|未確認|未照合|要照合|要確認|未検証|要検証|未取得|入手待ち|確認待ち|確認が必要|未確認|照合待ち",
                        check,
                    ),
                    f"{key}: 原本未照合の記録は未検証として管理",
                )
            if kind in ("fact", "calculation") and "number" in r:
                validate_value(r, rows)
            questions = r.get("questions", [])
            require(
                isinstance(questions, list)
                and all(isinstance(q, str) and q.strip() for q in questions),
                f"{key}: 補足の問いは文字列の配列",
            )
            require(
                all(
                    isinstance(r.get(k, ""), str)
                    for k in (
                        "note",
                        "detail",
                        "checked",
                        "decision_impact",
                        "verification",
                        "locator",
                    )
                ),
                f"{key}: 補足欄は文字列",
            )
            require(not key.startswith(("GAP-", "PL-")), f"予約ID {key}")
    return rows, eligible, internal


def response_fields(q, active, shareable):
    """Keep roles separate. A reference is not an answer or a page assignment."""
    used = set()
    for field in ("refs", "context", "counter_refs"):
        ids = q.get(field, [])
        allowed = active if field == "refs" else shareable
        require(isinstance(ids, list) and all(isinstance(k, str) and k in allowed for k in ids),
                f"{field} の記録が未定義、制限付き、または対象外")
        require(len(ids) == len(set(ids)) and not used.intersection(ids), "同じ問いの根拠の役割が重複")
        used.update(ids)
    if q.get("counter_refs"):
        fields(q, "conflict")
    return {k: q[k] for k in (
        "question", "label", "purpose", "request", "checked", "finding", "missing", "conflict",
        "refs", "context", "counter_refs", "see_also", "reuse_reason"
    ) if k in q}


def compile_register(tree, doc, project, *, initializing=False, deferred_reasons=None):
    if not initializing:
        validate_plan(project, tree)
    meta = doc["meta"]
    fields(meta, "project_name")
    if tree.get("scoped") and "as_of" in tree:
        require((tree["title"],str(tree["as_of"])) == (meta["project_name"],str(meta["as_of"])),
                "調査設計と台帳の案件名または基準日が不一致")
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
    rows, eligible, internal = validate_ledger(doc)
    active = {k for k in rows if eligible[k]}
    shareable = active.copy()
    # Selection belongs to this tree. Never write its classifications to the ledger.
    selection = None
    if "selection" in tree:
        entries = tree["selection"]
        require(isinstance(entries, list) and all(isinstance(e, dict) for e in entries),
                "selection は id と branch の配列")
        selection = unique(entries, "id")
        require(set(selection) <= active, "採用IDが未定義、制限情報、または掲載対象外")
        active = set(selection)
        for key, entry in selection.items():
            fields(entry, "branch")
            visual = rows[key].get("visual", {})
            refs = visual.get("refs", [])
            require(isinstance(refs, list), f"{key}: 図の参照は配列")
            needed = set(rows[key].get("input_refs", [])) | set(refs)
            if visual.get("total_ref"):
                needed.add(visual["total_ref"])
            missing = needed - active
            if missing:
                # Do not expose confidential IDs in the error.
                visible = sorted(str(k) for k in missing if eligible.get(k))
                detail = "、".join(visible) or "未定義または掲載対象外"
                raise ValueError(f"{key}: 計算・図表の参照先を選択できません。{detail}")
    rows = annotated_rows(rows, tree.get("source_annotations", {}), active)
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
        b = selection[k]["branch"] if selection is not None else rows[k].get("branch")
        require(
            b in branches and b not in omitted, f"{k}: 分類が未指定、未定義または対象外"
        )
        require(
            selection is not None or rows[k].get("domain") == domains[b], f"{k}: domainとbranchの分野が不一致"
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

    primary = {}
    cross_refs = {}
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
        year_numbers = [re.search(r"\d{4}", y) for y in years]
        if all(year_numbers):
            y0, y1, y2 = [int(n[0]) for n in year_numbers]
            require(y0 + 1 == y1 and y1 + 1 == y2, "通期PLは連続3期を古い順に指定")
        groups = pl["refs"]
        require(len(groups) == 3 and all(len(g) == 5 for g in groups), "PLは3期×5項目")
        refs = [k for group in groups for k in group]
        values, unit = inputs(refs)
        require(
            len(set(refs)) == 15 and all(owners[k] == code for k in refs),
            "PLのIDが重複または分類外",
        )
        data = [values[j : j + 5] for j in (0, 5, 10)]
        rounding = pl.get("rounding_allowance", 0)
        require(
            type(rounding) in (int, float)
            and 0 <= rounding <= 1
            and (
                rounding == 0
                or (isinstance(pl.get("note"), str) and pl["note"].strip())
            ),
            "許容する端数は原単位の1まで。根拠の注記が必要",
        )
        for sale, cost, gross, sga, op in data:
            require(
                sale >= 0
                and abs(sale - cost - gross) < rounding + 1e-7
                and abs(gross - sga - op) < rounding + 1e-7,
                "売上高が負または損益の差引不一致。原典の丸め差を点検し、必要なら個別表示",
            )
        for j, group in enumerate(groups):
            for k, metric in zip(
                group, ("売上高", "売上原価", "売上総利益", "販管費", "営業利益")
            ):
                row = rows[k]
                normalized = (
                    row["label"]
                    .replace("粗利", "売上総利益")
                    .replace("販売費及び一般管理費", "販管費")
                )
                require(
                    row.get("period", years[j] if years[j] in normalized else None)
                    == years[j]
                    and row.get(
                        "metric", metric if normalized.endswith(metric) else None
                    )
                    == metric,
                    f"{k}: PLの対象期間または科目が不一致",
                )
        titles = pl_titles(years, data, unit)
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
            urls = list(
                dict.fromkeys(
                    rows[k]["source_url"] for k in selected if rows[k].get("source_url")
                )
            )
            target = pl.get("overview_branch", code) if i == 1 else code
            require(
                target in branches and target not in omitted,
                f"{code}: PLの概要の配置先が無効",
            )
            if i == 1:
                primary.update({ref: (key, target) for ref in refs})
            if target != code:
                cross_refs.setdefault(code, []).append(key)
            pages[target].append(
                make_item(
                    key,
                    label,
                    "事実",
                    titles[i - 1],
                    meta["as_of"],
                    source="、".join(sources),
                    url=urls[0] if len(urls) == 1 else "",
                    source_urls=urls,
                    locator=pl.get("locator", "損益計算書"),
                    note=pl.get("note", ""),
                    visual={
                        "type": "pl",
                        "page": i,
                        "years": years,
                        "rows": data,
                        "unit": unit,
                        "rounding_allowance": rounding,
                    },
                )
            )
    grouped = {k for refs in source_map.values() for k in refs}
    # Collapse only an explicitly selected series. Each hidden row must be
    # traceable to a plotted point on the same page, with the same source.
    hidden = set()
    pl_refs = grouped.copy()
    for key in sorted(active):
        row = rows[key]
        spec = row.get("visual", {})
        require(type(spec.get("combine", False)) is bool, f"{key}: combine は真偽値")
        if not spec.get("combine"):
            continue
        refs = spec.get("refs", [])
        require(
            spec["type"] in ("bar", "line", "flow", "timeline")
            and set(refs) <= active
            and key in refs
            and not grouped.intersection(refs),
            f"{key}: 集約先が重複または不正",
        )
        for k in refs:
            other = rows[k]
            require(
                other["epistemic"] == "fact"
                and owners[k] == owners[key]
                and (k == key or not other.get("visual"))
                and all(
                    row.get(x) == other.get(x)
                    for x in ("source", "locator", "source_url", "as_of")
                ),
                f"{key}: 根拠や分類が異なる場合は個別に掲載",
            )
            if k != key:
                hidden.add(k)
        grouped.update(refs)
    for key, r in rows.items():
        if key not in active or key in hidden or key in pl_refs:
            continue
        code = owners[key]
        status = STATUS[r["epistemic"]]
        note = "　".join(dict.fromkeys(t.strip() for t in (r.get("note", ""), r.get("detail", "")) if t.strip()))
        extra = {}
        if status == "事実" and "number" in r:
            extra.update(number=r["number"], unit=r["unit"])
        if r["epistemic"] == "calculation":
            expression = r["formula"]
            for ref in r["input_refs"]:
                value = rows[ref]["number"]
                expression = expression.replace(
                    "{" + ref + "}", f"({value})" if value < 0 else str(value)
                )
            expression = (
                expression.replace("**", "^").replace("*", " × ").replace("/", " ÷ ")
            )
            extra["calculation"] = f"{expression} ＝ {r['number']}{r['unit']}"
            if r.get("unit_conversion"):
                note = r["unit_conversion"] + "　" + note
        if status == "疑問":
            fields(r, "decision_impact", "verification", "checked")
        visual = {}
        spec = r.get("visual", {})
        if spec:
            require(
                not spec.get("total_ref") or spec.get("type") == "bar",
                "total_ref は棒グラフにのみ指定",
            )
            if spec.get("combine"):
                fields(spec, "headline")

                # A new quantity cannot appear only in the heading.
                def tokens(text):
                    return set(
                        re.findall(
                            r"[-+]?\d+(?:\.\d+)?",
                            unicodedata.normalize("NFKC", text).replace(",", ""),
                        )
                    )

                details = " ".join(
                    rows[k]["value"] + " " + rows[k].get("point_label", "")
                    for k in spec["refs"]
                )
                require(
                    tokens(spec["headline"]) <= tokens(details),
                    f"{key}: 集約見出しに根拠のない数値",
                )
            require(status == "事実", "未検証データは比較系列に含めない")
            refs = spec.get("refs", [])
            require(
                isinstance(refs, list) and len(set(refs)) == len(refs),
                f"{key}: 図の参照が重複",
            )
            if spec["type"] in ("timeline", "flow"):
                require(
                    2 <= len(refs) <= 5
                    and key in refs
                    and all(
                        k in active and rows[k]["epistemic"] == "fact" for k in refs
                    ),
                    f"{key}: 経緯・流れには確認済み事実が2〜5件必要",
                )
                visual = {
                    "type": spec["type"],
                    "steps": [
                        {
                            "label": rows[k].get("point_label", rows[k]["label"]),
                            "text": rows[k]["value"],
                        }
                        for k in refs
                    ],
                }
            elif spec["type"] == "excerpt":
                require(not refs, f"{key}: 原資料抜粋に追加の系列を指定できません")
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
                labels = [rows[k].get("point_label") for k in refs]
                if not any(labels):
                    labels = spec.get("labels", [])
                require(
                    isinstance(labels, list)
                    and all(isinstance(x, str) and x.strip() for x in labels)
                    and len(set(labels)) == len(labels)
                    and spec.get("labels", labels) == labels,
                    f"{key}: 比較軸の表示名を確認",
                )
                require(
                    spec["type"] in ("bar", "line")
                    and len(vals) == len(labels) >= 2
                    and key in spec["refs"],
                    "図の系列が不正",
                )
                if spec.get("total_ref"):
                    total = spec["total_ref"]
                    require(
                        spec["type"] == "bar" and total not in refs, "合計の指定が不正"
                    )
                    inputs(refs + [total])
                    require(
                        sum(Decimal(str(v)) for v in vals)
                        == Decimal(str(rows[total]["number"])),
                        f"{key}: 内訳と合計が不一致",
                    )
                if spec.get("combine"):
                    for point, val in zip(labels, vals):
                        mentions = re.findall(
                            re.escape(point)
                            + r"(?:が|は|の|に|の出荷数は|：|、|の合計は)?([+-]?[0-9.]+)"
                            + re.escape(unit),
                            spec["headline"].replace(",", ""),
                        )
                        require(
                            all(float(m) == val for m in mentions),
                            f"{key}: 見出しの系列と金額が不一致",
                        )
                visual = {
                    "type": spec["type"],
                    "values": vals,
                    "unit": unit,
                    "labels": labels,
                }
        if spec.get("total_ref"):
            total = rows[spec["total_ref"]]
            require(
                all(v >= 0 for v in vals) and total["number"] > 0,
                "構成比には非負の内訳と正の合計が必要",
            )
            visual["total"] = total["number"]
            visual["total_label"] = total["label"]
            visual["total_source"] = total["source"] + " " + total["locator"]
            if any(rows[k].get("basis") for k in refs):
                for k in refs:
                    fields(rows[k], "basis")
                visual["bases"] = [rows[k]["basis"] for k in refs]
        pages[code].append(
            make_item(
                key,
                r["label"],
                status,
                spec.get("headline", r["value"]) if spec.get("combine") else r["value"],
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
                **extra,
            )
        )
        source_map[key] = list(
            dict.fromkeys(
                [key]
                + spec.get("refs", [])
                + ([spec["total_ref"]] if spec.get("total_ref") else [])
                + [i for i in r.get("input_refs", []) if i in active]
            )
        )

    for k in active - pl_refs - hidden:
        primary[k] = (k, owners[k])
        for ref in rows[k].get("visual", {}).get("refs", []):
            if ref in hidden and rows[k]["visual"].get("combine"):
                primary[ref] = (k, owners[k])
    require(set(primary) == active, "主参照の欠落")
    sections = []
    for s in chapters.values():
        out = []
        for b in s["branches"]:
            code = b["code"]
            if code in omitted:
                continue
            items = pages[code]
            related = cross_refs.get(code, []).copy()
            for ref in b.get("related", []):
                require(
                    ref in primary and primary[ref][1] != code,
                    f"{code}: 関連参照が不正",
                )
                target = primary[ref][0]
                if target not in related:
                    related.append(target)
            unique(b.get("checks", []), "id")
            # A reviewed scope requires both a recorded reason and confirmed evidence.
            reviewed = isinstance(b.get("review_note"), str) and bool(
                b["review_note"].strip()
            )
            results = []
            checks = b.get("checks", [])
            require(not b.get("group_only") or "requirements" not in b, "見出しに根拠条件は指定できません")
            if b.get("group_only"):
                require(not {"answer", "refs", "checked", "missing", "conflict"}.intersection(b),
                        f"{code}: 見出しに回答を記載できません。配下の問いへ移してください")
            separate = not b.get("group_only") and (
                any(key in b for key in ("answer", "refs", "missing", "conflict", "requirements"))
                or str(b.get("checked", "")).strip() == "未調査"
                or any(c["id"].rsplit("-", 1)[0] in MODELS for c in checks)
            )
            core = answer_status(b, rows, active, owners, code) if separate else None
            core_ok = core == "確認済"
            seen_refs = set(b.get("refs", [])) if separate else set()
            for check in checks:
                fields(check, "id", "label", "question", "purpose", "request")
                refs = check.get("refs", [])
                require(isinstance(refs, list) and all(isinstance(k, str) for k in refs),
                        "refs は直接回答のIDの配列で指定")
                if separate or b.get("group_only"):
                    if seen_refs.intersection(refs):
                        fields(check, "reuse_reason")
                    seen_refs.update(refs)
                    if b.get("group_only"):
                        require(all(rows.get(k, {}).get("subject") == s["code"] for k in refs),
                                f"{code} の根拠の対象が不一致")
                if check.get("exclude_reason"):
                    require(not refs and isinstance(check["exclude_reason"], str)
                            and check["exclude_reason"].strip(), "対象外の理由と参照を確認")
                    results.append(dict(id=check["id"], question=check["question"],
                                        status="対象外", reason=check["exclude_reason"]))
                    continue
                state = answer_status(check, rows, active, owners, code, b.get("group_only"))
                results.append({"id": check["id"], "status": state, "refs": refs,
                                "missing": "", "conflict": "", **response_fields(check, active, shareable)})
                if state == "確認済":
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
                        question_id=code + "/" + check["id"],
                        purpose=check["purpose"],
                        checked=checked_note(check),
                        request=check["request"],
                    )
                )
                source_map[key] = []
            for check, result in zip(checks, results):
                result["label"] = check["label"]
                if "requirements" in check and not check.get("exclude_reason"):
                    result["requirements"] = check["requirements"]
                    result["evidence_by_part"] = match_evidence(
                        check["requirements"], check.get("refs", []), rows
                    )
                if check.get("applicability"):
                    result["applicability"] = check["applicability"]
            effective = [r["status"] for r in results if r["status"] != "対象外"]
            if separate:
                effective.append(core)
            require(not results or effective, f"{code}: 全問が対象外なら分類に exclude_reason を設定")
            confirmed = "確認済" in effective if results else any(it["status"] == "事実" for it in items)
            branch_question = b.get("question", "").strip()
            has_question = any(
                it["status"] == "疑問"
                and (not branch_question or it["text"].strip() == branch_question)
                for it in items
            )
            complete = (
                (not separate or core_ok) and reviewed and confirmed and all(it["status"] == "事実" for it in items)
            )
            if (
                not complete and not (core_ok and reviewed) and not b.get("group_only")
                and not has_question
                and (branch_question or not reviewed or not items)
            ):
                fields(b, "question", "purpose", "request")
                key = "GAP-" + code
                items.append(
                    make_item(
                        key,
                        b.get("gap_label", b["title"] + "の確認"),
                        "疑問",
                        b["question"],
                        meta["as_of"],
                        question_id=code + "/@",
                        purpose=b["purpose"],
                        checked=checked_note(b),
                        request=b["request"],
                    )
                )
                source_map[key] = []
            unique(items, "label")
            for item in items:
                if item["status"] == "疑問":
                    fields(item, "purpose", "request", "checked")
            if b.get("group_only") or separate:
                require(effective, "見出しには問いが必要")
                state = coverage(effective)
                if state == "確認済" and any(i["status"] != "事実" for i in items):
                    state = "一部確認"
            elif confirmed:
                state = "確認済" if complete else "一部確認"
            elif results:
                state = coverage(effective)
            else:
                state = "未調査" if all(it["status"] == "疑問" and it["checked"] == "未調査"
                                      for it in items) else "未確認"
            if state == "確認済" and not reviewed:
                state = "一部確認"
            out.append(
                {
                    "code": code,
                    "title": b["title"],
                    **({"response": {"status": core or "未調査", **response_fields(b, active, shareable),
                                     "checked": b.get("checked","調査範囲の記録なし")}}
                       if separate or (branch_question and not b.get("group_only")) else {}),
                    **({"applicability": b["applicability"]} if b.get("applicability") else {}),
                    **({"checks": results} if results else {}),
                    **({"group": b["group"], "links": b["links"], "perspectives": b["perspectives"]}
                       if "links" in b and tree.get("design_digest") else {}),
                    "evidence_audit": audit_questions(b, rows, active, separate, state, owners),
                    "coverage": state,
                    "items": items,
                    "related": related,
                }
            )
        if out:
            sections.append({"code": s["code"], "title": s["title"], "branches": out})
    require(
        sections and {k for refs in source_map.values() for k in refs} == active,
        "調査範囲またはIDの対応を確認",
    )
    # Keep each input's source and caveats together, even for a combined chart.
    for section in sections:
        for branch in section["branches"]:
            for item in branch["items"]:
                keys = source_map[item["id"]]
                item["record_ids"] = keys
                if len(keys) < 2:
                    continue
                require(set(keys) <= active, "集約元に掲載対象外の記録があります")
                item["evidence"] = [
                    {field: str(rows[k][field]) for field in (
                        "id", "label", "source", "locator", "source_url", "note", "detail", "as_of"
                    ) if rows[k].get(field)}
                    for k in keys
                ]
    deferred = {key: dict(row) for key, row in tree.get("deferred", {}).items()}
    for key, reason in (deferred_reasons or {}).items():
        deferred[key]["reason"] = reason
    check_private_text(rows, [sections, omitted, deferred, meta["project_name"]])
    return (
        {
            "title": meta["project_name"],
            "as_of": str(meta["as_of"]),
            "notice": "社内限り・第三者開示禁止",
            "sections": sections,
            **({"deferred": deferred} if deferred else {}),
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
    audit = [q for section in register["sections"] for branch in section["branches"]
             for q in branch["evidence_audit"]]
    if audit:
        direct = [q for q in audit if q["refs"]]
        count = sum(q["status"] != "条件未設定" for q in audit)
        unchecked = sum(q["status"] == "条件未設定" for q in direct)
        lines.append(f"対象{len(audit)}問中、根拠条件を設定した問いは{count}件。"
                     f"直接根拠を持つ{len(direct)}問のうち{unchecked}問は条件未設定。"
                     "条件一致は記録した属性の一致を示します。原資料の正しさは別途確認してください。")
    if register.get("deferred"):
        lines.append("## 採用範囲外の候補（観点見出しと個々の問いを含む。進捗集計外）")
        for key, entry in register["deferred"].items():
            lines.append(f'- {key}　{entry["label"]}　{entry["status"]}　{entry["reason"]}')
    for s in register["sections"]:
        lines.append("## " + s["title"])
        for b in s["branches"]:
            items = b["items"]
            lines.append(f"### {b['code']} {b['title']}　{b['coverage']}")
            if "links" in b:
                lines.append("- 事象　" + b["group"])
                lines.append("- 観点　" + ("、".join(b["perspectives"]) or "未指定"))
                lines.append("- 照合先　" + "、".join(k+" "+v for k, v in b["links"].items()))
            for entry in b["evidence_audit"]:
                lines.append(f'- {entry["key"]}　根拠の照合　{entry["status"]}')
                for key, label in (("other_branch", "旧回答の他分類参照・要照合"), ("candidates", "直接根拠を未指定の参考候補"), ("missing_subject", "対象ID未記録"), ("missing_dimensions", "属性未記録")):
                    if entry[key]:
                        lines.append("  - " + label + "　" + "、".join(entry[key]))
            if b.get("response"):
                lines.append(f'主な問い　{b["response"]["status"]}　{b["response"]["checked"]}')
            if b.get("applicability"):
                lines.append("適用条件　" + b["applicability"])
            for answer in b.get("checks", []):
                detail = answer.get("reason") or "、".join(answer.get("refs", []))
                lines.append(f'- {answer["status"]}　{answer["label"]}　{answer["question"]}　{detail}')
                for part, ids in answer.get("evidence_by_part", {}).items():
                    lines.append(f'  - {part}　' + ("、".join(ids) or "直接根拠なし"))
                if answer.get("applicability"):
                    lines.append("  - 適用条件　" + answer["applicability"])
            for result in ([b["response"]] if b.get("response") else []) + b.get("checks", []):
                for key, name in (("finding", "回答"), ("context", "参考"), ("counter_refs", "反証"),
                                  ("conflict", "矛盾"), ("missing", "未確認"), ("see_also", "関連する問い")):
                    value = result.get(key)
                    if value:
                        lines.append("  - " + result.get("id", "主な問い") + "　" + name + "　" +
                                     ("、".join(value) if isinstance(value, list) else str(value)))
            if b.get("related"):
                lines.append("関連する本文ID　" + "、".join(b["related"]))
            for j, it in enumerate(items, 1):
                lines.append(
                    f"- {j}/{len(items)}　{it['status']}　{it['label']}（{it['id']}）　{it['text']}"
                )
                for url in it.get("source_urls", []) or (
                    [it["url"]] if it["url"] else []
                ):
                    lines.append("  - 参照先　" + url)
                visual = it["visual"]
                for step in visual.get("steps", []):
                    lines.append(f"  - {step['label']}　{step['text']}")
                for label, value in zip(
                    visual.get("labels", []), visual.get("values", [])
                ):
                    lines.append(f"  - {label}　{value}{visual['unit']}")
                for name, key in [
                    ("確認の目的", "purpose"),
                    ("調査状況", "checked"),
                    ("確認資料", "request"),
                    ("出典", "source"),
                    ("該当箇所", "locator"),
                    ("算式", "calculation"),
                    ("注記", "note"),
                ]:
                    if it.get(key):
                        lines.append("  - " + name + "　" + it[key])
                for ref in it.get("evidence", []):
                    lines.append(f'  - 根拠 {ref["id"]}　{ref["label"]}　{ref["as_of"]}')
                    for field in ("source", "locator", "source_url", "note", "detail"):
                        if ref.get(field):
                            lines.append("    - " + ref[field])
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
    parser.add_argument("--model", action="append", choices=MODELS, default=[])
    parser.add_argument("--event", type=Path, help="固有事象の定義")
    parser.add_argument("--design-only", action="store_true", help="全社・事業・事象を別々に保存")
    parser.add_argument("--outline", action="store_true", help="台帳を作らず設計案を標準出力に表示")
    parser.add_argument("--from-design", action="store_true", help="採用した問いを新規台帳に展開")
    parser.add_argument("--reuse-facts", action="store_true", help="既存のfacts.yamlを変更せず、採用ゼロから新しいツリーを作る")
    parser.add_argument("--snapshot", action="store_true", help="分類前の台帳を記録")
    parser.add_argument("--handoff", action="store_true", help="引き渡し前の照合")
    parser.add_argument("--previous", type=Path, help="再構築前の台帳")
    args = parser.parse_args()
    if args.reuse_facts and (not (args.init or args.from_design) or args.design_only):
        parser.error("--reuse-facts は --init または --from-design で実査を始めるときに指定")
    if args.previous and not args.handoff:
        parser.error("--previous は --handoff と併用")
    if sum([args.snapshot, args.handoff, bool(args.init), args.from_design]) > 1:
        parser.error("収集時点の保存、引き渡し、初期化は別々に実行")
    if args.event and not args.design_only:
        parser.error("--event には --design-only が必要")
    if args.design_only and not args.init:
        parser.error("--design-only には --init が必要")
    if args.model and not args.init:
        parser.error("--model は初期化時のみ指定可能")
    p = args.project
    if args.outline:
        if args.init or args.from_design or args.handoff or args.snapshot:
            parser.error("--outline は単独で実行")
        tree, _ = subjects(p / "design")
        if "outline" not in tree:
            parser.error("新しい設計テンプレートで別の場所に候補を生成してください")
        print(tree["outline"], end="")
        raise SystemExit(0)
    if args.from_design:
        planned, as_of = subjects(p / "design")
        report = planned.pop("outline", None)
        path = p / "design/outline.md"
        if report and path.exists():
            require(path.read_text(encoding="utf-8") == report, "設計案が既にあります。別の場所で作成してください")
        save_new(p, planned, planned["title"], as_of, "design", reuse_facts=args.reuse_facts)
        if report and not path.exists():
            path.write_text(report, encoding="utf-8")
    if args.init:
        require(args.title and args.as_of, "--title と --as-of が必要")
        if args.design_only:
            design(p, args.init, args.title, args.as_of, args.model, args.event)
            raise SystemExit(0)
        init(p, args.init, args.title, args.as_of, args.model, reuse_facts=args.reuse_facts)
    # These are generated previews. Do not serve an old unrestricted view after a failed rebuild.
    if not args.snapshot:
        for name in ("register.json", "source_map.json", "coverage.md"):
            (p / "views" / name).unlink(missing_ok=True)
    if args.handoff:
        result_path = p / "ssot/review_result.json"
        result_path.write_text(json.dumps({"issues": ["検査または出力が未完了"]},
                                          ensure_ascii=False), encoding="utf-8")
    doc = load_yaml(p / "ssot/facts.yaml")
    if args.snapshot:
        from research_review import snapshot
        data = snapshot(doc)
        try:
            with (p / "ssot/collection.json").open("x", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
        except FileExistsError:
            parser.error("収集時の記録が既にあります。更新時は変更理由と旧版を保存してください")
        raise SystemExit(0)
    tree = load_yaml(p / "ssot/research_tree.yaml")
    output = compile_register(tree, doc, p)
    if args.handoff:
        from research_review import handoff
        report = handoff(p, tree, doc, args.previous, output[0])
        if reasons := json.loads(report)["deferred_reasons"]:
            output = compile_register(tree, doc, p, deferred_reasons=reasons)
    publish(p, *output)
    if args.handoff:
        result_path.write_text(report, encoding="utf-8")
