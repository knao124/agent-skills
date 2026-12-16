# /// script
# requires-python = ">=3.10"
# dependencies = ["PyYAML>=6,<7", "jsonschema[format]>=4.20,<5", "pymupdf>=1.24,<2","python-pptx>=1.0"]
# ///
from functools import partial

from contract import (
    check_evidence,
    check_fk,
    check_story,
    check_visual,
    cli,
    load_files,
    need,
    ordered,
    protected,
    require_files,
    validate_pair,
)


def domain(a, d, files, done):
    need(("story" in a) != ("story" in d), "STORY", "原稿から直接作ったときだけ説明案を付ける")
    st = a.get("story") or d["story"]
    need(
        a["audience"] == st["audience"] and a["purpose"] == st["purpose"],
        "AUDIENCE",
        "聞き手と目的",
    )
    need(
        not ("evidence" in d and ("evidence" in a or "story" in a)),
        "EVIDENCE",
        "原稿から起こした根拠だけを出力に添付します",
    )
    evidence = a.get("evidence") or d.get("evidence")
    look = check_evidence(evidence) if evidence else None
    cs = check_story(st, evidence)
    pages = d["pages"]
    ordered(pages)
    used = []
    withdrawn = {c["statement"] for c in cs.values() if c["decision"] in ("保留", "撤回")}
    if done or a.get("approved_pages"):
        protected(a, pages)
    for p in pages:
        if a["stage"] == "本編" and done:
            need(
                not withdrawn.intersection([p["title"], p["message"], *p["bullets"]]),
                "WITHDRAWN",
                "撤回した主張が本文にあります",
            )
        check_visual(p["visual"], look)
        if p["role"] == "表紙":
            need(p["page"] == 1, "ORDER", "表紙は1ページ目のみ指定できます")
            need(not p.get("claim_ids"), "CLAIM", "表紙に claim_ids は指定できません")
            continue
        check_fk(p["claim_ids"], cs, p["page"])
        need(len(p["claim_ids"]) == 1, "CLAIM", "1枚1主張")
        need(
            set(p["visual"].get("series", [])) <= set(cs[p["claim_ids"][0]]["fact_ids"]),
            "SERIES",
            "主張の根拠にない系列",
        )
        for k in p["claim_ids"]:
            c = cs[k]
            need(k in st["order"], "WITHDRAWN", k)
            if a["stage"] == "本編" and done:
                need(c["decision"] == "採用", "APPROVAL", k)
                if c["basis"] == "事実":
                    need(p["citations"], "CITATION", k)
            need(set(c["limits"]) <= set(p["caveats"]), "CAVEAT", k)
            if not used or used[-1] != k:
                used.append(k)
    if a["stage"] == "本編" and done:
        need(used == st["order"], "ORDER", "説明順")
        need(not d["issues"], "ISSUE", "修正が残る")
    if a["stage"] != "構成案" and done:
        require_files(files, "pptx", "pdf")


pair = partial(validate_pair, domain)
load_pair = partial(load_files, pair)
if __name__ == "__main__":
    cli(load_pair)
