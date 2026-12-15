# /// script
# requires-python = ">=3.10"
# dependencies = ["PyYAML>=6,<7", "jsonschema[format]>=4.20,<5", "pymupdf>=1.24,<2"]
# ///
from functools import partial

from contract import (
    check_evidence,
    check_fk,
    cli,
    load_files,
    need,
    require_files,
    validate_pair,
    verify_gaps,
)


def domain(a, d, files, done):
    _, _, _, q = check_evidence(d)
    for link in a.get("page_links", []):
        need(
            a["web"]
            and (link["evidence_id"], link["evidence_revision"]) == (d["id"], d["revision"]),
            "VERSION",
            "Webの参照版",
        )
        check_fk([link["question_id"]], q, "page_links")
        need(q[link["question_id"]]["label"] == link["label"], "NAV", "Webの項目名")
    need(d["as_of"] == a["as_of"], "DATE", "基準日")
    need(a["analysis"] == d["analysis"], "TREE", "分析の種類が異なります")
    verify_gaps(a.get("gaps", []), q)
    if a["mode"] == "掲載先更新":
        need(
            a.get("prior") == d and a.get("page_links") and not a.get("gaps"),
            "VERSION",
            "掲載先更新は同版の台帳に限定します",
        )
    elif a.get("prior"):
        import re

        check_evidence(a["prior"])
        versions = [a["prior"]["revision"], d["revision"]]
        if all(re.fullmatch(r"r\d+", v) for v in versions):
            need(int(versions[0][1:]) < int(versions[1][1:]), "STALE", "調査の版が逆順です")
        need(
            d["id"] == a["prior"]["id"] and d["revision"] != a["prior"]["revision"],
            "VERSION",
            "調査の改訂には新版が必要",
        )
    if done and a["web"]:
        require_files(files, "html")
    if a["mode"] == "設計":
        need(all(q["coverage"] == "未調査" for q in d["questions"]), "DESIGN", "設計のみ")


pair = partial(validate_pair, domain)
load_pair = partial(load_files, pair)
if __name__ == "__main__":
    cli(load_pair)
