"""Run with pytest. Each CLI runs in a clean interpreter, like an isolated installation."""

import json
import os
import re
import shutil
import subprocess
import sys
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf
import pytest
import yaml
from pptx import Presentation
from research_case import financial_case, load, write

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"
P, R, U, S, E, G = (
    "research-craft ssot-craft understanding-deck storyline-craft explanation-deck pptx-craft".split()
)
CHILDREN = [R, U, S, E, G]
GENERATORS = {R: "web", U: "render", S: "text", E: "render", G: "render"}
TYPES = {U: "understanding", E: "explanation", G: "general"}


def run(script, *args, error=None):
    result = subprocess.run(
        [sys.executable, str(script), *map(str, args)],
        capture_output=True,
        text=True,
        cwd=script.parent,
        env=dict(os.environ, PYTHONPATH="", PYTHONDONTWRITEBYTECODE="1"),
    )
    text = result.stderr + result.stdout
    if error is None:
        assert result.returncode == 0, text
    else:
        assert result.returncode != 0 and error in text, text
    return text


def validate(name, base, *opts, error=None):
    return run(
        SKILLS / name / "scripts/validate.py",
        base / "input.yaml",
        base / "output.yaml",
        *opts,
        error=error,
    )


def fixture(tmp_path, name):
    return shutil.copytree(SKILLS / name / "examples", tmp_path / name)


def mutate(path, fn):
    d = load(path)
    fn(d)
    write(path, d)


@pytest.mark.parametrize("name", [P, *CHILDREN])
def test_examples_and_independence(name):
    skill = SKILLS / name
    for pair in [("input", "output"), ("blocked-input", "blocked")] + (
        [("raw-input", "raw-output")] if name == U else []
    ):
        run(skill / "scripts/validate.py", *[skill / "examples" / f"{k}.yaml" for k in pair])
    text = (skill / "SKILL.md").read_text()
    front = yaml.safe_load(text.split("---")[1])
    assert front["license"] == "MIT" and front["name"] == name
    assert "誰が誰に何をしたか" in text and "依頼者にYAMLの手書きを求めない" in text
    if name != P:
        assert not any(s in text for s in [P, *CHILDREN] if s != name)
    for path in [
        skill / "SKILL.md",
        *skill.glob("references/*.schema.yaml"),
        *skill.glob("assets/**/*.yaml"),
    ]:
        assert not re.search("[①②③④]", path.read_text())
    assert all((skill / link).is_file() for link in re.findall(r"\]\(([^):]+)\)", text))
    for f in ("references/input.schema.yaml", "references/output.schema.yaml"):
        assert load(skill / f)["$schema"] == "https://json-schema.org/draft/2020-12/schema"


def test_common_code_is_identical():
    for path in [
        "deck_lib",
        "pptx_lint",
        "_fact_deck_primitives",
        "_fact_deck_pl",
        "_fact_deck_evidence",
        "contract",
    ]:
        assert len({(SKILLS / name / f"scripts/{path}.py").read_bytes() for name in TYPES}) == 1
    for path in ["render_fact_deck", "check_fact_pages"]:
        assert (SKILLS / U / f"scripts/{path}.py").read_bytes() == (
            SKILLS / G / f"scripts/{path}.py"
        ).read_bytes()
    assert (
        len({(SKILLS / name / "scripts/contract.py").read_bytes() for name in [P, *CHILDREN]}) == 1
    )


@pytest.mark.parametrize("name", CHILDREN)
def test_standalone(name):
    with TemporaryDirectory(dir="/tmp") as tmp:
        skill = shutil.copytree(
            SKILLS / name, Path(tmp) / name, ignore=shutil.ignore_patterns("__pycache__")
        )
        base = skill / "examples"
        scripts = skill / "scripts"
        args = [base / "input.yaml", base / "output.yaml"]
        for p in args:
            mutate(p, lambda d: d.update(example=False))
        run(scripts / "validate.py", *args)
        run(scripts / (GENERATORS[name] + ".py"), *args)
        run(scripts / "validate.py", *args, "--check-files")
        if name in TYPES:
            files = {f["format"]: base / f["path"] for f in load(args[1])["files"]}
            result = run(
                scripts / "pptx_lint.py",
                files["pptx"],
                "--deck-type",
                TYPES[name],
                "--pdf",
                files["pdf"],
                "--input",
                args[0],
                "--output",
                args[1],
            )
            assert "0 FAIL" in result
            with pymupdf.open(files["pdf"]) as pdf:
                assert len(pdf) == len(Presentation(files["pptx"]).slides)
                assert "架空の記入例" not in pdf[0].get_text()
            if name == U:
                assert (base / "understanding.md").read_text().count("## p.") == 4
            if name == E:
                prs = Presentation(files["pptx"])
                next(
                    sh for sh in prs.slides[0].shapes if sh.has_text_frame and "万通、" in sh.text
                ).text = "売上も50％伸びた。"
                prs.save(files["pptx"])
                run(
                    scripts / "pptx_lint.py",
                    files["pptx"],
                    "--deck-type",
                    "explanation",
                    error="L1-14",
                )
            if name == G:
                a, b = map(load, args)
                a["data"].update(
                    task="修正",
                    materials=[
                        dict(title="資料", revision="r1", access="社内", location="slides.pptx")
                    ],
                    replacements=[
                        dict(page=1, before=b["data"]["pages"][0]["title"], after="新しい表題")
                    ],
                )
                b["data"]["changes"] = ["表題を修正"]
                b["data"]["pages"][0]["title"] = "新しい表題"
                for f in b["files"]:
                    f["path"] = "updated." + f["format"]
                write(args[0], a)
                write(args[1], b)
                run(scripts / "render.py", *args)
                with pymupdf.open(base / "updated.pdf") as pdf:
                    assert "新しい表題" in pdf[0].get_text()
                a["data"].update(task="変換", target_format="pdf")
                b["files"] = [dict(path="converted.pdf", format="pdf")]
                write(args[0], a)
                write(args[1], b)
                run(scripts / "render.py", *args)
                with pymupdf.open(base / "converted.pdf") as pdf:
                    assert "新しい表題" not in pdf[0].get_text()
        if name == R:
            html = (base / "research.html").read_text()
            assert (
                "report.pdf#page=2" in html
                and "認証手段の変更" in html
                and '"example": false' in html
            )
        if name == S:
            text = (base / "story.md").read_text()
            assert "売上も20％伸びた" not in text.split("## 説明から除いた主張")[0]
            assert "見直しの条件" in text and "口頭練習" in text


@pytest.mark.parametrize(
    "field,value",
    [
        ("title", "差し替え"),
        ("message", "売上も20％伸びた。"),
        ("bullets", ["売上も20％伸びた。"]),
        ("caveats", ["無条件"]),
        ("bullets", ["前年上期50万通、当年上期120万通。"]),
        ("series", ["F2", "F1"]),
    ],
)
def test_approved_copy(tmp_path, field, value):
    project = fixture(tmp_path, P)
    base = project / "explanation"

    def change(d):
        page = d["data"]["pages"][0]
        (page["visual"] if field == "series" else page)[field] = value

    mutate(base / "output.yaml", change)
    validate(E, base, error="COPY")
    run(SKILLS / P / "scripts/reconcile.py", project, error="COPY")


@pytest.mark.parametrize(
    "case,error",
    [
        ("display", "DISPLAY"),
        ("calc", "CALC"),
        ("missing-order", "READING_ORDER"),
        ("parent-tree", "TREE"),
        ("mixed", "GRAIN"),
        ("total", "GRAIN"),
        ("three", "TREE"),
        ("failed", "SCHEMA"),
        ("gap", "GAP"),
        ("source", "PAGE"),
        ("conflict", "SCHEMA"),
        ("type", "SCHEMA"),
        ("period", "SCHEMA"),
        ("bad-id", "FK"),
        ("missing", "FILES"),
    ],
)
def test_bad_evidence(tmp_path, case, error):
    base = fixture(tmp_path, R)
    a, b = [load(base / f"{k}.yaml") for k in ("input", "output")]
    d = b["data"]
    f = d["facts"][2]
    q = d["questions"][1]
    if case == "display":
        f["value"] = "50％増"
    if case == "calc":
        f.update(number=50, value="50％増")
    if case == "missing-order":
        d["reading_order"].pop()
    if case == "parent-tree":
        d["branches"][1]["tree"] = "全社"
    if case == "mixed":
        for j, (label, level) in enumerate(
            [("全社の収益構造", "全社"), ("個別契約の検収日", "契約")]
        ):
            d["branches"].append(
                dict(d["branches"][1], id="Mix" + str(j), label=label, granularity_level=level)
            )
    if case == "total":
        q["branch_id"] = "B1"
    if case == "three":
        a["data"]["analysis"] = d["analysis"] = "企業分析"
    if case == "failed":
        b["checks"][0]["result"] = "不合格"
    if case == "gap":
        a["data"]["gaps"] = [
            dict(
                load(SKILLS / U / "examples/output.yaml")["data"]["gaps"][0],
                question_id="Q3",
                question="請求単価はいくらか。",
            )
        ]
    if case == "conflict":
        q.update(counter_refs=["F3"])
    if case == "type":
        a["data"]["web"] = "true"
    if case == "period":
        del f["period"]
    if case == "bad-id":
        f["calculation"]["inputs"][0] = "Missing"
    if case == "source":
        (base / "research.html").write_text("test")
        mutate(base / "catalog.yaml", lambda c: c["S8"].update(physical=400))
    write(base / "input.yaml", a)
    write(base / "output.yaml", b)
    validate(R, base, *(["--check-files"] if case in ("missing", "source") else []), error=error)


def test_gaps_and_order(tmp_path):
    base = fixture(tmp_path, U)
    mutate(base / "output.yaml", lambda d: d["data"]["gaps"][0].update(purpose=""))
    validate(U, base, error="SCHEMA")
    base = fixture(tmp_path, E)
    for k in ("input", "output"):
        mutate(
            base / f"{k}.yaml",
            lambda d: (
                d["data"]
                .get("approved_pages", d["data"].get("pages"))[0]["visual"]["series"]
                .reverse()
            ),
        )
    validate(E, base, error="ORDER")


def test_manuscript(tmp_path):
    base = fixture(tmp_path, E)
    a, b = [load(base / f"{k}.yaml") for k in ("input", "output")]
    b["data"]["story"] = a["data"].pop("story")
    b["data"]["evidence"] = a["data"].pop("evidence")
    a["data"]["materials"] = load(SKILLS / R / "examples/input.yaml")["data"]["materials"]
    write(base / "input.yaml", a)
    write(base / "output.yaml", b)
    validate(E, base)
    del b["data"]["evidence"]
    write(base / "output.yaml", b)
    validate(E, base, error="VERSION")


def test_same_revision_web(tmp_path):
    base = fixture(tmp_path, R)
    a, b = [load(base / f"{k}.yaml") for k in ("input", "output")]
    link = dict(
        evidence_id="E1",
        evidence_revision="r1",
        question_id="Q1",
        label="総通数の推移",
        document="report.pdf",
        revision="r1",
        page=2,
        access="社内",
    )
    a["data"].update(mode="掲載先更新", prior=deepcopy(b["data"]), page_links=[link])
    write(base / "input.yaml", a)
    run(SKILLS / R / "scripts/web.py", base / "input.yaml", base / "output.yaml")
    validate(R, base, "--check-files")
    html = (base / "research.html").read_text()
    data = json.loads(html.split("const D=", 1)[1].split(";\n", 1)[0])
    assert data["links"] == [link] and data["facts"] == b["data"]["facts"]
    mutate(base / "output.yaml", lambda d: d["data"]["questions"][0].update(answer="改変"))
    validate(R, base, error="VERSION")
    b["revision"] = b["data"]["revision"] = "r2"
    write(base / "output.yaml", b)
    validate(R, base, error="VERSION")


@pytest.mark.parametrize(
    "model", ["deli", "lease", "manufacturing", "projects", "restaurant", "sms", None]
)
def test_different_subject(tmp_path, model):
    base = fixture(tmp_path, R)
    a = load(base / "input.yaml")
    a["data"].update(
        mode="設計",
        subject="あおば倉庫",
        scope="2026年",
        purpose="今年の収益源を確認する。",
        analysis="企業分析" if model else "一般",
    )
    del a["data"]["materials"]
    write(base / "input.yaml", a)
    run(
        SKILLS / R / "scripts/design.py",
        base / "input.yaml",
        base / "draft.yaml",
        *(["--model", model] if model else []),
    )
    draft = load(base / "draft.yaml")["data"]
    assert not draft["facts"] and all(q["coverage"] == "未調査" for q in draft["questions"])
    if model:
        assert {b["tree"] for b in draft["branches"]} == {"全社", "個別事業", "個別事象"}
    assert "つばめ通信" not in str(draft) and "GPU" not in str(draft)
    if model != "sms":
        assert "SMS" not in str(draft)


@pytest.mark.parametrize(
    "field,value,error",
    [
        ("output_id", "Missing", "VERSION"),
        ("output_revision", "r2", "STALE"),
        ("input_id", "Unknown", "VERSION"),
        ("directory", "missing", "No such file"),
    ],
)
def test_invalid_run(tmp_path, field, value, error):
    base = fixture(tmp_path, P)
    mutate(base / "output.yaml", lambda b: b["data"]["runs"][0].update({field: value}))
    validate(P, base, error=error)


def test_partial_and_latest(tmp_path):
    base = fixture(tmp_path, P)
    a, b = [load(base / f"{k}.yaml") for k in ("input", "output")]
    a["data"]["requested"] = ["understanding"]
    b["data"]["runs"] = b["data"]["runs"][:2]
    b["data"]["deliveries"] = ["Run2"]
    write(base / "input.yaml", a)
    write(base / "output.yaml", b)
    validate(P, base)
    second = shutil.copytree(base / "research", base / "r2")
    prior = load(second / "output.yaml")["data"]
    mutate(second / "input.yaml", lambda doc: doc["data"].update(prior=prior))

    def revise(doc):
        doc["revision"] = doc["data"]["revision"] = "r2"

    mutate(second / "output.yaml", revise)
    b["data"]["runs"].append(
        dict(b["data"]["runs"][0], directory="r2", id="New", output_revision="r2")
    )
    write(base / "output.yaml", b)
    validate(P, base, error="STALE")
    mutate(
        base / "understanding/output.yaml",
        lambda d: d["data"]["gaps"][0].update(question_id="Fee", question="単価はいくらか。"),
    )
    validate(P, base, error="GAP")


def test_multiple_audiences(tmp_path):
    base = fixture(tmp_path, P)
    a, b = [load(base / f"{k}.yaml") for k in ("input", "output")]
    audience = "経営陣"
    a["data"]["audiences"].append(audience)
    for original in b["data"]["runs"][2:4]:
        run2 = deepcopy(original)
        for k in ("id", "directory", "input_id", "output_id"):
            run2[k] += "B"
        run2["audience"] = audience
        dest = shutil.copytree(base / original["directory"], base / run2["directory"])
        src, out = [load(dest / f"{k}.yaml") for k in ("input", "output")]
        src["id"] = out["input_id"] = run2["input_id"]
        src["data"]["audience"] = audience
        out["id"] = run2["output_id"]
        if run2["kind"] == "story":
            out["data"].update(id=out["id"], audience=audience)
            story = out["data"]
        else:
            src["data"]["story"] = story
            run2["uses"][1]["id"] = "Run3B"
        write(dest / "input.yaml", src)
        write(dest / "output.yaml", out)
        b["data"]["runs"].append(run2)
        b["data"]["deliveries"].append(run2["id"])
    write(base / "input.yaml", a)
    write(base / "output.yaml", b)
    validate(P, base)
    assert "Run4B" in run(SKILLS / P / "scripts/reconcile.py", base, "--changed", "Run3B")
    mutate(base / "output.yaml", lambda d: d["data"]["runs"][-1]["uses"][1].update(id="Run3"))
    validate(P, base, error="HANDOFF")


def test_requirements(tmp_path):
    base = fixture(tmp_path, P)
    mutate(base / "output.yaml", lambda d: d["data"].update(decisions=[]))
    validate(P, base, error="SCHEMA")
    tests = ROOT / "tests"
    assert set(load(tests / "baseline.yaml")) == {f"R{i:02}" for i in range(1, 25)}
    run(
        SKILLS / P / "scripts/check_requirements.py",
        tests / "baseline.yaml",
        tests / "requirements.yaml",
    )
    old = load(base / "requirements.yaml")
    for key in (
        "request",
        "owner",
        "acceptance",
        "deliverable",
        "reason",
        "evidence",
        "decision",
        "status",
    ):
        write(base / "requirements.yaml", {"R01": dict(old["R01"], **{key: None})})
        run(
            SKILLS / P / "scripts/check_requirements.py",
            base / "baseline.yaml",
            base / "requirements.yaml",
            error=key,
        )
    for data, error in [
        ({}, "脱落"),
        ({"R01": dict(old["R01"], deliverable="別の成果物")}, "維持項目"),
        ({"R01": dict(old["R01"], evidence="missing")}, "確認資料"),
    ]:
        write(base / "requirements.yaml", data)
        run(
            SKILLS / P / "scripts/check_requirements.py",
            base / "baseline.yaml",
            base / "requirements.yaml",
            error=error,
        )


def test_financial_and_navigation(tmp_path):
    base = fixture(tmp_path, U)
    scripts = SKILLS / U / "scripts"
    a, b = financial_case(SKILLS / U, base)
    run(scripts / "render.py", base / "input.yaml", base / "output.yaml")
    validate(U, base, "--check-files")
    lint = run(
        scripts / "pptx_lint.py",
        base / "understanding.pptx",
        "--deck-type",
        "understanding",
        "--pdf",
        base / "understanding.pdf",
        "--input",
        base / "input.yaml",
        "--output",
        base / "output.yaml",
    )
    assert "0 FAIL / 0 WARN" in lint
    with pymupdf.open(base / "understanding.pdf") as pdf:
        assert len(pdf) == len(pdf.get_toc()) == 32
        assert sum(len(page.get_links()) for page in pdf) == 47
        assert "1/16" in pdf[2].get_text() and "16/16" in pdf[17].get_text()
        assert "△2.0" in pdf[2].get_text() and "100.1" in pdf[2].get_text()
        assert "算出不可" in pdf[5].get_text() and "60.0%" in pdf[6].get_text()
        assert "連結調整" in pdf[7].get_text() and pdf[19].get_images()
    md = (base / "understanding.md").read_text()
    assert md.count("## p.") == 32 and "訂正前" in md and "取消分を含む" in md
    for kind in ["PL", "BRIDGE", "COST", "CONSOLIDATION"]:
        bad = deepcopy(a)
        ids = {"PL": "A4", "BRIDGE": "A24", "COST": "A20", "CONSOLIDATION": "A27"}
        f = next(f for f in bad["data"]["evidence"]["facts"] if f["id"] == ids[kind])
        f.update(number=777, value="777百万円")
        write(base / "input.yaml", bad)
        validate(U, base, error=kind)
    write(base / "input.yaml", a)
    mutate(base / "catalog.yaml", lambda c: c["S9"].update(crop=[0, 0, 24, 24]))
    run(scripts / "render.py", base / "input.yaml", base / "output.yaml", error="CROP")


def test_handoff_and_page_update(tmp_path):
    base = fixture(tmp_path, P)
    for name, folder in [(R, "research"), (U, "understanding"), (S, "story"), (E, "explanation")]:
        work = base / folder
        for item in ("catalog.yaml", "report.pdf"):
            src = SKILLS / name / "examples" / item
            if src.is_file():
                shutil.copy(src, work)
        run(
            SKILLS / name / "scripts" / (GENERATORS[name] + ".py"),
            work / "input.yaml",
            work / "output.yaml",
        )
    run(SKILLS / P / "scripts/reconcile.py", base, "--check-files")
    a = load(base / "research/input.yaml")
    prior = load(base / "research/output.yaml")["data"]
    a["data"].update(
        mode="掲載先更新",
        prior=prior,
        page_links=[
            dict(
                evidence_id="E1",
                evidence_revision="r1",
                question_id="Q1",
                label="総通数の推移",
                document="../understanding/understanding.pdf",
                revision="r1",
                page=2,
                access="社内",
            )
        ],
    )
    write(base / "research/input.yaml", a)
    run(SKILLS / R / "scripts/web.py", base / "research/input.yaml", base / "research/output.yaml")
    validate(P, base, "--check-files")
    a["data"]["page_links"][0]["page"] = 4
    write(base / "research/input.yaml", a)
    validate(P, base, error="NAV")
    a["data"]["page_links"][0]["page"] = 2
    write(base / "research/input.yaml", a)
    (base / "story/story.md").unlink()
    validate(P, base, "--check-files", error="FILES")


def test_explanation_order_and_copy(tmp_path):
    base = fixture(tmp_path, E)
    a, b = [load(base / f"{k}.yaml") for k in ("input", "output")]
    first = b["data"]["pages"][0]
    intro = deepcopy(first)
    intro.update(
        title="配信数とは何か",
        message="つばめ通信は取消分も配信数に含めて集計した。",
        role="導入",
        visual={"type": "文章", "reason": "先に集計条件を定義する。"},
        bullets=["請求通数は別に集計する。"],
    )
    first["page"] = 2
    b["data"]["pages"].insert(0, intro)
    a["data"]["approved_pages"] = deepcopy(b["data"]["pages"])
    a["data"]["approved_titles"] = [p["title"] for p in b["data"]["pages"]]
    write(base / "input.yaml", a)
    write(base / "output.yaml", b)
    run(SKILLS / E / "scripts/render.py", base / "input.yaml", base / "output.yaml")
    with pymupdf.open(base / "explanation.pdf") as doc:
        assert len(doc) == 2 and intro["message"] in doc[0].get_text()
    first["visual"]["display_values"][1] = "500万通"
    a["data"]["approved_pages"] = deepcopy(b["data"]["pages"])
    write(base / "input.yaml", a)
    write(base / "output.yaml", b)
    validate(E, base, error="DISPLAY")
    run(
        SKILLS / E / "scripts/pptx_lint.py",
        base / "explanation.pptx",
        "--deck-type",
        "explanation",
        "--input",
        base / "input.yaml",
        "--output",
        base / "output.yaml",
        error="L1-14",
    )


def test_lint_references(tmp_path):
    from pptx.opc.constants import RELATIONSHIP_TYPE
    from pptx.oxml.ns import qn
    from pptx.oxml.xmlchemy import OxmlElement
    from pptx.util import Inches

    prs = Presentation()
    first, second, third = [prs.slides.add_slide(prs.slide_layouts[6]) for _ in range(3)]
    shape = first.shapes.add_textbox(Inches(1), Inches(3), Inches(3), Inches(1))
    shape.name = "toc-jump"
    shape.text = "p.2"
    link = OxmlElement("a:hlinkClick")
    link.set("action", "ppaction://hlinksldjump")
    link.set(qn("r:id"), first.part.relate_to(second.part, RELATIONSHIP_TYPE.SLIDE))
    shape._element.nvSpPr.cNvPr.append(link)
    second.shapes.add_textbox(
        Inches(1), Inches(3), Inches(7), Inches(1)
    ).text = "X社との取引はp.3を参照。"
    path = tmp_path / "refs.pptx"
    prs.save(path)
    for kind in ("understanding", "explanation", "general"):
        report = json.loads(
            run(SKILLS / G / "scripts/pptx_lint.py", path, "--deck-type", kind, "--json")
        )
        issues = [i for i in report["issues"] if i["rule"] == "L1-13"]
        assert any(i["slide"] == 1 for i in issues) == (kind != "understanding")
        assert any(i["slide"] == 2 and "p.3" in i["message"] for i in issues)
        if kind != "general":
            assert any("X社" in i["message"] for i in issues)


def test_revision_with_updated_web(tmp_path):
    base = fixture(tmp_path, P)
    request, project = [load(base / f"{k}.yaml") for k in ("input", "output")]
    request["data"]["requested"] = ["research", "understanding"]
    d = project["data"]
    d["runs"] = d["runs"][:2]
    d["deliveries"] = ["R2", "U2"]
    for row in d["runs"][:2]:
        row["review"] = "要再確認"
        kind = row["kind"]
        new = deepcopy(row)
        new.update(
            directory=kind + "2",
            id="R2" if kind == "research" else "U2",
            output_revision="r2",
            input_revision="r2",
            review="確認済",
        )
        folder = shutil.copytree(base / kind, base / new["directory"])
        a, b = [load(folder / f"{k}.yaml") for k in ("input", "output")]
        a["revision"] = b["revision"] = b["input_revision"] = "r2"
        if kind == "research":
            b["data"]["revision"] = "r2"
            b["data"]["questions"][1]["checked"] = "年報と台帳を再確認した。"
            updated = b["data"]
            a["data"].update(
                mode="掲載先更新",
                prior=updated,
                page_links=[
                    dict(
                        evidence_id="E1",
                        evidence_revision="r2",
                        question_id="Q1",
                        label="総通数の推移",
                        document="../understanding2/understanding.pdf",
                        revision="r2",
                        page=2,
                        access="社内",
                    )
                ],
            )
        else:
            new["uses"] = [dict(id="R2", revision="r2")]
            a["data"]["evidence"] = updated
            b["data"]["gaps"][0]["checked"] = updated["questions"][1]["checked"]
            b["data"]["pages"][-1]["bullets"][1] = updated["questions"][1]["checked"]
            a["data"]["approved_pages"] = b["data"]["pages"]
        write(folder / "input.yaml", a)
        write(folder / "output.yaml", b)
        validate(R if kind == "research" else U, folder)
        d["runs"].append(new)
    write(base / "input.yaml", request)
    write(base / "output.yaml", project)
    validate(P, base)
    mutate(
        base / "understanding2/input.yaml",
        lambda a: a["data"]["evidence"]["questions"][1].update(checked="別の台帳"),
    )
    validate(P, base, error="HANDOFF")


def test_reused_observation_and_counterevidence(tmp_path):
    base = fixture(tmp_path, R)
    out = load(base / "output.yaml")
    ledger = out["data"]
    duplicate = dict(ledger["facts"][0], id="Reprint", source_ids=["S9"])
    ledger["facts"].append(duplicate)
    write(base / "output.yaml", out)
    validate(R, base, error="DUP_FACT")
    duplicate.update(metric="課金数", definition="取消後の請求対象")
    q = ledger["questions"][1]
    q.update(counter_refs=["Reprint"], conflict="配信数と課金数の範囲が異なる。")
    write(base / "output.yaml", out)
    validate(R, base)
    del q["conflict"]
    write(base / "output.yaml", out)
    validate(R, base, error="SCHEMA")
