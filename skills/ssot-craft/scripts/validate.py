# /// script
# requires-python = ">=3.10"
# dependencies = ["PyYAML>=6,<7", "jsonschema[format]>=4.20,<5", "pymupdf>=1.24,<2"]
# ///
from pathlib import Path

from contract import (
    check_evidence,
    check_fk,
    cli,
    current_schema_version,
    effective_pack,
    load_files,
    need,
    read,
    require_files,
    resolve_design_path,
    validate_pair,
    verify_design_lineage,
    verify_gaps,
)

_CURRENT_OUT_PATH: Path | None = None


def _after_design_lineage(a_env, b_env, base, check_files):
    if not check_files:
        return
    if b_env.get("schema_version") != "2.0":
        return
    a = a_env.get("data", {})
    d = b_env.get("data", {})
    if a.get("mode") != "実査":
        return
    ref = a.get("design_ref")
    if not ref:
        return
    design_path = resolve_design_path(base, ref)
    need(
        design_path is not None,
        "DESIGN_REF",
        f"design_ref の設計ファイルが見つかりません: {ref}",
    )
    if _CURRENT_OUT_PATH is not None:
        need(
            design_path.resolve() != _CURRENT_OUT_PATH.resolve(),
            "DESIGN_REF",
            "design_ref に自分自身の出力ファイルを指定できません",
        )
    design_doc = read(design_path)
    need(
        isinstance(design_doc, dict) and design_doc.get("kind") == "research.output",
        "DESIGN_REF",
        f"design_ref は research.output である必要があります: {ref}",
    )
    need(
        design_doc != b_env,
        "DESIGN_REF",
        "design_ref に自分自身の出力ファイルを指定できません",
    )
    design_data = design_doc.get("data")
    verify_design_lineage(
        a,
        d,
        design_data,
        base=base,
        design_dir=design_path.parent,
        exec_out_path=_CURRENT_OUT_PATH,
        design_path=design_path,
    )


def domain(a, d, files, done):
    ver = current_schema_version()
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
    if a.get("analysis") is not None and d.get("analysis") is not None:
        need(a["analysis"] == d["analysis"], "TREE", "分析の種類が異なります")
    need(effective_pack(a) == effective_pack(d), "TREE", "ドメインパックが異なります")
    if ver == "2.0" and a["mode"] == "実査":
        need(
            bool(a.get("design_ref")) and bool(d.get("design_ref")),
            "DESIGN_REF",
            "v2.0 の実査には入出力とも design_ref が必要です",
        )
        need(
            a.get("design_ref") == d.get("design_ref"),
            "DESIGN_REF",
            "入出力の design_ref が一致しません",
        )
    elif a.get("design_ref") and d.get("design_ref"):
        need(
            a["design_ref"] == d["design_ref"],
            "DESIGN_REF",
            "入出力の design_ref が一致しません",
        )
    verify_gaps(
        a.get("gaps", []),
        q,
        d.get("scope_decisions", ()),
        d.get("tree_changes", ()),
    )
    if a["mode"] == "掲載先更新":
        need(
            a.get("prior") == d and a.get("page_links") and not a.get("gaps"),
            "VERSION",
            "掲載先更新は同版の台帳に限定します",
        )
    elif a.get("prior"):
        import re

        prior_ver = (
            "2.0"
            if any(k in a["prior"] for k in ("domain_pack", "orientation"))
            else "1.0"
        )
        check_evidence(a["prior"], schema_version=prior_ver)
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


def pair(a, b, *, base=None, check_files=False, assets=None):
    return validate_pair(
        domain,
        a,
        b,
        base=base,
        check_files=check_files,
        assets=assets,
        after=_after_design_lineage if check_files else None,
    )


def load_pair(inp, out, check_files=False, assets=None):
    global _CURRENT_OUT_PATH
    prev = _CURRENT_OUT_PATH
    _CURRENT_OUT_PATH = Path(out).resolve()
    try:
        return load_files(pair, inp, out, check_files, assets)
    finally:
        _CURRENT_OUT_PATH = prev


if __name__ == "__main__":
    cli(load_pair)
