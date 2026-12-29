# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml", "jsonschema", "python-pptx>=1.0", "pymupdf>=1.24,<2", "pillow", "fonttools"]
# ///
"""ページ別の本文、相互リンク、図表と対応テキストを同じ原稿から生成する。"""

from collections import defaultdict

import _fact_deck_primitives as prim
import pymupdf as pdf
from check_fact_pages import check_navigation, flat
from contract import index, need
from deck_lib import (
    arguments,
    box,
    cover,
    detail,
    footer,
    notice,
    presentation,
    render_rich_message,
    save,
    visual_markdown,
)
from financial import render as financial
from paginate import sections
from pptx.oxml.ns import qn
from render_fact_deck import build_navigation_slide


def _branch_chain(branches, bid):
    chain = []
    cur = bid
    while cur is not None:
        chain.append(branches[cur])
        cur = branches[cur].get("parent_id")
    chain.reverse()
    return chain


def _format_breadcrumb(code, br, chain, position, title):
    branch_path = " › ".join(x["label"] for x in chain)
    crumb = f"{code} {br['tree']} › {branch_path}（{position}）› {title}"
    if prim.measure_text_in(crumb, 8.0, bold=True) > 10.30 and len(chain) > 1:
        crumb = f"{code} {br['tree']} › … › {br['label']}（{position}）› {title}"
    if prim.measure_text_in(crumb, 8.0, bold=True) > 10.30:
        crumb = prim.truncate_to_width(crumb, 10.30, 8.0, bold=True)
    return crumb


def _fit_sources(refs, max_w=9.50, pt=8.0):
    if not refs:
        return ""
    joined = " ／ ".join(refs)
    if prim.measure_text_in("出典　" + joined, pt) <= max_w:
        return joined
    kept = []
    for idx, r in enumerate(refs):
        rem = len(refs) - idx - 1
        suffix = f" ほか{rem}件" if rem > 0 else ""
        cand = " ／ ".join([*kept, r]) + suffix
        if prim.measure_text_in("出典　" + cand, pt) <= max_w:
            kept.append(r)
        else:
            if kept:
                return " ／ ".join(kept) + f" ほか{len(refs) - len(kept)}件"
            avail = max_w - prim.measure_text_in("出典　" + suffix, pt)
            return prim.truncate_to_width(r, max(1.0, avail), pt) + suffix
    return " ／ ".join(kept)


def verify(prs, path, pages, targets, returns, breadcrumbs, bookmarks):
    numbers = {s.part: i for i, s in enumerate(prs.slides, 1)}
    with pdf.open(path) as doc:
        need(doc.get_toc() == bookmarks and len(doc) == len(pages), "PDF", "しおり・ページ数")
        for p, slide, printed in zip(pages, prs.slides, doc):
            n = p["page"]
            if p["role"] == "表紙":
                continue
            if n in targets:
                failures = []
                check_navigation(slide, printed, targets[n], numbers, failures.append)
                need(not failures, "NAV", str((n, failures)))
            else:
                back = [
                    numbers[slide.part.related_part(t.get(qn("r:id")))]
                    for t in slide._element.xpath(".//a:hlinkClick")
                    if t.get("action") == "ppaction://hlinksldjump"
                ]
                need(
                    back
                    == [returns[n]]
                    == [l["page"] + 1 for l in printed.get_links() if l["kind"] == pdf.LINK_GOTO],
                    "BACK",
                    n,
                )
                for rect, expected in [
                    ((0, 0, 800, 34), breadcrumbs[n]),
                    ((801, 0, 960, 34), p["badge"]),
                ]:
                    need(
                        flat(expected) in flat(printed.get_text(clip=rect)),
                        "POSITION",
                        str((n, expected, printed.get_text(clip=rect))),
                    )


def main():
    a, b, assets, files = arguments()
    d = b["data"]
    pages = d["pages"]
    e = a["data"].get("evidence") or d["evidence"]
    sources = index(e["sources"])
    facts = index(e["facts"])
    branches = index(e["branches"])
    trees, groups = sections(e, pages)
    navs = [p for p in pages if p["role"] == "目次"]
    targets = {}
    returns = {}
    links = {}
    crumbs = {}
    toc = []
    by_branch = defaultdict(list)

    def add_bookmark(desired_level, title, page_num):
        prev = toc[-1][0] if toc else 0
        level = min(desired_level, prev + 1) if prev else 1
        toc.append([max(1, level), title, page_num])

    nav_branches = {p["branch_id"] for p in navs}
    for p in navs:
        n = p["page"]
        by_branch[p["branch_id"]].append(n)
        targets[n] = {}
        for link in p["links"]:
            dest = link["page"]
            target = pages[dest - 1]
            t_bid = target["branch_id"]
            if target["role"] == "目次":
                own = branches[t_bid].get("parent_id") == p["branch_id"]
                dest_code = groups[t_bid]["code"]
                label = (f"{dest_code} " if own else "参照　") + link["label"]
                span_end = groups[t_bid].get("span_end") or dest
            else:
                direct_suppressed_child = (
                    branches[t_bid].get("parent_id") == p["branch_id"]
                    and t_bid not in nav_branches
                )
                own = (t_bid == p["branch_id"]) or direct_suppressed_child
                label = ("" if own else "参照　") + link["label"]
                span_end = dest
            targets[n][dest] = dict(
                status=target["role"],
                label=label,
                display_label=label,
                cross_reference=not own,
                span_end=span_end,
            )
            if own and target["role"] != "目次":
                returns[dest] = n
    prs = presentation()
    slides = [prs.slides.add_slide(prs.slide_layouts[6]) for _ in pages]
    md = ["# " + e["scope"], notice(b), *e["highlights"]]
    for slide, p in zip(slides, pages):
        n = p["page"]
        md += ["", f"## p.{n}　{p['title']}", "", p["message"], *p["bullets"], *p["caveats"]]
        if p["role"] == "表紙":
            meta_line = "　".join(
                x
                for x in (
                    f"基準日：{p.get('as_of') or e.get('as_of', '')}" if (p.get("as_of") or e.get("as_of")) else "",
                    b.get("revision", ""),
                )
                if x
            )
            cover(slide, p, b, meta_line=meta_line, total_pages=len(pages))
            add_bookmark(1, p["title"], n)
            continue
        key = p["branch_id"]
        br = branches[key]
        grp = groups[key]
        if p["role"] == "目次":
            chunk = by_branch[key]
            sec = next(s for s in trees if s["title"] == br["tree"])
            meta = dict(title=e["scope"], notice=notice(b))
            links[n] = build_navigation_slide(
                slide,
                meta,
                trees,
                sec,
                grp,
                [(v, k) for k, v in targets[n].items()],
                chunk.index(n) + 1,
                len(chunk),
                navs.index(p) + 1,
                len(navs),
                n,
                len(pages),
                len(groups),
                slides,
            )
            # Use the approved summary in the caption below the tree.
            caption = next(
                (
                    sh
                    for sh in slide.shapes
                    if sh.has_text_frame
                    and sh.text.startswith(("この分類の収録内容", "「参照」は"))
                ),
                None,
            )
            if caption:
                caption.text_frame.paragraphs[0].runs[0].text = p["message"]
            add_bookmark(grp["depth"] + 1, f"{grp['code']} {br['tree']} › {p['title']}", n)
            md.extend(f"- {v['label']}　p.{k}" for k, v in targets[n].items())
            continue
        chain = _branch_chain(branches, key)
        crumbs[n] = _format_breadcrumb(grp["code"], br, chain, p["position"], p["title"])
        add_bookmark(grp["depth"] + 2, crumbs[n] + "　" + p["badge"], n)
        md.extend([crumbs[n], p["badge"]])
        # Styled 2-tone header breadcrumb (path in Steel Blue + current title in Deep Navy Bold)
        crumb_txt = crumbs[n]
        c_pt = prim.fit_pt(crumb_txt, 10.35, 10.5, True, min_pt=7.8)
        if "› " in crumb_txt:
            prefix, tail = crumb_txt.rsplit("› ", 1)
            crumb_runs = [(prefix + "› ", c_pt, True, prim.TEXT_MUTED), (tail, c_pt, True, prim.NAVY)]
        else:
            crumb_runs = [(crumb_txt, c_pt, True, prim.NAVY)]
        prim.add_textbox(
            slide, 0.55, 0.09, 10.35, 0.32,
            [{"runs": crumb_runs, "align": prim.PP_ALIGN.LEFT}],
            vertical_anchor=prim.MSO_ANCHOR.MIDDLE, word_wrap=False,
        )
        color = prim.OXFORD_BLUE if p["badge"] == "事実" else prim.AMBER
        prim.add_rect(slide, 11.66, 0.10, 1.12, 0.30, fill_hex=color)
        box(slide, 11.66, 0.10, 1.12, 0.30, p["badge"], 10.5, True, prim.WHITE, center=True)
        render_rich_message(
            slide, 0.55, 0.45, 12.22, 0.72, p["message"], p.get("emphasis"), max_pt=16.5, min_pt=11.0
        )
        v = p["visual"]
        has_editorial = any(v.get(k) for k in ("kpi_strip", "table", "panels", "callout"))
        top_has_own_rule = bool(
            has_editorial
            or v["type"] in ("商流", "時系列", "棒", "折れ線", "構成比")
        )
        if not top_has_own_rule:
            prim.add_hline(slide, 0.55, 1.20, 12.22, color_hex=prim.NAVY, thickness_pt=0.9)
        if v["type"] in ("通期PL", "上期費用構成", "部門利益増減"):
            if p["bullets"]:
                box(slide, 0.55, 1.25, 12.2, 0.28, "　".join(p["bullets"]), 10.5, False, prim.SLATE_DARK)
            md.extend(financial(slide, v, [facts[k] for k in v["series"]]))
        else:
            body_top = 1.28 if top_has_own_rule else 1.64
            detail(slide, p, e, assets, body_top)
            md.extend(visual_markdown(v))
        ids = []
        for k in p["fact_ids"]:
            f = facts[k]
            ids.extend(f["source_ids"])
            md.append(
                f"- {k}　{f['subject']}　{f['period']}　{f['metric']}　{f['value']}　"
                + "、".join(f["source_ids"])
            )
            if f.get("calculation"):
                md.append(f["calculation"]["formula"])
            if f.get("supersedes"):
                md.append("訂正前　" + facts[f["supersedes"]]["value"])
        if v.get("source_id"):
            ids.append(v["source_id"])
            md.append(v["excerpt"])
        grouped = defaultdict(list)
        for k in dict.fromkeys(ids):
            s = sources[k]
            ref = "　".join(s[x] for x in ("title", "revision", "locator"))
            md.append("- " + k + "　" + ref)
            doc_key = (s["title"], s["revision"])
            if s["locator"] not in grouped[doc_key]:
                grouped[doc_key].append(s["locator"])
        refs = [
            f"{title}　{rev}　{'・'.join(locs)}"
            for (title, rev), locs in grouped.items()
        ]
        footer(slide, p, b, _fit_sources(refs), total_pages=len(pages))
        dest = returns[n]
        rect = (10.13, 6.47, 2.65, 0.32)
        back = box(slide, *rect, f"目次に戻る　p.{dest}", 10, True, prim.BLUE, right=True)
        prim.attach_slide_jump(back, slide, slides[dest - 1])
        links[n] = [dict(target_page=dest, rect_in=rect)]
    save(prs, files, pages, links, toc)
    from pptx import Presentation

    verify(Presentation(files["pptx"]), files["pdf"], pages, targets, returns, crumbs, toc)
    files["md"].write_text("\n".join(md) + "\n")


if __name__ == "__main__":
    main()
