# /// script
# dependencies = ["pyyaml", "jsonschema"]
# ///
"""要求IDと検証記録を改訂前後で照合する。"""

import sys
from pathlib import Path

from contract import local, read


def check(old, new, root):
    errors = []
    if not isinstance(old, dict) or not old or not isinstance(new, dict):
        return ["要求一覧が空か形式が違います"]
    for key in old.keys() | new.keys():
        if key not in new:
            errors.append(f"{key} 要求の脱落")
            continue
        row = new[key]
        if not isinstance(row, dict):
            errors.append(f"{key} 記録の欠落")
            continue
        for field in (
            "request",
            "owner",
            "deliverable",
            "acceptance",
            "decision",
            "reason",
            "status",
            "evidence",
        ):
            if not isinstance(row.get(field), str) or not row[field].strip():
                errors.append(f"{key} {field} が空")
        if row.get("decision") not in ("維持", "変更", "保留", "対象外", "追加"):
            errors.append(f"{key} 判断区分")
        if (key not in old) != (row.get("decision") == "追加"):
            errors.append(f"{key} 追加区分")
        if row.get("decision") == "維持" and key in old:
            for field in ("request", "owner", "method", "deliverable", "acceptance"):
                if row.get(field) != old[key].get(field):
                    errors.append(f"{key} 維持項目の変更 {field}")
        if row.get("status") not in ("確認済", "例で確認", "一部", "不足", "未検証"):
            errors.append(f"{key} 検証区分")
        if isinstance(row.get("evidence"), str) and row.get("status") != "未検証":
            path = local(root, row["evidence"])
            if not path.is_file() or not path.stat().st_size:
                errors.append(f"{key} 確認資料がない")
    return sorted(errors)


if __name__ == "__main__":
    old, new = map(Path, sys.argv[1:])
    errors = check(read(old), read(new), new.resolve().parent)
    if errors:
        sys.exit("\n".join(errors))
    print("OK 要求の引き継ぎ欄と根拠ファイルを確認しました。")
