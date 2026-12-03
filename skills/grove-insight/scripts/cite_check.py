#!/usr/bin/env python3
"""骨格(spine.md)が使う事実の URL を取得し、quote が本文に含まれるかを確かめる。

使い方:
    python3 cite_check.py <dir> <spine.md>

<spine.md> は絶対パスか、<dir> からの相対パス。
出力: <dir>/synthesis/cite_check.json と cite_check.md。件数を標準出力に出す。

判定:
    ok             quote が本文に見つかった(8 語の窓の 60% 以上)
    quote_missing  本文は取れたが quote が見つからない
    dead           404 / 410 / DNS 失敗 / local: のパスが無い
    blocked        401 / 403 / 429
    unchecked_pdf  PDF だが本文を取り出せなかった
    error          その他(タイムアウト、5xx、F id が台帳に無い、url が空など)
"""
import argparse
import html
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
TIMEOUT = 20
WORKERS = 8
MAX_BYTES = 40 * 1024 * 1024
WINDOW = 8
THRESHOLD = 0.6

FID_RE = re.compile(r"\bF\d+\b")

SWIFT_PDF_TEXT = r"""
import Foundation
import PDFKit
let args = CommandLine.arguments
guard args.count >= 2, let doc = PDFDocument(url: URL(fileURLWithPath: args[1])) else { exit(2) }
FileHandle.standardOutput.write((doc.string ?? "").data(using: .utf8)!)
"""


def read_jsonl(path):
    rows, bad = [], 0
    if not os.path.exists(path):
        return rows, bad
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                bad += 1
                continue
            if isinstance(obj, dict):
                rows.append(obj)
            else:
                bad += 1
    return rows, bad


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template"}
    BLOCK = {"p", "div", "br", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6",
             "section", "article", "blockquote", "pre", "dd", "dt", "figcaption", "table"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BLOCK:
            self.out.append("\n")
        # meta description も本文の一部として拾う(SPA で本文が空のとき用)
        if tag == "meta":
            d = dict(attrs)
            if (d.get("name") or d.get("property") or "").lower() in (
                    "description", "og:description", "twitter:description", "citation_abstract"):
                self.out.append("\n" + (d.get("content") or "") + "\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(s):
    p = _Text()
    try:
        p.feed(s)
        p.close()
    except Exception:
        return html.unescape(re.sub(r"<[^>]+>", " ", s))
    return "".join(p.out)


def norm(s):
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = s.replace("\u00ad", "")
    s = re.sub(r"[^\w]+", " ", s)  # 句読点・記号を空白に
    s = s.replace("_", " ")
    return re.sub(r"\s+", " ", s).strip()


def quote_score(quote, body_ns):
    """quote の窓のうち本文(空白を除いた正規化文字列)に見つかった割合。"""
    q = norm(quote)
    if not q:
        return None
    words = q.split()
    if len(words) >= WINDOW:
        step = max(1, WINDOW // 2)
        starts = list(range(0, len(words) - WINDOW + 1, step))
        if starts[-1] != len(words) - WINDOW:
            starts.append(len(words) - WINDOW)
        wins = ["".join(words[i:i + WINDOW]) for i in starts]
    else:
        qns = "".join(words)
        if len(qns) > 40:  # 空白の少ない言語(日本語など)は文字の窓
            size, step = 24, 12
            starts = list(range(0, len(qns) - size + 1, step))
            if starts[-1] != len(qns) - size:
                starts.append(len(qns) - size)
            wins = [qns[i:i + size] for i in starts]
        else:
            wins = [qns]
    hit = sum(1 for w in wins if w in body_ns)
    return hit / len(wins)


def _ssl_context():
    """既定の CA が無い Python(python.org 版の macOS など)では、システムの CA 束を読む。検証は切らない。"""
    ctx = ssl.create_default_context()
    if not ctx.get_ca_certs():
        for p in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt"):
            if os.path.exists(p):
                try:
                    ctx.load_verify_locations(cafile=p)
                    break
                except Exception:
                    pass
    return ctx


SSL_CTX = _ssl_context()
_pdf_swift_path = None


def pdf_text(data):
    global _pdf_swift_path
    if sys.platform != "darwin":
        return None
    try:
        if _pdf_swift_path is None:
            fd, _pdf_swift_path = tempfile.mkstemp(suffix=".swift", prefix="cite_pdf_")
            with os.fdopen(fd, "w") as f:
                f.write(SWIFT_PDF_TEXT)
        fd, pdf_path = tempfile.mkstemp(suffix=".pdf", prefix="cite_")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        try:
            r = subprocess.run(["swift", _pdf_swift_path, pdf_path], stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=180)
        finally:
            os.unlink(pdf_path)
        if r.returncode != 0:
            return None
        txt = r.stdout.decode("utf-8", errors="replace")
        return txt if txt.strip() else None
    except Exception:
        return None


def _fetch1(url):
    """URL を取得して (status, http_code, text, detail) を返す。status は None なら本文あり。"""
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.8,ja;q=0.6",
    })
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=SSL_CTX) as resp:
            code = resp.status
            ctype = (resp.headers.get("Content-Type") or "").lower()
            data = resp.read(MAX_BYTES)
            charset = resp.headers.get_content_charset() or "utf-8"
    except urllib.error.HTTPError as e:
        c = e.code
        if c in (404, 410):
            return "dead", c, None, f"HTTP {c}"
        if c in (401, 403, 429):
            return "blocked", c, None, f"HTTP {c}"
        return "error", c, None, f"HTTP {c}"
    except urllib.error.URLError as e:
        r = e.reason
        if isinstance(r, socket.gaierror):
            return "dead", None, None, f"DNS: {r}"
        if isinstance(r, (TimeoutError, socket.timeout)):
            return "error", None, None, "timeout"
        return "error", None, None, f"URLError: {r}"
    except (TimeoutError, socket.timeout):
        return "error", None, None, "timeout"
    except Exception as e:  # 接続リセットなど
        return "error", None, None, f"{type(e).__name__}: {e}"

    if "application/pdf" in ctype or data[:5] == b"%PDF-":
        txt = pdf_text(data)
        if txt is None:
            return "unchecked_pdf", code, None, "PDF のテキスト化に失敗"
        return None, code, txt, "pdf"
    try:
        s = data.decode(charset, errors="replace")
    except LookupError:
        s = data.decode("utf-8", errors="replace")
    if "html" in ctype or re.search(r"<\s*(html|body|div|p)\b", s[:5000], re.I):
        return None, code, html_to_text(s), "html"
    return None, code, s, "text"


_ARXIV = re.compile(r"https?://(?:www\.)?arxiv\.org/(?:abs|html|pdf)/([0-9]{4}\.[0-9]{4,5})(v\d+)?", re.I)


def fetch(url):
    """arXiv は abs(要旨)に加えて本文(html 版、無ければ PDF)も取って連結する。ほかは 1 回取得。"""
    m = _ARXIV.match(url or "")
    if not m:
        return _fetch1(url)
    aid = m.group(1) + (m.group(2) or "")
    texts, first = [], None
    for u in (f"https://arxiv.org/abs/{aid}", f"https://arxiv.org/html/{aid}", f"https://arxiv.org/pdf/{aid}"):
        r = _fetch1(u)
        if first is None:
            first = r
        if r[0] is None and r[2]:
            texts.append(r[2])
            if "/abs/" not in u and len(r[2]) > 20000:
                break
    if texts:
        return None, 200, "\n".join(texts), "arxiv(abs+本文)"
    return first


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dir")
    ap.add_argument("spine")
    ap.add_argument("--workers", type=int, default=WORKERS)
    a = ap.parse_args()

    d = os.path.abspath(os.path.expanduser(a.dir))
    spine = os.path.expanduser(a.spine)
    if not os.path.isabs(spine) and not os.path.exists(spine):
        spine = os.path.join(d, spine)
    with open(spine, encoding="utf-8", errors="replace") as f:
        stext = f.read()
    fids = []
    for m in FID_RE.findall(stext):
        if m not in fids:
            fids.append(m)

    facts, bad = read_jsonl(os.path.join(d, "ledger", "facts.jsonl"))
    by_fid = {}
    for r in facts:
        fid = r.get("fid")
        if isinstance(fid, str) and fid not in by_fid:
            by_fid[fid] = r

    results = []
    url_groups = {}
    for fid in fids:
        r = by_fid.get(fid)
        row = {"fid": fid, "sid": None, "url": None, "status": None, "http": None,
               "score": None, "detail": "", "claim": ""}
        results.append(row)
        if r is None:
            row.update(status="error", detail="facts.jsonl に無い")
            continue
        row.update(sid=r.get("sid"), url=(r.get("url") or "").strip(), claim=(r.get("claim") or "")[:200])
        row["_quote"] = r.get("quote") or ""
        if not row["url"]:
            row.update(status="error", detail="url が空")
        elif row["url"].startswith("local:"):
            p = row["url"][len("local:"):]
            p = p if os.path.isabs(p) else os.path.join(d, p)
            ok = os.path.exists(p)
            row.update(status="ok" if ok else "dead", detail="local: 存在" if ok else "local: 無い")
        else:
            url_groups.setdefault(row["url"], []).append(row)

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=max(1, a.workers)) as ex:
        fetched = dict(zip(url_groups, ex.map(fetch, list(url_groups))))
    for url, rows in url_groups.items():
        st, code, text, detail = fetched[url]
        body_ns = norm(text).replace(" ", "") if text is not None else None
        for row in rows:
            row["http"] = code
            if st is not None:
                row.update(status=st, detail=detail)
                continue
            sc = quote_score(row["_quote"], body_ns)
            if sc is None:
                row.update(status="error", detail=f"quote が空 ({detail})")
            else:
                row["score"] = round(sc, 2)
                row.update(status="ok" if sc >= THRESHOLD else "quote_missing", detail=detail)
    for row in results:
        row.pop("_quote", None)

    out_dir = os.path.join(d, "synthesis")
    os.makedirs(out_dir, exist_ok=True)
    order = ["ok", "quote_missing", "dead", "blocked", "unchecked_pdf", "error"]
    counts = {k: 0 for k in order}
    for row in results:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    summary = {"spine": spine, "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
               "n_fids": len(fids), "n_urls": len(url_groups), "counts": counts,
               "bad_fact_lines": bad, "seconds": round(time.time() - t0, 1), "results": results}
    tmp = os.path.join(out_dir, "cite_check.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    os.replace(tmp, os.path.join(out_dir, "cite_check.json"))

    def cell(s):
        return str(s if s is not None else "").replace("|", "\\|").replace("\n", " ")

    lines = ["# 引用の照合(cite_check)", "",
             f"- 骨格: `{spine}`", f"- 実行: {summary['checked_at']}",
             f"- F id {len(fids)} 件、URL {len(url_groups)} 件、壊れた事実行 {bad} 件", "",
             "| 判定 | 件数 |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in counts.items()]
    lines += ["", "| F id | S id | 判定 | HTTP | 一致率 | URL | 備考 |", "|---|---|---|---|---|---|---|"]
    rank = {k: i for i, k in enumerate(order)}
    for row in sorted(results, key=lambda r: (-rank.get(r["status"], 9), r["fid"])):
        lines.append("| " + " | ".join(cell(x) for x in (
            row["fid"], row["sid"], row["status"], row["http"], row["score"], row["url"], row["detail"])) + " |")
    lines += ["", "blocked は取得を拒まれただけで、反証ではない。"]
    with open(os.path.join(out_dir, "cite_check.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    print(" ".join(f"{k}={v}" for k, v in counts.items()) + f"  (F id {len(fids)}, URL {len(url_groups)})")
    print(os.path.join(out_dir, "cite_check.md"))


if __name__ == "__main__":
    main()
