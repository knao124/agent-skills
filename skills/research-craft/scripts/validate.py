# /// script
# requires-python = ">=3.10"
# dependencies = ["PyYAML>=6,<7", "jsonschema[format]>=4.20,<5", "pymupdf>=1.24,<2","python-pptx>=1.0"]
# ///
from functools import partial

from contract import check_fk, cli, graph, index, load_files, need, validate_pair
from reconcile import verify_runs


def domain(a, d, files, done):
    runs = index(d["runs"])
    need(
        len({(r["output_id"], r["output_revision"]) for r in runs.values()}) == len(runs),
        "DUP_ID",
        "成果物IDと版が重複",
    )
    graph(runs, lambda r: [v["id"] for v in r["uses"]])
    check_fk(d["deliveries"], runs, "deliveries")
    for r in runs.values():
        if r.get("design_run_id"):
            check_fk([r["design_run_id"]], runs, f"{r['id']}.design_run_id")
            need(
                runs[r["design_run_id"]]["kind"] == "research",
                "DESIGN_REF",
                f"{r['id']} の design_run_id は research ランを指定してください",
            )
        for p in r["uses"]:
            need(p["revision"] == runs[p["id"]]["output_revision"], "STALE", r["id"])
    if done:
        for k in d["deliveries"]:
            stack = [k]
            seen = set()
            while stack:
                current = stack.pop()
                if current in seen:
                    continue
                seen.add(current)
                need(
                    runs[current]["review"] == "確認済" and runs[current]["state"] == "完了",
                    "STALE",
                    current,
                )
                did = runs[current].get("design_run_id")
                if did:
                    need(
                        runs[did]["review"] == "確認済" and runs[did]["state"] == "完了",
                        "DESIGN_REF",
                        f"{current} が参照する設計ラン {did} が完了・確認済ではありません",
                    )
                stack.extend(x["id"] for x in runs[current]["uses"])
        need(
            set(a["requested"]) == {runs[k]["kind"] for k in d["deliveries"]},
            "SCOPE",
            "納品対象が一致しない",
        )


pair = partial(validate_pair, domain, after=verify_runs)
load_pair = partial(load_files, pair)
if __name__ == "__main__":
    cli(load_pair)
