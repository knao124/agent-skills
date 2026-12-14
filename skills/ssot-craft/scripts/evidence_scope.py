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
