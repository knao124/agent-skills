# /// script
# requires-python = ">=3.10"
# dependencies = ["PyYAML>=6,<7", "jsonschema[format]>=4.20,<5", "pymupdf>=1.24,<2","python-pptx>=1.0"]
# ///
from functools import partial

from contract import (
    check_evidence,
    check_fk,
    check_visual,
    cli,
    index,
    load_files,
    need,
    ordered,
    protected,
    require_files,
    validate_pair,
)


def domain(a, d, files, done):
    need(
        ("evidence" in a) != ("evidence" in d),
        "EVIDENCE",
        "入力に根拠がない場合だけ対象一覧を出力に付ける",
    )
    e = a.get("evidence") or d["evidence"]
    source, branches, facts, questions = look = check_evidence(e)
    pages = d["pages"]
    ordered(pages)
    from financial import verify_financials

    verify_financials(d, facts)
    if done or a.get("approved_pages"):
        protected(a, pages)
    if done and a["stage"] != "構成案":
        require_files(files, "pptx", "pdf", "md")
    gaps = index(d["gaps"], "question_id")
    check_fk(gaps, questions, "gaps")
    unknown = {k for k, v in questions.items() if v["coverage"] != "確認済"}
    need(unknown == set(gaps), "GAP", "未解決の問いが一致しない")
    for key, g in gaps.items():
        need(
            all(
                g[k] == questions[key][k]
                for k in ("question", "purpose", "period", "request", "checked")
            ),
            "GAP",
            key,
        )
    seen = set()
    body = set()
    targets = set()
    issues = set()
    covered = set()
    excerpts = set()
    nav = set()
    check_fk(a.get("important_sources", []), source, "important_sources")
    for p in pages:
        num = p["page"]
        branch = p["branch_id"]
        v = p["visual"]
        check_fk([branch], branches, num)
        check_visual(v, look)
        if "source_id" in v:
            excerpts.add(v["source_id"])
        if p["role"] == "目次":
            need(
                not any(x in p for x in ["question_ids", "fact_ids", "badge", "position"]),
                "NAV",
                "目次に本文用データ",
            )
            nav.add(branch)
            need(
                len(p["links"]) <= 14 and len({x["page"] for x in p["links"]}) == len(p["links"]),
                "NAV",
                "目次は14件ずつに分割してください",
            )
            for link in p["links"]:
                dest = link["page"]
                need(
                    dest <= len(pages)
                    and pages[dest - 1]["title"] == link["label"]
                    and pages[dest - 1]["role"] != "目次",
                    "NAV",
                    str(num),
                )
                if pages[dest - 1]["branch_id"] == branch:
                    targets.add(dest)
            continue
        need("links" not in p, "NAV", "本文に目次用リンク")
        need(branch in nav, "NAV", "分類の冒頭に目次がない")
        body.add(num)
        nums = [p2["page"] for p2 in pages if p2["role"] != "目次" and p2["branch_id"] == branch]
        need(p["position"] == f"{nums.index(num) + 1}/{len(nums)}", "POSITION", str(num))
        check_fk(p["question_ids"], questions, num)
        check_fk(p["fact_ids"], facts, num)
        need(
            any(questions[k]["branch_id"] == branch for k in p["question_ids"]), "BRANCH", str(num)
        )
        need(set(v.get("series", [])) <= set(p["fact_ids"]), "SERIES", str(num))
        allowed = {
            f
            for q in p["question_ids"]
            for group in ("refs", "counter_refs", "context")
            for f in questions[q][group]
        }
        need(set(p["fact_ids"]) <= allowed, "PAGE_EVIDENCE", f"p.{num} 問いに属さない記録")
        if p["role"] == "事実":
            need(all(facts[k]["status"] == "事実" for k in p["fact_ids"]), "UNVERIFIED", str(num))
        if p["role"] == "未検証":
            need(all(facts[k]["status"] == "未検証" for k in p["fact_ids"]), "UNVERIFIED", str(num))
        if p["role"] == "疑問":
            issues.update(p["question_ids"])
        covered.update(p["question_ids"])
        seen.update(p["fact_ids"])
    need(body == targets and set(branches) == nav, "NAV", "目次から到達できない本文または分類")
    need(issues == unknown, "GAP", "疑問ページの欠落")
    if done:
        need(set(a.get("important_sources", [])) <= excerpts, "EXCERPT", "必須の原文がない")
    omitted = index(d.get("omissions", []))
    need(
        set(omitted) == set(facts) - seen and (not omitted or a["scope"] == "要点"),
        "COVERAGE",
        "元の記録と掲載先が一致しない",
    )
    if a["scope"] == "全件":
        need(set(questions) == covered, "COVERAGE", "未掲載の問い")
        need(
            set(questions) == set(e["reading_order"]), "READING_ORDER", "全件の読む順から落ちた問い"
        )


pair = partial(validate_pair, domain)
load_pair = partial(load_files, pair)
if __name__ == "__main__":
    cli(load_pair)
