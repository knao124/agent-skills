#!/usr/bin/env python3
"""事実の一覧 synthesis/facts_index.tsv を書く。再構築役と組み立て役に渡す、1 事実 1 行の索引。

使い方:
    python3 facts_index.py <dir>

列: fid, checked, source_type, domain, origin, published, claim
  checked: confirmed / contradicted / unverifiable(grove.py の mark と V ノードの値)。無ければ「未照合」
  source_type: 一次 / 二次 / 実験 / 理論 / 本体の検算。事実の source_type が 実験・理論・本体の検算 ならそれを、それ以外(一次、二次、
    T ノードの 実証 など)は ledger/sources.tsv の type 列(ヘッダーの名前で引く)を使い、無ければ事実の値の一次・二次を使う
  domain: 出典 URL のホスト名(www. を除く)。local: の URL は local
  origin: 系統。事実の origin(最初に出した一次資料の URL)を正規化したもの(スキーム、www.、引数、# 以降、末尾の / を落とす。
    arXiv は abs / pdf / html と版番号をまとめて arxiv:<id>)。origin が無いか URL でなければ、一次・実験・本体の検算・理論は
    事実の url を同じく正規化した値、それ以外は「不明」。独立した系統の数はこの列の値の種類で数える(「不明」は合わせて 1 系統)
  published: 事実の published、無ければ sources.tsv の published
  claim: 1 行(改行とタブを空白にする)
並びは F id の番号順。壊れた行は飛ばして件数を標準出力に出す。
"""
import json
import os
import re
import sys


def clean(s):
    return re.sub(r"[\t\r\n]+", " ", str(s or "")).strip()


def domain(url):
    u = str(url or "").strip()
    if u.startswith("local:"):
        return "local"
    m = re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://([^/?#]+)", u)
    host = (m.group(1) if m else u.split("/")[0]).lower()
    return re.sub(r"^www\.", "", host.split("@")[-1].split(":")[0])


def origin_key(url):
    u = str(url or "").strip()
    if u.startswith("local:"):
        return u
    m = re.search(r"arxiv\.org/(?:abs|pdf|html)/((?:\d{4}\.\d{4,5})|(?:[a-z\-]+/\d{7}))", u, re.I)
    if m:
        return "arxiv:" + m.group(1)
    u = re.sub(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", "", u)
    u = re.split(r"[?#]", u, maxsplit=1)[0]
    u = re.sub(r"^www\.", "", u, flags=re.I).rstrip("/")
    return u.lower() if u else "不明"


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0 if len(sys.argv) >= 2 else 2)
    d = os.path.abspath(os.path.expanduser(sys.argv[1]))
    fp = os.path.join(d, "ledger", "facts.jsonl")
    if not os.path.exists(fp):
        print(f"エラー: 事実台帳が無い: {fp}", file=sys.stderr)
        sys.exit(1)
    src = {}
    sp = os.path.join(d, "ledger", "sources.tsv")
    if os.path.exists(sp):
        head = None
        for line in open(sp, encoding="utf-8", errors="replace"):
            cols = line.rstrip("\n").split("\t")
            if head is None:
                head = cols if cols and cols[0] == "id" else ["id", "url", "published", "type", "first_node", "title"]
                if cols and cols[0] == "id":
                    continue
            if len(cols) < 2:
                continue
            cols += [""] * (len(head) - len(cols))
            rec = dict(zip(head, cols))
            src[rec["id"]] = rec
    rows, bad = [], 0
    for line in open(fp, encoding="utf-8", errors="replace"):
        line = line.strip()
        if not line:
            continue
        try:
            f = json.loads(line)
        except ValueError:
            bad += 1
            continue
        if not isinstance(f, dict) or not re.fullmatch(r"F\d+", str(f.get("fid", ""))):
            bad += 1
            continue
        s = src.get(str(f.get("sid") or ""), {})
        st = str(f.get("source_type") or "")
        if st in ("実験", "理論", "本体の検算"):
            typ = st
        elif s.get("type") in ("一次", "二次"):
            typ = s["type"]
        elif "一次" in st or "一次" in str(f.get("primary", "")):
            typ = "一次"
        elif "二次" in st or "二次" in str(f.get("primary", "")):
            typ = "二次"
        else:
            typ = "不明"
        dom = domain(f.get("url") or s.get("url"))
        org = str(f.get("origin") or "").strip()
        if re.match(r"^(https?://|local:)", org):
            org = origin_key(org)
        elif typ in ("一次", "実験", "本体の検算", "理論"):
            org = origin_key(f.get("url") or s.get("url"))
        else:
            org = "不明"
        rows.append((int(f["fid"][1:]), [f["fid"], f.get("checked") or "未照合", typ, dom, org,
                                        clean(f.get("published") or s.get("published") or "不明"), clean(f.get("claim"))]))
    rows.sort(key=lambda x: x[0])
    od = os.path.join(d, "synthesis")
    os.makedirs(od, exist_ok=True)
    op = os.path.join(od, "facts_index.tsv")
    with open(op, "w", encoding="utf-8") as fo:
        fo.write("fid\tchecked\tsource_type\tdomain\torigin\tpublished\tclaim\n")
        for _, r in rows:
            fo.write("\t".join(clean(x) for x in r) + "\n")
    cnt = {}
    for _, r in rows:
        cnt[r[2]] = cnt.get(r[2], 0) + 1
    ck = {}
    for _, r in rows:
        ck[r[1]] = ck.get(r[1], 0) + 1
    print(f"{op}: {len(rows)} 行(壊れた行 {bad})。source_type: " + "、".join(f"{k} {v}" for k, v in sorted(cnt.items()))
          + "。checked: " + "、".join(f"{k} {v}" for k, v in sorted(ck.items())))


if __name__ == "__main__":
    main()
