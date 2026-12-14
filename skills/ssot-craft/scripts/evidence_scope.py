"""Aggregate answers, never the number of documents or slides."""


def coverage(states):
    valid = {"確認済", "一部確認", "未確認", "未調査", "対象外"}
    states = set(states)
    if not states or not states <= valid:
        raise ValueError(f"確認状態が不正: {states}")
    states.discard("対象外")
    if not states:
        return "対象外"
    if states == {"確認済"}:
        return "確認済"
    if states & {"確認済", "一部確認"}:
        return "一部確認"
    return "未確認" if "未確認" in states else "未調査"


def dimensions(values):
    return isinstance(values, dict) and all(
        isinstance(x, str) and x and x == x.strip()
        for pair in values.items() for x in pair
    )


def evidence_parts(rule):
    """Return disjoint requirements. A record must not fill two slots by accident."""
    if not isinstance(rule, dict) or set(rule) - {"fixed", "parts"}:
        raise ValueError("根拠条件は fixed と parts で指定")
    fixed, parts = rule.get("fixed", {}), rule.get("parts", {})
    if not dimensions(fixed) or not isinstance(parts, dict) or not (parts or fixed):
        raise ValueError("空の根拠条件または条件の型を確認")
    result = {}
    for name, values in (parts or {"回答": {}}).items():
        if (not isinstance(name, str) or not name.strip() or not dimensions(values)
                or (parts and not values) or fixed.keys() & values.keys()):
            raise ValueError("内訳名、条件の空欄、固定条件との重複を確認")
        current = {**fixed, **values}
        for other in result.values():
            if all(current[k] == other[k] for k in current.keys() & other.keys()):
                raise ValueError("同じ根拠が複数の内訳に該当します。区別する軸を指定")
        result[name] = current
    return result


def check_attributes(key, rows, expected):
    # Only scope-preserving calculations can directly establish a scoped answer.
    pending, seen = [key], set()
    while pending:
        ref = pending.pop()
        if ref in seen:
            continue
        seen.add(ref)
        row = rows[ref]
        attrs = row.get("dimensions", {})
        if (row["epistemic"] not in ("fact", "calculation") or not dimensions(attrs)
                or not expected.items() <= attrs.items()):
            raise ValueError(f"{ref} の算出入力と根拠条件が不一致または未記入")
        for attr in attrs.keys() & row.keys():
            if attrs[attr] != str(row[attr]):
                raise ValueError(f"{ref} の {attr} が台帳の属性と矛盾")
        if row["epistemic"] == "calculation":
            if not row.get("input_refs"):
                raise ValueError(f"{ref} の算出入力がありません")
            pending.extend(row["input_refs"])


def match_evidence(rule, refs, rows):
    parts = evidence_parts(rule)
    found = {name: [] for name in parts}
    for key in refs:
        row = rows[key]
        attrs = row.get("dimensions", {})
        if row["epistemic"] not in ("fact", "calculation") or not dimensions(attrs):
            raise ValueError(f"{key} は検証済みの直接根拠として使えません")
        for name, expected in parts.items():
            if expected.items() <= attrs.items():
                check_attributes(key, rows, expected)
                found[name].append(key)
                break
        else:
            raise ValueError(f"{key} の属性が根拠条件と不一致または未記入。参考資料は refs から除く")
    return found


def divergent_parts(matched, rows):
    """Flag distinct claims. A slot represents one observation, not a source."""
    def fingerprint(row):
        value = row.get("number")
        if value is None:
            value = str(row.get("value", "")).strip()
        return (str(value), str(row.get("value","")).strip(), row.get("subject"), row.get("unit"), str(row.get("as_of", "")),
                tuple(sorted(row["dimensions"].items())))
    return [name for name, ids in matched.items()
            if len({fingerprint(rows[key]) for key in ids}) > 1]


def audit_questions(branch, rows, active, separate, state, owners):
    """Inventory legacy direct responses as well as checks without upgrading either."""
    code = branch["code"]
    audit = []
    checks = branch.get("checks", [])
    entries = [(q["id"], q, q.get("refs", [])) for q in checks if not q.get("exclude_reason")]
    repeated = (branch.get("checked") == "未調査"
                and not any(k in branch for k in ("answer","refs","requirements","missing","conflict"))
                and any(q.get("question") == branch.get("question")
                        and q.get("checked") == "未調査" and not q.get("exclude_reason") for q in checks))
    previous = branch.get("review")
    legacy = previous.get("refs", []) if isinstance(previous, dict) else []
    if legacy and "requirements" in branch and "refs" not in branch:
        raise ValueError(f"{code} の旧回答を照合し、主な問いの refs を指定してください")
    if legacy and (branch.get("group_only") or ("refs" in branch and branch["refs"] != legacy)):
        raise ValueError(f"{code} の旧回答と直接根拠を照合してください")
    if not branch.get("group_only") and (legacy or ((separate or not checks) and not repeated)):
        entries.insert(0, ("@", branch, branch.get("refs", legacy)))
    if len({name for name, _, _ in entries}) != len(entries):
        raise ValueError(f"{code} の問いIDが重複")
    for name, q, refs in entries:
        if not isinstance(refs, list) or any(not isinstance(k, str) or k not in active for k in refs):
            raise ValueError(f"{code} の根拠に採用外の記録があります")
        candidates = [k for k in rows if owners.get(k) == code and k in active
                      and rows[k]["epistemic"] in ("fact","calculation")
                      ] if name == "@" and not separate and not refs else []
        foreign = [k for k in refs if owners.get(k) != code]
        defined = "requirements" in q
        if defined and foreign:
            raise ValueError(f"{code} の直接根拠が分類外")
        status = "条件未設定"
        if defined:
            matched = match_evidence(q["requirements"], refs, rows)
            status = ("要照合" if divergent_parts(matched, rows) or q.get("conflict")
                      else "内訳不足" if not all(matched.values()) else "条件一致")
        audit.append(dict(key=code + "/" + name, status=status, refs=refs, candidates=candidates, other_branch=foreign,
                          missing_subject=[k for k in refs + candidates if not rows[k].get("subject")],
                          missing_dimensions=[k for k in refs + candidates if not rows[k].get("dimensions")],
                          needs_review=not defined and (bool(refs or candidates) or (
                              name == "@" and not separate and state in ("確認済", "一部確認")))))
    return audit


def annotated_rows(rows, annotations, active):
    """Use reviewed attributes for old evidence without changing the source ledger."""
    if not isinstance(annotations, dict) or not annotations.keys() <= active:
        raise ValueError("原典の再照合は採用したIDに限定")
    result = rows.copy()
    for key, record in annotations.items():
        if not isinstance(record, dict) or set(record) - {"subject", "dimensions", "checked"}:
            raise ValueError(f"{key} の再照合項目が不正")
        checked = record.get("checked")
        if not isinstance(checked, str) or not checked.strip() or checked.strip() == "未調査":
            raise ValueError(f"{key} の原典の再照合記録が必要")
        row = rows[key].copy()
        if "subject" in record:
            target = record["subject"]
            if not isinstance(target, str) or not target.strip() or row.get("subject", target) != target:
                raise ValueError(f"{key} の対象IDが不正または上書き")
            row["subject"] = target
        extra = record.get("dimensions", {})
        if not dimensions(extra) or not (extra or "subject" in record):
            raise ValueError(f"{key} の再照合属性が不正")
        original = row.get("dimensions", {})
        if not dimensions(original) or any(original.get(k, v) != v for k, v in extra.items()):
            raise ValueError(f"{key} の元属性は上書きできません")
        row["dimensions"] = {**original, **extra}
        result[key] = row
    return result
