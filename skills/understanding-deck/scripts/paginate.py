# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml", "jsonschema", "python-pptx>=1.0", "pymupdf>=1.24,<2", "pillow", "fonttools"]
# ///
"""承認前に本文と他分類への参照から目次を組み立てる。"""

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

import yaml
from contract import (
    branch_children_map,
    branch_coverage,
    branch_depth_map,
    branch_descendants,
    index,
    need,
    read,
)
from render_fact_deck import _plan_slides


def sections(evidence, pages, *, active_branches=None):
    branches_list = evidence["branches"]
    branches_by_id = {br["id"]: br for br in branches_list}
    orig_idx = {br["id"]: i for i, br in enumerate(branches_list)}
    children_map = branch_children_map(branches_list)
    depths = branch_depth_map(branches_by_id)
    ro_rank = {qid: i for i, qid in enumerate(evidence["reading_order"])}
    q_by_branch = defaultdict(list)
    for q in evidence["questions"]:
        q_by_branch[q["branch_id"]].append(q)

    # When called on already-paginated pages (e.g. render.py / viewer.py on scope=要点
    # or tier_rollup decks), restrict active branches to those present in pages + ancestors.
    if active_branches is None and any(p.get("role") == "目次" for p in pages):
        present = {p["branch_id"] for p in pages if p.get("branch_id")}
        keep = set(present)
        for bid in list(present):
            cur = branches_by_id.get(bid, {}).get("parent_id")
            while cur is not None:
                keep.add(cur)
                cur = branches_by_id.get(cur, {}).get("parent_id")
        active_set = keep
    elif active_branches is not None:
        active_set = set(active_branches)
    else:
        active_set = set(branches_by_id)

    def branch_rank(bid):
        desc = branch_descendants(bid, children_map)
        return min(
            (
                ro_rank[q["id"]]
                for dbid in desc
                if dbid in active_set
                for q in q_by_branch[dbid]
                if q["id"] in ro_rank
            ),
            default=len(ro_rank),
        )

    tree_first_idx = {}
    tree_roots = defaultdict(list)
    for br in branches_list:
        bid = br["id"]
        if bid not in active_set:
            continue
        tname = br["tree"]
        if tname not in tree_first_idx:
            tree_first_idx[tname] = len(tree_first_idx)
        if br.get("parent_id") is None or br.get("parent_id") not in active_set:
            tree_roots[tname].append(bid)

    ordered_trees = sorted(
        tree_first_idx,
        key=lambda tname: (
            min((branch_rank(rid) for rid in tree_roots[tname]), default=len(ro_rank)),
            tree_first_idx[tname],
        ),
    )

    trees_out = []
    branches = {}

    for t_idx, tree_name in enumerate(ordered_trees, 1):
        tree_dict = dict(code=str(t_idx), title=tree_name, branches=[])
        trees_out.append(tree_dict)

        def walk(bid, code):
            br = branches_by_id[bid]
            ordered_children = sorted(
                [cid for cid in children_map.get(bid, []) if cid in active_set],
                key=lambda cid: (branch_rank(cid), orig_idx[cid]),
            )
            own_body = [
                p
                for p in pages
                if p.get("branch_id") == bid and p.get("role") not in ("目次", "表紙")
            ]
            is_container = (not own_body) and bool(ordered_children)
            if is_container:
                desc_set = set(branch_descendants(bid, children_map)) & active_set
                counts = Counter(
                    p["role"]
                    for p in pages
                    if p.get("branch_id") in desc_set and p.get("role") not in ("目次", "表紙")
                )
            else:
                counts = Counter(p["role"] for p in own_body)
            status = branch_coverage(bid, branches_list, evidence["questions"])
            group = dict(
                code=code,
                title=br["label"],
                coverage=status,
                count_fact=counts["事実"],
                count_unverified=counts["未検証"],
                count_question=counts["疑問"],
                items=[],
                related=[],
                id=bid,
                depth=depths[bid],
                parent_id=br.get("parent_id") if br.get("parent_id") in active_set else None,
                child_ids=ordered_children,
                is_container=is_container,
            )
            branches[bid] = group
            tree_dict["branches"].append(group)
            for j, cid in enumerate(ordered_children, 1):
                walk(cid, f"{code}.{j}")

        roots = sorted(
            tree_roots[tree_name],
            key=lambda rid: (branch_rank(rid), orig_idx[rid]),
        )
        for i, root_id in enumerate(roots, 1):
            walk(root_id, f"{t_idx}.{i}")

    # Populate recursive physical span_start / span_end when pages carry physical page numbers.
    if pages and all("page" in p for p in pages):
        for bid, grp in branches.items():
            if grp["is_container"]:
                desc_non_self = (set(branch_descendants(bid, children_map)) & active_set) - {bid}
                desc_nums = [
                    p["page"] for p in pages if p.get("branch_id") in desc_non_self
                ]
                if desc_nums:
                    grp["span_start"] = min(desc_nums)
                    grp["span_end"] = max(desc_nums)
            else:
                own_nums = [
                    p["page"]
                    for p in pages
                    if p.get("branch_id") == bid and p.get("role") not in ("目次", "表紙")
                ]
                if own_nums:
                    grp["span_start"] = min(own_nums)
                    grp["span_end"] = max(own_nums)

    return trees_out, branches


def expected_reading_order(evidence, pages):
    """Return the canonical question_id sequence induced by paginate.py's DFS tree/branch grouping."""
    _, groups = sections(evidence, pages)
    ro_rank = {qid: i for i, qid in enumerate(evidence["reading_order"])}
    q_by_branch = defaultdict(list)
    for q in evidence["questions"]:
        q_by_branch[q["branch_id"]].append(q["id"])
    # Preserve exact branch traversal order from sections(), sorting questions within each branch by ro_rank.
    seen_in_pages = {
        qid
        for p in pages
        if p.get("role") not in ("目次", "表紙")
        for qid in p.get("question_ids", [])
    }
    ordered_qs = []
    seen = set()
    for bid in groups:
        # Include questions directly on this branch, plus any questions rolled up into this branch's tier_rollup pages
        branch_qs = sorted(
            [qid for qid in q_by_branch[bid] if qid in seen_in_pages],
            key=lambda qid: ro_rank.get(qid, len(ro_rank)),
        )
        for qid in branch_qs:
            if qid not in seen:
                seen.add(qid)
                ordered_qs.append(qid)
        # Also include any cross-branch tier_rollup question_ids placed on this branch's pages
        for p in pages:
            if p.get("branch_id") == bid and p.get("tier_rollup"):
                for qid in sorted(
                    p.get("question_ids", []), key=lambda x: ro_rank.get(x, len(ro_rank))
                ):
                    if qid not in seen:
                        seen.add(qid)
                        ordered_qs.append(qid)
    return ordered_qs


def paginate(evidence, body, related=None, *, scope="全件"):
    """本文は reading_order に沿って並べ、コンテナ枝の目次・横断リンク・任意表紙を組み立てる。"""
    cover_page = None
    body_items = list(body)
    if body_items and body_items[0].get("role") == "表紙":
        cover_page = deepcopy(body_items.pop(0))
        cover_page["page"] = 1

    branches_by_id = index(evidence["branches"])
    questions_by_id = index(evidence["questions"])
    children_map = branch_children_map(evidence["branches"])
    ro_rank = {qid: i for i, qid in enumerate(evidence["reading_order"])}
    q_by_branch = defaultdict(list)
    for q in evidence["questions"]:
        q_by_branch[q["branch_id"]].append(q["id"])

    # Determine active branches: prune empty branches in scope=要点, or leaf branches whose
    # questions are 100% covered by tier_rollup=True slides.
    rollup_qs = {
        qid
        for p in body_items
        if p.get("tier_rollup")
        for qid in p.get("question_ids", [])
    }
    branches_with_body = {p["branch_id"] for p in body_items}
    branches_with_related = {k for k, v in (related or {}).items() if v}

    active_branches = set(branches_by_id)
    if scope == "要点":
        keep = set()
        for bid in branches_by_id:
            desc = set(branch_descendants(bid, children_map))
            if desc & (branches_with_body | branches_with_related):
                keep.add(bid)
        active_branches = keep
    elif rollup_qs:
        # Prune empty leaf branches whose questions are fully covered by tier_rollup slides
        pruned = set()
        for bid in branches_by_id:
            if (
                not children_map.get(bid)
                and bid not in branches_with_body
                and bid not in branches_with_related
                and q_by_branch[bid]
                and all(qid in rollup_qs for qid in q_by_branch[bid])
            ):
                pruned.add(bid)
        if pruned:
            active_branches -= pruned
            # Also prune any container whose descendants were all pruned
            changed = True
            while changed:
                changed = False
                for bid in list(active_branches):
                    desc = set(branch_descendants(bid, children_map)) & active_branches
                    if bid not in branches_with_body and bid not in branches_with_related and desc == {bid} and children_map.get(bid):
                        active_branches.remove(bid)
                        changed = True

    tree, groups = sections(evidence, body_items, active_branches=active_branches)

    pages_by_q = defaultdict(list)
    branch_of_item = {}
    for n, p in enumerate(body_items, 1):
        need(p["role"] not in ("目次", "表紙"), "NAV", "本文だけを指定してください（表紙は先頭のみ）")
        item_id = str(n)
        groups[p["branch_id"]]["items"].append(
            dict(id=item_id, display_label=p["title"], page_data=p)
        )
        branch_of_item[item_id] = p["branch_id"]
        for qid in p.get("question_ids", []):
            pages_by_q[qid].append(item_id)

    for group in groups.values():
        group["items"].sort(
            key=lambda it: (
                min(
                    (
                        ro_rank.get(qid, len(ro_rank))
                        for qid in it["page_data"].get("question_ids", [])
                    ),
                    default=len(ro_rank),
                ),
                int(it["id"]),
            )
        )

    rel_map = defaultdict(list)
    for key, nums in (related or {}).items():
        if key not in groups:
            continue
        for num in nums:
            snum = str(num)
            if snum not in rel_map[key]:
                rel_map[key].append(snum)

    for cl in evidence.get("cross_links", []):
        from_id = cl["from_id"]
        to_id = cl["to_id"]
        if from_id in branches_by_id:
            src_branch = from_id
        elif from_id in questions_by_id:
            src_branch = questions_by_id[from_id]["branch_id"]
        else:
            need(False, "CROSS_LINK", f"不明な from_id: {from_id}")
        if src_branch not in groups:
            continue
        target_ids = []
        if to_id in questions_by_id:
            target_ids = list(pages_by_q.get(to_id, []))
        elif to_id in branches_by_id:
            for dbid in branch_descendants(to_id, children_map):
                if dbid in groups and groups[dbid]["items"]:
                    target_ids = [groups[dbid]["items"][0]["id"]]
                    break
        else:
            need(False, "CROSS_LINK", f"不明な to_id: {to_id}")
        for tid in target_ids:
            if branch_of_item.get(tid) != src_branch and tid not in rel_map[src_branch]:
                rel_map[src_branch].append(tid)

    for key, rels in rel_map.items():
        groups[key]["related"] = rels

    # P1-2 / R1-P1-7: Suppress redundant leaf TOC slides under Container Branches when:
    # (a) leaf consists exclusively of tier_rollup=True body pages, OR
    # (b) leaf belongs to a tier="minor" entity and has <=2 body pages, OR
    # (c) leaf has <=2 body pages and no cross-links.
    # For (a)/(b), lift external cross-links to the parent Container's footer-strip `related`
    # ONLY when total parent `related` stays <= 4; otherwise keep the leaf TOC.
    minor_entities = {
        ent["id"]
        for ent in (evidence.get("orientation") or {}).get("entities", [])
        if ent.get("tier") == "minor"
    }
    for bid, grp in groups.items():
        parent_id = grp.get("parent_id")
        if (
            parent_id
            and parent_id in groups
            and groups[parent_id]["is_container"]
            and not grp["child_ids"]
            and grp["items"]
        ):
            all_rollup = all(it["page_data"].get("tier_rollup") for it in grp["items"])
            is_minor_leaf = (
                branches_by_id[bid].get("entity_id") in minor_entities
                and len(grp["items"]) <= 2
            )
            if all_rollup or is_minor_leaf:
                if grp["related"]:
                    parent_desc = set(branch_descendants(parent_id, children_map))
                    parent_rels = groups[parent_id]["related"]
                    new_ext = [
                        tid
                        for tid in grp["related"]
                        if branch_of_item.get(tid) not in parent_desc and tid not in parent_rels
                    ]
                    if len(parent_rels) + len(new_ext) <= 4:
                        parent_rels.extend(new_ext)
                        grp["related"] = []
                        grp["suppress_toc"] = True
                else:
                    grp["suppress_toc"] = True
            elif len(grp["items"]) <= 2 and not grp["related"]:
                grp["suppress_toc"] = True

    plans, _, _ = _plan_slides(tree, start_page=2 if cover_page else 1)
    pages = [cover_page] if cover_page else []
    for item in plans:
        br = item["br"]
        for number, entries in item["nav_chunks"]:
            need(entries, "NAV", "空の分類には未調査の問いか関連項目を置いてください")
            pages.append(
                dict(
                    page=number,
                    role="目次",
                    branch_id=br["id"],
                    title=br["title"],
                    message=br["title"] + "の確認状況は「" + br["coverage"] + "」です。",
                    bullets=[],
                    visual=dict(type="ツリー", reason="同じ分類で事実と疑問をたどる。"),
                    caveats=[],
                    links=[
                        (
                            dict(page=n, label=it["page_data"]["title"], target_role="目次")
                            if it.get("status") == "目次"
                            else dict(page=n, label=it["page_data"]["title"])
                        )
                        for it, n in entries
                    ],
                )
            )
        for j, (it, n) in enumerate(item["item_pages"], 1):
            p = deepcopy(it["page_data"])
            p.update(
                page=n,
                position=f"{j}/{len(item['item_pages'])}",
                badge="事実" if p["role"] == "事実" else "未検証",
            )
            pages.append(p)
    return pages


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for key in ("input", "draft", "output"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    a = read(args.input)["data"]
    out = read(args.draft)
    d = out["data"]
    need("approved_pages" not in a, "COPY", "承認済みの構成は変更できません")
    d["pages"] = paginate(
        a.get("evidence") or d["evidence"],
        d["pages"],
        d.pop("related", {}),
        scope=a.get("scope", "全件"),
    )
    with args.output.open("x") as f:
        yaml.safe_dump(out, f, allow_unicode=True, sort_keys=False)
