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
