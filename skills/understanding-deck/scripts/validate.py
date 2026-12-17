# /// script
# requires-python = ">=3.10"
# dependencies = ["PyYAML>=6,<7", "jsonschema[format]>=4.20,<5", "pymupdf>=1.24,<2","python-pptx>=1.0"]
# ///
import re
import sys
from collections import defaultdict
from functools import partial

from contract import (
    branch_children_map,
    branch_descendants,
    check_evidence,
    check_fk,
    check_visual,
    cli,
    current_schema_version,
    evidence_warnings,
    index,
    load_files,
    local,
    need,
    ordered,
    protected,
    require_files,
    validate_pair,
)
from paginate import expected_reading_order


_QUIET_LINT = False


def _check_markdown_tables(md_text: str) -> None:
    """Verify every Markdown pipe-table block has consistent unescaped column counts."""
    expected_cols: int | None = None
    in_table = False
    for lineno, raw in enumerate(md_text.splitlines(), 1):
        s = raw.strip()
        if s.startswith("|"):
            need(
                s.endswith("|"),
                "MARKDOWN",
                f"understanding.md {lineno}行目のMarkdown表行が「|」で閉じていません（セル内改行未エスケープの疑い）",
            )
            cols = len(re.findall(r"(?<!\\)(?:\\\\)*\|", s)) - 1
            if not in_table:
                expected_cols = cols
                in_table = True
            else:
                need(
                    cols == expected_cols,
                    "MARKDOWN",
                    f"understanding.md {lineno}行目のMarkdown表列数({cols})がヘッダ({expected_cols})と一致しません",
                )
        else:
            in_table = False
            expected_cols = None


def domain(a, d, files, done):
    need(
        ("evidence" in a) != ("evidence" in d),
        "EVIDENCE",
        "入力に根拠がない場合だけ対象一覧を出力に付ける",
    )
    e = a.get("evidence") or d["evidence"]
    source, branches, facts, questions = look = check_evidence(e)
    for w in evidence_warnings(e):
        print(f"WARN  {w}", file=sys.stderr)
    pages = d["pages"]
    ordered(pages)
    from financial import should_verify_financials, verify_financials

    if should_verify_financials(e, d):
        verify_financials(d, facts)
    from pptx_lint import editorial_text_integrity_issues, headline_chart_issues, prose_number_issues

    is_v2_ev = current_schema_version() == "2.0" or any(
        k in e for k in ("domain_pack", "orientation", "scope_decisions", "cross_links")
    )
    for iss in editorial_text_integrity_issues(pages, evidence=e, gaps=d.get("gaps")):
        if iss.severity == "FAIL":
            need(False, "TEXT_INTEGRITY", f"[{iss.rule}] p.{iss.slide}: {iss.message}")
    for iss in prose_number_issues(pages, facts, questions, evidence=e, strict_bullets=is_v2_ev):
        if iss.severity == "FAIL":
            need(False, "FACT_TRACE", f"[{iss.rule}] p.{iss.slide}: {iss.message}")
        elif not _QUIET_LINT:
            print(f"WARN  [{iss.rule}] p.{iss.slide}: {iss.message}", file=sys.stderr)
    if not _QUIET_LINT:
        for iss in headline_chart_issues(pages, facts):
            print(f"WARN  [{iss.rule}] p.{iss.slide}: {iss.message}", file=sys.stderr)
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
    children_map = branch_children_map(e["branches"])
    first_nav = {}
    body_by_branch = defaultdict(list)
    for p in pages:
        if p["role"] == "表紙":
            continue
        if p["role"] == "目次":
            first_nav.setdefault(p["branch_id"], p["page"])
        else:
            body_by_branch[p["branch_id"]].append(p["page"])
    nav_branches = set(first_nav)

    seen = set()
    body = set()
    targets = set()
    child_targets = defaultdict(set)
    child_branches_linked = defaultdict(set)
    issues = set()
    covered = set()
    excerpts = set()
    nav = set()
    check_fk(a.get("important_sources", []), source, "important_sources")
    for p in pages:
        num = p["page"]
        v = p["visual"]
        check_visual(v, look)
        if p.get("emphasis"):
            need(
                p["role"] not in ("表紙", "目次"),
                "EMPHASIS",
                f"p.{num} 表紙・目次には emphasis を指定できません",
            )
            seen_em = set()
            spans = []
            for em in p["emphasis"]:
                et = em["text"]
                idx_em = p["message"].find(et)
                need(idx_em >= 0, "EMPHASIS", f"p.{num} 強調語「{et}」が message に含まれません")
                need(et not in seen_em, "EMPHASIS", f"p.{num} 強調語「{et}」が重複しています")
                seen_em.add(et)
                spans.append((idx_em, idx_em + len(et), et))
            spans.sort(key=lambda t: (t[0], -t[1]))
            for prev, curr in zip(spans, spans[1:]):
                need(
                    prev[1] <= curr[0],
                    "EMPHASIS",
                    f"p.{num} 強調語「{prev[2]}」と「{curr[2]}」が重なっています",
                )
        if "source_id" in v:
            excerpts.add(v["source_id"])
        if p["role"] == "表紙":
            need(num == 1, "NAV", "表紙は1ページ目のみ指定できます")
            need(
                not any(
                    x in p
                    for x in ("links", "question_ids", "fact_ids", "badge", "position")
                ),
                "NAV",
                "表紙に目次・本文用データを含められません",
            )
            continue
        branch = p["branch_id"]
        check_fk([branch], branches, num)
        if p["role"] == "目次":
            need(
                not any(
                    x in p
                    for x in ["question_ids", "fact_ids", "badge", "position", "tier_rollup"]
                ),
                "NAV",
                "目次に本文用データ",
            )
            nav.add(branch)
            need(
                len({x["page"] for x in p["links"]}) == len(p["links"]),
                "NAV",
                "目次に重複リンクがあります",
            )
            own_links = 0
            ref_links = 0
            for link in p["links"]:
                dest = link["page"]
                need(1 <= dest <= len(pages), "NAV", str(num))
                target = pages[dest - 1]
                need(target["role"] != "表紙", "NAV", str(num))
                need(target["title"] == link["label"], "NAV", str(num))
                if link.get("target_role"):
                    need(link["target_role"] == target["role"], "NAV", str(num))
                if target["role"] == "目次":
                    need(
                        branches[target["branch_id"]].get("parent_id") == branch,
                        "NAV",
                        f"p.{num} 目次リンクは直下子分類の目次のみ許可されます",
                    )
                    child_targets[branch].add(dest)
                    child_branches_linked[branch].add(target["branch_id"])
                    own_links += 1
                elif target["branch_id"] == branch:
                    targets.add(dest)
                    own_links += 1
                elif (
                    branches[target["branch_id"]].get("parent_id") == branch
                    and target["branch_id"] not in nav_branches
                ):
                    targets.add(dest)
                    child_branches_linked[branch].add(target["branch_id"])
                    own_links += 1
                else:
                    ref_links += 1
            max_refs = (6 if 1 <= own_links <= 4 else 4) if own_links > 0 else 14
            need(
                own_links <= 14 and ref_links <= max_refs,
                "NAV",
                "目次は14件ずつに分割してください（参照欄は最大4〜6件）",
            )
            continue
        need("links" not in p, "NAV", "本文に目次用リンク")
        parent_bid = branches[branch].get("parent_id")
        need(
            branch in nav or (parent_bid is not None and parent_bid in nav),
            "NAV",
            "分類の冒頭に目次がない",
        )
        body.add(num)
        nums = body_by_branch[branch]
        need(p["position"] == f"{nums.index(num) + 1}/{len(nums)}", "POSITION", str(num))
        check_fk(p["question_ids"], questions, num)
        check_fk(p["fact_ids"], facts, num)
        if p.get("tier_rollup"):
            desc_set = set(branch_descendants(branch, children_map))
            need(
                any(questions[k]["branch_id"] in desc_set for k in p["question_ids"]),
                "BRANCH",
                str(num),
            )
        else:
            need(
                any(questions[k]["branch_id"] == branch for k in p["question_ids"]),
                "BRANCH",
                str(num),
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

    # Determine active branches (supporting scope=要点 pruning and cross-branch tier_rollup)
    q_by_branch = defaultdict(list)
    for qid, q in questions.items():
        q_by_branch[q["branch_id"]].append(qid)
    rollup_qs = {
        qid
        for p in pages
        if p.get("tier_rollup")
        for qid in p.get("question_ids", [])
    }
    if a["scope"] == "要点":
        active_branches = set()
        for bid in branches:
            desc = set(branch_descendants(bid, children_map))
            if any(body_by_branch[db] for db in desc):
                active_branches.add(bid)
        active_branches |= nav
    else:
        active_branches = set(branches)
        pruned = {
            bid
            for bid in branches
            if not children_map.get(bid)
            and not body_by_branch[bid]
            and bid not in nav
            and q_by_branch[bid]
            and all(qid in rollup_qs for qid in q_by_branch[bid])
        }
        if pruned:
            active_branches -= pruned
            changed = True
            while changed:
                changed = False
                for bid in list(active_branches):
                    desc = set(branch_descendants(bid, children_map)) & active_branches
                    if (
                        not body_by_branch[bid]
                        and bid not in nav
                        and desc == {bid}
                        and children_map.get(bid)
                    ):
                        active_branches.remove(bid)
                        changed = True

    need(body == targets and nav <= active_branches, "NAV", "目次から到達できない本文または分類")
    for bid in active_branches:
        active_children = [cid for cid in children_map.get(bid, []) if cid in active_branches]
        if not body_by_branch[bid] and active_children:
            need(bid in nav, "NAV", f"コンテナ分類 {bid} に目次がありません")
            for cid in active_children:
                if cid in nav:
                    need(
                        first_nav[cid] in child_targets[bid],
                        "NAV",
                        f"コンテナ分類 {bid} の目次に直下子分類 {cid} へのリンクが不足",
                    )
                else:
                    need(
                        cid in child_branches_linked[bid],
                        "NAV",
                        f"コンテナ分類 {bid} の目次に直下葉分類 {cid} の本文リンクが不足",
                    )
        else:
            parent_bid = branches[bid].get("parent_id")
            need(
                bid in nav
                or (
                    parent_bid is not None
                    and parent_bid in nav
                    and bool(body_by_branch[bid])
                ),
                "NAV",
                f"分類 {bid} が目次から到達できません",
            )

    if a["scope"] == "全件":
        need(issues == unknown, "GAP", "疑問ページの欠落")
    else:
        need(issues <= unknown, "GAP", "疑問ページの対象が不正")
    if done:
        need(set(a.get("important_sources", [])) <= excerpts, "EXCERPT", "必須の原文がない")

    ver = current_schema_version()
    is_v2 = ver == "2.0" or any(
        k in e for k in ("domain_pack", "orientation", "scope_decisions", "cross_links")
    )
    omitted = index(d.get("omissions", []))
    if is_v2:
        question_facts = {
            fid
            for q in questions.values()
            for group in ("refs", "counter_refs", "context")
            for fid in q[group]
        }
        required_facts = set(facts) & question_facts
    else:
        required_facts = set(facts)
    need(
        set(omitted) == required_facts - seen and (not omitted or a["scope"] == "要点"),
        "COVERAGE",
        "元の記録と掲載先が一致しない",
    )
    if a["scope"] == "全件":
        need(set(questions) == covered, "COVERAGE", "未掲載の問い")
        need(
            set(questions) == set(e["reading_order"]), "READING_ORDER", "全件の読む順から落ちた問い"
        )
        seen_q_order = list(
            dict.fromkeys(
                qid
                for p in pages
                if p["role"] not in ("目次", "表紙")
                for qid in p["question_ids"]
            )
        )
        expected_q_order = expected_reading_order(e, pages)
        need(
            seen_q_order == expected_q_order,
            "READING_ORDER",
            "全件の本文ページ順が reading_order と一致しません",
        )


def _after_files(a, b, base, check_files):
    if not check_files or b.get("state") != "完了" or a["data"].get("stage") == "構成案":
        return
    for item in b.get("files", []):
        if item.get("format") == "md":
            md_path = local(base, item["path"])
            if md_path.is_file():
                _check_markdown_tables(md_path.read_text(encoding="utf-8"))


pair = partial(validate_pair, domain, after=_after_files)
load_pair = partial(load_files, pair)
if __name__ == "__main__":
    cli(load_pair)
