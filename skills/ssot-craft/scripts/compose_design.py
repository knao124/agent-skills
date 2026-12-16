# /// script
# requires-python = ">=3.10"
# dependencies = ["PyYAML>=6,<7", "jsonschema[format]>=4.20,<5"]
# ///
"""Declarative domain-pack & overlay composer for v2.0 research designs."""

from __future__ import annotations

import argparse
from copy import deepcopy
from pathlib import Path

import yaml
from contract import (
    HERE,
    branch_children_map,
    branch_depth_map,
    effective_pack,
    need,
    read,
)
from jsonschema import Draft202012Validator
from validate import pair

PACKS_DIR = HERE / "assets/packs"

# Maps core entity template slot_ids to supporting-tier floor slot_ids so overlays
# targeting core slots specialize supporting entities cleanly without redundant siblings.
SUPPORTING_SLOT_MAP = {
    "B_PROFILE": "B_FLOOR_COMMERCIAL",
    "B_MARKET_COMP": "B_FLOOR_RISKS",
    "B_REVENUE_MARGIN": "B_FLOOR_ECONOMICS",
    "B_SUPPLY_CAPITAL": "B_FLOOR_ECONOMICS",
}


def _pack_validator() -> Draft202012Validator:
    schema = read(PACKS_DIR / "pack.schema.yaml")
    return Draft202012Validator(schema)


def load_pack(pack_id: str, packs_dir: Path = PACKS_DIR) -> dict:
    path = Path(pack_id)
    if not path.is_file():
        path = packs_dir / f"{pack_id}.yaml"
    need(path.is_file(), "PACK", f"ドメインパックが見つかりません: {pack_id}")
    data = read(path)
    err = next(_pack_validator().iter_errors(data), None)
    need(err is None, "PACK", f"{pack_id}: {err.message if err else ''}")
    need(data.get("kind") == "domain_pack", "PACK", f"domain_pack ではありません: {pack_id}")
    return data


def load_overlay(
    overlay_ref: str,
    packs_dir: Path = PACKS_DIR,
    base_dir: Path | None = None,
) -> dict:
    candidates: list[Path] = []
    if base_dir is not None:
        candidates.append(Path(base_dir) / overlay_ref)
    candidates.extend(
        [
            Path(overlay_ref),
            packs_dir / "overlays" / f"{overlay_ref}.yaml",
            packs_dir / "overlays" / "bm" / f"{overlay_ref}.yaml",
            packs_dir / f"{overlay_ref}.yaml",
        ]
    )
    path = next((p for p in candidates if p.is_file()), None)
    need(path is not None, "OVERLAY", f"オーバーレイが見つかりません: {overlay_ref}")
    data = read(path)
    err = next(_pack_validator().iter_errors(data), None)
    need(err is None, "OVERLAY", f"{overlay_ref}: {err.message if err else ''}")
    need(data.get("kind") == "domain_overlay", "OVERLAY", f"domain_overlay ではありません: {overlay_ref}")
    return data


def load_entities(path: Path) -> list[dict]:
    raw = read(path)
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        if "entities" in raw and isinstance(raw["entities"], list):
            return raw["entities"]
        if isinstance(raw.get("orientation"), dict) and isinstance(
            raw["orientation"].get("entities"), list
        ):
            return raw["orientation"]["entities"]
    raise ValueError(f"ENTITIES  エンティティ一覧を読み取れません: {path}")


def _default_boundary_rule(label: str) -> dict:
    return {
        "unit": f"{label}に属する一次資料・個別論点",
        "split_example": f"{label}の中で独立した検証軸・構成要素ごとに子枝へ分ける",
        "keep_example": f"{label}の同一検証軸内の個別事例は子枝を増やさず問い内で照合する",
    }


def _tag_questions(questions: list[dict], slot_id: str) -> list[dict]:
    tagged: list[dict] = []
    for q in questions:
        q_copy = deepcopy(q)
        q_copy["_slot_id"] = slot_id
        tagged.append(q_copy)
    return tagged


def _apply_overlay_ops_to_container_nodes(
    nodes: list[dict],
    overlay: dict,
    *,
    default_tree: str,
    entity_id: str | None,
    scope_decisions: list[dict],
    default_parent_slot: str | None = None,
) -> list[dict]:
    """Apply declarative overlay operations (adds/specializes/replaces/removes) cleanly
    without creating hybrid parent+question nodes.

    - specializes: merges specialized questions directly into target leaf slot (or adds child
      if target is a container), keeping zero hybrid nodes.
    - adds: appends child under container parent_slot (or tree root); if parent_slot is a leaf
      with existing questions, merges added questions into that leaf tagged with op.slot_id so
      zero hybrid branches are created.
    - replaces: replaces target slot and auto-logs ScopeDecision(subsumed).
    - removes: removes target slot and auto-logs ScopeDecision(deferred).
    """
    nodes = [deepcopy(n) for n in nodes]
    target_kind = "branch" if entity_id is not None else "backbone_slot"

    def find_index(slot_id: str) -> int | None:
        for i, n in enumerate(nodes):
            if n.get("slot_id") == slot_id:
                return i
        return None

    def has_child_slots(slot_id: str) -> bool:
        return any(n.get("parent_slot") == slot_id for n in nodes)

    for op in overlay["operations"]:
        kind = op["op"]
        if kind == "specializes":
            target_id = op["target_slot"]
            idx = find_index(target_id)
            if idx is None:
                continue
            target = nodes[idx]
            if target.get("is_container") or (has_child_slots(target_id) and not target.get("questions")):
                # Target is a pure container -> attach as clean leaf child
                new_node = {
                    "slot_id": op["slot_id"],
                    "tree": target["tree"],
                    "parent_slot": target_id,
                    "label": op["label"],
                    "stop_when": op["stop_when"],
                    "questions": _tag_questions(op["questions"], op["slot_id"]),
                    "origin_layer": "overlay",
                    "entity_id": entity_id,
                }
                if op.get("boundary_rule"):
                    new_node["boundary_rule"] = deepcopy(op["boundary_rule"])
                nodes.insert(idx + 1, new_node)
            else:
                # Target is a leaf -> merge specialized questions directly into target leaf (0 hybrids!)
                existing_qs = list(target.get("questions", []))
                for q in existing_qs:
                    q.setdefault("_slot_id", target["slot_id"])
                target["questions"] = existing_qs + _tag_questions(op["questions"], op["slot_id"])
                target["stop_when"] = op["stop_when"]
                target["origin_layer"] = "overlay"
                if op.get("boundary_rule"):
                    target["boundary_rule"] = deepcopy(op["boundary_rule"])
        elif kind == "adds":
            parent_slot = op.get("parent_slot")
            if parent_slot:
                idx = find_index(parent_slot)
                if idx is None:
                    continue
                parent = nodes[idx]
                if parent.get("is_container") or (
                    has_child_slots(parent_slot) and not parent.get("questions")
                ):
                    new_node = {
                        "slot_id": op["slot_id"],
                        "tree": parent["tree"],
                        "parent_slot": parent_slot,
                        "label": op["label"],
                        "stop_when": op["stop_when"],
                        "questions": _tag_questions(op["questions"], op["slot_id"]),
                        "origin_layer": "overlay",
                        "entity_id": entity_id,
                    }
                    if op.get("split_type") and op.get("split_axis"):
                        new_node["split_type"] = op["split_type"]
                        new_node["split_axis"] = op["split_axis"]
                    if op.get("boundary_rule"):
                        new_node["boundary_rule"] = deepcopy(op["boundary_rule"])
                    nodes.insert(idx + 1, new_node)
                else:
                    # Parent is a leaf -> merge added questions into parent leaf (0 hybrids!)
                    existing_qs = list(parent.get("questions", []))
                    for q in existing_qs:
                        q.setdefault("_slot_id", parent["slot_id"])
                    parent["questions"] = existing_qs + _tag_questions(op["questions"], op["slot_id"])
            else:
                tree = op.get("tree") or default_tree
                new_node = {
                    "slot_id": op["slot_id"],
                    "tree": tree,
                    "parent_slot": default_parent_slot,
                    "label": op["label"],
                    "stop_when": op["stop_when"],
                    "questions": _tag_questions(op["questions"], op["slot_id"]),
                    "origin_layer": "overlay",
                    "entity_id": entity_id,
                }
                if op.get("split_type") and op.get("split_axis"):
                    new_node["split_type"] = op["split_type"]
                    new_node["split_axis"] = op["split_axis"]
                if op.get("boundary_rule"):
                    new_node["boundary_rule"] = deepcopy(op["boundary_rule"])
                nodes.append(new_node)
        elif kind == "replaces":
            target_id = op["target_slot"]
            idx = find_index(target_id)
            if idx is None:
                continue
            old = nodes[idx]
            replacement = {
                "slot_id": op["slot_id"],
                "tree": old["tree"],
                "parent_slot": old.get("parent_slot"),
                "label": op["label"],
                "stop_when": op["stop_when"],
                "questions": _tag_questions(op["questions"], op["slot_id"]),
                "origin_layer": "overlay",
                "entity_id": old.get("entity_id", entity_id),
            }
            if op.get("split_type") and op.get("split_axis"):
                replacement["split_type"] = op["split_type"]
                replacement["split_axis"] = op["split_axis"]
            if op.get("boundary_rule"):
                replacement["boundary_rule"] = deepcopy(op["boundary_rule"])
            nodes[idx] = replacement
            for n in nodes:
                if n.get("parent_slot") == target_id:
                    n["parent_slot"] = op["slot_id"]
            scope_decisions.append(
                {
                    "target_id": target_id,
                    "target_kind": target_kind,
                    "disposition": "subsumed",
                    "subsumed_by": op["slot_id"],
                    "reason": op.get("reason")
                    or f"オーバーレイ {overlay['id']} により {op['slot_id']} に置換",
                }
            )
        elif kind == "removes":
            target_id = op["target_slot"]
            idx = find_index(target_id)
            if idx is None:
                continue
            to_drop = {target_id}
            changed = True
            while changed:
                changed = False
                for n in nodes:
                    if n.get("parent_slot") in to_drop and n.get("slot_id") not in to_drop:
                        to_drop.add(n["slot_id"])
                        changed = True
            nodes = [n for n in nodes if n.get("slot_id") not in to_drop]
            scope_decisions.append(
                {
                    "target_id": target_id,
                    "target_kind": target_kind,
                    "disposition": op["disposition"],
                    "reason": op["reason"],
                }
            )
    return nodes


def _apply_overlay_ops_to_entity_leaf(
    leaf_node: dict,
    overlay: dict,
    *,
    scope_decisions: list[dict],
) -> dict:
    """Apply entity-level overlay operations directly onto a supporting/minor entity LEAF branch.
    Maps core slot targets (e.g. B_REVENUE_MARGIN -> B_FLOOR_ECONOMICS) to replace generic floor
    questions cleanly with zero redundant overlapping siblings.
    """
    leaf = deepcopy(leaf_node)
    qs: list[dict] = list(leaf.get("questions", []))

    for op in overlay["operations"]:
        kind = op["op"]
        if kind == "specializes":
            mapped = SUPPORTING_SLOT_MAP.get(op["target_slot"], op["target_slot"])
            # Replace generic floor question for the mapped slot to avoid redundant overlap
            replaced = False
            new_qs: list[dict] = []
            for q in qs:
                if q.get("_slot_id") in (op["target_slot"], mapped) and not replaced:
                    new_qs.extend(_tag_questions(op["questions"], op["slot_id"]))
                    replaced = True
                elif q.get("_slot_id") in (op["target_slot"], mapped):
                    continue
                else:
                    new_qs.append(q)
            if not replaced:
                new_qs.extend(_tag_questions(op["questions"], op["slot_id"]))
            qs = new_qs
            leaf["origin_layer"] = "overlay"
        elif kind == "adds":
            qs.extend(_tag_questions(op["questions"], op["slot_id"]))
            leaf["origin_layer"] = "overlay"
        elif kind == "replaces":
            mapped = SUPPORTING_SLOT_MAP.get(op["target_slot"], op["target_slot"])
            qs = [q for q in qs if q.get("_slot_id") not in (op["target_slot"], mapped)]
            qs.extend(_tag_questions(op["questions"], op["slot_id"]))
            leaf["origin_layer"] = "overlay"
            scope_decisions.append(
                {
                    "target_id": op["target_slot"],
                    "target_kind": "branch",
                    "disposition": "subsumed",
                    "subsumed_by": op["slot_id"],
                    "reason": op.get("reason")
                    or f"オーバーレイ {overlay['id']} により {op['slot_id']} に置換",
                }
            )
        elif kind == "removes":
            mapped = SUPPORTING_SLOT_MAP.get(op["target_slot"], op["target_slot"])
            qs = [q for q in qs if q.get("_slot_id") not in (op["target_slot"], mapped)]
            scope_decisions.append(
                {
                    "target_id": op["target_slot"],
                    "target_kind": "branch",
                    "disposition": op["disposition"],
                    "reason": op["reason"],
                }
            )

    leaf["questions"] = qs
    return leaf


def compose(
    doc: dict,
    *,
    pack_id: str | None = None,
    overlays: list[str] | tuple[str, ...] = (),
    entities: list[dict] | None = None,
    schema_version: str | None = None,
    packs_dir: Path = PACKS_DIR,
    base_dir: Path | None = None,
) -> dict:
    a = doc["data"]
    need(a["mode"] == "設計" and not a.get("prior"), "MODE", "初回設計専用")

    if pack_id is not None:
        expected = effective_pack(a)
        need(
            pack_id == expected,
            "PACK",
            f"--pack ({pack_id}) が入力の domain_pack / analysis ({expected}) と一致しません",
        )
    resolved_pack_id = pack_id or effective_pack(a)
    pack = load_pack(resolved_pack_id, packs_dir=packs_dir)
    is_corp = resolved_pack_id == "corporate"

    overlay_refs: list[str] = []
    for ov in list(a.get("overlays", [])) + list(overlays):
        if ov not in overlay_refs:
            overlay_refs.append(ov)
    overlay_specs = [
        load_overlay(ov, packs_dir=packs_dir, base_dir=base_dir) for ov in overlay_refs
    ]
    for ov in overlay_specs:
        need(
            resolved_pack_id in ov["applies_to"],
            "OVERLAY",
            f"オーバーレイ {ov['id']} はパック {resolved_pack_id} に適用できません",
        )

    out_ver = schema_version or doc["schema_version"]
    entity_list = deepcopy(entities if entities is not None else a.get("entities_seed", []))
    # In v2.0, packs with entity_templates require >=1 orientation entity (G2);
    # auto-seed a representative entity if caller omitted entities_seed / --entities.
    if out_ver == "2.0" and not entity_list and pack.get("entity_templates"):
        default_kind = "business" if is_corp else "component"
        entity_list = [
            {
                "id": "ENT_MAIN",
                "name": a["subject"],
                "kind": default_kind,
                "tier": "core",
                "tier_reason": "初回設計時の代表構成主体（実査前に必要に応じて分割・確定）",
            }
        ]

    origin_base = "common" if resolved_pack_id == "general" else "domain"
    scope_decisions: list[dict] = []

    # 1. Build base pack slots
    base_nodes: list[dict] = []
    for slot in pack["slots"]:
        node = deepcopy(slot)
        node.setdefault("parent_slot", None)
        node["questions"] = _tag_questions(node.get("questions", []), node["slot_id"])
        node["origin_layer"] = origin_base
        node["entity_id"] = None
        base_nodes.append(node)

    # Split overlay operations into base-slot ops vs entity-template ops
    base_slot_ids = {n["slot_id"] for n in base_nodes}
    top_level_ops_overlays: list[dict] = []
    entity_level_overlays: list[dict] = []
    for ov in overlay_specs:
        top_ops = [
            op
            for op in ov["operations"]
            if (op.get("target_slot") in base_slot_ids)
            or (op.get("parent_slot") in base_slot_ids)
            or (op["op"] == "adds" and op.get("tree") and not op.get("parent_slot"))
        ]
        ent_ops = [op for op in ov["operations"] if op not in top_ops]
        if top_ops:
            top_level_ops_overlays.append(dict(ov, operations=top_ops))
        if ent_ops:
            entity_level_overlays.append(dict(ov, operations=ent_ops))

    for ov in top_level_ops_overlays:
        base_nodes = _apply_overlay_ops_to_container_nodes(
            base_nodes,
            ov,
            default_tree=pack["trees"][0]["name"],
            entity_id=None,
            scope_decisions=scope_decisions,
        )

    # 2. Build entity_decomposition nodes
    ent_tree_def = next(
        (t for t in pack["trees"] if t["role"] == "entity_decomposition"),
        pack["trees"][0],
    )
    ent_tree_name = ent_tree_def["name"]
    entity_templates = pack.get("entity_templates", {})
    entity_nodes: list[dict] = []

    if entity_list and entity_templates:
        by_id = {e["id"]: e for e in entity_list}
        has_child = set()
        for e in entity_list:
            if e.get("parent_entity_id"):
                has_child.add(e["parent_entity_id"])
            if e.get("segment"):
                for cid, cand in by_id.items():
                    if cid != e["id"] and e["segment"] in (cid, cand["name"]):
                        has_child.add(cid)

        seg_entities = [e for e in entity_list if e["kind"] == "segment" and e["id"] in has_child]
        leaf_entities = [
            e for e in entity_list if not (e["kind"] == "segment" and e["id"] in has_child)
        ]

        # Create segment container nodes, honoring nested segment parent_entity_id!
        seg_slot_by_key: dict[str, str] = {}
        for seg in seg_entities:
            seg_slot = f"SEG_{seg['id']}"
            seg_slot_by_key[seg["id"]] = seg_slot
            seg_slot_by_key[seg["name"]] = seg_slot

        for seg in seg_entities:
            seg_slot = seg_slot_by_key[seg["id"]]
            parent_seg = seg_slot_by_key.get(seg.get("parent_entity_id") or "")
            seg_axis = (
                f"{seg['name']}を構成する事業・法人単位"
                if is_corp
                else f"{seg['name']}を構成する構成主体単位"
            )
            seg_node: dict = {
                "slot_id": seg_slot,
                "tree": ent_tree_name,
                "parent_slot": parent_seg,
                "label": seg["name"],
                "is_container": True,
                "split_type": "entity_instance",
                "split_axis": seg_axis,
                "stop_when": f"{seg['name']}に属する全構成主体の論点設計が完了した時点。",
                "questions": [],
                "origin_layer": "target_specific",
                "entity_id": seg["id"],
            }
            if parent_seg is not None:
                seg_node["boundary_rule"] = {
                    "unit": f"{seg['name']}に属する下位区分・構成主体",
                    "split_example": f"{seg['name']}配下の独立した構成主体ごとに子枝へ分ける",
                    "keep_example": f"{seg['name']}と他の区分に属する主体を混在させない",
                }
            entity_nodes.append(seg_node)

        bound_overlay_ids: set[str] = set()
        for e in leaf_entities:
            if e.get("overlay"):
                ov_tmp = load_overlay(e["overlay"], packs_dir=packs_dir, base_dir=base_dir)
                bound_overlay_ids.add(e["overlay"])
                bound_overlay_ids.add(ov_tmp["id"])
        unbound_entity_overlays = [
            ov for ov in entity_level_overlays if ov["id"] not in bound_overlay_ids
        ]

        for ent in leaf_entities:
            parent_seg_slot = None
            if ent.get("parent_entity_id") in seg_slot_by_key:
                parent_seg_slot = seg_slot_by_key[ent["parent_entity_id"]]
            elif ent.get("segment") in seg_slot_by_key:
                parent_seg_slot = seg_slot_by_key[ent["segment"]]

            # Resolve overlays for this entity
            ent_overlays: list[dict] = []
            seen_ov_ids: set[str] = set()
            if ent.get("overlay"):
                ov_spec = load_overlay(ent["overlay"], packs_dir=packs_dir, base_dir=base_dir)
                need(
                    resolved_pack_id in ov_spec["applies_to"],
                    "OVERLAY",
                    f"オーバーレイ {ov_spec['id']} はパック {resolved_pack_id} に適用できません",
                )
                ent_overlays.append(ov_spec)
                seen_ov_ids.add(ov_spec["id"])
                if ov_spec["id"] not in overlay_refs:
                    overlay_refs.append(ov_spec["id"])
            if ent["tier"] == "core" and unbound_entity_overlays:
                for ov in unbound_entity_overlays:
                    if ov["id"] not in seen_ov_ids:
                        ent_overlays.append(ov)
                        seen_ov_ids.add(ov["id"])

            tier_slots = entity_templates.get(ent["tier"]) or entity_templates.get("minor", [])

            if ent["tier"] == "core":
                # Core entities get a Container Branch with 3-4 aspect leaf sub-branches
                ent_container_slot = f"ENT_{ent['id']}"
                ent_axis = (
                    f"{ent['name']}の事業構造・市場・採算・供給観点"
                    if is_corp
                    else f"{ent['name']}の構成・仕組み・実績・制約の分析観点"
                )
                ent_container: dict = {
                    "slot_id": ent_container_slot,
                    "tree": ent_tree_name,
                    "parent_slot": parent_seg_slot,
                    "label": ent["name"],
                    "is_container": True,
                    "split_type": "aspect_parallel",
                    "split_axis": ent_axis,
                    "stop_when": f"{ent['name']}の全主要論点について一次資料または不足資料を特定できた時点。",
                    "questions": [],
                    "origin_layer": "target_specific",
                    "entity_id": ent["id"],
                }
                if parent_seg_slot is not None:
                    ent_container["boundary_rule"] = (
                        {
                            "unit": f"{ent['name']}に属する事業実績・契約単位",
                            "split_example": f"{ent['name']}の商流・市場・採算・供給などの独立観点へ分ける",
                            "keep_example": f"{ent['name']}と他事業の合算指標や全社共通費を混在させない",
                        }
                        if is_corp
                        else {
                            "unit": f"{ent['name']}に属する一次記録・検証対象単位",
                            "split_example": f"{ent['name']}の定義・仕組み・実績・制約など独立した観点へ分ける",
                            "keep_example": f"{ent['name']}と他の構成要素の指標や前提を混在させない",
                        }
                    )

                local_nodes: list[dict] = []
                for tpl in tier_slots:
                    n = deepcopy(tpl)
                    n["tree"] = ent_tree_name
                    n["parent_slot"] = tpl.get("parent_slot") or ent_container_slot
                    n["questions"] = _tag_questions(n.get("questions", []), n["slot_id"])
                    n["origin_layer"] = origin_base
                    n["entity_id"] = ent["id"]
                    local_nodes.append(n)

                for ov in ent_overlays:
                    local_nodes = _apply_overlay_ops_to_container_nodes(
                        local_nodes,
                        ov,
                        default_tree=ent_tree_name,
                        entity_id=ent["id"],
                        scope_decisions=scope_decisions,
                        default_parent_slot=ent_container_slot,
                    )

                prefix = f"{ent['id']}__"
                local_slot_set = {n["slot_id"] for n in local_nodes}
                for n in local_nodes:
                    n["_uid"] = prefix + n["slot_id"]
                    ps = n.get("parent_slot")
                    if ps in local_slot_set:
                        n["_parent_uid"] = prefix + ps
                    else:
                        n["_parent_uid"] = ent_container_slot
                ent_container["_uid"] = ent_container_slot
                ent_container["_parent_uid"] = parent_seg_slot
                entity_nodes.append(ent_container)
                entity_nodes.extend(local_nodes)
            else:
                # Supporting & Minor entities are compact LEAF branches directly holding their tier questions!
                ent_leaf_slot = f"ENT_{ent['id']}"
                leaf_qs: list[dict] = []
                for tpl in tier_slots:
                    leaf_qs.extend(_tag_questions(tpl.get("questions", []), tpl["slot_id"]))
                ent_leaf: dict = {
                    "slot_id": ent_leaf_slot,
                    "tree": ent_tree_name,
                    "parent_slot": parent_seg_slot,
                    "label": ent["name"],
                    "is_container": False,
                    "stop_when": f"{ent['name']}の概要・実績水準・主要リスクおよび不足資料を特定できた時点。",
                    "questions": leaf_qs,
                    "origin_layer": "target_specific",
                    "entity_id": ent["id"],
                    "_uid": ent_leaf_slot,
                    "_parent_uid": parent_seg_slot,
                }
                for ov in ent_overlays:
                    ent_leaf = _apply_overlay_ops_to_entity_leaf(
                        ent_leaf,
                        ov,
                        scope_decisions=scope_decisions,
                    )
                entity_nodes.append(ent_leaf)
    elif not any(n["tree"] == ent_tree_name for n in base_nodes) and entity_templates.get("core"):
        # Legacy v1.0 path without entities_seed (e.g., design.py --model ...)
        local_nodes = []
        for tpl in entity_templates["core"]:
            n = deepcopy(tpl)
            n["tree"] = ent_tree_name
            n["parent_slot"] = tpl.get("parent_slot")
            n["questions"] = _tag_questions(n.get("questions", []), n["slot_id"])
            n["origin_layer"] = origin_base
            n["entity_id"] = None
            local_nodes.append(n)
        for ov in entity_level_overlays:
            local_nodes = _apply_overlay_ops_to_container_nodes(
                local_nodes,
                ov,
                default_tree=ent_tree_name,
                entity_id=None,
                scope_decisions=scope_decisions,
            )
        entity_nodes.extend(local_nodes)

    # Combine nodes ordered by pack["trees"]
    all_nodes: list[dict] = []
    for n in base_nodes + entity_nodes:
        n.setdefault("_uid", n["slot_id"])
        n.setdefault("_parent_uid", n.get("parent_slot"))
        all_nodes.append(n)

    def has_content(
        uid: str,
        nodes_by_uid: dict[str, dict],
        children_by_uid: dict[str | None, list[str]],
    ) -> bool:
        node = nodes_by_uid[uid]
        if node.get("questions"):
            return True
        return any(has_content(c, nodes_by_uid, children_by_uid) for c in children_by_uid.get(uid, []))

    nodes_by_uid = {n["_uid"]: n for n in all_nodes}
    children_by_uid: dict[str | None, list[str]] = {}
    for n in all_nodes:
        children_by_uid.setdefault(n["_parent_uid"], []).append(n["_uid"])

    all_nodes = [n for n in all_nodes if has_content(n["_uid"], nodes_by_uid, children_by_uid)]

    # Order all_nodes in tree-order DFS preorder
    tree_order = [t["name"] for t in pack["trees"]]
    tree_rank = {name: i for i, name in enumerate(tree_order)}
    remaining_uids = {n["_uid"] for n in all_nodes}
    ordered_nodes: list[dict] = []
    visited: set[str] = set()

    def dfs(uid: str) -> None:
        if uid in visited or uid not in remaining_uids:
            return
        visited.add(uid)
        ordered_nodes.append(nodes_by_uid[uid])
        for child_uid in children_by_uid.get(uid, []):
            dfs(child_uid)

    roots = [n for n in all_nodes if n["_parent_uid"] not in remaining_uids]
    roots.sort(key=lambda n: tree_rank.get(n["tree"], len(tree_order)))
    for root in roots:
        dfs(root["_uid"])

    uid_to_bid: dict[str, str] = {}
    for i, n in enumerate(ordered_nodes, 1):
        uid_to_bid[n["_uid"]] = f"B{i}"

    temp_branches: dict[str, dict] = {}
    for n in ordered_nodes:
        bid = uid_to_bid[n["_uid"]]
        p_uid = n["_parent_uid"]
        parent_bid = uid_to_bid.get(p_uid) if p_uid in uid_to_bid else None
        temp_branches[bid] = {
            "id": bid,
            "tree": n["tree"],
            "parent_id": parent_bid,
            "label": n["label"],
        }
    child_map = branch_children_map(temp_branches)
    depth_map = branch_depth_map(temp_branches)
    tree_defs_by_name = {t["name"]: t for t in pack["trees"]}

    branches: list[dict] = []
    questions: list[dict] = []
    input_gaps = list(a.get("gaps", []))
    reserved_qids = {g["question_id"] for g in input_gaps}
    q_seq = 1

    def next_qid() -> str:
        nonlocal q_seq
        while f"Q{q_seq}" in reserved_qids:
            q_seq += 1
        qid = f"Q{q_seq}"
        q_seq += 1
        return qid

    for n in ordered_nodes:
        bid = uid_to_bid[n["_uid"]]
        parent_bid = temp_branches[bid]["parent_id"]
        has_children = bool(child_map.get(bid))
        depth = depth_map[bid]

        br: dict = {
            "id": bid,
            "tree": n["tree"],
            "parent_id": parent_bid,
            "label": n["label"],
            "stop_when": n["stop_when"],
        }
        if has_children:
            st = n.get("split_type") or "aspect_parallel"
            sa = n.get("split_axis") or f"{n['label']}の細分化観点"
            br["split_type"] = st
            br["split_axis"] = sa
            if depth >= 1:
                br["boundary_rule"] = n.get("boundary_rule") or _default_boundary_rule(n["label"])
        elif n.get("split_type") and n.get("split_axis"):
            br["split_type"] = n["split_type"]
            br["split_axis"] = n["split_axis"]
            if n.get("boundary_rule"):
                br["boundary_rule"] = n["boundary_rule"]

        if n.get("entity_id"):
            br["entity_id"] = n["entity_id"]
        if n.get("slot_id") and not str(n["slot_id"]).startswith(("SEG_", "ENT_")):
            br["slot_id"] = n["slot_id"]
        if n.get("origin_layer"):
            br["origin_layer"] = n["origin_layer"]
        if has_children and not n.get("questions"):
            br["is_container"] = True

        if out_ver == "1.0":
            if parent_bid is None:
                parent_axis = tree_defs_by_name.get(n["tree"], {}).get(
                    "split_axis", f"{n['tree']}の主要分析観点"
                )
            else:
                parent_br = next(x for x in branches if x["id"] == parent_bid)
                parent_axis = parent_br.get("split_axis") or f"{parent_br['label']}の分解観点"
            grain_level = f"{n['tree']}_L{depth + 2}"
            br["axis"] = parent_axis
            br["grain"] = f"{n['tree']}の階層L{depth + 2}論点"
            br["granularity_level"] = grain_level

        branches.append(br)

        for qtpl in n.get("questions", []):
            qid = next_qid()
            q_slot = qtpl.get("_slot_id") or br.get("slot_id")
            q_obj: dict = {
                "id": qid,
                "branch_id": bid,
                "label": qtpl["label"],
                "question": qtpl["question"],
                "period": a["scope"],
                "purpose": qtpl["purpose"],
                "coverage": "未調査",
                "checked": "原資料の確認前",
                "request": qtpl["request"],
                "refs": [],
                "context": [],
                "counter_refs": [],
                "caveats": [],
            }
            if q_slot and not str(q_slot).startswith(("SEG_", "ENT_")):
                q_obj["slot_id"] = q_slot
            if br.get("entity_id"):
                q_obj["entity_id"] = br["entity_id"]
            if qtpl.get("requirements"):
                q_obj["requirements"] = deepcopy(qtpl["requirements"])
            if out_ver == "1.0":
                q_obj["granularity_level"] = br["granularity_level"]
            questions.append(q_obj)

    if input_gaps:
        gap_tree_def = next(
            (t for t in pack["trees"] if t["role"] == "exceptions_and_events"),
            pack["trees"][-1],
        )
        gap_tree_name = gap_tree_def["name"]
        existing_bids = {b["id"] for b in branches}
        b_seq = len(branches) + 1
        while f"B{b_seq}" in existing_bids:
            b_seq += 1
        gap_bid = f"B{b_seq}"
        gap_br: dict = {
            "id": gap_bid,
            "tree": gap_tree_name,
            "parent_id": None,
            "label": "依頼時引き継ぎ論点（追加確認事項）",
            "stop_when": "依頼時に引き継いだ未解決論点について一次資料での裏付けまたはスコープ判断が完了した時点。",
            "origin_layer": "target_specific",
        }
        if out_ver == "1.0":
            gap_br["axis"] = gap_tree_def.get("split_axis", f"{gap_tree_name}の主要分析観点")
            gap_br["grain"] = f"{gap_tree_name}の階層L2論点"
            gap_br["granularity_level"] = f"{gap_tree_name}_L2"
        branches.append(gap_br)

        for g in input_gaps:
            raw_q = g["question"].strip().rstrip("？?。")
            q_label = raw_q if len(raw_q) <= 40 else raw_q[:39] + "…"
            if not q_label:
                q_label = g["question_id"]
            gap_q: dict = {
                "id": g["question_id"],
                "branch_id": gap_bid,
                "label": q_label,
                "question": g["question"],
                "period": g["period"],
                "purpose": g["purpose"],
                "coverage": "未調査",
                "checked": g["checked"],
                "request": g["request"],
                "refs": [],
                "context": [],
                "counter_refs": [],
                "caveats": [],
            }
            if out_ver == "1.0":
                gap_q["granularity_level"] = gap_br["granularity_level"]
            questions.append(gap_q)

    # Deduplicate scope_decisions preserving order
    dedup_sd: list[dict] = []
    seen_sd: set[tuple] = set()
    for sd in scope_decisions:
        sd_key = (
            sd["target_id"],
            sd["target_kind"],
            sd["disposition"],
            sd.get("subsumed_by"),
            sd.get("prerequisite_question_id"),
        )
        if sd_key not in seen_sd:
            seen_sd.add(sd_key)
            dedup_sd.append(sd)
    scope_decisions = dedup_sd

    exclude_text = "、".join(a.get("exclude", [])) if a.get("exclude") else "なし"
    orientation = {
        "summary": f"{a['subject']}（範囲: {a['scope']}）に対する{pack['title']}の初回調査設計。目的: {a['purpose']}",
        "boundary": f"基準日 {a['as_of']} 時点の入手可能資料を対象（範囲: {a['scope']}、対象外: {exclude_text}）。",
        "entities": entity_list,
    }

    data: dict = {
        "id": "Evidence",
        "revision": "r1",
        "as_of": a["as_of"],
        "scope": a["subject"] + "　" + a["scope"],
        "sources": [],
        "facts": [],
        "branches": branches,
        "questions": questions,
        "reading_order": [q["id"] for q in questions],
        "highlights": [],
    }
    if out_ver == "2.0":
        data["domain_pack"] = resolved_pack_id
        data["analysis"] = pack["legacy_analysis"]
        if overlay_refs:
            data["overlays"] = overlay_refs
        data["orientation"] = orientation
        if scope_decisions:
            data["scope_decisions"] = scope_decisions
    else:
        data["analysis"] = a.get("analysis") or pack["legacy_analysis"]
        data["domain_pack"] = resolved_pack_id
        if overlay_refs:
            data["overlays"] = overlay_refs
        if entity_list:
            data["orientation"] = orientation
        if scope_decisions:
            data["scope_decisions"] = scope_decisions

    out = {
        "schema_version": out_ver,
        "example": doc["example"],
        "access": doc["access"],
        "kind": "research.output",
        "id": "Design",
        "revision": "r1",
        "input_id": doc["id"],
        "input_revision": doc["revision"],
        "state": "確認待ち",
        "data": data,
        "checks": [],
        "files": [{"format": "html", "path": "research.html"}] if a["web"] else [],
        "remaining": ["調査設計アウトライン（outline.md）の確認と承認"],
        "usable": "調査設計案",
        "resume_when": "対象範囲・構成主体Tier・分岐境界の確認後",
    }
    pair(doc, out)
    return out


def render_outline(doc: dict, out: dict) -> str:
    """Render a 1-page reviewable outline.md for human review prior to execution."""
    a = doc["data"]
    d = out["data"]
    branches = {b["id"]: b for b in d["branches"]}
    children = branch_children_map(branches)
    depths = branch_depth_map(branches)
    qs_by_branch: dict[str, list[dict]] = {}
    for q in d["questions"]:
        qs_by_branch.setdefault(q["branch_id"], []).append(q)

    pack_id = d.get("domain_pack") or effective_pack(d)
    lines: list[str] = [
        f"# 調査設計アウトライン: {a['subject']}",
        "",
        f"- **調査目的**: {a['purpose']}",
        f"- **対象期間・範囲**: {a['scope']}（基準日: {a['as_of']}）",
        f"- **ドメインパック**: `{pack_id}`",
        f"- **適用オーバーレイ**: {', '.join(f'`{o}`' for o in d.get('overlays', [])) or 'なし'}",
        f"- **総枝数 / 総問い数**: {len(d['branches'])} 枝 / {len(d['questions'])} 問",
        "",
    ]

    ori = d.get("orientation")
    if ori:
        lines.extend(
            [
                "## 全体地図・前提境界（Orientation）",
                "",
                f"- **概要**: {ori['summary']}",
                f"- **分析境界**: {ori['boundary']}",
                "",
            ]
        )
        if ori.get("entities"):
            ent_by_id = {e["id"]: e for e in ori["entities"]}

            def eff_ent(bid: str) -> str | None:
                cur: str | None = bid
                while cur is not None:
                    if branches[cur].get("entity_id"):
                        return branches[cur]["entity_id"]
                    cur = branches[cur].get("parent_id")
                return None

            # Direct question counts per entity
            direct_counts: dict[str, int] = {e["id"]: 0 for e in ori["entities"]}
            for q in d["questions"]:
                eid = q.get("entity_id") or eff_ent(q["branch_id"])
                if eid in direct_counts:
                    direct_counts[eid] += 1

            # Roll up child entity counts into parent segment entities
            child_ents: dict[str, list[str]] = {e["id"]: [] for e in ori["entities"]}
            for e in ori["entities"]:
                pid = e.get("parent_entity_id")
                if pid and pid in child_ents:
                    child_ents[pid].append(e["id"])
                elif e.get("segment"):
                    for cid, cand in ent_by_id.items():
                        if cid != e["id"] and e["segment"] in (cid, cand["name"]):
                            child_ents[cid].append(e["id"])
                            break

            def total_ent_qs(eid: str, seen: set[str] | None = None) -> int:
                seen = seen or set()
                if eid in seen:
                    return 0
                seen.add(eid)
                return direct_counts.get(eid, 0) + sum(
                    total_ent_qs(c, seen) for c in child_ents.get(eid, [])
                )

            group_col = "セグメント" if pack_id == "corporate" else "親区分"
            lines.extend(
                [
                    "### 構成エンティティと重要度区分（Materiality Tiers）",
                    "",
                    f"| ID | 名称 | 種別 | {group_col} | Tier | 区分理由 | オーバーレイ | 予定問い数 |",
                    "|---|---|---|---|---|---|---|---:|",
                ]
            )
            for e in ori["entities"]:
                q_cnt = total_ent_qs(e["id"])
                lines.append(
                    f"| `{e['id']}` | {e['name']} | {e['kind']} | {e.get('segment') or e.get('parent_entity_id') or '-'} "
                    f"| `{e['tier']}` | {e['tier_reason']} | {e.get('overlay', '-')} | {q_cnt} |"
                )
            lines.append("")

    lines.extend(["## N階層ロジックツリー設計", ""])
    trees_seen: list[str] = []
    for b in d["branches"]:
        if b["tree"] not in trees_seen:
            trees_seen.append(b["tree"])

    def walk_branch(bid: str, code: str) -> None:
        br = branches[bid]
        indent = "  " * depths[bid]
        has_kids = bool(children.get(bid))
        has_qs = bool(qs_by_branch.get(bid))
        if has_kids and has_qs:
            tag = "[Hybrid]"
        elif has_kids or br.get("is_container"):
            tag = "[Container]"
        else:
            tag = "[Leaf]"
        meta = []
        if br.get("slot_id"):
            meta.append(f"slot=`{br['slot_id']}`")
        if br.get("split_type"):
            meta.append(f"split=`{br['split_type']}`: {br['split_axis']}")
        meta_str = f" ({', '.join(meta)})" if meta else ""
        lines.append(f"{indent}- **{code} {br['label']}** `{bid}` {tag}{meta_str}")
        if br.get("boundary_rule"):
            rule = br["boundary_rule"]
            lines.append(
                f"{indent}  - 境界ルール: 単位={rule['unit']} / 分ける例={rule['split_example']} / 混ぜない例={rule['keep_example']}"
            )
        lines.append(f"{indent}  - 終了条件: {br['stop_when']}")
        for q in qs_by_branch.get(bid, []):
            lines.append(f"{indent}  - `{q['id']}` {q['label']}: {q['question']}")
        for j, cid in enumerate(children.get(bid, []), 1):
            walk_branch(cid, f"{code}.{j}")

    for t_idx, tree in enumerate(trees_seen, 1):
        lines.append(f"### {t_idx}. {tree}")
        roots = [b["id"] for b in d["branches"] if b["tree"] == tree and b["parent_id"] is None]
        for r_idx, rid in enumerate(roots, 1):
            walk_branch(rid, f"{t_idx}.{r_idx}")
        lines.append("")

    if d.get("scope_decisions"):
        lines.extend(
            [
                "## スコープ判断（Scope Decisions）",
                "",
                "| 対象ID | 種別 | 区分 | 吸収先 / 前提 | 理由 |",
                "|---|---|---|---|---|",
            ]
        )
        for sd in d["scope_decisions"]:
            ref = sd.get("subsumed_by") or sd.get("prerequisite_question_id") or "-"
            lines.append(
                f"| `{sd['target_id']}` | `{sd['target_kind']}` | `{sd['disposition']}` | {ref} | {sd['reason']} |"
            )
        lines.append("")

    lines.extend(
        [
            "## 実査着手前の確認チェックリスト",
            "",
            "- [ ] 対象の構成エンティティ（事業・法人・章・モジュール等）に抜け漏れはないか",
            "- [ ] `core` / `supporting` / `minor` の重要度区分と理由に違和感はないか",
            "- [ ] 各親枝の `split_type` / `split_axis` と L3+ `boundary_rule` に重複・混在はないか",
            "- [ ] 適用オーバーレイの固有観点・前提式は対象の実態に合致しているか",
            "- [ ] `scope_decisions` で保留・置換した項目に実査で必要な論点が隠れていないか",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Compose a v2.0 research design from declarative packs.")
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--pack", default=None)
    parser.add_argument("--overlay", action="append", default=[])
    parser.add_argument("--entities", type=Path, default=None)
    parser.add_argument("--outline", type=Path, default=None)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()

    doc = read(args.input)
    entities = load_entities(args.entities) if args.entities else None
    result = compose(
        doc,
        pack_id=args.pack,
        overlays=args.overlay,
        entities=entities,
        schema_version=doc["schema_version"],
        base_dir=args.input.resolve().parent,
    )
    mode = "w" if args.overwrite else "x"
    with args.output.open(mode) as f:
        yaml.safe_dump(result, f, allow_unicode=True, sort_keys=False)
    if args.outline:
        args.outline.parent.mkdir(parents=True, exist_ok=True)
        args.outline.write_text(render_outline(doc, result))
    print("OK", args.output)


if __name__ == "__main__":
    main()
