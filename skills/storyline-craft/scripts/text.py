# /// script
# dependencies = ["pyyaml","jsonschema"]
# ///
import sys
from pathlib import Path

from validate import load_pair

inp, out = [Path(p) for p in sys.argv[1:]]
a, b = load_pair(inp, out)
d = b["data"]
claims = {c["id"]: c for c in d["claims"]}
facts = {f["id"]: f for f in a["data"].get("evidence", {}).get("facts", [])}
s = ["# " + d["audience"] + "への説明案", d["purpose"]]
if b["example"]:
    s.insert(1, "架空の例です。実際の採用や承認を示すものではありません。")
s.append("## 口頭練習")
s.extend(claims[k]["statement"] + "　" + " ".join(claims[k]["limits"]) for k in d["order"])
for k in d["order"]:
    c = claims[k]
    if c["decision"] not in ("採用", "検討中"):
        raise ValueError("採否")
    s += [
        "## " + c["statement"],
        c["owner"] + "の見解　／　" + c["decision"] + "　／　" + c["basis"],
    ]
    for f in c["fact_ids"]:
        x = facts[f]
        s.append("- " + x["period"] + "の" + x["metric"] + "は" + x["value"] + "。")
    if c.get("citation"):
        s.append(c["citation"])
    s += [
        "### 考えられる反論",
        c["counterargument"],
        "### 説明に添える条件",
        *c["limits"],
        "### 見直しの条件",
        c["revise_if"],
    ]
if d["gaps"]:
    s += ["## 確認が残る点"] + [
        g["question"] + "　" + g["purpose"] + "　" + g["request"] for g in d["gaps"]
    ]
for c in d["claims"]:
    if c["id"] not in d["order"]:
        s += [
            "## 説明から除いた主張",
            c["statement"] + "　" + c["owner"] + "  ／  " + c["decision"],
            c["reason"],
            "見直す条件は次のとおり。" + c["revise_if"],
        ]
target = out.parent / next(f["path"] for f in b["files"] if f["format"] == "md")
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text("\n\n".join(s) + "\n")
