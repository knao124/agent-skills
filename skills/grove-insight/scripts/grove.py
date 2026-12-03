#!/usr/bin/env python3
"""grove.py: grove-insight のスケジューラ(問いの木を AB-MCTS 風に掘る)。

仕様: references/tree.md, references/explorer.md
標準ライブラリだけで動く。

  grove.py init <dir>
  grove.py run <dir> [--dry] [--seed N]
  grove.py status <dir>
  grove.py tree <dir> [--depth N]
  grove.py export <dir>
  grove.py ingest <dir> <id> [--no-judge]     worker=claude のとき外部で回したノードを取り込む
  grove.py pick <dir> --n N                   worker=claude のとき次に回すノードを N 本選んで prompt.md を書く
  grove.py add-root <dir> <json>              steer.jsonl に parent=ROOT の add を追記する補助
  grove.py mark <dir> <F id> <confirmed|contradicted|unverifiable> [--note "..."]
  grove.py add-fact <dir> <json>              本体が検算・訂正した値を事実として台帳に足す(1 件または配列。node=MAIN, depth=0)

  run の --dry と環境変数 GROVE_FAKE=1 は同じ。検索役と判定役を偽物にする(課金なし)
"""
import json
import math
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import time
try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))
KAPPA = 4.0
DELTA = 0.02
STALL_SEC = 90
CAPACITY_WAIT = 90
CAPACITY_WAIT_DRY = 5
STATUS_EVERY = 60

DEFAULTS = {
    "question": "",
    "today": "",
    "period": "",
    "runs": 100,
    "concurrency": 8,
    "max_depth": 6,
    "max_children": 4,
    "wall_minutes": 120,
    "checkpoint_every": 12,
    "model": "luna",
    "effort": "high",
    "judge_effort": "high",
    "worker": "codex",
    "node_timeout_min": 30,
    "search_cap": 20,
    "page_cap": 35,
    "branch_cap": 4,
    "mode": "research",
    "experiment_network": True,
    "experiment_timeout_min": 45,
    "experiment_data_cap_mb": 300,
    "local_data": [],
    "reasoning_summary": "detailed",
    "keep_rollout": True,
    "experiment_model": "",
    "experiment_effort": "",
}

KIND_NAME = {"Q": "問い", "H": "仮説の検証", "C": "食い違いの解消", "W": "広げる", "F": "鮮度", "V": "照合",
             "X": "軽い実験", "D": "突き合わせ", "T": "枠組みの問い"}
VERDICTS = ("supported", "contradicted", "mixed", "untested")
PID_RE = re.compile(r"^M\d+\.p\d+$")
CHECK_MAP = {"supported": "confirmed", "partial": "unverifiable", "unsupported": "contradicted", "unreachable": "unverifiable"}
URGENT_BONUS = 10.0  # steer で本体が足したノード(urgent)を先に起動する
THINK_BOOST = 1.15
SEARCH_PHASES = ("search", "search_retry")
JUDGE_PHASES = ("judge_wait", "judging", "judge_retry")


# ---------------------------------------------------------------- utilities

def resolve_model(name):
    """系統名(luna など)をその系統の最新版の slug に解決する。完全な slug はそのまま返す(models.py)。"""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import models
    return models.resolve(name)


def now_jst():
    return datetime.now(JST)


def iso_now():
    return now_jst().isoformat(timespec="seconds")


def parse_iso(s):
    try:
        return datetime.fromisoformat(s).timestamp()
    except Exception:
        return None


def read_text(path, default=""):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except Exception:
        return default


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def atomic_write_json(path, obj):
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def atomic_write_text(path, text):
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def append_line(path, line):
    with open(path, "a", encoding="utf-8") as f:
        f.write(line.rstrip("\n") + "\n")


class FileLock:
    """ledger/facts.jsonl の追記と書き換えを run と mark の間で直列にする。"""

    def __init__(self, path):
        self.path = path
        self.f = None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.f = open(self.path, "a")
        if fcntl:
            fcntl.flock(self.f.fileno(), fcntl.LOCK_EX)
        return self

    def __exit__(self, *a):
        if fcntl:
            fcntl.flock(self.f.fileno(), fcntl.LOCK_UN)
        self.f.close()


def sum_usage(path):
    """codex --json の events.jsonl から turn.completed の usage を合計する。"""
    keys = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")
    out = dict.fromkeys(keys, 0)
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if "turn.completed" not in line:
                    continue
                o = parse_json_loose(line)
                u = (o or {}).get("usage") or {}
                for k in keys:
                    try:
                        out[k] += int(u.get(k) or 0)
                    except Exception:
                        pass
    except Exception:
        pass
    return out


def fsize(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return -1


def to_float(x, default=None, lo=0.0, hi=1.0):
    try:
        v = float(x)
        if math.isnan(v):
            return default
        return max(lo, min(hi, v))
    except Exception:
        return default


def one_line(s, n=200):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def tsv_clean(s):
    return re.sub(r"[\t\r\n]+", " ", str(s or "")).strip()


_DEC = json.JSONDecoder()


def iter_json_objects(text):
    """テキスト中の JSON オブジェクトを前後のゴミを無視して順に拾う。"""
    i, n = 0, len(text)
    while i < n:
        j = text.find("{", i)
        if j < 0:
            return
        try:
            obj, end = _DEC.raw_decode(text, j)
            if isinstance(obj, dict):
                yield obj
            i = end
        except ValueError:
            i = j + 1


def parse_jsonl_loose(path):
    """壊れた行は捨てて数える。複数行に整形された JSON や配列、コードフェンスも拾う。"""
    text = read_text(path)
    if not text.strip():
        return [], 0
    good, bad = [], 0
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("```") or s in ("[", "]", ","):
            continue
        objs = list(iter_json_objects(s))
        if objs:
            good.extend(objs)
        else:
            bad += 1
    if bad:
        whole = list(iter_json_objects(text))
        if len(whole) > len(good):
            # 整形された複数行 JSON だった。行単位で拾えなかった分は壊れていない
            return whole, 0
    return good, bad


def parse_json_loose(text, must_have=None):
    for obj in iter_json_objects(text or ""):
        if must_have is None or must_have in obj:
            return obj
    return None


_WORD = re.compile(r"[a-z0-9][a-z0-9\-\._]*[a-z0-9]|[a-z0-9]")
_CJK = re.compile(r"[぀-ヿ㐀-鿿豈-﫿]+")
_STOP = {"the", "a", "an", "of", "and", "or", "to", "in", "on", "for", "is", "are", "was", "with", "by",
         "what", "which", "how", "does", "do", "be", "as", "at", "it", "that", "this", "from"}


def tokens(text):
    t = str(text or "").lower()
    out = set(w for w in _WORD.findall(t) if w not in _STOP and len(w) > 1)
    for run in _CJK.findall(t):
        if len(run) == 1:
            continue
        for k in range(len(run) - 1):
            out.add(run[k:k + 2])
    return out


def norm_url(url):
    """出典台帳の照合キー。スキーム、末尾 /、# 以降、utm 系を落とす。arXiv は abs/html/pdf と版を同一視。"""
    u = str(url or "").strip()
    if not u:
        return ""
    u = u.split("#", 1)[0]
    u = re.sub(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", "", u)
    if "?" in u:
        base, q = u.split("?", 1)
        params = [p for p in q.split("&") if p and not p.lower().startswith("utm_")]
        u = base + ("?" + "&".join(params) if params else "")
    host, _, rest = u.partition("/")
    host = host.lower()
    u = host + ("/" + rest if rest else "")
    m = re.match(r"^(?:www\.|export\.)?arxiv\.org/(?:abs|html|pdf)/([a-z\-\.]*/?\d{4}\.\d{4,5}|[a-z\-\.]+/\d{7})(?:v\d+)?(?:\.pdf)?/?$", u)
    if m:
        return "arxiv.org/abs/" + m.group(1)
    while u.endswith("/"):
        u = u[:-1]
    return u


def norm_claim(c):
    return re.sub(r"[\s\W_]+", "", str(c or "").lower())


def pid_alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        r = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if r.stdout.strip().startswith("Z"):
            return False
    except Exception:
        pass
    return True


def pid_cmdline(pid):
    try:
        r = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        return r.stdout.strip()
    except Exception:
        return ""


# ---------------------------------------------------------------- process wrapper

class Proc:
    """自分が起動した子プロセス(Popen)か、前回の run が起動して生き残ったもの(pid だけ)。"""

    def __init__(self, popen=None, pid=None, started=None):
        self.popen = popen
        self.pid = popen.pid if popen else pid
        self.started = started or time.time()

    def alive(self):
        if self.popen is not None:
            return self.popen.poll() is None
        return pid_alive(self.pid)

    def returncode(self):
        if self.popen is not None:
            return self.popen.poll()
        return None

    def kill(self, verify_cmd=True):
        if not self.alive():
            return
        if self.popen is None and verify_cmd:
            cmd = pid_cmdline(self.pid)
            if "codex" not in cmd and "grove.py" not in cmd:
                return  # pid が別のプロセスに再利用されている。触らない
        for sig, wait in ((signal.SIGTERM, 5.0), (signal.SIGKILL, 2.0)):
            try:
                os.killpg(self.pid, sig)  # start_new_session で起動したので pgid == pid
            except (ProcessLookupError, PermissionError):
                try:
                    os.kill(self.pid, sig)
                except Exception:
                    pass
            t0 = time.time()
            while time.time() - t0 < wait:
                if not self.alive():
                    return
                time.sleep(0.2)


# ---------------------------------------------------------------- grove

class Grove:
    def __init__(self, d, dry=False):
        self.d = os.path.abspath(os.path.expanduser(d))
        self.dry = dry
        self.cfg = dict(DEFAULTS)
        self.cfg.update(json.loads(read_text(self.p("config.json"), "{}") or "{}"))
        self.tree = json.loads(read_text(self.p("tree.json"), "") or "null")
        if self.tree is None:
            raise SystemExit(f"tree.json がありません。先に init してください: {self.d}")
        self.tree.setdefault("overrides", {})
        self.tree.setdefault("steer_applied", [])
        self.procs = {}  # (nid, role) -> Proc
        self.dirty = False
        self.last_status = 0.0
        self.stop_flag = None
        self._load_ledger()

    # ---- paths / settings
    def p(self, *a):
        return os.path.join(self.d, *a)

    def ndir(self, nid, *a):
        return self.p("nodes", nid, *a)

    def S(self, key):
        return self.tree["overrides"].get(key, self.cfg.get(key, DEFAULTS.get(key)))

    def log(self, msg):
        line = f"{now_jst().strftime('%Y-%m-%d %H:%M:%S')} JST {msg}"
        append_line(self.p("grove.log"), line)
        if os.environ.get("GROVE_ECHO"):
            print(line, flush=True)

    def save(self):
        atomic_write_json(self.p("tree.json"), self.tree)
        self.dirty = False

    @property
    def nodes(self):
        return self.tree["nodes"]

    # ---- ledger
    def _load_ledger(self):
        self.src_by_key = {}
        self.sources = []
        for i, line in enumerate(read_text(self.p("ledger", "sources.tsv")).splitlines()):
            cols = line.split("\t")
            if i == 0 and cols and cols[0] == "id":
                continue
            if len(cols) < 2:
                continue
            cols += [""] * (6 - len(cols))
            rec = dict(zip(["id", "url", "published", "type", "first_node", "title"], cols[:6]))
            self.sources.append(rec)
            self.src_by_key[norm_url(rec["url"])] = rec
        self.facts, _ = parse_jsonl_loose(self.p("ledger", "facts.jsonl"))
        self.fact_keys = set((f.get("sid", ""), norm_claim(f.get("claim"))) for f in self.facts)
        self.fact_tokens = {}

    def _ftok(self, f):
        k = f.get("fid")
        if k not in self.fact_tokens:
            self.fact_tokens[k] = tokens(" ".join(str(f.get(x, "")) for x in ("claim", "entity", "value", "about")))
        return self.fact_tokens[k]

    # ---- tree helpers
    def new_id(self):
        n = self.tree.get("next_id", 1)
        self.tree["next_id"] = n + 1
        return f"N{n}"

    def ancestors(self, nid):
        out = []
        cur = self.nodes[nid]["parent"]
        while cur and cur != "ROOT" and cur in self.nodes:
            out.append(cur)
            cur = self.nodes[cur]["parent"]
        return list(reversed(out))

    def branch_of(self, nid):
        anc = self.ancestors(nid)
        return anc[0] if anc else nid

    def children_of(self, pid):
        if pid == "ROOT":
            return [k for k, v in self.nodes.items() if v["parent"] == "ROOT"]
        return list(self.nodes[pid].get("children", []))

    def subtree(self, nid):
        out, stack = [], [nid]
        while stack:
            x = stack.pop()
            out.append(x)
            stack.extend(self.nodes[x].get("children", []))
        return out

    def make_node(self, parent, kind, fields, created_by):
        nid = self.new_id()
        depth = 1 if parent == "ROOT" else self.nodes[parent]["depth"] + 1
        terms = fields.get("terms") or []
        if isinstance(terms, str):
            terms = [t.strip() for t in re.split(r"[,、]", terms) if t.strip()]
        node = {
            "id": nid, "parent": parent, "depth": depth,
            "kind": kind if kind in KIND_NAME else "Q",
            "question": str(fields.get("question", "")).strip(),
            "why": str(fields.get("why", "")), "where": str(fields.get("where", "")),
            "entry": str(fields.get("entry", "")), "terms": [str(t) for t in terms][:12],
            "expect": str(fields.get("expect", "")),
            "status": "open",
            "prior": to_float(fields.get("prior"), 0.7),
            "reward": None,
            "created_by": created_by, "created_at": iso_now(),
            "started_at": None, "ended_at": None,
            "answer": None, "confidence": None,
            "n_facts": 0, "n_new_sources": 0, "n_primary_new": 0,
            "children": [], "dup_of": None, "insight_ref": fields.get("insight_ref"),
        }
        # kind 別の追加情報(H: statement / n_support, C: claim_a.., F: anchor / venues, V: claims,
        # T: naive_q / frameworks, 予測の検証の H: pid / framework / observable / direction / horizon)
        for k in ("statement", "n_support", "claim_a", "url_a", "claim_b", "url_b", "anchor", "venues", "claims", "evidence",
                  "hypotheses", "local_data", "pid_hint", "naive_q", "frameworks", "framework", "observable",
                  "direction", "horizon", "assumption", "data", "method"):
            if k in fields and fields[k] not in (None, ""):
                node[k] = fields[k]
        if isinstance(node.get("frameworks"), str):
            node["frameworks"] = [t.strip() for t in re.split(r"[,、]", node["frameworks"]) if t.strip()]
        # steer の pid(予測の id)はノードの pred_pid に入れる。ノードの pid は検索役のプロセス id に使っている
        if str(fields.get("pid") or "").strip():
            node["pred_pid"] = str(fields["pid"]).strip()
        self.nodes[nid] = node
        if parent != "ROOT":
            self.nodes[parent].setdefault("children", []).append(nid)
        self.dirty = True
        return nid

    # ---- answer helpers
    def answer_md(self, nid):
        """X は experiment.md、D は debate.md を答えとして扱う(answer.md があればそれを先に)。"""
        t = read_text(self.ndir(nid, "answer.md"))
        if not t.strip():
            alt = {"X": "experiment.md", "D": "debate.md"}.get(self.nodes.get(nid, {}).get("kind"))
            if alt:
                t = read_text(self.ndir(nid, alt))
        return t

    @staticmethod
    def section(md, title):
        m = re.search(r"^#+\s*" + re.escape(title) + r"\s*$(.*?)(?=^#+\s|\Z)", md, re.M | re.S)
        return m.group(1).strip() if m else ""

    def answer_summary(self, nid, n=240):
        node = self.nodes[nid]
        if node.get("answer"):
            return one_line(node["answer"], n)
        return "(未回答)"

    # ---- 理論の地図(ledger/frameworks.json。統合役が書き、grove.py は読むだけ)
    def frameworks(self):
        p = self.p("ledger", "frameworks.json")
        m = os.path.getmtime(p) if os.path.exists(p) else None
        if m != getattr(self, "_fw_mtime", "unset"):
            self._fw_mtime = m
            obj = None
            if m is not None:
                try:
                    obj = json.loads(read_text(p))
                except ValueError:
                    obj = parse_json_loose(read_text(p))
            self._fw = obj if isinstance(obj, dict) else {}
        return self._fw

    def fw_by_id(self):
        return {str(f.get("id")): f for f in self.frameworks().get("frameworks") or [] if isinstance(f, dict) and f.get("id")}

    def pred_by_pid(self):
        out = {}
        for f in self.frameworks().get("frameworks") or []:
            if not isinstance(f, dict):
                continue
            for pr in f.get("predictions") or []:
                if isinstance(pr, dict) and pr.get("pid"):
                    out[str(pr["pid"])] = (f, pr)
        return out

    def naive_q_text(self, qid):
        """Q0-3 → その素朴な問いの文。frameworks.json の naive_questions、無ければ brief.md の行から引く。"""
        if not qid:
            return ""
        for q in self.frameworks().get("naive_questions") or []:
            if isinstance(q, dict) and str(q.get("qid")) == str(qid) and q.get("question"):
                return str(q["question"])
        m = re.search(r"^\s*-\s*" + re.escape(str(qid)) + r"\s*[::]\s*(.+)$", read_text(self.p("brief.md")), re.M)
        return re.sub(r"[((]型[::].*?[))]\s*$", "", m.group(1)).strip() if m else ""

    def is_pred(self, nid):
        """予測の検証のノード: kind H で、pid を持つか、親が T のもの。"""
        n = self.nodes[nid]
        if n.get("kind") != "H" or n.get("assumption"):
            return False  # 前提の検証の H は予測の検証として扱わない
        par = n.get("parent")
        return bool(n.get("pred_pid")) or (par in self.nodes and self.nodes[par].get("kind") == "T")

    def pred_info(self, nid):
        """予測の検証に要る statement / framework / observable / direction を、ノードの欄(add の欄)、frameworks.json の
        predictions(pid で引く)の順に埋める。どちらにも無ければ statement は問いの文を使い、missing に名前を返す。"""
        n = self.nodes[nid]
        pid = n.get("pred_pid") or ""
        f, pr = self.pred_by_pid().get(pid, ({}, {}))
        fw_id = pid.split(".p")[0] if pid else ""
        fw = n.get("framework") or ""
        if not fw:
            name = f.get("name") or (self.fw_by_id().get(fw_id) or {}).get("name") or ""
            fw = f"{fw_id}({name})" if fw_id and name else (fw_id or name or "不明")
        missing = [k for k in ("statement", "observable", "direction") if not (n.get(k) or pr.get(k))]
        if fw == "不明":
            missing.append("理論")
        return {"pid": pid,
                "statement": n.get("statement") or pr.get("statement") or n["question"],
                "framework": fw,
                "observable": n.get("observable") or pr.get("observable") or "問いの文を参照",
                "direction": n.get("direction") or pr.get("direction") or "問いの文を参照",
                "horizon": n.get("horizon") or pr.get("horizon") or "",
                "missing": missing}

    def fw_candidates_text(self, names):
        """T の検索役に渡す候補の理論。frameworks.json にある id なら中身を添える。"""
        idx = self.fw_by_id()
        lines = []
        for x in names or []:
            f = idx.get(str(x))
            if not f:
                lines.append(f"  - {x}")
                continue
            org = "; ".join(f"{o.get('author', '')} {o.get('year', '')} {o.get('title', '')}".strip()
                            for o in f.get("origin") or [] if isinstance(o, dict)) or "不明"
            preds = "; ".join(f"{p.get('pid', '')} {one_line(p.get('statement'), 100)}"
                              for p in f.get("predictions") or [] if isinstance(p, dict)) or "(無し)"
            lines.append(f"  - {x} {f.get('name', '')}: {one_line(f.get('core'), 200)}\n"
                         f"    原典の候補: {org}({f.get('origin_status', '記憶由来・未確認')})\n"
                         f"    登録済みの予測: {preds}")
        return "\n".join(lines) or "  (無し。問いの文から理論を選ぶ)"

    def parse_verdict(self, md):
        sec = self.section(md, "予測の判定")
        pat = r"判定\s*[::]\s*[*`]*\s*(supported|contradicted|mixed|untested)"
        m = re.search(pat, sec, re.I)
        if m:
            return m.group(1).lower()
        ms = re.findall(pat, md or "", re.I)
        return ms[-1].lower() if ms else None

    # ---- prompt building
    def path_text(self, nid):
        lines = []
        for a in self.ancestors(nid):
            an = self.nodes[a]
            lines.append(f"- {a} の問い: {one_line(an['question'], 160)} → 答え: {self.answer_summary(a, 200)}")
        return "\n".join(lines) if lines else "(第 1 層。祖先は根の問いだけ)"

    def known_for(self, nid, k=15):
        node = self.nodes[nid]
        lines, used = [], []
        rel = [(a, "祖先") for a in self.ancestors(nid)]
        if node["parent"] != "ROOT":
            rel += [(s, "兄弟") for s in self.children_of(node["parent"]) if s != nid]
        else:
            rel += [(s, "兄弟") for s in self.children_of("ROOT") if s != nid]
        for r, lab in rel:
            if self.nodes[r].get("answer"):
                lines.append(f"- {r}({lab})の答え: {self.answer_summary(r, 200)}")
        self.refresh_checked()
        q = tokens(" ".join([node["question"], node.get("expect", ""), node.get("statement", ""),
                             " ".join(node.get("terms", []))]))
        scored = []
        for f in self.facts:
            if f.get("node") == nid or f.get("checked") == "contradicted":
                continue
            # 理論の命題そのもの(T の原典の引用)は frameworks.json の側に置き、事実として渡さない
            if f.get("source_type") == "理論" or f.get("stance") == "frame":
                continue
            s = len(q & self._ftok(f))
            if s > 0:
                scored.append((1 if f.get("checked") == "confirmed" else 0, s, f))
        scored.sort(key=lambda x: (-x[0], -x[1]))
        for _, _, f in scored[:k]:
            tag = "[照合済]" if f.get("checked") == "confirmed" else "[未照合]"
            lines.append(f"- {tag} {f.get('fid')}: {one_line(f.get('claim'), 180)} [{f.get('url', '')}]")
            used.append(f.get("fid"))
        head = "[未照合] は他の検索役の報告で、まだ確かめていない。前提にせず、使うなら自分で出典を開いて確かめる。\n"
        return head + ("\n".join(lines) if lines else "(まだ無い)"), used

    def refresh_checked(self):
        """本体の mark で付いた checked を台帳ファイルから読み直す。"""
        p = self.p("ledger", "facts.jsonl")
        m = os.path.getmtime(p) if os.path.exists(p) else 0
        if m == getattr(self, "_facts_mtime", None):
            return
        self._facts_mtime = m
        cur, _ = parse_jsonl_loose(p)
        ck = {f.get("fid"): (f.get("checked"), f.get("checked_note")) for f in cur if f.get("checked")}
        for f in self.facts:
            if f.get("fid") in ck:
                f["checked"], f["checked_note"] = ck[f["fid"]]

    def add_facts(self, items):
        """本体の事実を台帳に足す。[(fid, sid), ...] を返す。run と同じロックで直列化し、台帳を読み直してから採番する。"""
        out = []
        with FileLock(self.p("ledger", "facts.jsonl.lock")):
            self._load_ledger()
            for f in items:
                claim = str(f.get("claim") or "").strip()
                url = str(f.get("url") or "").strip()
                if not claim or not url:
                    raise ValueError("claim と url は必須")
                key = norm_url(url)
                rec = self.src_by_key.get(key)
                if rec is None:
                    rec = {"id": f"S{len(self.sources) + 1}", "url": url,
                           "published": tsv_clean(f.get("published") or "不明"), "type": "不明",
                           "first_node": "MAIN", "title": tsv_clean(f.get("title") or "")[:200]}
                    self.sources.append(rec)
                    self.src_by_key[key] = rec
                    append_line(self.p("ledger", "sources.tsv"),
                                "\t".join(tsv_clean(rec[c]) for c in ("id", "url", "published", "type", "first_node", "title")))
                sid = rec["id"]
                fk = (sid, norm_claim(claim))
                if fk in self.fact_keys:
                    dup = next(x for x in self.facts if (x.get("sid", ""), norm_claim(x.get("claim"))) == fk)
                    out.append((dup["fid"], sid))
                    continue
                fact = {"claim": claim, "url": url, "published": f.get("published", "不明"),
                        "source_type": f.get("source_type") or "本体の検算"}
                for k in ("quote", "value", "where_in_doc", "note"):
                    if f.get(k) not in (None, ""):
                        fact[k] = f[k]
                fact["stance"] = f.get("stance") or "context"
                fact["checked"] = f.get("checked") or "confirmed"
                fact.update({"fid": f"F{len(self.facts) + 1}", "sid": sid, "node": "MAIN", "depth": 0})
                self.facts.append(fact)
                self.fact_keys.add(fk)
                append_line(self.p("ledger", "facts.jsonl"), json.dumps(fact, ensure_ascii=False))
                out.append((fact["fid"], sid))
        return out

    def set_checked(self, updates):
        """updates: {fid: (checked, note)}。facts.jsonl を原子的に書き換える。"""
        p = self.p("ledger", "facts.jsonl")
        with FileLock(p + ".lock"):
            cur, _ = parse_jsonl_loose(p)
            n = 0
            for f in cur:
                if f.get("fid") in updates:
                    f["checked"], f["checked_note"] = updates[f["fid"]]
                    n += 1
            atomic_write_text(p, "".join(json.dumps(f, ensure_ascii=False) + "\n" for f in cur))
        for f in self.facts:
            if f.get("fid") in updates:
                f["checked"], f["checked_note"] = updates[f["fid"]]
        return n

    def deadends_for(self, nid, k=8):
        """ledger/insights.json の deadends のうち、このノードの語に近いものを最大 k 件。"""
        try:
            ins = json.loads(read_text(self.p("ledger", "insights.json")) or "{}")
        except (ValueError, TypeError):
            return "(まだ無い)"
        dl = [d for d in (ins.get("deadends") or []) if isinstance(d, dict)] if isinstance(ins, dict) else []
        if not dl:
            return "(まだ無い)"
        node = self.nodes[nid]
        q = tokens(" ".join([node["question"], node.get("where", ""), node.get("entry", ""),
                             " ".join(node.get("terms", []))]))
        scored = []
        for d in dl:
            s = len(q & tokens(f"{d.get('where', '')} {d.get('note', '')}"))
            if s > 0:
                scored.append((s, d))
        scored.sort(key=lambda x: -x[0])
        lines = [f"- {one_line(d.get('where'), 160)}: {one_line(d.get('note'), 160)}" for _, d in scored[:k]]
        return "\n".join(lines) if lines else "(まだ無い)"

    def seen_urls(self, nid, k=40):
        node = self.nodes[nid]
        rel = set(self.subtree(nid)) | set(self.ancestors(nid))
        sib = self.children_of(node["parent"])
        rel |= set(sib)
        urls = []
        for r in rel:
            for u in self.nodes[r].get("urls", []):
                if u not in urls:
                    urls.append(u)
        return urls[-k:]

    def kind_extra(self, nid):
        node = self.nodes[nid]
        kd = node["kind"]
        if kd == "T":
            nq = node.get("naive_q") or ""
            nqt = self.naive_q_text(nq)
            nq_s = f"{nq}({nqt})" if nq and nqt else (nq or "(問いの文を参照)")
            fws = node.get("frameworks") or []
            fw_s = "、".join(map(str, fws)) or "(問いの文を参照)"
            return (f"\n素朴な問い {nq_s} と、次の理論を確かめる: {fw_s}。(1) 各理論の原典(著者・年・題)を開き、中心の命題を引く。"
                    "原典が読めなければサーベイか教科書から引き、そう書く。(2) 現在の実証の評価(支持と批判)をサーベイから引く。"
                    "(3) この調査の対象でその理論が予測することを、観測できる値・系列・向き・期間の形で 2〜4 個書く。"
                    "(4) 当てはまらない条件を書く。(5) 候補に無いが、より合う理論が資料から見つかれば足す。"
                    "対象期間の制限はかけない。数値は資料からだけ取る\n"
                    "候補の理論(理論の地図から。記憶由来の候補を含む。確かめる対象であって前提にしない):\n"
                    f"{self.fw_candidates_text(fws)}\n")
        if kd == "H" and self.is_pred(nid):
            pi = self.pred_info(nid)
            if pi["missing"]:
                self.log(f"{nid} 警告: 予測の {'、'.join(pi['missing'])} が add の欄にも frameworks.json にも無い"
                         f"(pid {pi['pid'] or 'なし'})。statement は問いの文をそのまま使う")
            hz = f"、期間 {pi['horizon']}" if pi["horizon"] else ""
            return (f"\n次の予測を確かめる: {pi['statement']}(理論 {pi['framework']}、観測 {pi['observable']}、"
                    f"向き {pi['direction']}{hz})。支持する資料より先に、反する資料と条件の違いを探す\n"
                    + (f"予測の id: {pi['pid']}\n" if pi["pid"] else "")
                    + "answer.md の末尾に `## 予測の判定` の節を置き、`判定: supported` のように 1 行で書く。値は "
                    "supported(予測どおりの観測がある)、contradicted(予測に反する観測がある)、mixed(条件や期間で分かれる)、"
                    "untested(観測がまだ無いか、資料で決まらない)のどれか 1 つ\n")
        if kd == "H" and node.get("assumption"):
            return (f"\n確かめる前提({node['assumption']}): {node.get('why') or node['question']}。"
                    "この前提は論が書かずに置いている前提で、通説や標準モデルの仮定であることが多い。"
                    "通説を支持する資料より先に、この対象・この時期で前提が成り立たない証拠(実証の反例、構造変化、"
                    "前提の検定の結果、サンプル期間による結論の違い)を探す。answer.md の末尾に `## 前提の判定` の節を置き、"
                    "`判定: 成り立つ` / `判定: 条件付き` / `判定: 崩れる` / `判定: 決まらない` のどれか 1 行と、"
                    "崩れるならこの対象で何が代わりに成り立つかを書く\n")
        if kd == "H":
            st = node.get("statement") or node["question"]
            return (f"\n検証する仮説: {st}(インサイト {node.get('insight_ref') or '不明'})。支持する証拠は既に "
                    f"{node.get('n_support', '数')} 件ある。あなたの仕事は反証を探すことである。仮説が成り立たない条件、"
                    "反例、測り方の違い、より新しい結果を先に探し、見つからなければ探した場所を書く\n")
        if kd == "C":
            if node.get("claim_a"):
                return (f"\n次の 2 つの主張が食い違っている: (a) {node.get('claim_a')} [{node.get('url_a', '')}] "
                        f"(b) {node.get('claim_b', '')} [{node.get('url_b', '')}]。どちらが正しいか、条件の違いで両立するかを、"
                        "一次資料を開いて決める\n")
            return "\n問いに書かれた食い違いについて、どちらが正しいか、条件の違いで両立するかを、一次資料を開いて決める\n"
        if kd == "W":
            par = node["parent"]
            sibs = [self.nodes[s]["question"] for s in self.children_of(par) if s != nid] if par != "ROOT" else []
            sl = "; ".join(one_line(s, 120) for s in sibs) or "(まだ無い)"
            return (f"\n親の問いには、既に次の子の問いがある: {sl}。これらと重ならない角度(別の分野、別の当事者、"
                    "反対の立場、別の測り方、別の言語圏)から親の問いに当たる。最初に自分の問いを 1 文で決め、"
                    "answer.md の冒頭に `問い: ...` と書く\n")
        if kd == "F":
            anchor = node.get("anchor") or (str(self.S("period")).split("〜")[0] if self.S("period") else self.S("today"))
            venues = node.get("venues") or ["arXiv の新しい順の検索", "HF Papers", "GitHub の更新順", "各組織のブログ一覧", "リーダーボード"]
            if isinstance(venues, list):
                venues = "、".join(map(str, venues))
            return f"\n基準日は {anchor}。次の日付順の場で、基準日より後に出たものを探す: {venues}。見つけたら値まで掘る\n"
        if kd == "X":
            st = node.get("statement") or node["question"]
            ld = node.get("local_data") or self.S("local_data") or []  # ノード単位の指定が優先
            if isinstance(ld, str):
                ld = [ld]
            ld_t = "、".join(map(str, ld)) if ld else "(指定なし)"
            return (f"\n確かめる命題: {st}。手元でデータを読み、計算して確かめる。データは作業ディレクトリの data/ に置き、"
                    f"合計 {self.S('experiment_data_cap_mb')}MB まで。取得元は公的な配布元(Hugging Face、公式 GitHub リポジトリのリリース、"
                    f"arXiv、政府・国際機関の統計、論文付属のデータ)か、次のローカルのパス(読み取りのみ): {ld_t}。"
                    "ダウンロードしたものはデータとして読むだけにし、スクリプトやバイナリを実行しない。パッケージのグローバルインストールを"
                    "しない(要るなら作業ディレクトリ内の venv か uv)。コードは scripts/ に保存し、再実行できる形にする。"
                    "結果は数値で書き、主張は実験で示せた範囲に限る\n"
                    + (f"使うデータ: {node['data']}\n" if node.get("data") else "")
                    + (f"手順: {node['method']}\n" if node.get("method") else "")
                    + (f"確かめる前提: {node['assumption']}。experiment.md の末尾に `## 前提の判定` と `判定: 成り立つ|条件付き|崩れる|決まらない` を書く\n"
                       if node.get("assumption") else ""))
        if kd == "D":
            hs = node.get("hypotheses") or []
            fidx = {f.get("fid"): f for f in self.facts}

            def fl(ids):
                out = []
                for x in ids or []:
                    f = fidx.get(x)
                    out.append(f"{x}: {one_line(f.get('claim'), 140)} [{f.get('url', '')}]" if f else str(x))
                return "; ".join(out) or "(無し)"
            ht = "\n".join(f"  - {h.get('id', '?')}: {h.get('statement', '')}\n    支持: {fl(h.get('support'))}\n    反対: {fl(h.get('counter'))}"
                           for h in hs if isinstance(h, dict)) or "  (問いの文を参照)"
            return (f"\n次の仮説を突き合わせる:\n{ht}\n各仮説の最強の形を書いてから、互いの証拠で相手を崩す。"
                    "両立する条件、どちらかを決める判別テスト(文献で決まるか実験で決まるか)を出す\n")
        if kd == "V":
            claims = node.get("claims") or []
            cl = "\n".join(f"  - {json.dumps(c, ensure_ascii=False)}" for c in claims) or "  (問いの文を参照)"
            return ("\n次の主張の引用を照合する。各主張について、出典を開き、原文が主張を支えるかを "
                    "`supported / partial / unsupported / unreachable` で判定し、原文を引く。子の問いは出さない。\n"
                    f"{cl}\n返却は verify.jsonl(1 行 1 件: {{\"claim_id\", \"verdict\", \"quote\", \"note\"}})だけでよい\n")
        return ""

    def build_prompt(self, nid):
        node = self.nodes[nid]
        W = self.ndir(nid)
        known, used = self.known_for(nid)
        node["known_fids"] = used
        seen = self.seen_urls(nid)
        seen_t = "\n".join(f"- {u}" for u in seen) if seen else "(まだ無い)"
        terms = ", ".join(node.get("terms", [])) or "(無し)"
        if node["kind"] == "V":
            ret = """## 返却(作業ディレクトリに verify.jsonl)

verify.jsonl(1 行 1 件の JSON):
{"claim_id": "主張の id", "verdict": "supported か partial か unsupported か unreachable", "quote": "原文 1〜2 文", "note": "1 文"}

最終メッセージは 3 行以内: 判定の内訳。"""
        elif node["kind"] == "X":
            ret = RETURN_X.replace("{nid}", nid)
        elif node["kind"] == "D":
            ret = RETURN_D
        elif node["kind"] == "T":
            ret = RETURN_T
        elif self.is_pred(nid):
            ret = RETURN_P
        else:
            ret = RETURN_SPEC
        if node["kind"] == "T":
            period = f"制限なし(理論の原典と実証の評価は年代を問わない。この調査の対象への予測は {self.S('period')} を念頭に置く)"
            step9 = ("9. 理論の原典と実証の評価は年代を問わず findings に入れる。原典やサーベイから理論の命題を引いた行は "
                     "`source_type` を `理論`、`stance` を `frame` にする")
        else:
            period = self.S("period")
            step9 = "9. 対象期間より前のものは、比較の基準として要る場合だけ findings に入れ、`stance` を `context` にする"
        txt = f"""# 研究の依頼: {nid}

今日は {self.S('today')} である。あなたの学習時の知識はこの日付より古い。モデル名、論文名、記録、「最新」といった
情報を記憶から書いてはいけない。書くものはすべて、この作業中に開いたページから取り、URL と公開日を付ける。

あなたは検索エンジンではなく、1 本の問いを受け持つ研究者である。問いに答えを出し、根拠を持って帰ること。

## 根の問い(全体の目的)
{self.S('question')}

## 根からこの問いまでの道
{self.path_text(nid)}

## あなたの問い({KIND_NAME.get(node['kind'], '問い')})
- 問い: {node['question']}
- なぜこれを問うか: {node.get('why', '')}
- 答えがありそうな場所の仮説: {node.get('where', '')}
- 入口: {node.get('entry', '')}
- 検索語の候補: {terms}
- 何が分かれば何が決まるか: {node.get('expect', '')}
- 対象期間: {period}
{self.kind_extra(nid)}
## 既に分かっていること(繰り返し調べない)
{known}

## 既に開いた URL(開き直さない)
{seen_t}

## 既に探して見つからなかった場所(同じ探し方を繰り返さない。別の入口か別の語で当たる)
{self.deadends_for(nid)}

## 進め方
1. 最初に、この問いへの答えの見込みと、確かめ方を 3 行で考える(書かなくてよい)
2. 検索語は候補で終わらせず、読んだページの用語で言い換えて検索し直す
3. 検索結果の一覧で止まらず、ページを開いて本文を読む。論文は html 版(arxiv.org/html/<id>)や PDF の
   方法・表・付録・限界の節まで読む。ページ内の検索で該当箇所を探す
4. 本文の中のリンク、参照文献、表、脚注、付録、変更履歴、issue や PR の議論を 2 段まで辿る
5. 二次資料の値は一次資料まで遡って確かめ、遡った先の URL を origin に書く。遡れなければ二次資料として記録し、
   origin を「不明」にする。同じ一次資料を引き写した記事は、何本あっても 1 つの系統である
6. 列挙は日付順に並ぶ一覧ページから取る(arXiv の新しい順の検索、HF Papers、GitHub の更新順、
   各組織のブログ一覧、リーダーボード)
7. 自分の答えに反する資料、条件が違う資料を少なくとも 1 回は探す
8. 公開日はページの日付、arXiv ID、コミット日から取る。取れなければ「不明」
{step9}
10. 上限: 検索 {self.S('search_cap')} 回、開くページ {self.S('page_cap')} 枚

## 禁止事項
- 書き込みは作業ディレクトリ {W} の中だけにする
- git の操作、別のエージェントの起動、認証情報や設定ファイルを読むことをしない
- 記憶から固有名や数値を補わない

{ret}
"""
        write_text(self.ndir(nid, "prompt.md"), txt)
        return txt

    def existing_questions(self, nid, extra_text="", k=40):
        node = self.nodes[nid]
        q = tokens(node["question"] + " " + extra_text)
        br = self.branch_of(nid)
        scored = []
        for oid, o in self.nodes.items():
            if oid == nid or o["status"] not in ("open", "done", "running"):
                continue
            s = len(q & tokens(o["question"])) + (1 if self.branch_of(oid) == br else 0)
            scored.append((s, oid))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [f"- {oid} [{self.nodes[oid]['status']}] {one_line(self.nodes[oid]['question'], 160)}" for _, oid in scored[:k]]

    def build_judge_prompt(self, nid):
        node = self.nodes[nid]
        findings, _ = parse_jsonl_loose(self.ndir(nid, "findings.jsonl"))
        children, _ = parse_jsonl_loose(self.ndir(nid, "children.jsonl"))
        top = "\n".join(f"  - {one_line(f.get('claim'), 200)} [{f.get('url', '')}]" for f in findings[:10]) or "  (無し)"
        ch = "\n".join(f"{i}. [{c.get('kind', 'Q')}] {one_line(c.get('question'), 200)}(why: {one_line(c.get('why'), 160)}; "
                       f"self_score: {c.get('self_score', '')})" for i, c in enumerate(children)) or "(無し)"
        ex = "\n".join(self.existing_questions(nid, " ".join(str(c.get("question", "")) for c in children))) or "(無し)"
        frames_t = ""
        if node["kind"] == "T":
            frames, _ = parse_jsonl_loose(self.ndir(nid, "frames.jsonl"))
            fl = []
            for fr in frames:
                org = "; ".join(f"{o.get('author', '')} {o.get('year', '')}".strip() for o in fr.get("origin") or [] if isinstance(o, dict))
                preds = [p for p in fr.get("predictions") or [] if isinstance(p, dict)]
                pl = "".join(f"\n    - 予測: {one_line(p.get('statement'), 140)}(観測 {one_line(p.get('observable'), 80)}、"
                             f"向き {one_line(p.get('direction'), 40)})" for p in preds[:4])
                fl.append(f"  - {fr.get('id') or '(新)'} {fr.get('name', '')}: 原典 {org or '不明'}({fr.get('origin_status', '')})。"
                          f"中心の命題: {one_line(fr.get('core'), 200)}。適用条件: {one_line(fr.get('scope'), 120) or '(無し)'}{pl}")
            frames_t = "## 理論の整理(frames.jsonl)\n" + ("\n".join(fl) or "  (無し)") + "\n"
            guide = """- r_judge 0.8 以上: 原典かサーベイを開いて中心の命題を引き、予測が観測できる形で、適用条件が書かれている
- 0.4〜0.7: 原典かサーベイは開いたが、予測が観測できる形でないか、適用条件が無い
- 0.3 以下: 理論の名前と一般論だけ"""
        else:
            guide = """- r_judge 0.8 以上: 問いに一次資料つきで答え、根の問いの答えを変えうる情報がある
- 0.4〜0.7: 部分的に答えた、または有用だが予想どおりの情報
- 0.3 以下: 答えていない、二次資料だけ、既知の繰り返し"""
        txt = f"""# 判定の依頼: {nid}

あなたは研究の評価役である。検索役の成果を、根の問いに照らして採点する。甘く採点しない。
Web 検索はしない。作業ディレクトリ {self.ndir(nid, 'judge')} に judge.json を 1 つ書くことだけが仕事である。

## 根の問い
{self.S('question')}
## 根からの道
{self.path_text(nid)}
## この問い
{node['question']}(why: {node.get('why', '')})
## 検索役の答え
{self.answer_md(nid) or '(answer.md が無い)'}
## 事実の件数
{node.get('n_facts', 0)} 件、新しい出典 {node.get('n_new_sources', 0)} 件(うち一次 {node.get('n_primary_new', 0)})。主な事実:
{top}
{frames_t}## 子の問いの候補
{ch}
## 既にある問い(重複の判定用)
{ex}

## 返却: judge.json だけを書く
{{"r_judge": 0.0〜1.0,
 "rationale": "1〜2 文",
 "answered": "yes か partial か no",
 "non_obvious": "ふつうの Web 検索 1〜2 回では出ない情報を持ち帰ったか: yes か no",
 "children": [{{"idx": 0, "relevance": 0〜1, "gain": 0〜1, "depth_value": 0〜1, "answerable": 0〜1,
               "score": 0〜1, "dup_of": "N12 か null", "note": "1 文"}}],
 "conflicts": [{{"claim_a": "...", "url_a": "...", "claim_b": "...", "url_b": "...", "why": "..."}}]}}

採点の目安:
{guide}
- 子の score: relevance(根の問いへの関わり)× gain(答えが出たときに変わるものの大きさ)を基本に、
  depth_value(浅い検索では届かない問いか)と answerable(既存の資料かデータで答えが出る見込み。0〜1)で
  上下させる(score の目安 = relevance × gain × (0.5 + 0.5 × answerable) を depth_value で ±0.1)。
  兄弟の候補の間で差を付ける: 最も良い候補は 0.75 以上、明らかに劣る候補は 0.4 以下にし、全部を同じ値にしない。既にある問いと実質同じなら dup_of を付ける

最終メッセージは 1 行: r_judge の値。
"""
        write_text(self.ndir(nid, "judge", "prompt.md"), txt)
        return txt

    # ---- launching
    def spawn(self, workdir, argv):
        os.makedirs(workdir, exist_ok=True)
        ev = open(os.path.join(workdir, "events.jsonl"), "wb")
        er = open(os.path.join(workdir, "stderr.log"), "wb")
        try:
            po = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=ev, stderr=er, cwd=workdir,
                                  start_new_session=True)
        finally:
            ev.close()
            er.close()
        write_text(os.path.join(workdir, "pid"), str(po.pid))
        return po

    def search_argv(self, nid, prompt):
        W = self.ndir(nid)
        if self.dry:
            return ([sys.executable, os.path.abspath(__file__), "_fake_search", W, self.nodes[nid]["kind"]]
                    + (["pred"] if self.is_pred(nid) else []))
        model, effort = self.S("model"), self.S("effort")
        if self.nodes[nid]["kind"] == "X":
            model = self.S("experiment_model") or model
            effort = self.S("experiment_effort") or effort
        model = resolve_model(model)
        argv = ["codex", "exec", "-m", model, "-c", f"model_reasoning_effort={effort}",
                "-C", W, "--skip-git-repo-check", "-s", "workspace-write", "-c", "tools.web_search=true"]
        if self.nodes[nid]["kind"] == "X" and self.S("experiment_network"):
            argv += ["-c", "sandbox_workspace_write.network_access=true"]
        return argv + self.traj_args() + ["-o", os.path.join(W, "final.txt"), "--json", prompt]

    def traj_args(self):
        """トラジェクトリーを残す引数。--ephemeral を付けると rollout が残らない。"""
        a = []
        if self.S("reasoning_summary"):
            a += ["-c", f"model_reasoning_summary={self.S('reasoning_summary')}"]
        if not self.S("keep_rollout"):
            a += ["--ephemeral"]
        return a

    def save_traj(self, workdir):
        if self.dry or not self.S("keep_rollout"):
            return
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            import trajectory
            trajectory.save(workdir)
        except Exception as e:
            self.log(f"トラジェクトリーの保存に失敗: {workdir}: {e}")

    def judge_argv(self, nid, prompt):
        J = self.ndir(nid, "judge")
        if self.dry:
            return [sys.executable, os.path.abspath(__file__), "_fake_judge", J]
        return ["codex", "exec", "-m", resolve_model(self.S("model")), "-c", f"model_reasoning_effort={self.S('judge_effort')}",
                "-C", J, "--skip-git-repo-check", "-s", "workspace-write"] + self.traj_args() + [
                "-o", os.path.join(J, "final.txt"), "--json", prompt]

    def launch_search(self, nid, retry=False):
        node = self.nodes[nid]
        W = self.ndir(nid)
        os.makedirs(W, exist_ok=True)
        if not retry:
            for f in ("findings.jsonl", "answer.md", "children.jsonl", "verify.jsonl", "frames.jsonl", "final.txt"):
                try:
                    os.remove(os.path.join(W, f))
                except FileNotFoundError:
                    pass
            prompt = self.build_prompt(nid)
            self.tree["launched"] = self.tree.get("launched", 0) + 1
            node["started_at"] = iso_now()
        else:
            prompt = read_text(self.ndir(nid, "prompt.md")) or self.build_prompt(nid)
        node["status"] = "running"
        node["phase"] = "search"
        try:
            po = self.spawn(W, self.search_argv(nid, prompt))
        except Exception as e:
            self.log(f"{nid} 起動失敗: {e}")
            self.finalize_failed(nid, f"spawn: {e}")
            return
        node["pid"] = po.pid
        self.procs[(nid, "search")] = Proc(po)
        self.dirty = True
        self.log(f"{nid} 検索役を起動 pid={po.pid} kind={node['kind']} depth={node['depth']}"
                 f"{' (再試行)' if retry else ''} [{self.tree['launched']}/{self.S('runs')}]")

    def launch_judge(self, nid, retry=False):
        node = self.nodes[nid]
        J = self.ndir(nid, "judge")
        os.makedirs(J, exist_ok=True)
        if not retry:
            for f in ("judge.json", "final.txt"):
                try:
                    os.remove(os.path.join(J, f))
                except FileNotFoundError:
                    pass
            prompt = self.build_judge_prompt(nid)
            node["judge_attempts"] = node.get("judge_attempts", 0) + 1
        else:
            prompt = read_text(os.path.join(J, "prompt.md")) or self.build_judge_prompt(nid)
        node["phase"] = "judging"
        node["judge_started_at"] = iso_now()
        try:
            po = self.spawn(J, self.judge_argv(nid, prompt))
        except Exception as e:
            self.log(f"{nid} 判定役の起動失敗: {e}")
            self.finalize_judged(nid, None)
            return
        node["judge_pid"] = po.pid
        self.procs[(nid, "judge")] = Proc(po)
        self.dirty = True
        self.log(f"{nid} 判定役を起動 pid={po.pid}{' (再試行)' if retry else ''}")

    # ---- collect
    def collect(self, nid):
        """検索役の返却を台帳に足す。壊れていても落ちない。"""
        node = self.nodes[nid]
        if node.get("collected"):
            return
        W = self.ndir(nid)
        findings, bad = parse_jsonl_loose(os.path.join(W, "findings.jsonl"))
        n_new = n_prim = n_added = 0
        urls, sids, fids = [], [], []
        lk = FileLock(self.p("ledger", "facts.jsonl.lock"))
        lk.__enter__()  # add-fact との採番の衝突を避けるため、ループ全体を直列にして台帳を読み直す
        self._load_ledger()
        for f in findings:
            claim = f.get("claim")
            if not claim:
                bad += 1
                continue
            url = str(f.get("url") or "").strip()
            key = norm_url(url)
            sid = ""
            if key:
                if url not in urls:
                    urls.append(url)
                rec = self.src_by_key.get(key)
                if rec is None:
                    sid = f"S{len(self.sources) + 1}"
                    st = str(f.get("source_type", ""))
                    if st in ("理論", "実証"):  # T の返却は一次・二次を primary の欄に持つ
                        pr = str(f.get("primary", ""))
                        typ = "一次" if "一次" in pr else ("二次" if "二次" in pr else "不明")
                    else:
                        typ = "一次" if "一次" in st or st.lower() == "primary" else ("二次" if st else "不明")
                    rec = {"id": sid, "url": url, "published": tsv_clean(f.get("published", "不明")),
                           "type": typ,
                           "first_node": nid, "title": tsv_clean(f.get("title") or f.get("entity") or "")[:200]}
                    self.sources.append(rec)
                    self.src_by_key[key] = rec
                    append_line(self.p("ledger", "sources.tsv"),
                                "\t".join(tsv_clean(rec[c]) for c in ("id", "url", "published", "type", "first_node", "title")))
                    n_new += 1
                    if rec["type"] == "一次":
                        n_prim += 1
                sid = rec["id"]
                if sid not in sids:
                    sids.append(sid)
            fk = (sid, norm_claim(claim))
            if fk in self.fact_keys:
                continue
            self.fact_keys.add(fk)
            fact = dict(f)
            fact.update({"fid": f"F{len(self.facts) + 1}", "sid": sid, "node": nid, "depth": node["depth"]})
            self.facts.append(fact)
            append_line(self.p("ledger", "facts.jsonl"), json.dumps(fact, ensure_ascii=False))
            fids.append(fact["fid"])
            n_added += 1
        lk.__exit__()
        self._facts_mtime = None
        md = self.answer_md(nid)
        if node["kind"] == "W":
            m = re.search(r"^\s*問い\s*[::]\s*(.+)$", md, re.M)
            if m:
                node["question_seed"] = node["question"]
                node["question"] = m.group(1).strip()
        ans = (self.section(md, "答え") or self.section(md, "結果の数値") or self.section(md, "判定")
               or md.strip())
        node["answer"] = one_line(re.sub(r"^\s*問い\s*[::].*$", "", ans, flags=re.M), 600) if ans else None
        conf = self.section(md, "確度")
        mc = re.search(r"[高中低]", conf)
        node["confidence"] = mc.group(0) if mc else None
        node["n_facts"] = len([f for f in findings if f.get("claim")])
        node["n_facts_added"] = n_added
        node["n_bad_lines"] = bad
        node["n_new_sources"] = n_new
        node["n_primary_new"] = n_prim
        node["urls"] = urls
        node["sids"] = sids
        node["fids"] = fids
        children, cbad = parse_jsonl_loose(os.path.join(W, "children.jsonl"))
        node["n_children_proposed"] = len(children)
        node["n_bad_lines"] += cbad
        if node["kind"] == "V":
            ver, vbad = parse_jsonl_loose(os.path.join(W, "verify.jsonl"))
            node["n_bad_lines"] += vbad
            upd = {}
            for v in ver:
                v = dict(v)
                v["node"] = nid
                append_line(self.p("ledger", "verify.jsonl"), json.dumps(v, ensure_ascii=False))
                cid = str(v.get("claim_id", "")).strip()
                verdict = str(v.get("verdict", "")).strip().lower()
                if re.fullmatch(r"F\d+", cid) and verdict in CHECK_MAP:
                    upd[cid] = (CHECK_MAP[verdict], f"{nid}: {verdict}; {one_line(v.get('note'), 200)}")
            if upd:
                node["n_checked"] = self.set_checked(upd)
            node["n_verify"] = len(ver)
        if node["kind"] == "T":
            self.collect_frames(nid)
        if self.is_pred(nid):
            v = self.parse_verdict(md)
            pi = self.pred_info(nid)
            rec = {"pid": pi["pid"], "node": nid, "verdict": v or "untested", "ts": iso_now()}
            if not pi["pid"]:  # T の子など、まだ frameworks.json に id の無い予測
                rec.update({"statement": pi["statement"], "framework": pi["framework"], "parent": node["parent"]})
            if v is None:
                rec["note"] = "answer.md に判定の行が無い"
            node["verdict"] = rec["verdict"]
            append_line(self.p("ledger", "verdicts.jsonl"), json.dumps(rec, ensure_ascii=False))
            self.log(f"{nid} 予測の判定: {pi['pid'] or '(pid なし)'} {rec['verdict']}{'(判定の行が無い)' if v is None else ''}")
        node["collected"] = True
        self.dirty = True
        self.log(f"{nid} 回収: findings {node['n_facts']}(台帳に {n_added})、新出典 {n_new}(一次 {n_prim})、"
                 f"子の候補 {len(children)}、壊れた行 {node['n_bad_lines']}")

    def collect_frames(self, nid):
        """T の frames.jsonl を ledger/frames.jsonl に追記する。1 行は frameworks.json の framework の 1 要素の形。
        source_urls は台帳の S id に直して source_ids に入れる。id の割り当てと重複の統合は統合役が行う。"""
        node = self.nodes[nid]
        frames, bad = parse_jsonl_loose(self.ndir(nid, "frames.jsonl"))
        n = 0
        for fr in frames:
            if not (fr.get("name") or fr.get("core")):
                bad += 1
                continue
            fr = dict(fr)
            fr.setdefault("id", "")
            urls = fr.get("source_urls") or []
            if isinstance(urls, str):
                urls = [urls]
            sids = list(fr.get("source_ids") or [])
            for u in urls:
                rec = self.src_by_key.get(norm_url(u))
                if rec and rec["id"] not in sids:
                    sids.append(rec["id"])
            fr["source_ids"] = sids
            ost = str(fr.get("origin_status") or "記憶由来・未確認")
            if ost.startswith(("原典確認済み", "サーベイで確認")) and "(" not in ost and "(" not in ost:
                ost = f"{ost}({nid})"
            fr["origin_status"] = ost
            preds = []
            for p in fr.get("predictions") or []:
                if not isinstance(p, dict):
                    continue
                p = dict(p)
                p.setdefault("pid", "")
                p.setdefault("verdict", "untested")
                p.setdefault("registered_at", nid)
                p.setdefault("registered_by", "T-node")
                for k in ("support", "counter", "tests"):
                    p.setdefault(k, [])
                preds.append(p)
            fr["predictions"] = preds
            for k in ("mechanism", "assumptions", "explains", "rivals"):
                fr.setdefault(k, [])
            fr.setdefault("added_by", "T-node")
            fr["node"] = nid
            fr["ts"] = iso_now()
            append_line(self.p("ledger", "frames.jsonl"), json.dumps(fr, ensure_ascii=False))
            n += 1
        node["n_frames"] = n
        node["n_bad_lines"] = node.get("n_bad_lines", 0) + bad
        self.log(f"{nid} 枠組み: frames {n} 件を ledger/frames.jsonl に追記")

    def has_output(self, nid):
        W = self.ndir(nid)
        if self.nodes[nid]["kind"] == "V":
            return fsize(os.path.join(W, "verify.jsonl")) > 0
        return any(fsize(os.path.join(W, f)) > 0 for f in ("answer.md", "findings.jsonl", "experiment.md", "debate.md",
                                                            "frames.jsonl"))

    # ---- finalize
    def _end(self, nid, status):
        node = self.nodes[nid]
        node["ended_at"] = iso_now()
        if node.pop("prune_after", False):
            status = "pruned"
        node["status"] = status
        node.pop("phase", None)
        self.tree["completed"] = self.tree.get("completed", 0) + 1
        node["end_seq"] = self.tree["completed"]
        self.dirty = True

    def finalize_failed(self, nid, why):
        node = self.nodes[nid]
        node["reward"] = 0.0
        node["fail_reason"] = why
        self._end(nid, "failed")
        self.log(f"{nid} failed: {why}")

    def after_search(self, nid):
        """検索役が正常に終わった。回収し、V なら終わり、それ以外は判定待ちへ。"""
        self.collect(nid)
        node = self.nodes[nid]
        if node["kind"] == "V":
            self._end(nid, "done")
            self.log(f"{nid} 照合を集約: {node.get('n_verify', 0)} 件")
            return
        node["phase"] = "judge_wait"
        self.dirty = True

    def recompute_rewards(self, nid=None):
        """報酬を、終わったノード全体で標準化した成分の合成から計算し直す。
        名目の重みと実効の重みがずれないよう(判定役の採点は幅が狭く、新規出典数は幅が広い)、
        各成分を z 化してから重み 0.6 / 0.25 / 0.15 で合わせ、ロジスティックで [0,1] に戻す。
        6 本に満たないうちは素の重み付き和を使う。失敗したノードは 0 のまま。"""
        done = [n for n in self.nodes.values() if n.get("status") == "done" and n.get("kind") != "V"
                and n.get("r_judge") is not None and not n.get("failed_reward")]
        if nid is not None and nid not in [n["id"] for n in done]:
            done.append(self.nodes[nid])
        def comp(n):
            nov = n.get("novelty_raw")
            if nov is None:  # 古い版の木: 素の値から埋める
                nov = min(1.0, n.get("n_new_sources", 0) / 12.0)
            no = n.get("non_obvious")
            if no is None:
                no = 1.0 if str((n.get("judge") or {}).get("non_obvious", "")).lower().startswith("y") else 0.0
            return (to_float(n.get("r_judge"), 0.3), to_float(nov, 0.0), to_float(no, 0.0))
        W = (0.6, 0.25, 0.15)
        if len(done) < 6:
            for n in done:
                c = comp(n)
                n["reward"] = round(sum(w * x for w, x in zip(W, c)), 4)
            return
        cols = list(zip(*[comp(n) for n in done]))
        stats = []
        for col in cols:
            m = sum(col) / len(col)
            sd = (sum((x - m) ** 2 for x in col) / len(col)) ** 0.5
            stats.append((m, sd))
        for n in done:
            z = sum(w * ((x - m) / sd if sd > 1e-6 else 0.0) for w, x, (m, sd) in zip(W, comp(n), stats))
            n["reward"] = round(1.0 / (1.0 + math.exp(-1.5 * z)), 4)

    def finalize_judged(self, nid, judge):
        node = self.nodes[nid]
        children, _ = parse_jsonl_loose(self.ndir(nid, "children.jsonl"))
        if judge is None:
            node["judge_failed"] = True
            r_judge = 0.3
            jch = [{"idx": i, "score": min(0.5, to_float(c.get("self_score"), 0.4)), "dup_of": None}
                   for i, c in enumerate(children)]
            conflicts = []
        else:
            r_judge = to_float(judge.get("r_judge"), 0.3)
            jch = judge.get("children") if isinstance(judge.get("children"), list) else []
            conflicts = judge.get("conflicts") if isinstance(judge.get("conflicts"), list) else []
            node["judge"] = {k: judge.get(k) for k in ("rationale", "answered", "non_obvious")}
        n_new = node.get("n_new_sources", 0)
        node["r_judge"] = r_judge
        node["non_obvious"] = 1.0 if judge and str(judge.get("non_obvious", "")).lower().startswith("y") else 0.0
        node["novelty_raw"] = min(1.0, n_new / 12.0)
        self.recompute_rewards(nid)
        node["conflicts"] = [c for c in conflicts if isinstance(c, dict)]
        for c in node["conflicts"]:
            cc = dict(c)
            cc["node"] = nid
            append_line(self.p("ledger", "conflicts.jsonl"), json.dumps(cc, ensure_ascii=False))
        made, bumped = [], []
        if not node.get("prune_after") and node["depth"] < self.S("max_depth"):
            scored = []
            for jc in jch:
                if not isinstance(jc, dict):
                    continue
                try:
                    idx = int(jc.get("idx"))
                except Exception:
                    continue
                if not (0 <= idx < len(children)):
                    continue
                score = to_float(jc.get("score"), 0.0)
                dup = jc.get("dup_of")
                if isinstance(dup, str) and dup.strip() and dup.strip().lower() not in ("null", "none"):
                    d = dup.strip()
                    if d in self.nodes and self.nodes[d]["status"] == "open":
                        self.nodes[d]["prior"] = max(self.nodes[d]["prior"], score)
                        bumped.append(d)
                    continue
                if score >= 0.35:
                    scored.append((score, idx))
            scored.sort(key=lambda x: -x[0])
            room = self.S("max_children") - len([c for c in node.get("children", []) if self.nodes[c]["status"] != "pruned"])
            for score, idx in scored[:max(0, room)]:
                c = children[idx]
                if not str(c.get("question", "")).strip():
                    continue
                dflt = "H" if node["kind"] == "T" else "Q"  # T の子の既定は予測の検証(H)
                kind = str(c.get("kind") or dflt).strip().upper()[:1]
                if kind not in ("Q", "H", "C", "X", "D"):
                    kind = dflt
                fields = dict(c)
                fields["prior"] = score
                # 検索役が付けた pid は、frameworks.json に登録済みのものだけ使う。それ以外は pid_hint に残す
                pid = str(fields.get("pid") or "").strip()
                if pid and pid not in self.pred_by_pid():
                    fields["pid_hint"] = pid
                    fields.pop("pid", None)
                made.append(self.make_node(nid, kind, fields, created_by=nid))
        self._end(nid, "done")
        self.log(f"{nid} 判定: r_judge={r_judge:.2f} reward={node['reward']:.2f} 子 {made or '無し'}"
                 f"{' prior 引き上げ ' + str(bumped) if bumped else ''}{' (判定役失敗、既定値)' if judge is None else ''}")

    def read_judge(self, nid):
        J = self.ndir(nid, "judge")
        j = parse_json_loose(read_text(os.path.join(J, "judge.json")), "r_judge")
        if j is None:
            j = parse_json_loose(read_text(os.path.join(J, "final.txt")), "r_judge")
        return j

    # ---- monitoring
    def capacity_hit(self, workdir):
        t = read_text(os.path.join(workdir, "stderr.log"))[-20000:]
        ev = os.path.join(workdir, "events.jsonl")
        try:
            with open(ev, "rb") as f:
                f.seek(max(0, fsize(ev) - 20000))
                t += f.read().decode("utf-8", "replace")
        except Exception:
            pass
        return "at capacity" in t.lower()

    def check_proc(self, nid, role):
        """戻り値: None(継続中), 'ok', 'stalled', 'timeout', 'exit'"""
        pr = self.procs.get((nid, role))
        if pr is None:
            return "exit"
        wd = self.ndir(nid) if role == "search" else self.ndir(nid, "judge")
        el = time.time() - pr.started
        if pr.alive():
            if el > STALL_SEC and fsize(os.path.join(wd, "events.jsonl")) <= 0:
                pr.kill()
                return "stalled"
            lim = self.S("experiment_timeout_min") if self.nodes[nid]["kind"] == "X" else self.S("node_timeout_min")
            if el > lim * 60:
                pr.kill()
                return "timeout"
            return None
        return "exit"

    def poll_searchers(self):
        now = time.time()
        for nid, node in list(self.nodes.items()):
            ph = node.get("phase")
            if ph == "search_retry":
                if now >= node.get("retry_at", 0) and not self.draining_stop():
                    self.launch_search(nid, retry=True)
                continue
            if ph != "search":
                continue
            st = self.check_proc(nid, "search")
            if st is None:
                continue
            self.procs.pop((nid, "search"), None)
            self.save_traj(self.ndir(nid))
            if st in ("stalled", "timeout"):
                self.finalize_failed(nid, f"{st}(pid {node.get('pid')} を停止)")
                continue
            if self.has_output(nid):
                self.after_search(nid)
            elif self.capacity_hit(self.ndir(nid)) and not node.get("cap_retried"):
                node["cap_retried"] = True
                node["phase"] = "search_retry"
                node["retry_at"] = now + (CAPACITY_WAIT_DRY if self.dry else CAPACITY_WAIT)
                self.dirty = True
                self.log(f"{nid} at capacity。{int(node['retry_at'] - now)} 秒後に 1 回だけ再試行")
            else:
                self.finalize_failed(nid, "返却ファイルが無い" + ("(at capacity)" if self.capacity_hit(self.ndir(nid)) else ""))

    def poll_judges(self):
        now = time.time()
        for nid, node in list(self.nodes.items()):
            ph = node.get("phase")
            if ph == "judge_retry":
                if now >= node.get("retry_at", 0):
                    self.launch_judge(nid, retry=True)
                continue
            if ph != "judging":
                continue
            st = self.check_proc(nid, "judge")
            if st is None:
                continue
            self.procs.pop((nid, "judge"), None)
            self.save_traj(self.ndir(nid, "judge"))
            j = self.read_judge(nid) if st == "exit" else None
            if j is not None:
                self.finalize_judged(nid, j)
            elif st == "exit" and self.capacity_hit(self.ndir(nid, "judge")) and not node.get("judge_cap_retried"):
                node["judge_cap_retried"] = True
                node["phase"] = "judge_retry"
                node["retry_at"] = now + (CAPACITY_WAIT_DRY if self.dry else CAPACITY_WAIT)
                self.dirty = True
                self.log(f"{nid} 判定役 at capacity。再試行を予約")
            else:
                self.log(f"{nid} 判定役 {st}、judge.json が読めない")
                self.finalize_judged(nid, None)

    def start_judges(self):
        busy = sum(1 for n in self.nodes.values() if n.get("phase") in ("judging", "judge_retry"))
        waiting = sorted((n.get("ended_search_seq", 0), nid) for nid, n in self.nodes.items() if n.get("phase") == "judge_wait")
        for _, nid in waiting:
            if busy >= self.S("concurrency"):
                break
            self.launch_judge(nid)
            busy += 1

    def draining_stop(self):
        return self.tree.get("draining") == "stop"

    # ---- selection
    def n_running_search(self):
        return sum(1 for n in self.nodes.values() if n.get("phase") in SEARCH_PHASES)

    def n_active(self):
        return sum(1 for n in self.nodes.values() if n.get("phase") in SEARCH_PHASES + JUDGE_PHASES)

    def select(self, rng=random):
        mx_d = self.S("max_depth")
        mx_c = self.S("max_children")
        conc = self.S("concurrency")
        # 部分木の報酬和
        agg = {}

        def sub(nid):
            if nid in agg:
                return agg[nid]
            n = self.nodes[nid]
            s, c = (n["reward"], 1) if n.get("reward") is not None and n.get("kind") != "V" else (0.0, 0)
            for ch in n.get("children", []):
                a, b = sub(ch)
                s += a
                c += b
            agg[nid] = (s, c)
            return agg[nid]

        Bc = {}

        def B(pid):
            if pid not in Bc:
                if pid == "ROOT":
                    s = c = 0
                    for r in self.children_of("ROOT"):
                        a, b = sub(r)
                        s += a
                        c += b
                else:
                    s, c = sub(pid)
                Bc[pid] = rng.betavariate(1 + s, 1 + (c - s))
            return Bc[pid]

        cands = []
        for nid, n in self.nodes.items():
            # 本体が steer の add で足したノード(created_by trunk)は max_depth の制限を受けない
            if n["status"] == "open" and (n["depth"] <= mx_d or n.get("created_by") == "trunk"):
                pr = to_float(n.get("prior"), 0.7)
                th = rng.betavariate(1 + KAPPA * pr, 1 + KAPPA * (1 - pr))
                v = th * B(n["parent"])
                if self.S("mode") == "think" and n["kind"] in ("X", "D"):
                    v *= THINK_BOOST
                if n.get("urgent"):
                    v += URGENT_BONUS
                cands.append((v + DELTA * n["depth"], "open", nid))
            elif n["status"] == "done" and n["kind"] != "V" and n["depth"] < mx_d and not n.get("pruned_branch"):
                kids = [c for c in n.get("children", []) if self.nodes[c]["status"] != "pruned"]
                if len(kids) >= mx_c:
                    continue
                rs = [self.nodes[c]["reward"] for c in kids if self.nodes[c].get("reward") is not None]
                th = rng.betavariate(1 + sum(rs), 1 + len(rs) - sum(rs))
                cands.append((0.8 * th * B(n["parent"]) + DELTA * (n["depth"] + 1), "gen", nid))
        cands.sort(key=lambda x: -x[0])
        cap = int(self.S("branch_cap") or math.ceil(conc / 2))
        br_run = {}
        w_run = {}
        for nid, n in self.nodes.items():
            if n.get("phase") in SEARCH_PHASES:
                b = self.branch_of(nid)
                br_run[b] = br_run.get(b, 0) + 1
                if n["kind"] == "W":
                    w_run[n["parent"]] = w_run.get(n["parent"], 0) + 1
        for v, typ, nid in cands:
            if br_run.get(self.branch_of(nid), 0) >= cap:
                continue
            if typ == "gen" and w_run.get(nid, 0) >= 1:
                continue
            if typ == "open" and self.nodes[nid]["kind"] == "W" and w_run.get(self.nodes[nid]["parent"], 0) >= 1:
                continue
            return typ, nid, v
        return None

    def take(self, typ, nid):
        if typ == "gen":
            p = self.nodes[nid]
            nid = self.make_node(nid, "W", {
                "question": f"{p['question']}(既存の子と違う角度から)",
                "why": f"{p['id']} の問いに、既存の子とは別の角度から当たる",
                "where": p.get("where", ""), "entry": p.get("entry", ""), "terms": p.get("terms", []),
                "expect": p.get("expect", ""), "prior": 0.5}, created_by="scheduler")
        return nid

    # ---- steer
    def apply_steer(self):
        path = self.p("steer.jsonl")
        text = read_text(path)
        if not text:
            return
        applied = set(self.tree["steer_applied"])
        lines = text.split("\n")
        complete_last = text.endswith("\n")
        for i, line in enumerate(lines, start=1):
            if i in applied or not line.strip():
                continue
            last_partial = (i == len(lines)) and not complete_last
            cmd = parse_json_loose(line)
            if cmd is None:
                if last_partial:
                    continue  # 書きかけ
                self.log(f"steer {i} 行目を読めない、無視: {one_line(line, 120)}")
            else:
                try:
                    self.steer_one(cmd, i)
                except Exception as e:
                    self.log(f"steer {i} 行目の適用に失敗: {e}")
            self.tree["steer_applied"].append(i)
            self.dirty = True

    def steer_one(self, c, i):
        op = c.get("op")
        if op == "add":
            par = c.get("parent", "ROOT")
            if par != "ROOT" and par not in self.nodes:
                self.log(f"steer {i}: add の parent {par} が無い")
                return
            fields = dict(c)
            fields.setdefault("prior", 0.7)
            nid = self.make_node(par, str(c.get("kind", "Q")).upper(), fields, created_by="trunk")
            # 本体が足したノードは既定で優先して起動する(検索役の子の問いとの競争で後回しにしない)
            self.nodes[nid]["urgent"] = bool(c.get("urgent", True))
            self.log(f"steer {i}: add {nid} [{self.nodes[nid]['kind']}] parent={par} prior={self.nodes[nid]['prior']}")
        elif op == "prune":
            t = c.get("id")
            if t not in self.nodes:
                self.log(f"steer {i}: prune 対象 {t} が無い")
                return
            k = 0
            for x in self.subtree(t):
                n = self.nodes[x]
                n["pruned_branch"] = True  # 部分木の done から GEN を出さない
                if n["status"] == "open":
                    n["status"] = "pruned"
                    n["prune_reason"] = c.get("reason", "")
                    k += 1
                elif n["status"] == "running":
                    n["prune_after"] = True
            self.log(f"steer {i}: prune {t} 部分木の open {k} 件を pruned に({c.get('reason', '')})")
        elif op == "boost":
            t = c.get("id")
            if t in self.nodes:
                self.nodes[t]["prior"] = to_float(c.get("prior"), self.nodes[t]["prior"])
                if "urgent" in c:
                    self.nodes[t]["urgent"] = bool(c.get("urgent"))
                self.log(f"steer {i}: boost {t} prior={self.nodes[t]['prior']} urgent={self.nodes[t].get('urgent', False)}")
        elif op == "budget":
            self.tree["overrides"]["runs"] = int(c.get("runs"))
            if self.tree.get("draining") == "runs":
                self.tree["draining"] = None
            self.log(f"steer {i}: budget runs={self.S('runs')}")
        elif op == "concurrency":
            self.tree["overrides"]["concurrency"] = max(1, int(c.get("n")))
            self.log(f"steer {i}: concurrency={self.S('concurrency')}")
        elif op == "wall":
            self.tree["overrides"]["wall_minutes"] = float(c.get("minutes"))
            if self.tree.get("draining") == "wall":
                self.tree["draining"] = None
            self.log(f"steer {i}: wall wall_minutes={self.S('wall_minutes')}")
        elif op == "drain":
            self.tree["draining"] = "drain"
            self.log(f"steer {i}: drain")
        elif op == "stop":
            self.tree["draining"] = "stop"
            self.log(f"steer {i}: stop")
        else:
            self.log(f"steer {i}: 未知の op {op}")

    # ---- recovery
    def recover(self):
        """前回の run が running のまま残したノードを拾い直す。"""
        for nid, node in list(self.nodes.items()):
            if node["status"] != "running":
                continue
            ph = node.get("phase")
            if ph in ("search", "search_retry"):
                pid = node.get("pid")
                if ph == "search" and pid and pid_alive(pid) and ("codex" in pid_cmdline(pid) or "grove.py" in pid_cmdline(pid)):
                    self.procs[(nid, "search")] = Proc(pid=pid, started=parse_iso(node.get("started_at")) or time.time())
                    self.log(f"{nid} 前回の検索役 pid={pid} が生きている。監視を引き継ぐ")
                elif self.has_output(nid):
                    self.log(f"{nid} 前回の検索役は終了済み。返却を回収する")
                    self.after_search(nid)
                elif ph == "search_retry":
                    pass
                else:
                    self.finalize_failed(nid, "前回の run の中断で返却が無い")
            elif ph in ("judging", "judge_retry"):
                pid = node.get("judge_pid")
                if ph == "judging" and pid and pid_alive(pid) and ("codex" in pid_cmdline(pid) or "grove.py" in pid_cmdline(pid)):
                    self.procs[(nid, "judge")] = Proc(pid=pid, started=parse_iso(node.get("judge_started_at")) or time.time())
                    self.log(f"{nid} 前回の判定役 pid={pid} を引き継ぐ")
                else:
                    j = self.read_judge(nid)
                    if j is not None:
                        self.finalize_judged(nid, j)
                    elif node.get("judge_attempts", 0) < 2:
                        node["phase"] = "judge_wait"
                        self.log(f"{nid} 判定をやり直す")
                    else:
                        self.finalize_judged(nid, None)
            elif ph == "judge_wait":
                pass
            elif ph in ("external", "external_judge"):
                pass
            else:
                self.finalize_failed(nid, "状態不明で残っていた")
        self.dirty = True

    def stop_all(self):
        for (nid, role), pr in list(self.procs.items()):
            pr.kill()
            self.log(f"{nid} {role} pid={pr.pid} を停止")
            self.procs.pop((nid, role), None)
        for nid, n in list(self.nodes.items()):
            ph = n.get("phase")
            if ph in SEARCH_PHASES:
                self.finalize_failed(nid, "stop で停止")
            elif ph in JUDGE_PHASES:
                self.finalize_judged(nid, None)

    # ---- reporting
    def stats(self):
        st = {}
        depth = {}
        for n in self.nodes.values():
            st[n["status"]] = st.get(n["status"], 0) + 1
            depth[n["depth"]] = depth.get(n["depth"], 0) + 1
        prim = sum(1 for s in self.sources if s.get("type") == "一次")
        return st, dict(sorted(depth.items())), prim

    def status_text(self, finished=None):
        st, depth, prim = self.stats()
        runs = self.S("runs")
        launched = self.tree.get("launched", 0)
        el = self.tree.get("elapsed_sec", 0)
        lines = []
        if finished:
            lines.append(f"FINISHED {finished}")
            lines.append("")
        lines += [
            f"# status ({iso_now()})",
            "",
            f"- 消化 / 予算: {launched} / {runs}({100 * launched / max(1, runs):.0f}%)",
            f"- 走っている検索役: {self.n_running_search()} / {self.S('concurrency')}、判定中・判定待ち: "
            f"{sum(1 for n in self.nodes.values() if n.get('phase') in JUDGE_PHASES)}",
            f"- 経過: {el / 60:.1f} 分 / {self.S('wall_minutes')} 分",
            f"- 出典: {len(self.sources)}(一次 {prim}、{100 * prim / max(1, len(self.sources)):.0f}%)、事実: {len(self.facts)}",
            f"- ノード: {sum(st.values())} " + ", ".join(f"{k} {v}" for k, v in sorted(st.items())),
            f"- 最大深さ: {max(depth) if depth else 0}、深さごと: " + ", ".join(f"d{k}={v}" for k, v in depth.items()),
            f"- 節目: {self.tree.get('ckpt_k', 0)} 回",
        ]
        tk = self.token_totals()
        for role, lab in (("search", "検索役"), ("judge", "判定役")):
            u = tk[role]
            lines.append(f"- トークン({lab}): input {u['input_tokens']:,}(cached {u['cached_input_tokens']:,})、"
                         f"output {u['output_tokens']:,}(reasoning {u['reasoning_output_tokens']:,})")
        if self.tree.get("draining") and not finished:
            lines.append(f"- 終了処理中: {self.tree['draining']}")
        if launched >= 0.75 * runs:
            lines.append("- 予算の 75% を消化した。本体は F(鮮度)ノードを steer の add で足すこと")
        top = sorted((n for n in self.nodes.values() if n.get("reward") is not None and n["status"] == "done"),
                     key=lambda n: -n["reward"])[:5]
        if top:
            lines += ["", "## 報酬の高いノード"]
            lines += [f"- {n['id']} r={n['reward']:.2f} {one_line(n['question'], 90)} → {one_line(n.get('answer'), 100)}" for n in top]
        run = [n for n in self.nodes.values() if n.get("phase")]
        if run:
            lines += ["", "## 走っているノード"]
            lines += [f"- {n['id']} [{n['kind']}] {n['phase']} d{n['depth']} {one_line(n['question'], 90)}" for n in run]
        return "\n".join(lines) + "\n"

    def token_totals(self):
        tot = {"search": None, "judge": None}
        for role in tot:
            tot[role] = dict.fromkeys(("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens"), 0)
        for nid in self.nodes:
            for role, path in (("search", self.ndir(nid, "events.jsonl")), ("judge", self.ndir(nid, "judge", "events.jsonl"))):
                for k, v in sum_usage(path).items():
                    tot[role][k] += v
        return tot

    def write_status(self, finished=None):
        atomic_write_text(self.p("status.md"), self.status_text(finished))
        self.last_status = time.time()

    def write_ckpt(self, k, label=None):
        last = self.tree.get("ckpt_last_seq", 0)
        cur = self.tree.get("completed", 0)
        inter = [n for n in self.nodes.values() if n.get("end_seq") and last < n["end_seq"] <= cur]
        st, depth, prim = self.stats()
        runs = self.S("runs")
        launched = self.tree.get("launched", 0)
        new_s = sum(n.get("n_new_sources", 0) for n in inter)
        used_s = sum(len(n.get("sids", [])) for n in inter)
        lines = [
            f"# 節目 {label or k}({iso_now()})",
            "",
            "## 現在値",
            f"- 消化 / 予算: {launched} / {runs}、走っている検索役: {self.n_running_search()}、経過: {self.tree.get('elapsed_sec', 0) / 60:.1f} 分",
            f"- 出典: {len(self.sources)}(一次 {100 * prim / max(1, len(self.sources)):.0f}%)、事実: {len(self.facts)}",
            f"- 木の最大深さ: {max(depth) if depth else 0}、深さごとのノード数: " + ", ".join(f"d{a}={b}" for a, b in depth.items()),
            f"- 状態: " + ", ".join(f"{a} {b}" for a, b in sorted(st.items())),
            f"- 区間のノード: {len(inter)} 件(seq {last + 1}〜{cur})",
            f"- 区間の新規出典の割合: {new_s} / {used_s} = {new_s / max(1, used_s):.2f}",
        ]
        ids = {n["id"] for n in inter}
        stc = {"supports": 0, "refutes": 0, "context": 0}
        for f in self.facts:
            if f.get("node") in ids and f.get("stance") in stc and f.get("source_type") != "理論":
                stc[f["stance"]] += 1
        sr = stc["supports"] + stc["refutes"]
        lines.append(f"- 区間の事実の向き: 支持 {stc['supports']}、反対 {stc['refutes']}、文脈 {stc['context']}"
                     f"(支持と反対のうち反対の割合 {stc['refutes'] / max(1, sr):.2f})")
        if sr >= 10 and stc["refutes"] < 0.1 * sr:
            lines.append("- **反対の資料が 1 割に満たない。統合役の H(反証を探す問い)と C を優先して足すこと**")
        if launched >= 0.75 * runs:
            lines.append("- **予算の 75% を消化した。本体は F(鮮度)ノードを steer.jsonl の add で足すこと**")
        top = sorted((n for n in inter if n.get("reward") is not None and n["status"] == "done"), key=lambda n: -n["reward"])[:5]
        lines += ["", "## 区間で報酬の高かったノード"]
        lines += [f"- {n['id']} [{n['kind']}] r={n['reward']:.2f} 問い: {one_line(n['question'], 120)} / 答え: {one_line(n.get('answer'), 160)}"
                  for n in top] or ["- (無し)"]
        conf = [(n["id"], c) for n in inter for c in n.get("conflicts", [])]
        lines += ["", "## 判定役が拾った食い違い"]
        lines += [f"- {nid}: (a) {one_line(c.get('claim_a'), 120)} [{c.get('url_a', '')}] / (b) {one_line(c.get('claim_b'), 120)} "
                  f"[{c.get('url_b', '')}] — {one_line(c.get('why'), 120)}" for nid, c in conf] or ["- (無し)"]
        tn = [n for n in inter if n["kind"] == "T" and n["status"] == "done"]
        if tn:
            lines += ["", "## 区間の枠組みの問い(T。ledger/frames.jsonl に追記)"]
            lines += [f"- {n['id']}: 理論 {n.get('n_frames', 0)} 件、事実 {n.get('n_facts', 0)} 件 / {one_line(n['question'], 100)}" for n in tn]
        vn = [n for n in inter if n.get("verdict")]
        if vn:
            lines += ["", "## 区間の予測の判定(ledger/verdicts.jsonl に追記)"]
            lines += [f"- {n['id']} {n.get('pred_pid') or '(pid なし)'}: {n['verdict']} / {one_line(self.pred_info(n['id'])['statement'], 100)}"
                      for n in vn]
        fails = [n for n in inter if n["status"] == "failed"]
        if fails:
            lines += ["", "## 区間の失敗"] + [f"- {n['id']}: {n.get('fail_reason')}" for n in fails]
        os.makedirs(self.p("ckpt"), exist_ok=True)
        write_text(self.p("ckpt", f"{label or k}.md"), "\n".join(lines) + "\n")
        self.tree["ckpt_last_seq"] = cur
        self.log(f"節目 {label or k} を書いた(区間 {len(inter)} 件)")

    def maybe_ckpt(self):
        every = max(1, int(self.S("checkpoint_every")))
        while self.tree.get("completed", 0) // every > self.tree.get("ckpt_k", 0):
            self.tree["ckpt_k"] = self.tree.get("ckpt_k", 0) + 1
            self.write_ckpt(self.tree["ckpt_k"])
            self.write_status()
            self.dirty = True

    # ---- main loop
    def run(self):
        lock = self.p("grove.pid")
        old = read_text(lock).strip()
        if old.isdigit() and int(old) != os.getpid() and pid_alive(int(old)) and "grove.py" in pid_cmdline(int(old)):
            raise SystemExit(f"別の grove.py run が動いている(pid {old})")
        write_text(lock, str(os.getpid()))
        if self.S("worker") != "codex" and not self.dry:
            raise SystemExit("worker が codex ではない。pick / ingest で本体が回すこと")

        def on_sig(signum, frame):
            self.stop_flag = signum
        signal.signal(signal.SIGTERM, on_sig)
        signal.signal(signal.SIGINT, on_sig)

        # run の起動は明示的な再開とみなす。前回の draining は drain / stop も含めて解除する
        prev = self.tree.get("draining")
        self.tree["finished"] = None
        self.tree["draining"] = None
        models_note = "" if self.dry else (f" model={resolve_model(self.S('model'))}"
                                           + (f" experiment_model={resolve_model(self.S('experiment_model'))}"
                                              if self.S("experiment_model") else ""))
        self.log(f"run 開始 pid={os.getpid()} dry={self.dry} runs={self.S('runs')} concurrency={self.S('concurrency')}"
                 f"{models_note}"
                 f"{f' (前回の draining={prev} を解除)' if prev else ''}")
        self.recover()
        self.save()
        self.write_status()  # 前回の FINISHED 行を消す
        poll = 2.0 if self.dry else 4.0
        last_tick = time.time()
        finished = None
        while True:
            now = time.time()
            self.tree["elapsed_sec"] = self.tree.get("elapsed_sec", 0) + (now - last_tick)
            last_tick = now
            if self.stop_flag:
                self.log(f"シグナル {self.stop_flag} を受けた。子プロセスは残し、次の run で引き継ぐ")
                self.save()
                self.write_status("INTERRUPTED(シグナル。run で再開できる)")
                break
            self.apply_steer()
            if self.tree.get("draining") == "stop":
                self.stop_all()
                finished = "stop(steer)"
            else:
                self.poll_searchers()
                self.poll_judges()
                self.start_judges()
                dr = self.tree.get("draining")
                if not dr:
                    if self.tree.get("launched", 0) >= self.S("runs"):
                        self.tree["draining"] = dr = "runs"
                        self.log("予算に達した。走っているものを待って終わる")
                    elif self.tree["elapsed_sec"] >= self.S("wall_minutes") * 60:
                        self.tree["draining"] = dr = "wall"
                        self.log("wall_minutes に達した。走っているものを待って終わる")
                if not dr:
                    while self.n_running_search() < self.S("concurrency") and self.tree.get("launched", 0) < self.S("runs"):
                        pick = self.select()
                        if pick is None:
                            break
                        typ, nid, v = pick
                        nid = self.take(typ, nid)
                        self.launch_search(nid)
                    if self.n_active() == 0 and self.select() is None:
                        self.tree["draining"] = dr = "no_candidates"
                        self.log("起動できる候補が無い")
                if self.tree.get("launched", 0) >= 0.75 * self.S("runs") and not self.tree.get("warned75"):
                    self.tree["warned75"] = True
                    self.log("予算の 75% を消化。本体は F ノードを足すこと(status.md / ckpt に記載)")
                if dr and self.n_active() == 0:
                    finished = {"runs": "runs に達した", "wall": "wall_minutes に達した", "no_candidates": "起動できる候補が無い",
                                "drain": "drain(steer)"}.get(dr, dr)
            self.maybe_ckpt()
            if finished:
                break
            if self.dirty:
                self.save()
            if time.time() - self.last_status >= STATUS_EVERY:
                self.write_status()
            time.sleep(poll)
        if finished:
            self.tree["finished"] = finished
            if self.tree.get("completed", 0) > self.tree.get("ckpt_last_seq", 0):
                self.write_ckpt(None, label="final")
            self.save()
            if not self.dry and self.S("keep_rollout"):
                try:
                    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
                    import trajectory
                    trajectory.export(self.d)
                except Exception as e:
                    self.log(f"トラジェクトリーの書き出しに失敗: {e}")
            self.write_status(finished)
            self.log(f"FINISHED {finished}")
        try:
            if read_text(lock).strip() == str(os.getpid()):
                os.remove(lock)
        except Exception:
            pass

    # ---- export
    def export(self):
        nodes = []
        for nid in sorted(self.nodes, key=lambda x: int(x[1:])):
            n = dict(self.nodes[nid])
            n["answer_md"] = self.answer_md(nid)
            n["fids"] = n.get("fids", [])
            n["known_fids"] = n.get("known_fids", [])
            nodes.append(n)
        out = {
            "generated_at": iso_now(),
            "config": self.cfg, "overrides": self.tree.get("overrides", {}),
            "summary": {"launched": self.tree.get("launched", 0), "completed": self.tree.get("completed", 0),
                        "finished": self.tree.get("finished"), "n_sources": len(self.sources), "n_facts": len(self.facts)},
            "nodes": nodes, "sources": self.sources, "facts": self.facts,
            "conflicts": parse_jsonl_loose(self.p("ledger", "conflicts.jsonl"))[0],
            "verify": parse_jsonl_loose(self.p("ledger", "verify.jsonl"))[0],
            "frames": parse_jsonl_loose(self.p("ledger", "frames.jsonl"))[0],
            "verdicts": parse_jsonl_loose(self.p("ledger", "verdicts.jsonl"))[0],
        }
        ins = self.p("ledger", "insights.json")
        if os.path.exists(ins):
            try:
                out["insights"] = json.loads(read_text(ins))
            except Exception:
                out["insights"] = parse_json_loose(read_text(ins))
        atomic_write_json(self.p("tree_export.json"), out)
        return self.p("tree_export.json"), out


RETURN_SPEC = """## 返却(作業ディレクトリに 3 ファイル)

findings.jsonl(1 行 1 件の JSON):
{"claim": "事実か値を 1 文で", "entity": "対象", "value": "値と単位(無ければ空)",
 "url": "出典", "published": "YYYY-MM-DD か 不明", "source_type": "一次 か 二次",
 "quote": "原文 1〜2 文(300 字以内、原語のまま)", "where_in_doc": "節・表・付録の名前",
 "stance": "supports か refutes か context", "about": "この事実が答える問い(あなたの問いか、その小問)",
 "origin": "この値か主張を最初に出した一次資料の URL(開いたページが一次資料なら url と同じ。遡れなければ 不明)",
 "fetched_at": "ページを開いた時刻(ISO8601)", "path": "検索語 → 開いたページ → 辿ったリンク"}

answer.md:
```
## 答え
(問いへの答え。3〜8 文。主張ごとに根拠の URL を [n] で付け、末尾に番号と URL の対応を書く)
## 確度
高 / 中 / 低 と、その理由 1 文
## 反対の資料・条件の違い
(見つけたもの。無ければ「探したが見つからなかった」と探した場所)
## まだ分からないこと
```

children.jsonl(子の問い。原則 2〜4 件。1 行 1 件の JSON):
{"question": "次に問うべき問い(1 文)", "kind": "Q か H か C",
 "why": "この答えがあなたの問いの答えをどう変えるか", "where": "答えが埋まっていそうな場所",
 "entry": "入口の URL や場", "terms": ["検索語"], "expect": "何が分かれば何が決まるか",
 "evidence": "この問いを思いついた根拠の URL", "self_score": 0.0〜1.0}

子の問いは、この木を深く伸ばすための最も大事な返却物である。原則 2〜4 件出す。
- 出どころ: (a)「まだ分からないこと」に書いたもの (b) 答えを出す途中で見つけた、予想外の事実・数値の食い違い・
  説明されていない観測 (c) 読んだ資料の付録・脚注・引用文献・issue に出てきた、まだ誰も開いていない手がかり
  (d) あなたの答えが正しいとすると次に成り立つはずのことの確認
- 条件: 調べ終えたことの言い換えにしない。答えが出ればあなたの答えか根の問いの答えが変わる問いだけを出す。
  既存の資料(論文の本文・付録・表、公式文書、リポジトリ、データ)を探せば答えが出る見込みのある問いにする。
  「X は Y を何ポイント改善するか」のような、まだ誰も測っていない研究課題の形にしない。資料に無さそうなら、
  近い測定を報告している資料を探す問いに言い換える
  「〜について詳しく調べる」のような方向だけの問いにせず、答えの形が分かる問いにする
- 0 件にしてよいのは、問いが一次資料で完全に閉じ、その先に根の問いへ効く問いが見当たらないときだけ。
  そのときは answer.md の末尾に「子の問いなし: 理由」を 1 行書く

最終メッセージは 6 行以内: 答えの 1 行、確度、findings の件数、最も重要な発見 2 件。"""


_FINDINGS_SPEC = """findings.jsonl(1 行 1 件の JSON):
{"claim": "事実か値を 1 文で", "entity": "対象", "value": "値と単位(無ければ空)",
 "url": "出典", "published": "YYYY-MM-DD か 不明", "source_type": "一次 か 二次%s",
 "quote": "原文 1〜2 文(300 字以内、原語のまま)", "where_in_doc": "節・表・付録の名前",
 "stance": "supports か refutes か context", "about": "この事実が答える問い(あなたの問いか、その小問)",
 "origin": "この値か主張を最初に出した一次資料の URL(開いたページが一次資料なら url と同じ。遡れなければ 不明)",
 "fetched_at": "ページを開いた時刻(ISO8601)", "path": "検索語 → 開いたページ → 辿ったリンク"}"""

_CHILDREN_SPEC = """children.jsonl(子の問い。原則 2〜4 件。1 行 1 件の JSON):
{"question": "次に問うべき問い(1 文)", "kind": "%s",
 "why": "この答えがあなたの問いの答えをどう変えるか", "where": "答えが埋まっていそうな場所",
 "entry": "入口の URL や場", "terms": ["検索語"], "expect": "何が分かれば何が決まるか",
 "evidence": "この問いを思いついた根拠の URL", "self_score": 0.0〜1.0}"""

RETURN_X = ("## 返却(作業ディレクトリに 3 ファイル。data/ と scripts/ は残す)\n\n"
            + _FINDINGS_SPEC % " か 実験"
            + "\n実験で得た値は source_type を \"実験\"、url を \"local:nodes/{nid}/<成果物の相対パス>\" にする。\n\n"
            + """experiment.md:
```
## 目的
## 仮説
## 手順
## 使ったデータと出所 URL
## コードの場所
## 結果の数値
## 解釈
## 限界
```

""" + _CHILDREN_SPEC % "Q か H か X" + """

最終メッセージは 6 行以内: 結果の数値の 1 行、確度、findings の件数、最も重要な発見 2 件。""")

RETURN_D = ("## 返却(作業ディレクトリに 3 ファイル)\n\n"
            + """debate.md:
```
## 各仮説の最強形
## 相手への反論
## 判定
(どの仮説がどの条件で成り立つか)
## 判別テスト
(文献で決まるか実験で決まるか)
```

""" + _FINDINGS_SPEC % "" + "\n\n" + _CHILDREN_SPEC % "H か X(判別テストを子として出す)" + """

最終メッセージは 6 行以内: 判定の 1 行、確度、findings の件数、最も重要な判別テスト 2 件。""")

# 予測の検証(pid つき H、T の子の H): answer.md の末尾に「予測の判定」を足す
RETURN_P = RETURN_SPEC.replace(
    "## まだ分からないこと\n```",
    "## まだ分からないこと\n## 予測の判定\n判定: supported か contradicted か mixed か untested(1 つだけ)\n"
    "(判定の根拠 1〜2 文。支持と反対の資料を [n] で示す)\n```\n\n"
    "`判定:` の行は grove.py が読む。値は英語の 4 語のどれか 1 つにし、行の中に他の語を書かない",
    1)

RETURN_T = ("## 返却(作業ディレクトリに 4 ファイル)\n\n"
            + """frames.jsonl(理論 1 つにつき 1 行の JSON。候補の理論と、資料から見つけたより合う理論):
{"id": "候補の id(M1 など。候補に無い理論なら空)", "name": "理論の名前",
 "origin": [{"author": "著者", "year": 1986, "title": "原典の題"}],
 "origin_status": "原典確認済み か サーベイで確認 か 記憶由来・未確認(原典もサーベイも開けなかったとき)",
 "source_urls": ["原典やサーベイの URL(findings.jsonl の url と同じもの)"],
 "level": "theory か model か identity", "domain": "分野",
 "core": "中心の命題(1〜2 文。原典かサーベイから)",
 "mechanism": ["因果の 1 段目", "2 段目"], "assumptions": ["成り立つ前提"],
 "scope": "当てはまらない条件",
 "current_standing": "実証の支持と批判の要約(サーベイの URL つき)",
 "predictions": [{"pid": "", "statement": "この調査の対象で理論が予測すること", "observable": "観測できる値・系列",
                  "direction": "向き", "horizon": "期間(例: 0-12m)"}],
 "rivals": ["対立する理論の名前"], "fit": "deep か partial か surface か none", "fit_reason": "1 文"}
予測は理論ごとに 2〜4 個、観測できる値・系列・向き・期間の形で書く。pid は空のままでよい(統合役が付ける)。

findings.jsonl(1 行 1 件の JSON):
{"claim": "事実か値を 1 文で", "entity": "対象", "value": "値と単位(無ければ空)",
 "url": "出典", "published": "YYYY-MM-DD か 不明", "source_type": "理論 か 実証",
 "primary": "一次 か 二次(原典・原論文・公式統計は一次、サーベイ・教科書・解説は二次)",
 "quote": "原文 1〜2 文(300 字以内、原語のまま)", "where_in_doc": "節・表・付録の名前",
 "stance": "frame(理論の命題そのものの引用)か supports か refutes か context",
 "about": "この事実が答える問い",
 "origin": "この値か主張を最初に出した一次資料の URL(開いたページが一次資料なら url と同じ。遡れなければ 不明)",
 "fetched_at": "ページを開いた時刻(ISO8601)",
 "path": "検索語 → 開いたページ → 辿ったリンク"}

answer.md:
```
## 答え
(理論ごとに、原典で確かめた中心の命題、実証の評価、この対象での予測、当てはまらない条件。主張ごとに根拠の URL を [n] で付け、末尾に番号と URL の対応を書く)
## 確度
高 / 中 / 低 と、その理由 1 文
## 反対の資料・条件の違い
## まだ分からないこと
```

children.jsonl(予測を確かめる問い。2〜3 件。1 行 1 件の JSON):
{"question": "予測を確かめる問い(1 文)", "kind": "H",
 "framework": "理論の名前か id", "statement": "確かめる予測", "observable": "観測できる値・系列",
 "direction": "向き", "horizon": "期間",
 "why": "この予測の当否で根の問いの答えがどう変わるか", "where": "観測が載っていそうな場所",
 "entry": "入口の URL や場", "terms": ["検索語"], "expect": "何が分かれば何が決まるか",
 "evidence": "この予測の根拠の URL", "self_score": 0.0〜1.0}

最終メッセージは 6 行以内: 確かめた理論の数、原典を開けた数、予測の数、最も重要な発見 2 件。""")


# ---------------------------------------------------------------- fake workers (--dry)

_VOCAB = ("treequest release changelog sampler thompson beta prior benchmark latency throughput mcts "
          "abmcts pruning depth reward judge novelty primary source arxiv github issue appendix table "
          "footnote 検索 深さ 報酬 一次 資料 変更 履歴 評価 推論 予算").split()


def fake_search(W, kind, pred=False):
    rnd = random.Random()
    # 監視の試験用: GROVE_FAKE_SILENT=1 で events を書かない、GROVE_FAKE_SLEEP=秒 で長く寝る
    if not os.environ.get("GROVE_FAKE_SILENT"):
        print(json.dumps({"type": "thread.started", "fake": True}), flush=True)
    time.sleep(float(os.environ.get("GROVE_FAKE_SLEEP") or rnd.uniform(2, 6)))
    x = rnd.random()
    if x < 0.04:
        print("Selected model is at capacity. Please try a different model.", file=sys.stderr, flush=True)
        sys.exit(1)
    if x < 0.08:
        print("fake failure", file=sys.stderr)
        sys.exit(2)
    if kind == "V":
        with open(os.path.join(W, "verify.jsonl"), "w") as f:
            ids = re.findall(r'"claim_id": "([^"]+)"', read_text(os.path.join(W, "prompt.md"))) or [f"c{i}" for i in range(3)]
            for cid in ids:
                f.write(json.dumps({"claim_id": cid, "verdict": rnd.choice(["supported", "partial", "unsupported"]),
                                    "quote": "fake quote", "note": "fake"}) + "\n")
        print(json.dumps({"type": "turn.completed"}), flush=True)
        return
    with open(os.path.join(W, "findings.jsonl"), "w") as f:
        for i in range(rnd.randint(3, 8)):
            n = rnd.randint(1, 80)
            url = rnd.choice([f"https://arxiv.org/abs/2610.{n:05d}v{rnd.randint(1, 3)}",
                              f"https://arxiv.org/pdf/2610.{n:05d}.pdf",
                              f"http://example.com/doc/{n}/?utm_source=x#sec{i}",
                              f"https://blog.example.org/post-{n}"])
            words = " ".join(rnd.sample(_VOCAB, 4))
            f.write(json.dumps({"claim": f"fake claim {n}-{i}: {words}", "entity": f"E{n}", "value": str(rnd.randint(1, 99)),
                                "url": url, "published": "2026-10-01", "source_type": rnd.choice(["一次", "二次"]),
                                "quote": "q", "where_in_doc": "Table 1", "stance": rnd.choice(["supports", "refutes", "context"]),
                                "about": "fake", "origin": rnd.choice([url, "https://origin.example.org/report", "不明"]),
                                "path": "fake"}, ensure_ascii=False) + "\n")
        if rnd.random() < 0.3:
            f.write("{broken json line\n")
    if kind == "X":
        os.makedirs(os.path.join(W, "data"), exist_ok=True)
        os.makedirs(os.path.join(W, "scripts"), exist_ok=True)
        with open(os.path.join(W, "data", "sample.csv"), "w") as f:
            f.write("a,b\n1,2\n3,4\n")
        with open(os.path.join(W, "scripts", "count.py"), "w") as f:
            f.write("print(sum(1 for _ in open('data/sample.csv')) - 1)\n")
        with open(os.path.join(W, "findings.jsonl"), "a") as f:
            f.write(json.dumps({"claim": "fake experiment: sample.csv has 2 rows", "value": "2 rows",
                                "url": "local:nodes/%s/data/sample.csv" % os.path.basename(W), "source_type": "実験",
                                "published": "2026-11-05", "stance": "supports"}, ensure_ascii=False) + "\n")
        with open(os.path.join(W, "experiment.md"), "w") as f:
            f.write("## 目的\nfake\n## 仮説\nfake\n## 手順\nfake\n## 使ったデータと出所 URL\nfake\n## コードの場所\n"
                    "scripts/count.py\n## 結果の数値\n2 rows\n## 解釈\nfake\n## 限界\nfake\n")
        os.remove(os.path.join(W, "answer.md")) if os.path.exists(os.path.join(W, "answer.md")) else None
    if kind == "D":
        with open(os.path.join(W, "debate.md"), "w") as f:
            f.write("## 各仮説の最強形\nfake\n## 相手への反論\nfake\n## 判定\nH1 は条件 A で成り立つ\n## 判別テスト\nfake\n")
    if kind == "T":
        # 理論の原典の引用(source_type 理論、stance frame)と、frames.jsonl
        prompt = read_text(os.path.join(W, "prompt.md"))
        cand = re.findall(r"^\s+- (M\d+) ", prompt, re.M) or ["M1"]
        turls = {mid: f"https://theory.example.org/{mid or 'new'}-{rnd.randint(1, 999)}" for mid in cand[:2] + [""]}
        with open(os.path.join(W, "findings.jsonl"), "a") as f:
            for i, mid in enumerate(cand[:2] + [""]):
                f.write(json.dumps({"claim": f"fake theory core {mid or 'new'} {' '.join(rnd.sample(_VOCAB, 3))}",
                                    "url": turls[mid],
                                    "published": "1986-01-01", "source_type": "理論" if i < 2 else "実証",
                                    "primary": rnd.choice(["一次", "二次"]), "quote": "q",
                                    "stance": "frame" if i < 2 else "supports", "about": "fake"}, ensure_ascii=False) + "\n")
        with open(os.path.join(W, "frames.jsonl"), "w") as f:
            for mid in cand[:2] + [""]:
                f.write(json.dumps({"id": mid, "name": f"fake theory {mid or 'new'}",
                                    "origin": [{"author": "Fake, A.", "year": 1986, "title": "Fake Origin"}],
                                    "origin_status": rnd.choice(["原典確認済み", "サーベイで確認", "記憶由来・未確認"]),
                                    "source_urls": [turls[mid]], "level": "theory", "domain": "fake",
                                    "core": "fake core", "mechanism": ["a", "b"], "assumptions": ["c"], "scope": "fake scope",
                                    "current_standing": "fake",
                                    "predictions": [{"pid": "", "statement": f"fake prediction {k}", "observable": "fake series",
                                                     "direction": "up", "horizon": "0-12m"} for k in range(2)],
                                    "rivals": [], "fit": "partial", "fit_reason": "fake"}, ensure_ascii=False) + "\n")
    q = ""
    if kind == "W":
        q = f"問い: 別の角度からの問い {' '.join(rnd.sample(_VOCAB, 3))}\n\n"
    pv = f"## 予測の判定\n判定: {rnd.choice(VERDICTS)}\nfake reason [1]\n" if pred else ""
    with open(os.path.join(W, "answer.md") if kind not in ("X", "D") else os.devnull, "w") as f:
        f.write(f"{q}## 答え\nfake answer {' '.join(rnd.sample(_VOCAB, 5))} [1]\n\n[1] https://example.com\n"
                f"## 確度\n{rnd.choice('高中低')} fake\n## 反対の資料・条件の違い\n探したが見つからなかった\n## まだ分からないこと\nfake\n{pv}")
    with open(os.path.join(W, "children.jsonl"), "w") as f:
        for i in range(rnd.randint(2, 3) if kind == "T" else rnd.randint(0, 4)):
            ck = ["H", "X"] if kind == "D" else ["Q", "Q", "Q", "H", "C"]
            ch = {"question": f"fake child {i} {' '.join(rnd.sample(_VOCAB, 4))}?",
                  "kind": rnd.choice(ck), "why": "fake", "where": "fake",
                  "entry": "https://example.com", "terms": rnd.sample(_VOCAB, 2), "expect": "fake",
                  "evidence": "https://example.com", "self_score": round(rnd.random(), 2)}
            if kind == "T":  # 予測を確かめる H。kind を省いた行も混ぜて既定の H を試す
                ch.update({"framework": "fake theory", "statement": f"fake prediction {i}", "observable": "fake series",
                           "direction": "up", "horizon": "0-12m", "pid": "M9.p9" if i == 0 else ""})
                if i == 1:
                    ch.pop("kind")
                else:
                    ch["kind"] = "H"
            f.write(json.dumps(ch, ensure_ascii=False) + "\n")
    with open(os.path.join(W, "final.txt"), "w") as f:
        f.write("fake final\n")
    print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 1000, "cached_input_tokens": 400,
                                                          "output_tokens": 100, "reasoning_output_tokens": 50}}), flush=True)


def fake_judge(J):
    rnd = random.Random()
    print(json.dumps({"type": "thread.started", "fake": True}), flush=True)
    time.sleep(rnd.uniform(1, 3))
    children, _ = parse_jsonl_loose(os.path.join(os.path.dirname(J), "children.jsonl"))
    ids = re.findall(r"^- (N\d+) \[open\]", read_text(os.path.join(J, "prompt.md")), re.M)
    ch = []
    for i, _ in enumerate(children):
        dup = rnd.choice(ids) if ids and rnd.random() < 0.1 else None
        ch.append({"idx": i, "relevance": round(rnd.random(), 2), "gain": round(rnd.random(), 2),
                   "depth_value": round(rnd.random(), 2), "score": round(rnd.uniform(0.1, 0.9), 2), "dup_of": dup, "note": "fake"})
    conf = [{"claim_a": "A says x", "url_a": "https://a.example", "claim_b": "B says y", "url_b": "https://b.example",
             "why": "fake"}] if rnd.random() < 0.15 else []
    j = {"r_judge": round(rnd.betavariate(2, 2), 2), "rationale": "fake", "answered": "partial", "non_obvious": "no",
         "children": ch, "conflicts": conf}
    body = json.dumps(j, ensure_ascii=False, indent=1)
    if rnd.random() < 0.3:
        body = "以下が判定です。\n```json\n" + body + "\n```\n以上"
    with open(os.path.join(J, "judge.json"), "w") as f:
        f.write(body)
    print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 300, "cached_input_tokens": 0,
                                                          "output_tokens": 30, "reasoning_output_tokens": 20}}), flush=True)


# ---------------------------------------------------------------- commands

def cmd_init(d):
    d = os.path.abspath(os.path.expanduser(d))
    cfgp = os.path.join(d, "config.json")
    if not os.path.exists(cfgp):
        print(f"エラー: config.json が無い: {cfgp}\nreferences/tree.md 2 節の例から書く(question、today、period は必須)",
              file=sys.stderr)
        return 1
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(read_text(cfgp)))
    except ValueError as e:
        print(f"エラー: config.json を読めない: {e}", file=sys.stderr)
        return 1
    if not str(cfg.get("question") or "").strip():
        print(f"エラー: config.json の question が空。根の問いを書いてから init する: {cfgp}", file=sys.stderr)
        return 1
    for sub in ("nodes", "ledger", "ckpt", "synthesis", "docs"):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
    tp = os.path.join(d, "tree.json")
    if os.path.exists(tp):
        print(f"tree.json は既にある。触らない: {tp}")
    else:
        atomic_write_json(tp, {"version": 1, "created_at": iso_now(), "question": cfg.get("question", ""),
                               "nodes": {}, "next_id": 1, "launched": 0, "completed": 0, "steer_applied": [],
                               "overrides": {}, "ckpt_k": 0, "ckpt_last_seq": 0, "elapsed_sec": 0.0,
                               "draining": None, "finished": None})
    sp = os.path.join(d, "ledger", "sources.tsv")
    if not os.path.exists(sp):
        write_text(sp, "id\turl\tpublished\ttype\tfirst_node\ttitle\n")
    for f in ("facts.jsonl", "verify.jsonl", "conflicts.jsonl", "frames.jsonl", "verdicts.jsonl"):
        fp = os.path.join(d, "ledger", f)
        if not os.path.exists(fp):
            write_text(fp, "")
    if not os.path.exists(os.path.join(d, "steer.jsonl")):
        write_text(os.path.join(d, "steer.jsonl"), "")
    g = Grove(d)
    g.write_status()
    g.log("init")
    print(f"init 完了: {d}")
    return 0


def cmd_tree(d, maxd=None):
    g = Grove(d)

    def show(nid, ind):
        n = g.nodes[nid]
        if maxd is not None and n["depth"] > maxd:
            return
        r = f"{n['reward']:.2f}" if n.get("reward") is not None else "  - "
        ph = f"/{n['phase']}" if n.get("phase") else ""
        print(f"{'  ' * ind}{nid} [{n['kind']}] {n['status']}{ph} r={r} p={to_float(n.get('prior'), 0):.2f} {one_line(n['question'], 100)}")
        for c in n.get("children", []):
            show(c, ind + 1)
    print(f"ROOT: {one_line(g.S('question'), 120)}")
    for r in sorted(g.children_of("ROOT"), key=lambda x: int(x[1:])):
        show(r, 1)


def cmd_ingest(d, nid, no_judge=False):
    g = Grove(d)
    if nid not in g.nodes:
        raise SystemExit(f"{nid} が無い")
    node = g.nodes[nid]
    if node["status"] in ("done", "failed", "pruned"):
        raise SystemExit(f"{nid} は既に {node['status']}")
    node["status"] = "running"
    if not node.get("started_at"):
        node["started_at"] = iso_now()
    if not node.get("counted"):
        node["counted"] = True
        if node.get("phase") != "external":
            g.tree["launched"] = g.tree.get("launched", 0) + 1
    if not g.has_output(nid):
        g.finalize_failed(nid, "ingest: 返却ファイルが無い")
    else:
        g.collect(nid)
        if node["kind"] == "V":
            g._end(nid, "done")
        else:
            j = g.read_judge(nid)
            if j is not None:
                g.finalize_judged(nid, j)
            elif no_judge:
                g.finalize_judged(nid, None)
            else:
                node["phase"] = "external_judge"
                g.build_judge_prompt(nid)
                print(f"判定役のプロンプトを書いた: {g.ndir(nid, 'judge', 'prompt.md')}\n"
                      f"judge.json を {g.ndir(nid, 'judge')} に書かせてから、もう一度 ingest する(省くなら --no-judge)")
    g.maybe_ckpt()
    g.save()
    g.write_status()
    print(f"{nid}: status={node['status']} reward={node.get('reward')} children={node.get('children')}")


def cmd_pick(d, n=1):
    g = Grove(d)
    g.apply_steer()
    out = []
    for _ in range(n):
        if g.tree.get("launched", 0) >= g.S("runs"):
            break
        pk = g.select()
        if pk is None:
            break
        typ, nid, _ = pk
        nid = g.take(typ, nid)
        g.build_prompt(nid)
        node = g.nodes[nid]
        node["status"] = "running"
        node["phase"] = "external"
        node["counted"] = True
        node["started_at"] = iso_now()
        g.tree["launched"] = g.tree.get("launched", 0) + 1
        g.dirty = True
        out.append(nid)
        g.log(f"{nid} pick(外部の検索役用)")
        # 同じ枝・W の制約のため、phase を search 扱いで数えさせる
        node["phase"] = "search"
    for nid in out:
        g.nodes[nid]["phase"] = "external"
    g.save()
    for nid in out:
        print(f"{nid}\t{g.ndir(nid, 'prompt.md')}")
    if not out:
        print("候補が無い、または予算に達した")


COMMANDS = ("init", "run", "status", "tree", "export", "ingest", "pick", "add-root", "mark", "add-fact")


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd = argv[1]
    args = argv[2:]
    if cmd == "_fake_search":
        fake_search(args[0], args[1] if len(args) > 1 else "Q", pred="pred" in args[2:])
        return 0
    if cmd == "_fake_judge":
        fake_judge(args[0])
        return 0
    # --help / -h と未知のサブコマンドは usage を出して終える(引数を作業ディレクトリと取り違えない)
    if cmd in ("-h", "--help", "help") or "-h" in args or "--help" in args:
        print(__doc__)
        return 0
    if cmd not in COMMANDS:
        print(f"未知のサブコマンド: {cmd}\n{__doc__}", file=sys.stderr)
        return 2
    if not args or args[0].startswith("-"):
        print(__doc__, file=sys.stderr)
        return 2
    d = args[0]
    if cmd == "init":
        return cmd_init(d)
    elif cmd == "run":
        dry = "--dry" in args or os.environ.get("GROVE_FAKE", "") not in ("", "0")
        if "--seed" in args:
            random.seed(int(args[args.index("--seed") + 1]))
        Grove(d, dry=dry).run()
    elif cmd == "status":
        g = Grove(d)
        t = read_text(g.p("status.md"))
        print(t if t else g.status_text())
    elif cmd == "tree":
        maxd = int(args[args.index("--depth") + 1]) if "--depth" in args else None
        cmd_tree(d, maxd)
    elif cmd == "export":
        path, out = Grove(d).export()
        print(f"{path}: nodes {len(out['nodes'])}, sources {len(out['sources'])}, facts {len(out['facts'])}"
              f"{', insights あり' if 'insights' in out else ''}")
    elif cmd == "ingest":
        cmd_ingest(d, args[1], no_judge="--no-judge" in args)
    elif cmd == "pick":
        # pick <dir> --n N(正)と pick <dir> N(旧形)の両方を受ける
        n = 1
        if "--n" in args:
            i = args.index("--n")
            if i + 1 >= len(args) or not args[i + 1].isdigit():
                print("usage: grove.py pick <dir> --n N", file=sys.stderr)
                return 2
            n = int(args[i + 1])
        elif len(args) > 1 and args[1].isdigit():
            n = int(args[1])
        cmd_pick(d, n)
    elif cmd == "mark":
        if len(args) < 3 or args[2] not in ("confirmed", "contradicted", "unverifiable"):
            print("usage: grove.py mark <dir> <F id> <confirmed|contradicted|unverifiable> [--note \"...\"]")
            return 2
        note = args[args.index("--note") + 1] if "--note" in args else ""
        g = Grove(d)
        n = g.set_checked({args[1]: (args[2], note)})
        g.log(f"mark {args[1]} {args[2]} {note}")
        print(f"{args[1]}: {args[2]}" if n else f"{args[1]} が台帳に無い")
        return 0 if n else 1
    elif cmd == "add-fact":
        if len(args) < 2:
            print("usage: grove.py add-fact <dir> '<json>'  (claim と url は必須。配列で複数件)", file=sys.stderr)
            return 2
        try:
            obj = json.loads(args[1])
            items = obj if isinstance(obj, list) else [obj]
            if not all(isinstance(x, dict) for x in items):
                raise ValueError("json はオブジェクトか、その配列")
            g = Grove(d)
            res = g.add_facts(items)
        except ValueError as e:
            print(f"エラー: {e}", file=sys.stderr)
            return 1
        for fid, sid in res:
            g.log(f"add-fact {fid} {sid}")
            print(f"{fid}\t{sid}")
    elif cmd == "add-root":
        obj = json.loads(args[1])
        obj["op"] = "add"
        obj["parent"] = "ROOT"
        append_line(os.path.join(os.path.abspath(os.path.expanduser(d)), "steer.jsonl"), json.dumps(obj, ensure_ascii=False))
        print("steer.jsonl に追記した")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
