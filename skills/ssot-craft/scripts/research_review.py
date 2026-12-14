"""Check recorded work before handoff. Never infer semantic quality from counts."""

import hashlib
import json
from collections import Counter
from pathlib import Path

from company_scope import load_design as load_yaml


def digest(value):
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(data.encode()).hexdigest()


def index(rows, key):
    result = {}
    for row in rows:
        code = row[key]
        if not isinstance(code, str) or not code.strip() or code in result:
            raise ValueError(f"{key} が空欄または重複")
        result[code] = row
    return result


def snapshot(doc):
    return {key: digest(row) for key, row in index(doc["facts"], "id").items()}


def check_review(tree, doc, previous, frozen, review):
    current = snapshot(doc)
    current_rows = index(doc["facts"], "id")
    prior = index(previous["facts"], "id")
    selected = index(tree.get("selection", []), "id")
    decisions = index(review.get("migration", []), "id")
    groups = index(review.get("boundaries", []), "code")
    issues = []

    def written(row, key):
        return isinstance(row.get(key), str) and bool(row[key].strip())

    def issue(message):
        issues.append(message)

    undecided = [
        key for key, row in tree.get("deferred", {}).items()
        if not written(row, "reason") or row["reason"].strip() == "採否の理由が未記録"
    ]
    reasons = review.get("deferred_reasons", {})
    if not isinstance(reasons, dict):
        issue("deferred_reasons は候補IDと理由の対応で指定")
        reasons = {}
    for key in reasons:
        if key not in undecided or not written(reasons, key) or reasons[key].strip() == "採否の理由が未記録":
            issue(f"補足理由の対象または記載が不正 {key}")
    remaining = [key for key in undecided if key not in reasons]
    if remaining:
        issue("採否の理由が未記録 " + "、".join(remaining))
    if tree.get("scoped"):
        from company_scope import signature
        if tree.get("question_digest") != digest(signature(tree)):
            issue("採用した問いが設計時と異なる")
    if frozen is None:
        issue("収集時の台帳記録がない")
    elif frozen != current:
        issue("収集時の台帳と現在の記録が不一致。分類の上書きや更新内容を点検")
    if "selection" not in tree:
        issue("採用IDを selection に明記")
    if not selected.keys() <= current.keys():
        issue("採用IDに台帳外の参照")
    if not decisions.keys() <= prior.keys():
        issue("旧台帳にない移行元ID")
    sections = {s["code"] for s in tree["sections"] if not s.get("exclude_reason")}
    if groups.keys() != sections:
        issue("対象分野と分岐の検討記録が不一致")
    for code, group in groups.items():
        if not all(written(group, k) for k in ("axis", "split", "keep")) or (
            group["split"].strip() == group["keep"].strip()
        ):
            issue(f"{code} の分解軸、分ける例、分けない例を確認")

    # Unchanged IDs are carried forward automatically. Renames require a mapping.
    migration = {}
    for key, row in prior.items():
        decision = decisions.get(key, {})
        if key in current and current[key] == digest(row) and key not in decisions:
            migration[key] = {"status": "継続", "refs": [key]}
            continue
        refs = decision.get("refs", [])
        if not isinstance(refs, list) or not all(isinstance(r, str) for r in refs):
            raise ValueError("移行先 refs はIDの配列")
        status = decision.get("status")
        valid = written(decision, "reason") and (
            (status == "移行" and refs and set(refs) <= current.keys())
            or (status == "調査範囲外" and not refs and key not in selected)
        )
        if key in selected and key not in refs:
            valid = False
        if row.get("restricted") and any(
            not current_rows.get(r, {}).get("restricted") for r in refs
        ):
            valid = False
        migration[key] = decision if valid else {"status": "未分類"}
    counts = Counter(entry["status"] for entry in migration.values())
    if counts["未分類"]:
        issue(f"旧記録の未分類 {counts['未分類']}件")
    for key in ("reviewer", "gaps", "counterevidence", "resolution"):
        if not written(review, key):
            issue(f"独立レビューの {key} が未記録")
    if review.get("open_findings") != []:
        issue("未解決の設計指摘が残るか、対応結果が未記録")
    stamp = digest(
        [tree, doc, previous, {k: v for k, v in review.items() if k != "revision"}]
    )
    if review.get("revision") != stamp:
        issue("レビュー対象の版が未確定または変更済み")
    return {
        "revision": stamp,
        "deferred_reasons": reasons,
        "issues": issues,
        "migration": migration,
        "counts": {
            "previous": len(prior),
            "unresolved": counts["未分類"],
            "collected": len(current),
            "selected": len(selected),
            "unused": len(current.keys() - selected.keys()),
        },
        "selected": {k: v["branch"] for k, v in selected.items()},
        "unused": sorted(current.keys() - selected.keys()),
    }


def handoff(project: Path, tree, doc, previous_file, register):
    root = project / "ssot"
    previous = load_yaml(previous_file) if previous_file else {"facts": []}
    review = load_yaml(root / "review.yaml") if (root / "review.yaml").exists() else {}
    if previous_file and previous_file.resolve() == (root / "facts.yaml").resolve():
        raise ValueError("比較元には現在の台帳とは別の旧台帳を指定")
    if not previous_file and review.get("new_project") is not True:
        raise ValueError(
            "再構築時は --previous で旧台帳を指定。新規案件だけ new_project: true"
        )
    frozen = root / "collection.json"
    report = check_review(
        tree,
        doc,
        previous,
        json.loads(frozen.read_text()) if frozen.exists() else None,
        review,
    )
    # Keep the crosswalk with the private ledger, outside distributable views.
    print(report["counts"])
    pending = [q["key"] for s in register["sections"] for b in s["branches"]
               for q in b["evidence_audit"] if q["needs_review"]]
    notes = review.get("evidence_review", {})
    if not isinstance(notes, dict) or set(notes) - set(pending):
        report["issues"].append("evidence_review の対象を確認")
    else:
        missing = [key for key in pending if not isinstance(notes.get(key), str) or not notes[key].strip()]
        if missing:
            report["issues"].append("条件未設定の回答に独立照合の記録が必要 " + "、".join(missing))
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if report["issues"]:
        (root / "review_result.json").write_text(text, encoding="utf-8")
        raise SystemExit("\n".join(report["issues"]))
    return text
