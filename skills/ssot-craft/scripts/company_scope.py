"""Bind selected questions to subjects, independently of the evidence ledger."""

from pathlib import Path
import re

import yaml

from evidence_scope import evidence_parts


class DesignLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        seen = set()
        for key, _ in node.value:
            name = self.construct_object(key, deep=deep)
            if name in seen:
                raise ValueError(f"YAMLのキー重複 {name}（{key.start_mark.line + 1}行）")
            seen.add(name)
        return super().construct_mapping(node, deep=deep)


def load_design(path):
    with path.open(encoding="utf-8") as stream:
        doc = yaml.load(stream, Loader=DesignLoader)
    if not isinstance(doc, dict):
        raise ValueError(f"{path} は辞書で指定")
    return doc


def indexed(rows, field):
    items = {}
    for row in rows:
        value = row.get(field)
        if not isinstance(value, str) or not value.strip() or value in items:
            raise ValueError(f"{field} が空欄または重複 {value}")
        items[value] = row
    return items


def subjects(folder):
    company, business, events, plan = [
        load_design(folder / f"{name}.yaml") for name in ("company", "business", "events", "scope")
    ]
    if any(
        (d["project"], d["as_of"]) != (company["project"], company["as_of"])
        for d in (business, events, plan)
    ):
        raise ValueError("設計の案件名と基準日が不一致")
    from research_review import digest
    design_digest = digest([company, business, events, plan])
    models = indexed(business["models"], "id")
    all_codes = {
        b["code"] for d in (company, business) for s in d["sections"] for b in s["branches"]
    }
    indexed(events["branches"], "code")
    for event in events["branches"]:
        if not all(isinstance(event.get(k), str) and event[k].strip()
                   for k in ("group", "title", "question", "request", "purpose")):
            raise ValueError(f"事象の名称・問い・目的・資料を確認 {event['code']}")
        if (
            not event.get("cross_checks")
            or not isinstance(event["cross_checks"], list)
            or any(not isinstance(k, str) or (k not in all_codes and "/" not in k)
                   for k in event["cross_checks"])
            or not set(event.get("models", [])) <= set(models)
            or type(event.get("transaction", False)) is not bool
        ):
            raise ValueError(f"事象の照合先が不正 {event['code']}")
    if set(plan) - {"project", "as_of", "company", "businesses", "additions", "deferred", "requirements", "segments"}:
        raise ValueError("scope.yaml の未定義キーを確認")
    units = plan["businesses"]
    for unit in units:
        if set(unit) - {"id", "title", "model", "include", "segments", "focus", "rule"}:
            raise ValueError("事業の未定義キーを確認。additions は scope.yaml 直下に指定")
    used = {"C", "E"}
    sections = []
    omitted = {}
    selected_codes = {}
    candidate_codes = {}
    additions = plan.get("additions", {})
    if not isinstance(additions, dict):
        raise ValueError("additions は全社または事業IDごとに指定")

    def defer(key, label):
        decision = plan.get("deferred", {}).get(key)
        if decision is None:
            decision = {"status": "判断保留", "reason": "採否の理由が未記録"}
        if (
            decision["status"] not in ("判断保留", "対象外", "見送り")
            or not decision["reason"].strip()
        ):
            raise ValueError(f"{key} の適用区分と理由を確認")
        omitted[key] = dict(label=label, **decision)

    def section(key, title, source, selected, model=None):
        lenses = indexed(source["lenses"], "code")
        owners = {}
        for lens in lenses.values():
            for k in lens["primary"]:
                if k in owners:
                    raise ValueError(f"主項目が重複 {k}")
                owners[k] = lens["code"]
        pool = indexed([b for s in source["sections"] for b in s["branches"]], "code")
        if owners.keys() != pool.keys():
            raise ValueError("観点と主項目が不一致")
        pool = {k: dict(b, lens=owners[k]) for k, b in pool.items()}
        if model:
            for qid, q in indexed(models[model]["checks"], "id").items():
                lens = lenses.get(q["lens"])
                if qid in pool or not lens or q["base"] not in lens["primary"] + lens["related"]:
                    raise ValueError(f"{qid} の所属または照合先が不正")
                pool[qid] = dict(q, title=q["path"])
        if not isinstance(selected, list) or len(set(selected)) != len(selected):
            raise ValueError(f"{key} の採用IDが重複または不正")
        # Only the selected subject gains these questions. Preserve the shared catalogue.
        selected = list(selected)
        extra = indexed(additions.get(key, []), "id")
        for qid, q in extra.items():
            if (
                qid in pool
                or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", qid)
                or q.get("lens") not in lenses
                or set(q) != {"id", "lens", "title", "question", "purpose", "request"}
                or not all(isinstance(v, str) and v.strip() for v in q.values())
            ):
                raise ValueError(f"{key}/{qid} の追加項目を確認")
            selected.append(qid)
            pool[qid] = q
        selected_codes[key] = set(selected)
        candidate_codes[key] = set(pool)
        for candidate, entry in pool.items():
            if candidate not in selected:
                defer(key + "/" + candidate, title + " ／ " + entry["title"])
        for lid, lens in lenses.items():
            if not any(pool[k]["lens"] == lid for k in selected if k in pool):
                defer(key + "/" + lid, title + " ／ " + lens["title"] + "（採用なし）")
        groups = {}
        for code in selected:
            if code not in pool:
                raise ValueError(f"{key} の選択対象外 {code}")
            q = pool[code]
            lens = q["lens"]
            groups.setdefault(lens, []).append(
                dict(
                    id=code,
                    applicability=q.get("applicability", ""),
                    base=q.get("base", code),
                    label=title + " ／ " + q["title"],
                    question=q["question"],
                    request=q["request"],
                    purpose=q["purpose"],
                    refs=[],
                    checked="未調査",
                    answer="未調査",
                )
            )
        branches = [
            dict(
                code=key + "." + l["code"],
                title=l["title"],
                checks=groups[l["code"]],
                group_only=True,
            )
            for l in source["lenses"]
            if l["code"] in groups
        ]
        emitted = [q["id"] for b in branches for q in b["checks"]]
        if sorted(emitted) != sorted(selected):
            raise ValueError(f"{key} の採用項目と展開結果が不一致")
        if not branches:
            raise ValueError(f"{key} の採用項目を指定")
        sections.append(dict(code=key, title=title, model=model, branches=branches))

    section("C", "全社", company, plan["company"])
    for unit in units:
        key, name, model = unit["id"], unit["title"], unit.get("model")
        if (
            not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", key)
            or key in used
            or not name.strip()
            or (model is not None and model not in models)
        ):
            raise ValueError(f"事業ID・名称・モデルを確認 {key}")
        used.add(key)
        section(key, name, business, unit["include"], model)
    if set(additions) - selected_codes.keys():
        raise ValueError("追加項目に不明な対象があります")
    for mid in sorted(models.keys() - {unit.get("model") for unit in units}):
        defer("model/" + mid, models[mid]["title"] + "（対象事業なし）")
    company_codes = {k for lens in company["lenses"] for k in lens["primary"]}
    with_outline = any("output" in lens for lens in company["lenses"])
    by_target = {s["code"]: [q for b in s["branches"] for q in b["checks"]] for s in sections}
    if with_outline:
        # Requests are often exported without the section heading.
        from collections import Counter
        repeated = Counter(q["question"] for key in by_target if key != "C" for q in by_target[key])
        for unit in units:
            for q in by_target[unit["id"]]:
                if repeated[q["question"]] > 1:
                    q["request"] = f'{unit["title"]}について、{q["request"]}（合算資料は対象範囲を明示）'
    for event in events["branches"]:
        linked = [
            u["id"] for u in units if not event.get("models") or u.get("model") in event["models"]
        ]
        specified = event.get("targets")
        cross = event["cross_checks"]
        if "targets" in event:
            if (not isinstance(specified, list) or not specified
                    or any(not isinstance(t, str) or t not in by_target for t in specified)
                    or len(set(specified)) != len(specified)
                    or (event.get("models") and not (set(specified) - {"C"}) <= set(linked))):
                raise ValueError(f"{event['code']} の対象事業と照合先を確認")
            linked = [t for t in specified if t != "C"]
        pairs = []
        for ref in cross:
            if "/" in ref:
                target, key = ref.split("/", 1)
                if not specified or target not in specified or key not in candidate_codes[target]:
                    raise ValueError(f"{event['code']} の対象事業と照合先を確認 {ref}")
                pairs.append((target, key))
            elif ref in company_codes:
                pairs.append(("C", ref))
            else:
                if specified and len(linked) > 1:
                    raise ValueError("複数事業の照合先は事業ID/問いIDで指定")
                pairs.extend((target, ref) for target in linked or ["?"])
        if (len(set(pairs)) != len(pairs)
                or (specified and set(specified) != {t for t, _ in pairs})):
            raise ValueError(f"{event['code']} の対象事業と照合先を確認")
        aspects = event.get("perspectives", [])
        allowed = events["perspectives"] + (events["transaction"] if event.get("transaction") else [])
        if (not isinstance(aspects, list) or any(x not in allowed for x in aspects)
                or len(set(aspects)) != len(aspects)):
            raise ValueError(f"{event['code']} の事象の観点を確認")
        links = {}
        for target, key in pairs:
            label = target + "/" + key
            if key in selected_codes.get(target, set()):
                links[label] = "採用"
                continue
            detail = [q["id"] for q in by_target.get(target, []) if q["base"] == key]
            links[label] = "未採用"
            if with_outline and detail:
                links[label] += "（詳細との対応を確認 " + "、".join(detail) + "）"
            defer(event["code"] + "/" + label,
                  event["title"] + " ／ 未採用の照合先 " + target + " " + key)
        if with_outline:
            event["links"] = links
    if set(plan.get("deferred", {})) - omitted.keys():
        raise ValueError("採用済みまたは不明の項目が保留一覧にあります")
    if events["branches"]:
        sections.append(
            dict(
                code="E",
                title=events.get("title", "個別事象"),
                branches=[
                    dict(
                        code="E." + b["code"],
                        **(dict(group=b["group"], links=b["links"],
                                perspectives=b.get("perspectives", [])) if with_outline else {}),
                        title=b["title"],
                        group_only=True,
                        cross_checks=b["cross_checks"],
                        models=b.get("models", []),
                        transaction=b.get("transaction", False),
                        checks=[
                            dict(
                                id=b["code"],
                                label=b["title"],
                                question=b["question"],
                                purpose=b["purpose"],
                                request=b["request"],
                                refs=[],
                                checked="未調査",
                                answer="未調査",
                            )
                        ],
                    )
                    for b in events["branches"]
                ],
            )
        )
    rules = plan.get("requirements", {})
    if not isinstance(rules, dict):
        raise ValueError("requirements は対象ID/問いIDごとに指定")
    questions = {
        section["code"] + "/" + q["id"]: q
        for section in sections for b in section["branches"] for q in b["checks"]
    }
    for key, rule in rules.items():
        if key not in questions:
            raise ValueError(f"根拠条件の対象が未採用または不明 {key}")
        evidence_parts(rule)
        questions[key]["requirements"] = rule
    info = {}
    if with_outline:
        from company_outline import outline
        info["design_digest"] = design_digest
        info["outline"] = outline(company, business, events, plan, sections, omitted)
    return (
        dict(
            **info,
            title=company["project"],
            as_of=company["as_of"],
            sections=sections,
            scoped=True,
            deferred=omitted,
        ),
        company["as_of"],
    )


def signature(tree):
    out = {"@scope": tree.get("deferred", {})}
    if "design_digest" in tree:
        out["@design"] = tree["design_digest"]
    for s in tree["sections"]:
        for b in s["branches"]:
            for q in [b, *b.get("checks", [])]:
                if q is b and b.get("group_only"):
                    continue
                key = b["code"] + "/" + ("@" if q is b else q["id"])
                if key in out:
                    raise ValueError(f"設計ID重複 {key}")
                out[key] = [
                    s["code"],
                    s["title"],
                    b["title"],
                    q.get("label"),
                    q.get("question"),
                    q.get("purpose"),
                    q.get("request"),
                    s.get("model"),
                    q.get("base"),
                    q.get("applicability"),
                    b.get("cross_checks"),
                    b.get("models"),
                    b.get("transaction"),
                ]
                if "links" in b:
                    out[key].extend([b["group"], b["links"], b["perspectives"]])
                if "requirements" in q:
                    out[key].append(q["requirements"])
    return out


def validate_plan(project, tree):
    path = Path(project) / "ssot" / "questions.yaml"
    if (
        not path.exists()
        and not tree.get("scoped")
        and not any(b.get("group_only") for s in tree["sections"] for b in s["branches"])
    ):
        return
    if not path.is_file():
        raise ValueError("採用した問いの一覧がありません")
    frozen = load_design(path)
    if frozen["source"] not in ("models", "design"):
        raise ValueError("採用範囲の出所が不正")
    expected = frozen["questions"]
    candidates = [signature(tree)]
    if frozen["source"] == "design":
        design, as_of = subjects(Path(project) / "design")
        if design["title"] != tree["title"] or str(as_of) != str(tree.get("as_of")):
            raise ValueError("設計の案件名または基準日が不一致")
        candidates.append(signature(design))
    for actual in candidates:
        diff = sorted(k for k in set(expected) | set(actual) if expected.get(k) != actual.get(k))
        if diff:
            raise ValueError("設計と実査の問いが不一致 " + "、".join(diff))
    if frozen["source"] == "models":
        return
    for s in tree["sections"]:
        for b in s["branches"]:
            for obj in (s, b, *b.get("checks", [])):
                if obj.get("exclude_reason"):
                    raise ValueError("採用範囲を変更する場合は設計を改訂 " + b["code"])
