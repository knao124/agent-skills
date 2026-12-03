#!/usr/bin/env python3
"""論の設計(synthesis/reframe.md)の機械検査。synthesis.md 3c の (型) と (a)〜(f)。

使い方:
    python3 abstract_check.py <dir> [--file synthesis/reframe.md]

入力: synthesis/reframe.md、ledger/frameworks.json、ledger/facts.jsonl、synthesis/predictions.jsonl(あれば)
出力: synthesis/abstract_check.md。エラーがあれば終了コード 1、警告だけなら 0。

検査:
  (型) `### R<k>.` の各段に 9 行(なぜの問い / 理論 / 予測される観測 / 台帳での確認 / 反対の観測 / 採らなかった説明 /
       依存する前提 / 具体へ戻る / 元の木との対応)があるか(エラー)。0〜8 の見出しがあるか(警告)
  (a) 各段に F id が 1 個以上、framework id(M<n>)が 1 個以上あるか。F id が facts.jsonl に、M id が frameworks.json にあるか
  (b) reframe.md の数値が、同じ行の F id(行に無ければ同じ節の F id)の claim か value に含まれるか。
      年、日付、1 桁の整数、期間の幅(6〜12 か月など)、章・図・表・節の番号、構造の数(2 個、3 段など)は見ない
  (c) 理論の引用が【著者 年】の形で、frameworks.json の origin にあるか。origin の著者と年を【】の外に書いた引用も挙げる
  (d) 予測ごとに verdict と F id(または「台帳に無い」)があるか。対象は reframe.md が使う理論の frameworks.json の
      predictions と、各段の「台帳での確認:」の行。predictions.jsonl は kind H・pid つき・最大 10 件か
  (e) 抽象語(機構、構造、本質、ダイナミクス、パラダイム など)を含み、F id も観測の名指し(数値、「」、略号、
      観測・系列・指標などの語)も無い文の割合が 10% を超えたら警告
  (f) 前提と問いの連鎖: 各段の「依存する前提:」に A id があり、すべて「前提の台帳」の表にあるか。台帳が 6 行以上あり、
      判定の列が空でないか。「問いの連鎖」の表の行数と R の段の数が合うか。「採らなかった説明:」が「なし」だけでないか
  tests.jsonl(あれば)は kind H か X、最大 14 件。pid つきの行の pid が frameworks.json にあるか
"""
import argparse
import json
import os
import re
import sys

VERDICTS = ("supported", "contradicted", "mixed", "untested")
R_LINES = ["なぜの問い", "理論", "予測される観測", "台帳での確認", "反対の観測", "採らなかった説明", "依存する前提",
           "具体へ戻る", "元の木との対応"]
TOP = ["問いの連鎖", "素朴な問いへの答え", "枠組みの適用表", "一本の論", "説明できない観測", "元のインサイトの木に無い洞察",
       "理論どうしの対立", "ユーザーの問いへの答え", "前提の台帳"]
A_RE = re.compile(r"(?<![A-Za-z0-9])A(\d{1,3})(?![0-9])")
MIN_ASSUMPTIONS = 6
F_RE = re.compile(r"(?<![A-Za-z0-9])F(\d{1,5})(?![0-9])")
M_RE = re.compile(r"(?<![A-Za-z0-9])M(\d{1,4})(?![0-9])")
PID_RE = re.compile(r"(?<![A-Za-z0-9])M\d+\.p\d+(?![0-9])")
ANYID_RE = re.compile(r"(?<![A-Za-z0-9])(?:[FSICRNKMP]\d{1,5}(?:\.p\d+)?|Q0-\d+)(?![0-9])")
CITE_RE = re.compile(r"【([^】]+)】")
ABSTRACT = ["機構", "構造", "本質", "ダイナミクス", "パラダイム", "メカニズム", "力学", "転換"]
OBS_RE = re.compile(r"\d|「[^」]+」|\b[A-Z][A-Z0-9&/\-]{1,}\b|観測|系列|指標|データ|統計|指数|値")


def read(p):
    with open(p, encoding="utf-8", errors="replace") as f:
        return f.read()


def resolve(d, p):
    p = os.path.expanduser(p)
    return p if os.path.isabs(p) else os.path.join(d, p)


def one_line(s, n=90):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def norm_num_text(t):
    t = t.translate(str.maketrans("０１２３４５６７８９．，", "0123456789.,"))
    return re.sub(r"(?<=\d),(?=\d{3})", "", t)


def numbers_in(line):
    """検査する数値(正規化した文字列)の一覧。"""
    t = norm_num_text(line)
    t = CITE_RE.sub(" ", t)
    t = PID_RE.sub(" ", t)
    t = ANYID_RE.sub(" ", t)
    t = re.sub(r"https?://\S+", " ", t)
    t = re.sub(r"\[\d{1,3}\]", " ", t)
    # 日付と年
    t = re.sub(r"\d{4}\s*[-/年]\s*\d{1,2}(?:\s*[-/月]\s*\d{1,2}\s*日?)?", " ", t)
    t = re.sub(r"\d{1,2}\s*月\s*\d{1,2}\s*日|\d{1,2}/\d{1,2}", " ", t)
    t = re.sub(r"(?<![\d.])(?:1[6-9]|20)\d{2}(?![\d.])\s*(?:年代?|年度)?", " ", t)
    # 期間の幅、番号、構造の数
    t = re.sub(r"\d+\s*[-〜~]\s*\d+\s*(?:か月|ヶ月|カ月|m\b|年|週|日|四半期)", " ", t)
    t = re.sub(r"\d+\s*(?:か月|ヶ月|カ月)", " ", t)
    t = re.sub(r"(?:第|図|表|節|段|章)\s*\d+", " ", t)
    t = re.sub(r"\d+\s*(?:個|つ|段|章|節|行|文|本の|点)", " ", t)
    t = re.sub(r"^\s*(?:#+|[-*]|\d+\.)\s*", " ", t)
    t = re.sub(r"\(\s*[ivx]+\s*\)|\(\s*\d\s*\)", " ", t)
    out = []
    for m in re.finditer(r"\d+(?:\.\d+)?", t):
        s = m.group(0)
        if "." not in s and len(s) == 1:
            continue
        out.append(s)
    return out


def contains_num(text, n):
    return re.search(r"(?<![\d.])" + re.escape(n) + r"(?![\d])", text) is not None or \
        ("." in n and re.search(r"(?<![\d.])" + re.escape(n.rstrip("0").rstrip(".")) + r"(?![\d])", text) is not None)


def load_facts(d):
    p = os.path.join(d, "ledger", "facts.jsonl")
    out = {}
    if not os.path.exists(p):
        return None
    for line in open(p, encoding="utf-8", errors="replace"):
        line = line.strip()
        if not line:
            continue
        try:
            f = json.loads(line)
        except ValueError:
            continue
        if isinstance(f, dict) and f.get("fid"):
            out.setdefault(str(f["fid"]), f)
    return out


def sections(lines):
    """見出しで区切った節: [(見出し, 開始行, [(行番号, 行)])]"""
    out, cur = [], ("(冒頭)", 1, [])
    for i, l in enumerate(lines, 1):
        if re.match(r"^#{2,4}\s", l):
            out.append(cur)
            cur = (l.strip(), i, [])
        else:
            cur[2].append((i, l))
    out.append(cur)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dir")
    ap.add_argument("--file", default="synthesis/reframe.md")
    a = ap.parse_args()
    d = os.path.abspath(os.path.expanduser(a.dir))
    rp = resolve(d, a.file)
    fwp = os.path.join(d, "ledger", "frameworks.json")
    missing = [p for p in (rp, fwp, os.path.join(d, "ledger", "facts.jsonl")) if not os.path.exists(p)]
    if missing:
        print("エラー: 入力が無い: " + ", ".join(missing), file=sys.stderr)
        sys.exit(1)
    lines = read(rp).splitlines()
    # 9 節以降(本調査の試算の表、改訂の記録)は検査の対象外
    for _i, _l in enumerate(lines):
        if re.match(r"^##\s*(9[.．]|改訂の記録)", _l):
            lines = lines[:_i]
            break
    facts = load_facts(d)
    try:
        fwobj = json.loads(read(fwp))
    except ValueError as e:
        print(f"エラー: frameworks.json を読めない: {e}", file=sys.stderr)
        sys.exit(1)
    fws = {str(f.get("id")): f for f in fwobj.get("frameworks") or [] if isinstance(f, dict) and f.get("id")}

    res = {k: {"err": [], "warn": [], "note": []} for k in ("型", "a", "b", "c", "d", "e", "f")}
    E = lambda k, ln, msg: res[k]["err"].append((ln, msg))
    W = lambda k, ln, msg: res[k]["warn"].append((ln, msg))

    secs = sections(lines)
    heads = [h for h, _, _ in secs]
    # (型) 1〜7 の見出し
    for t in TOP:
        if not any(t in h for h in heads):
            W("型", None, f"見出し「{t}」が無い")
    rsecs = [(h, ln, body) for h, ln, body in secs if re.match(r"^###\s*R\d+[.．]", h)]
    if not rsecs:
        E("型", None, "`### R<k>.` の段が 1 つも無い")
    for h, ln, body in rsecs:
        rid = re.match(r"^###\s*(R\d+)", h).group(1)
        text = "\n".join(l for _, l in body)
        for key in R_LINES:
            m = re.search(r"^\s*-\s*" + key + r"\s*[::](.*)$", text, re.M)
            if not m:
                E("型", ln, f"{rid} に「- {key}:」の行が無い")
            elif not m.group(1).strip():
                E("型", ln, f"{rid} の「- {key}:」が空")
        # (a)
        fs = {"F" + x for x in F_RE.findall(PID_RE.sub(" ", text))}
        ms = {"M" + x for x in M_RE.findall(PID_RE.sub(" ", text))} | {p.split(".p")[0] for p in PID_RE.findall(text)}
        if not fs:
            E("a", ln, f"{rid} に F id が無い")
        if not ms:
            E("a", ln, f"{rid} に framework id(M<n>)が無い")
        res["a"]["note"].append(f"{rid}: F id {len(fs)} 個、M id {', '.join(sorted(ms)) or '無し'}")
        # (d) 台帳での確認
        m = re.search(r"^\s*-\s*台帳での確認\s*[::](.*)$", text, re.M)
        if m and m.group(1).strip() and not F_RE.search(m.group(1)) and "台帳に無い" not in m.group(1):
            E("d", ln, f"{rid} の「台帳での確認:」に F id も「台帳に無い」も無い: {one_line(m.group(1), 60)}")
    # (a) id の存在(文書全体)
    all_text = "\n".join(lines)
    for fid in sorted({"F" + x for x in F_RE.findall(PID_RE.sub(" ", all_text))}, key=lambda x: int(x[1:])):
        if facts is not None and fid not in facts:
            E("a", None, f"{fid} が ledger/facts.jsonl に無い")
    used_m = {"M" + x for x in M_RE.findall(PID_RE.sub(" ", all_text))} | {p.split(".p")[0] for p in PID_RE.findall(all_text)}
    for mid in sorted(used_m, key=lambda x: int(x[1:])):
        if mid not in fws:
            E("a", None, f"{mid} が ledger/frameworks.json に無い")
    for p in sorted(set(PID_RE.findall(all_text))):
        mid = p.split(".p")[0]
        if mid in fws and not any(isinstance(x, dict) and x.get("pid") == p for x in fws[mid].get("predictions") or []):
            E("a", None, f"{p} が frameworks.json の {mid} の predictions に無い")

    # (b) 数値
    n_num = 0
    for h, hl, body in secs:
        sec_f = {"F" + x for x in F_RE.findall(PID_RE.sub(" ", "\n".join(l for _, l in body)))}
        for ln, l in body:
            if re.match(r"^\s*\|?\s*-{3,}", l):
                continue
            nums = numbers_in(l)
            if not nums:
                continue
            line_f = {"F" + x for x in F_RE.findall(PID_RE.sub(" ", l))}
            ref = line_f or sec_f
            if not ref:
                for n in nums:
                    n_num += 1
                    E("b", ln, f"{n}: 行にも節にも F id が無い数値 / {one_line(l, 70)}")
                continue
            pool = norm_num_text(" ".join(str((facts or {}).get(f, {}).get(k, "")) for f in ref for k in ("claim", "value")))
            for n in nums:
                n_num += 1
                if not contains_num(pool, n):
                    E("b", ln, f"{n}: {', '.join(sorted(ref, key=lambda x: int(x[1:]))[:6])} の claim・value に無い / {one_line(l, 70)}")
    res["b"]["note"].append(f"検査した数値 {n_num} 個")

    # (c) 引用
    origins = []
    for mid, f in fws.items():
        for o in f.get("origin") or []:
            if isinstance(o, dict):
                origins.append((mid, str(o.get("author", "")), str(o.get("year", ""))))
    n_cite = 0
    for i, l in enumerate(lines, 1):
        for m in CITE_RE.finditer(l):
            n_cite += 1
            c = m.group(1)
            parts = [x.strip() for x in re.split(r"[;；、]", c) if x.strip()]
            for part in parts:
                mm = re.match(r"(.+?)[\s,、]*\(?(\d{4})[a-z]?\)?$", part)
                if not mm:
                    E("c", i, f"【{c}】が【著者 年】の形でない")
                    continue
                au = re.split(r"[\s,、]+", mm.group(1).strip())[0].lower()
                yr = mm.group(2)
                if not any(au and au in a_.lower() and yr == y_ for _, a_, y_ in origins):
                    E("c", i, f"【{part}】が frameworks.json の origin に無い")
        bare = CITE_RE.sub(" ", l)
        for mid, a_, y_ in origins:
            sur = re.split(r"[\s,、]+", a_.strip())[0] if a_.strip() else ""
            if sur and y_ and re.search(re.escape(sur) + r".{0,15}?" + re.escape(y_), bare):
                E("c", i, f"{sur} {y_}({mid})の引用が【著者 年】の形でない / {one_line(l, 60)}")
    res["c"]["note"].append(f"【】の引用 {n_cite} か所")

    # (d) 予測
    preds_jl = []
    all_pids = {x.get("pid") for f in fws.values() for x in f.get("predictions") or [] if isinstance(x, dict)}
    tp = os.path.join(d, "synthesis", "tests.jsonl")
    n_tests = 0
    if os.path.exists(tp):
        for i, line in enumerate(open(tp, encoding="utf-8", errors="replace"), 1):
            if not line.strip():
                continue
            try:
                o = json.loads(line)
            except ValueError:
                E("d", None, f"tests.jsonl の {i} 行目を読めない")
                continue
            n_tests += 1
            if str(o.get("kind", "")).upper() not in ("H", "X"):
                E("d", None, f"tests.jsonl の {i} 行目: kind は H か X")
            if o.get("pid"):
                preds_jl.append(o.get("pid"))
                if o.get("pid") not in all_pids:
                    E("d", None, f"tests.jsonl の {o.get('pid')} が frameworks.json の predictions に無い")
            if not o.get("question"):
                E("d", None, f"tests.jsonl の {i} 行目に question が無い")
        if n_tests > 14:
            W("d", None, f"tests.jsonl が {n_tests} 件(上限 14 件)")
    pp = os.path.join(d, "synthesis", "predictions.jsonl")
    if os.path.exists(pp):
        for i, line in enumerate(open(pp, encoding="utf-8", errors="replace"), 1):
            if not line.strip():
                continue
            try:
                o = json.loads(line)
            except ValueError:
                E("d", None, f"predictions.jsonl の {i} 行目を読めない")
                continue
            preds_jl.append(o.get("pid"))
            if str(o.get("kind", "")).upper() != "H" or not o.get("pid"):
                E("d", None, f"predictions.jsonl の {i} 行目: kind H と pid が要る({one_line(json.dumps(o, ensure_ascii=False), 60)})")
            elif o.get("pid") not in {x.get("pid") for f in fws.values() for x in f.get("predictions") or [] if isinstance(x, dict)}:
                E("d", None, f"predictions.jsonl の {o.get('pid')} が frameworks.json の predictions に無い")
        if len(preds_jl) > 10:
            W("d", None, f"predictions.jsonl が {len(preds_jl)} 件(上限 10 件)")
    n_pred = 0
    for mid in sorted(used_m & set(fws), key=lambda x: int(x[1:])):
        f = fws[mid]
        if not f.get("predictions"):
            E("d", None, f"{mid}({f.get('name', '')})に予測が無い。予測を持たない理論は使えない")
        for p in f.get("predictions") or []:
            if not isinstance(p, dict):
                continue
            n_pred += 1
            pid = p.get("pid") or "(pid なし)"
            v = p.get("verdict")
            if v not in VERDICTS:
                E("d", None, f"{mid} の {pid} に verdict が無い({v})")
            has_f = bool(p.get("support") or p.get("counter"))
            if not has_f and "台帳に無い" not in str(p.get("note", "")) and p.get("pid") not in preds_jl:
                E("d", None, f"{mid} の {pid} に F id(support / counter)も「台帳に無い」も無い")
    res["d"]["note"].append(f"予測 {n_pred} 個(reframe.md が使う理論 {len(used_m & set(fws))} 個)、predictions.jsonl {len(preds_jl)} 件")

    # (e) 抽象語
    sents = []
    for i, l in enumerate(lines, 1):
        if not l.strip() or re.match(r"^\s*(#|\|)", l):
            continue
        for s in re.split(r"(?<=[。！？])", l):
            if s.strip():
                sents.append((i, s.strip()))
    hollow = [(i, s) for i, s in sents if any(w in s for w in ABSTRACT) and not F_RE.search(s) and not OBS_RE.search(
        re.sub(r"^\s*(?:[-*]|\d+\.)\s*", "", s))]
    ratio = len(hollow) / max(1, len(sents))
    res["e"]["note"].append(f"文 {len(sents)} 個のうち、抽象語を含み F id も観測の名指しも無い文 {len(hollow)} 個({100 * ratio:.1f}%)")
    if ratio > 0.10:
        W("e", None, f"割合が 10% を超えた({100 * ratio:.1f}%)")
        for i, s in hollow[:8]:
            W("e", i, one_line(s, 80))

    # (f) 前提の台帳と問いの連鎖
    def table_rows(title):
        rows, on = [], False
        for _, l in [(i, x) for i, x in enumerate(lines, 1)]:
            if re.match(r"^##\s", l):
                on = title in l
                continue
            if on and l.strip().startswith("|") and not re.match(r"^\s*\|\s*-{3,}", l):
                rows.append([c.strip() for c in l.strip().strip("|").split("|")])
        return rows[1:] if rows else []  # 先頭は見出しの行
    arows = table_rows("前提の台帳")
    a_ids = set()
    for r in arows:
        m = A_RE.search(r[0]) if r else None
        if m:
            a_ids.add("A" + m.group(1))
            if len(r) >= 6 and not r[5]:
                E("f", None, f"前提の台帳の {r[0]} に判定が無い")
    res["f"]["note"].append(f"前提の台帳 {len(a_ids)} 行、問いの連鎖 {len(table_rows('問いの連鎖'))} 行、段 {len(rsecs)} 個、tests.jsonl {n_tests} 件")
    if len(a_ids) < MIN_ASSUMPTIONS:
        E("f", None, f"前提の台帳が {len(a_ids)} 行(下限 {MIN_ASSUMPTIONS} 行)")
    for h, ln, body in rsecs:
        rid = re.match(r"^###\s*(R\d+)", h).group(1)
        text = "\n".join(l for _, l in body)
        m = re.search(r"^\s*-\s*依存する前提\s*[::](.*)$", text, re.M)
        if m and m.group(1).strip():
            used = {"A" + x for x in A_RE.findall(m.group(1))}
            if not used:
                E("f", ln, f"{rid} の「依存する前提:」に A id が無い")
            for a_ in sorted(used - a_ids):
                E("f", ln, f"{rid} の前提 {a_} が前提の台帳に無い")
        m = re.search(r"^\s*-\s*採らなかった説明\s*[::](.*)$", text, re.M)
        if m and re.fullmatch(r"\s*(なし|無し|特になし)[。.]?\s*", m.group(1)):
            E("f", ln, f"{rid} の「採らなかった説明:」が「なし」。対立の説明を最強の形で書く")
    qrows = table_rows("問いの連鎖")
    if qrows and rsecs and abs(len(qrows) - len(rsecs)) > 0:
        W("f", None, f"問いの連鎖の表が {len(qrows)} 行、段が {len(rsecs)} 個で合わない")

    # 書き出し
    names = {"型": "(型)段の 9 行と見出し", "a": "(a)各段の F id と理論の id", "b": "(b)数値が F の claim にあるか",
             "c": "(c)理論の引用【著者 年】", "d": "(d)予測の判定と F id", "e": "(e)中身の無い抽象文の割合",
             "f": "(f)前提の台帳と問いの連鎖"}
    n_err = sum(len(r["err"]) for r in res.values())
    n_warn = sum(len(r["warn"]) for r in res.values())
    out = ["# 再構築の検査(abstract_check)", "", f"- 対象: {rp}、段 {len(rsecs)} 個、理論 {len(fws)} 個",
           f"- 結果: エラー {n_err} 件、警告 {n_warn} 件", "", "| 検査 | エラー | 警告 | 概要 |", "|---|---|---|---|"]
    for k, r in res.items():
        out.append(f"| {names[k]} | {len(r['err'])} | {len(r['warn'])} | {'; '.join(r['note'][:1]) if k != 'a' else f'段 {len(rsecs)} 個'} |")
    for k, r in res.items():
        out += ["", f"## {names[k]}", ""]
        out += [f"- {x}" for x in r["note"]]
        out += [f"- エラー{f'(行 {ln})' if ln else ''}: {msg}" for ln, msg in r["err"][:30]]
        if len(r["err"]) > 30:
            out.append(f"- ほか {len(r['err']) - 30} 件")
        out += [f"- 警告{f'(行 {ln})' if ln else ''}: {msg}" for ln, msg in r["warn"]]
        if not (r["err"] or r["warn"]):
            out.append("- 指摘なし")
    od = os.path.join(d, "synthesis")
    os.makedirs(od, exist_ok=True)
    with open(os.path.join(od, "abstract_check.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    print(f"{os.path.join(od, 'abstract_check.md')}: エラー {n_err} 件、警告 {n_warn} 件")
    for k, r in res.items():
        print(f"  {names[k]}: エラー {len(r['err'])}、警告 {len(r['warn'])}" + (f"(例: {r['err'][0][1][:70]})" if r["err"] else ""))
    sys.exit(1 if n_err else 0)


if __name__ == "__main__":
    main()
