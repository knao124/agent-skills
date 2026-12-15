"""Validate a pair locally. The schema files are bundled next to this script."""

import hashlib
import json
import math
import re
import unicodedata
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, FormatChecker

HERE = Path(__file__).resolve().parents[1]


class Bad(ValueError):
    pass


def need(cond, code, what):
    if not cond:
        raise Bad(f"{code}  {what}")


class Strict(yaml.SafeLoader):
    pass


def unique(loader, node, *args, **kw):
    d = {}
    for k, v in node.value:
        key = loader.construct_object(k, deep=True)
        need(
            isinstance(key, str) and key not in d,
            "YAML_KEY",
            f"キーの重複または文字列以外のキー  {key}",
        )
        d[key] = loader.construct_object(v, deep=True)
    return d


Strict.add_constructor("tag:yaml.org,2002:map", unique)


def read(path):
    v = yaml.load(Path(path).read_text(), Loader=Strict)
    try:
        json.dumps(v, allow_nan=False)
    except (TypeError, ValueError) as err:
        raise Bad("YAML_VALUE  日付は引用符で囲み、数値には有限値を使う") from err
    return v


@lru_cache
def validator(k):
    s = read(HERE / "references" / (k + ".schema.yaml"))
    Draft202012Validator.check_schema(s)
    return Draft202012Validator(s, format_checker=FormatChecker())


def typed(engine, data):
    error = next(engine.iter_errors(data), None)
    if error:
        raise Bad(f"SCHEMA  {error.json_path}  {error.message[:240]}")


def index(rows, key="id"):
    values = {r[key]: r for r in rows}
    need(len(values) == len(rows), "DUP_ID", f"{key} が重複")
    return values


def check_fk(keys, lookup, where):
    for k in keys:
        need(k in lookup, "FK", f"{where} に存在しない参照 {k}")


def graph(nodes, edges):
    seen = set()

    def visit(k, path):
        need(k not in path, "CYCLE", str(k))
        if k in seen:
            return
        refs = edges(nodes[k])
        check_fk(refs, nodes, k)
        for child in refs:
            visit(child, path | {k})
        seen.add(k)

    for key in nodes:
        visit(key, set())


def access(data, limit):
    if isinstance(data, dict):
        if "access" in data:
            seq = ["公開", "社内", "限定"]
            need(
                seq.index(data["access"]) <= seq.index(limit), "ACCESS", str(data.get("id", "資料"))
            )
        for v in data.values():
            access(v, limit)
    elif isinstance(data, list):
        for v in data:
            access(v, limit)


def ordered(pages):
    need([p["page"] for p in pages] == list(range(1, len(pages) + 1)), "PAGE_NO", "掲載順・連番")


def protected(a, pages):
    if a.get("stage") == "本編" or "approved_pages" in a:
        need(
            a.get("approved_pages") == pages,
            "COPY",
            "承認時のページと本文・順序・図表が一致しません",
        )
    if a.get("approved_titles"):
        need([p["title"] for p in pages] == a["approved_titles"], "COPY", "確定見出しが不一致")


def require_files(files, *formats):
    need(set(formats) <= files, "FILES", str(sorted(set(formats) - files)))


def check_evidence(e):
    s = index(e["sources"])
    b = index(e["branches"])
    f = index(e["facts"])
    q = index(e["questions"])
    graph(b, lambda x: [x["parent_id"]] if x["parent_id"] else [])
    for item in b.values():
        if item["parent_id"]:
            need(b[item["parent_id"]]["tree"] == item["tree"], "TREE", item["id"])
    if e["analysis"] == "企業分析":
        need(
            {r["tree"] for r in b.values()} == {"全社", "個別事業", "個別事象"},
            "TREE",
            "企業分析の3本",
        )
    siblings = {}
    for row in b.values():
        key = (row["tree"], row["parent_id"])
        level = (row["axis"], row["grain"], row["granularity_level"])
        need(level == siblings.setdefault(key, level), "GRAIN", row["id"])
    need(
        len(e["reading_order"]) == len(q) and set(e["reading_order"]) == set(q),
        "READING_ORDER",
        "未回答を含む全問を指定してください",
    )
    graph(f, lambda x: [x["supersedes"]] if "supersedes" in x else [])
    graph(f, lambda x: x.get("calculation", {}).get("inputs", []))
    observations = {}
    for fid, r in f.items():
        key = tuple(
            r.get(k) for k in ("subject", "metric", "period", "definition", "unit", "status")
        )
        observation = key + (r.get("number", r["value"]),)
        origin = fid
        while "supersedes" in f[origin]:
            origin = f[origin]["supersedes"]
        need(
            observations.setdefault(observation, origin) == origin,
            "DUP_FACT",
            f"{fid} の再掲は同じ事実の出典に加えてください",
        )
        check_fk(r["source_ids"], s, fid)
        for sid in r["source_ids"]:
            access(s[sid], r["access"])
        if "number" in r:
            value = (
                unicodedata.normalize("NFKC", r["value"])
                .replace("−", "-")
                .replace("△", "-")
                .replace(",", "")
            )
            m = re.fullmatch(
                r"\s*([+-]?\d+(?:\.\d+)?)\s*"
                + re.escape(unicodedata.normalize("NFKC", r["unit"]))
                + r"(増|減)?\s*",
                value,
            )
            need(m, "DISPLAY", fid)
            shown = Decimal(m[1])
            if m[2] == "減" and shown > 0:
                shown = -shown
            from decimal import ROUND_HALF_UP

            need(
                Decimal(str(r["number"])).quantize(shown, rounding=ROUND_HALF_UP) == shown,
                "DISPLAY",
                fid,
            )
        if r.get("supersedes"):
            old = f[r["supersedes"]]
            need(
                r["source_ids"]
                and old["source_ids"]
                and {(s[k]["title"], s[k]["revision"]) for k in old["source_ids"]}
                != {(s[k]["title"], s[k]["revision"]) for k in r["source_ids"]},
                "CORRECTION",
                fid,
            )
            need(
                all(old[k] == r[k] for k in ("subject", "metric", "period", "definition"))
                and old.get("unit") == r.get("unit")
                and old["source_ids"] != r["source_ids"],
                "CORRECTION",
                fid,
            )
        if "calculation" not in r:
            continue
        calc = r["calculation"]
        op = calc["operation"]
        args = [f[x] for x in calc["inputs"]]
        if r["status"] == "事実":
            need(all(x["status"] == "事実" for x in args), "UNVERIFIED", fid)
        need(all("number" in x for x in args), "NUMBER", fid)
        for x in args:
            access(x, r["access"])
        need(len({x["unit"] for x in args}) == 1, "UNIT", fid)
        xs = [Decimal(str(x["number"])) for x in args]
        if op in ("差", "増減率"):
            need(
                len({(x["definition"], x["metric"], x["subject"]) for x in args}) == 1, "BASIS", fid
            )
        if op == "合計":
            expected = sum(xs)
        else:
            need(len(xs) == 2, "ARITY", fid)
            x, y = xs
            if op == "差":
                expected = y - x
            else:
                need(x != 0, "ZERO", fid)
                expected = (y - x if op == "増減率" else y) * 100 / x
        need(r["unit"] == ("%" if op in ["増減率", "比率"] else args[0]["unit"]), "UNIT", fid)
        need(
            math.isclose(expected, r["number"], rel_tol=1e-10, abs_tol=1e-10),
            "CALC",
            f"{fid} の計算結果は {expected}",
        )
    check_fk(e["reading_order"], q, "reading_order")
    for qid, r in q.items():
        check_fk([r["branch_id"]], b, qid)
        need(r["granularity_level"] == b[r["branch_id"]]["granularity_level"], "GRAIN", qid)
        keys = r["refs"] + r["context"] + r["counter_refs"]
        check_fk(keys, f, qid)
        need(len(keys) == len(set(keys)), "ROLE", qid)
        need(all(f[x]["status"] == "事実" for x in r["refs"]), "UNVERIFIED", qid)
        if r.get("counter_refs"):
            need(r.get("conflict", "").strip(), "CONFLICT", qid)
        if r["coverage"] == "確認済":
            need(not r.get("request"), "GAP", qid)
    return s, b, f, q


def check_visual(v, e):
    if not e:
        need(not v.get("series") and not v.get("source_id"), "FK", "図表の元データ")
        return
    s, _, f, _ = e
    check_fk(v.get("series", []), f, "series")
    need(all("number" in f[x] for x in v.get("series", [])), "NUMBER", "図表")
    series = [f[k] for k in v.get("series", [])]
    need(len({x["unit"] for x in series}) <= 1, "UNIT", "図表")
    if len(series) > 1 and v["type"] not in ("通期PL", "部門利益増減", "上期費用構成"):
        keys = {(x["subject"], x["metric"], x["definition"]) for x in series}
        if len(keys) == 1:
            periods = [tuple(int(n) for n in re.findall(r"\d+", x["period"])) for x in series]
            need(periods == sorted(periods), "ORDER", "時系列が逆順です")
            if len(set(periods)) != len(periods):
                need(
                    v["series"] == [k for k in f if k in v["series"]], "ORDER", "定義順が異なります"
                )
        else:
            need(v["series"] == [k for k in f if k in v["series"]], "ORDER", "定義順が異なります")
    if v.get("display_values") is not None:
        need(
            v["display_values"] == [f[k]["value"] for k in v.get("series", [])],
            "DISPLAY",
            "図表の表示値",
        )
    if "source_id" in v:
        k = v["source_id"]
        check_fk([k], s, "excerpt")
        if "quote" in s[k]:
            need(v["excerpt"] in s[k]["quote"], "EXCERPT", k)


def check_story(st, e):
    cs = index(st["claims"])
    order = st["order"]
    check_fk(order, cs, "order")
    need(
        {x for x, c in cs.items() if c["decision"] in ["採用", "検討中"]} == set(order),
        "WITHDRAWN",
        "採否と説明順が一致しない",
    )
    if st.get("evidence_id") or any(c["fact_ids"] for c in cs.values()):
        need(
            e and (e["id"], e["revision"]) == (st.get("evidence_id"), st.get("evidence_revision")),
            "VERSION",
            "根拠の版",
        )
    fs = index(e["facts"]) if e else {}
    for k, c in cs.items():
        check_fk(c["fact_ids"], fs, k)
        if c["basis"] == "事実":
            need(all(fs[x]["status"] == "事実" for x in c["fact_ids"]), "UNVERIFIED", k)
    index(st["gaps"], "question_id")
    return cs


def local(root, name):
    path = (root / name).resolve()
    need(path.is_relative_to(root.resolve()), "PATH", name)
    return path


def existing(path):
    need(path.is_file() and path.stat().st_size, "FILES", str(path))
    return path


def pdf_source(source, assets, catalog):
    import pymupdf

    row = catalog.get(source["id"])
    if row:
        need(
            all(row[k] == source[k] for k in ("title", "revision", "locator")),
            "SOURCE",
            source["id"],
        )
        path = existing(assets / row["pdf"])
        page = row["physical"]
        if "physical" in source:
            need(page == source["physical"], "PAGE", source["id"])
    else:
        path = existing(assets / source["location"])
        match = re.fullmatch(r"p\.\s*(\d+)", source["locator"])
        page = source.get("physical", int(match[1]) if match else None)
        row = {}
    with pymupdf.open(path) as doc:
        need(type(page) == int and 1 <= page <= len(doc), "PAGE", source["id"])

        def normalize(s):
            return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s))

        content = normalize(doc[page - 1].get_text())
        digest = source.get("sha256") or row.get("sha256")
        if digest:
            need(hashlib.sha256(path.read_bytes()).hexdigest() == digest, "SOURCE", "PDFの版")
        else:
            need(
                all(normalize(source[k]) in content for k in ("title", "revision", "locator")),
                "SOURCE",
                "ページ上の版表示かPDFのsha256が必要です",
            )
        if source.get("quote"):
            need(normalize(source["quote"]) in content, "EXCERPT", source["id"])
    return path, page, row


def verify_files(a, b, base, assets):
    for item in b["files"]:
        path = existing(local(base, item["path"]))
        if item["format"] == "pptx" and b.get("kind") in (
            "understanding.output",
            "explanation.output",
            "slides.output",
        ):
            from pptx import Presentation

            prs = Presentation(path)
            stamp = prs.core_properties.comments or ""
            if stamp.startswith("deck-v1:"):
                expected = "deck-v1:" + digest(b["data"]["pages"]) + ":" + fingerprint(prs)
                need(stamp == expected, "COPY", "原稿またはPPTXが生成後に変更されました")
    catalog = read(assets / "catalog.yaml") if (assets / "catalog.yaml").is_file() else {}
    for data in (a.get("data", {}), b.get("data", {})):
        for material in data.get("materials", []):
            location = material.get("location", "")
            if location and not re.match("https?://", location):
                existing(assets / location)
        for s in data.get("evidence", data).get("sources", []):
            for m in a.get("data", {}).get("materials", []):
                if (
                    not s.get("location")
                    and m["title"] == s["title"]
                    and m["revision"] == s["revision"]
                    and "location" in m
                ):
                    s = dict(s, location=m["location"])
            loc = s.get("location", "")
            if s["id"] in catalog or (
                loc.lower().endswith(".pdf") and not re.match("https?://", loc)
            ):
                pdf_source(s, assets, catalog)
            elif loc and not re.match("https?://", loc):
                existing(assets / loc)
        for link in data.get("page_links", []):
            import pymupdf

            with pymupdf.open(existing(base / link["document"])) as pdf:
                need(link["page"] <= len(pdf), "PAGE", link["document"])


def verify_gaps(gaps, questions):
    for g in gaps:
        q = questions.get(g["question_id"])
        need(
            q and all(q[k] == g[k] for k in ("question", "purpose", "period")),
            "GAP",
            g["question_id"],
        )


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def fingerprint(prs):
    # Include editable table cells, shape order, position, and embedded excerpt images.
    return digest(
        [
            [
                (
                    sh._element.xml,
                    hashlib.sha256(sh.image.blob).hexdigest() if hasattr(sh, "image") else "",
                )
                for sh in slide.shapes
            ]
            for slide in prs.slides
        ]
    )


def validate_pair(
    domain, a, b, schemas=None, *, base=None, check_files=False, assets=None, after=None
):
    v = schemas or (validator("input"), validator("output"))
    typed(v[0], a)
    typed(v[1], b)
    need(
        a["id"] == b["input_id"] and a["revision"] == b["input_revision"],
        "VERSION",
        "入力のIDまたは版",
    )
    need(a["example"] == b["example"], "EXAMPLE", "作例と実案件の混在")
    access(a, a["access"])
    access(b, b["access"])
    access(a, b["access"])
    if "unresolved" in a:
        need(
            b["state"] == "入力不足" and not b["files"] and "data" not in b,
            "BLOCKED",
            "未入力の項目が残ったまま成果物を確定できない",
        )
        return True
    done = b["state"] == "完了"
    if "data" in b:
        if a["kind"] in ["research.input", "story.input"]:
            need(
                b["data"]["revision"] == b["revision"], "VERSION", "本体の版と出力の版が一致しない"
            )
        index(b["files"], "path")
        domain(a["data"], b["data"], {x["format"] for x in b["files"]}, done)
        if after:
            need(base is not None or a["example"], "PATH", "案件ディレクトリを指定してください")
            after(a, b, base or HERE / "examples", check_files)
    if check_files:
        need(base is not None, "PATH", "出力先を指定してください")
    if base:
        for item in b["files"]:
            path = local(base, item["path"])
            need(path.suffix.lower() == "." + item["format"], "FILES", item["path"])
        if check_files:
            verify_files(a, b, base, assets or base)
    return True


def load_files(pair, inp, out, check_files=False, assets=None):
    a, b = read(inp), read(out)
    for item in b["files"] if isinstance(b, dict) and isinstance(b.get("files"), list) else []:
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            need(
                (Path(out).parent / item["path"]).resolve()
                not in (Path(inp).resolve(), Path(out).resolve()),
                "PATH",
                "入出力を上書きできません",
            )
    pair(
        a,
        b,
        base=Path(out).resolve().parent,
        check_files=check_files,
        assets=assets or Path(inp).resolve().parent,
    )
    return a, b


def cli(load_pair):
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--check-files", action="store_true")
    parser.add_argument("--assets", type=Path)
    args = parser.parse_args()
    try:
        if args.output:
            load_pair(args.input, args.output, args.check_files, args.assets)
        else:
            a = read(args.input)
            typed(validator("input"), a)
            access(a, a["access"])
            if args.check_files:
                verify_files(a, {"files": []}, args.input.parent, args.assets or args.input.parent)
    except (ValueError, KeyError, TypeError, OSError, yaml.YAMLError) as e:
        parser.error(str(e))
    print("OK", args.input)
