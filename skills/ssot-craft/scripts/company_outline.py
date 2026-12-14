"""Render a proposed company research design before any answers are collected."""

from collections import defaultdict


def outline(company, business, events, plan, sections, omitted):
    """Keep coverage of the design separate from coverage of the evidence."""
    rows = {q["code"]: q for src in (company, business)
            for s in src["sections"] for q in s["branches"]}
    models = {m["id"]: m for m in business["models"]}
    units = {u["id"]: u for u in plan["businesses"]}
    lines = [f'# {company["project"]}　調査設計案', '',
             '社内限り・第三者開示禁止。設計上の空欄と照合候補を示す。回答の有無は別に判定する。']
    segments = plan.get("segments", [])
    if not isinstance(segments, list) or any(not isinstance(v, str) or not v.strip() for v in segments):
        raise ValueError("segments は報告区分名の一覧")
    if len(set(segments)) != len(segments):
        raise ValueError("報告区分が重複")
    for key, unit in units.items():
        names = unit.get("segments", [])
        if (not isinstance(names, list) or any(n not in segments for n in names)
                or len(set(names)) != len(names)):
            raise ValueError(f"{key} の報告区分を確認")
    selected = {s["code"]: {q["id"] for b in s["branches"] for q in b["checks"]}
                for s in sections}
    lines += ["", "## 調査の全体像",
              "- 全社　どの事業が利益を生み、いつ現金に戻り、どこに再投資したか。",
              "- 個別事業　誰が何に払い、一取引にどれだけ利益と資金負担が残るか。"]
    for key, unit in units.items():
        lines.append(f'  - {unit["title"]}（{key}）　{unit.get("focus") or "調査の深さを要確認"}')
    lines.append("- 個別事象　通常の収支と区別すべき影響はどこにあるか。")
    for name in dict.fromkeys(e["group"] for e in events["branches"]):
        lines.append("  - " + name)
    if not events["branches"]:
        lines.append("  - 採用なし")
    pending = defaultdict(list)
    for key, entry in omitted.items():
        if entry["reason"] == "採否の理由が未記録":
            owner, ref = key.split("/", 1)
            pending[owner].append(ref)
    if pending:
        lines += ["", "## 未決の選択",
                  "採否の理由が未記録。下記の候補と見出しは未調査件数に含めない。"
                  "重要な差に対応する問いが別にあるか、対象外・保留・見送りの根拠があるかを確認する。"]
        for owner, refs in pending.items():
            lines.append(f'- {owner}　' + "、".join(refs))
    if segments:
        lines += ["", "## 報告区分から事業への対応"]
        for name in segments:
            matches = [u["title"] for u in units.values() if name in u.get("segments", [])]
            lines.append(f'- {name} → ' + ("、".join(matches) or "未対応。事業の漏れを点検"))
        lines.append("複数事業に対応する区分は合計を各事業に転記しない。共通費・消去・未配分を残す。")
    else:
        lines.append("報告区分の一覧なし。単一区分か資料未入手かを確認する。")
    for section in sections:
        code = section["code"]
        if code == "E":
            continue
        unit = units.get(code)
        src = business if unit else company
        lines += ["", "## " + section["title"] + "（" + code + "）"]
        if unit:
            for key in ("focus", "rule"):
                if key in unit and (not isinstance(unit[key], str) or not unit[key].strip()):
                    raise ValueError(f"{code} の {key} を具体的に記載")
            names = unit.get("segments", [])
            rule = unit.get("rule") or models.get(unit.get("model"), {}).get("rule")
            lines += ["- 報告区分　" + ("、".join(names) or "未対応"),
                      "- 調査の深さと理由　" + unit.get("focus", "未設定"),
                      "- 収益の仕組み　" + (rule or "未設定。課金・費用・資金拘束・回収時期を一取引で確認")]
        adopted = {b["code"]: b["checks"] for b in section["branches"]}
        for lens in src["lenses"]:
            lid = lens["code"]
            checks = adopted.get(code + "." + lid, [])
            lines += ["", f'### {lid}　{lens["title"]}', lens["question"], "",
                      "- 答えの形　" + lens.get("output", lens["boundary"]),
                      "- 区分の境界　" + lens["boundary"]]
            if not checks:
                entry = omitted[code + "/" + lid]
                lines.append("- **採用なし**　" + entry["status"] + "　" + entry["reason"])
                continue
            for ref in lens["related"]:
                owners = ([code] if unit else list(units)) if rows[ref].get("scope") == "business" else ["C"]
                links = [k + "/" + ref + (" 採用" if ref in selected[k] else " 未採用") for k in owners]
                lines.append("- 照合先　" + rows[ref]["title"] + "　" + ("、".join(links) or "事業が未設定"))
            # The same base in another lens is a cross-reference, never a subtotal.
            ids = {q["id"] for q in checks}
            missing = [k for k in lens.get("anchors", []) if k not in ids]
            if missing:
                lines.append("- 代わりの問いで答えられるか確認　" +
                             "、".join(k + " " + rows[k]["title"] for k in missing))
            groups = defaultdict(list)
            for q in checks:
                base = q["base"]
                # Link back to the reconciliation point separately from the business question.
                if base in lens["related"]:
                    base = {"B1": "2.03", "B6": "2.18", "B8": "2.17"}.get(lid, base)
                groups[base].append(q)
            for base, members in groups.items():
                if base in rows:
                    lines.append(f'- 論点　{rows[base]["title"]}（{base}）')
                else:
                    lines.append("- 独自の論点　" + members[0]["label"].split(" ／ ",1)[-1])
                for q in members:
                    lines.append(f'  - {code}/{q["id"]}　{q["question"]}')
                    lines.append(f'    - {q["purpose"]}　〔{q["request"]}〕')
                    if q.get("applicability"):
                        lines.append("    - 適用条件　" + q["applicability"])
                    if q["base"] in lens["related"]:
                        ref = q["base"]
                        lines.append(f'    - 照合先　{rows[ref]["title"]}（{ref}）')
    if events["branches"]:
        lines += ["", "## " + events.get("title", "個別事象")]
        groups = defaultdict(list)
        for b in events["branches"]:
            groups[b["group"]].append(b)
        for group, branches in groups.items():
            lines += ["", "### " + group]
            for b in branches:
                lines.append(f'- E/{b["code"]}　{b["question"]}　〔{b["request"]}〕')
                lines.append("  - " + b["purpose"])
                lines.append("  - 照合先　" + "、".join(k + " " + v for k,v in b["links"].items()))
                if not b.get("targets") and any(not k.startswith("C/") for k in b["links"]):
                    lines.append("  - 対象事業を未指定。モデルから選んだ候補の範囲を要確認")
            for topic in events["perspectives"] + (events["transaction"] if any(
                    b.get("transaction") for b in branches) else []):
                keys = ["E/" + b["code"] for b in branches if topic in b.get("perspectives", [])]
                lines.append("- " + topic + "　" + ("、".join(keys) or "未対応・適用を点検"))
    else:
        lines += ["", "## 個別事象", "採用なし。通常の事業比較では追えない重大な出来事がないか点検する。"]
    return "\n".join(lines) + "\n"
