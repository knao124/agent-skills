# /// script
# requires-python = ">=3.10"
# dependencies = ["PyYAML>=6,<7", "jsonschema[format]>=4.20,<5", "pymupdf>=1.24,<2", "python-pptx>=1.0", "fonttools"]
# ///
"""理解用PDFとロジックツリーから、対話的なHTML閲覧版（understanding/index.html）を生成する。"""

import argparse
import base64
import hashlib
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

import fitz
from contract import (
    HERE,
    branch_children_map,
    branch_coverage,
    branch_descendants,
    existing,
    index,
    local,
    need,
)
from paginate import sections
from validate import load_pair


def _load_pdfjs(pdfjs_dist: Path | None) -> dict[str, str] | None:
    candidate = pdfjs_dist or (Path(os.getenv("PDFJS_DIST")) if os.getenv("PDFJS_DIST") else None)
    if candidate is None:
        return None
    candidate = candidate.resolve()
    for viewer_rel, worker_rel in (
        ("legacy/build/pdf.min.mjs", "legacy/build/pdf.worker.min.mjs"),
        ("build/pdf.min.mjs", "build/pdf.worker.min.mjs"),
    ):
        vpath = candidate / viewer_rel
        wpath = candidate / worker_rel
        if vpath.is_file() and wpath.is_file():
            lpath = candidate / "LICENSE"
            lic = lpath.read_bytes() if lpath.is_file() else b""
            return {
                "viewer": base64.b64encode(vpath.read_bytes()).decode("ascii"),
                "worker": base64.b64encode(wpath.read_bytes()).decode("ascii"),
                "license": base64.b64encode(lic).decode("ascii"),
            }
    if pdfjs_dist is not None:
        raise ValueError(f"PDFJS  pdfjs-dist のビルドファイルが見つかりません: {candidate}")
    return None


def build_viewer(
    input_path: Path,
    output_path: Path,
    *,
    out_path: Path | None = None,
    research_url: str = "../research/research.html",
    standalone: bool = False,
    pdfjs_dist: Path | None = None,
    assets: Path | None = None,
) -> Path:
    input_path = input_path.resolve()
    output_path = output_path.resolve()
    a, b = load_pair(input_path, output_path, assets=assets or input_path.parent)
    need(b.get("data"), "STATE", "閲覧版の生成には data を含む出力が必要です")

    pdf_entry = next((f for f in b.get("files", []) if f["format"] == "pdf"), None)
    need(pdf_entry is not None, "FILES", "出力の files に pdf が必要です")
    pdf_path = existing(local(output_path.parent, pdf_entry["path"]))

    dest_path = (out_path or (output_path.parent / "index.html")).resolve()
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    d = b["data"]
    pages = d["pages"]
    e = a["data"].get("evidence") or d["evidence"]
    branches_by_id = index(e["branches"])
    questions_by_id = index(e["questions"])
    children_map = branch_children_map(e["branches"])
    page_by_num = {p["page"]: p for p in pages}
    trees_raw, groups = sections(e, pages)

    first_nav = {}
    nav_pages_by_branch = defaultdict(list)
    items_by_branch = defaultdict(list)
    body_pages_by_branch = defaultdict(list)
    first_body_by_q = {}
    for p in pages:
        if p["role"] == "表紙":
            continue
        bid = p["branch_id"]
        if p["role"] == "目次":
            first_nav.setdefault(bid, p["page"])
            nav_pages_by_branch[bid].append(p["page"])
            for link in p.get("links", []):
                if link["page"] not in items_by_branch[bid]:
                    items_by_branch[bid].append(link["page"])
        else:
            body_pages_by_branch[bid].append(p["page"])
            for qid in p.get("question_ids", []):
                first_body_by_q.setdefault(qid, p["page"])

    def nav_page_of(bid: str) -> int:
        if bid in first_nav:
            return first_nav[bid]
        if body_pages_by_branch.get(bid):
            return body_pages_by_branch[bid][0]
        cur = branches_by_id.get(bid, {}).get("parent_id")
        while cur is not None:
            if cur in first_nav:
                return first_nav[cur]
            cur = branches_by_id.get(cur, {}).get("parent_id")
        return 1

    def section_page_of(bid: str) -> int:
        if bid in first_nav:
            return first_nav[bid]
        cur = branches_by_id.get(bid, {}).get("parent_id")
        while cur is not None:
            if cur in first_nav:
                return first_nav[cur]
            cur = branches_by_id.get(cur, {}).get("parent_id")
        return nav_page_of(bid)

    branches_flat = []

    def build_node(bid: str) -> dict:
        grp = groups[bid]
        br = branches_by_id[bid]
        cov = branch_coverage(bid, e["branches"], e["questions"])
        if grp["is_container"]:
            desc_ids = set(branch_descendants(bid, children_map)) - {bid}
            items = [
                n
                for n in items_by_branch[bid]
                if page_by_num.get(n, {}).get("branch_id") not in desc_ids
            ]
        else:
            items = items_by_branch[bid] or body_pages_by_branch[bid]
        node = {
            "id": bid,
            "parent_id": grp["parent_id"],
            "tree": br["tree"],
            "code": grp["code"],
            "depth": grp["depth"],
            "label": grp["title"],
            "coverage": cov,
            "is_container": grp["is_container"],
            "nav_page": nav_page_of(bid),
            "nav_pages": nav_pages_by_branch[bid],
            "items": items,
            "children": [],
        }
        branches_flat.append({k: v for k, v in node.items() if k != "children"})
        node["children"] = [build_node(cid) for cid in grp["child_ids"]]
        return node

    trees_payload = []
    for sec in trees_raw:
        roots = [build_node(br["id"]) for br in sec["branches"] if br["parent_id"] is None]
        leaf_count = len([b for b in sec["branches"] if not b.get("is_container")]) or len(
            sec["branches"]
        )
        trees_payload.append(
            {
                "code": sec["code"],
                "label": sec["title"],
                "branch_count": leaf_count,
                "branches": roots,
            }
        )

    tree_first_page = {
        t["label"]: t["branches"][0]["nav_page"]
        for t in trees_payload
        if t["branches"]
    }

    pages_payload = []
    with fitz.open(pdf_path) as doc:
        need(len(doc) == len(pages), "PDF", "PDFと原稿のページ数が一致しません")
        for p, pg in zip(pages, doc):
            n = p["page"]
            role = p["role"]
            bid = p.get("branch_id", "")
            is_nav = role == "目次"
            internal = [l for l in pg.get_links() if l["kind"] == fitz.LINK_GOTO]
            areas = []

            def add_area(dest: int, left: float, top: float, right: float, bottom: float) -> None:
                box = fitz.Rect(left, top, right, bottom) & pg.rect
                if box.is_empty:
                    return
                areas.append(
                    [
                        dest,
                        round(100.0 * box.x0 / pg.rect.width, 4),
                        round(100.0 * box.y0 / pg.rect.height, 4),
                        round(100.0 * box.width / pg.rect.width, 4),
                        round(100.0 * box.height / pg.rect.height, 4),
                    ]
                )

            if is_nav:
                limit = pg.rect.width * 0.55
                for entry in internal:
                    r = entry["from"]
                    left = max(
                        [
                            other["from"].x1 + 5
                            for other in internal
                            if abs(other["from"].y0 - r.y0) < 1 and other["from"].x1 < r.x0
                        ]
                        or [limit]
                    )
                    add_area(entry["page"] + 1, left, r.y0, r.x1, r.y1)

                words = [w for w in pg.get_text("words") if 115 < w[1] < 485]
                for t in trees_payload:
                    tpage = tree_first_page.get(t["label"])
                    if not tpage:
                        continue
                    # Primary match: L1 tree code word in left column (never truncated by "…")
                    w = next(
                        (
                            w
                            for w in words
                            if 50 < w[0] < 92 and w[4] == t["code"]
                        ),
                        None,
                    )
                    if not w:
                        # Fallback: match truncated/untruncated label prefix in left column
                        w = next(
                            (
                                w
                                for w in words
                                if 50 < w[0] < 170
                                and (
                                    w[4] == t["label"]
                                    or (
                                        len(w[4].rstrip("…")) >= 2
                                        and t["label"].startswith(w[4].rstrip("…"))
                                    )
                                )
                            ),
                            None,
                        )
                    if w:
                        cy = (w[1] + w[3]) / 2.0
                        add_area(tpage, 54, cy - 18, 202, cy + 18)

                cur_tree = branches_by_id[bid]["tree"]
                sec_branches = [b_flat for b_flat in branches_flat if b_flat["tree"] == cur_tree]
                for sec_br in sec_branches:
                    w = next(
                        (
                            w
                            for w in words
                            if 235 < w[0] < 400 and w[4] == sec_br["code"]
                        ),
                        None,
                    )
                    if w:
                        cy = (w[1] + w[3]) / 2.0
                        add_area(sec_br["nav_page"], 244, cy - 16, 480, cy + 16)
            else:
                for entry in internal:
                    r = entry["from"]
                    add_area(entry["page"] + 1, r.x0, r.y0, r.x1, r.y1)

            text = pg.get_text()
            qids = list(p.get("question_ids", []))
            pages_payload.append(
                {
                    "n": n,
                    "role": role,
                    "branch_id": bid,
                    "section": 1 if role == "表紙" else section_page_of(bid),
                    "label": p["title"],
                    "badge": p.get("badge", role),
                    "position": p.get("position", ""),
                    "question_ids": qids,
                    "question": qids[0] if qids else "",
                    "text": text if not is_nav else p["title"],
                    "areas": areas,
                }
            )

    def resolve_node(node_id: str) -> tuple[int, str]:
        if node_id in questions_by_id:
            q = questions_by_id[node_id]
            pg_num = first_body_by_q.get(node_id) or nav_page_of(q["branch_id"])
            return pg_num, q["label"]
        if node_id in branches_by_id:
            br = branches_by_id[node_id]
            return nav_page_of(node_id), br["label"]
        return 1, node_id

    cross_links_payload = []
    for cl in e.get("cross_links", []):
        f_page, f_label = resolve_node(cl["from_id"])
        t_page, t_label = resolve_node(cl["to_id"])
        cross_links_payload.append(
            {
                "from_id": cl["from_id"],
                "to_id": cl["to_id"],
                "relation": cl["relation"],
                "note": cl["note"],
                "from_page": f_page,
                "from_label": f_label,
                "to_page": t_page,
                "to_label": t_label,
            }
        )

    raw_pdf = pdf_path.read_bytes()
    pdfjs_bundle = _load_pdfjs(pdfjs_dist)
    if standalone and pdfjs_bundle is None:
        print(
            "WARN  --standalone には --pdfjs-dist の指定を推奨します（ブラウザ内蔵PDFビューアではページ遷移が制限される場合があります）",
            file=sys.stderr,
        )
    pdf_rel = Path(os.path.relpath(pdf_path, dest_path.parent)).as_posix()

    payload = {
        "title": e["scope"],
        "as_of": e.get("as_of", ""),
        "revision": b["revision"],
        "access": b["access"],
        "example": bool(b.get("example", False)),
        "standalone": bool(standalone),
        "pdf_src": pdf_rel,
        "research_url": research_url,
        "has_pdfjs": pdfjs_bundle is not None,
        "sha": hashlib.sha256(raw_pdf).hexdigest(),
        "trees": trees_payload,
        "branches_flat": branches_flat,
        "pages": pages_payload,
        "cross_links": cross_links_payload,
    }

    template = (HERE / "assets/viewer.html").read_text(encoding="utf-8")
    data_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    html = template.replace("__CASE_DATA__", data_json)
    pdf_b64 = base64.b64encode(raw_pdf).decode("ascii") if standalone else ""
    replacements = {
        "__PDF__": pdf_b64,
        "__VIEWER__": pdfjs_bundle["viewer"] if pdfjs_bundle else "",
        "__WORKER__": pdfjs_bundle["worker"] if pdfjs_bundle else "",
        "__LICENSE__": pdfjs_bundle["license"] if pdfjs_bundle else "",
    }
    for tag, value in replacements.items():
        need(html.count(tag) == 1, "TEMPLATE", f"テンプレートに {tag} がありません")
        html = html.replace(tag, value)

    tmp_path = dest_path.with_suffix(".tmp")
    tmp_path.write_text(html, encoding="utf-8")
    tmp_path.replace(dest_path)
    print(
        f"閲覧版を生成  {dest_path}  {len(pages_payload)}ページ  "
        f"{len(branches_flat)}枝  {sum(len(x['areas']) for x in pages_payload)}リンク"
        + ("  [standalone]" if standalone else "")
    )
    return dest_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--research-url", default="../research/research.html")
    parser.add_argument("--standalone", action="store_true")
    parser.add_argument("--pdfjs-dist", type=Path, default=None)
    parser.add_argument("--assets", type=Path, default=None)
    args = parser.parse_args()
    build_viewer(
        args.input,
        args.output,
        out_path=args.out,
        research_url=args.research_url,
        standalone=args.standalone,
        pdfjs_dist=args.pdfjs_dist,
        assets=args.assets,
    )


if __name__ == "__main__":
    main()
