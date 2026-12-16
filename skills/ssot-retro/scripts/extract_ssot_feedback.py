#!/usr/bin/env python3
"""Cross-agent SSOT / oral-exam / first-principles-audit feedback extractor (O(N) safe).

Scans local session logs without restricting cwd:
  1. Claude Code:  ~/.claude/projects/*/*.jsonl
  2. Codex:        ~/.codex/sessions/*/*/*/*.jsonl
  3. Antigravity:  ~/.t3/userdata/providers/antigravity/*/antigravity-acp/brain/*/.system_generated/logs/transcript.jsonl

Design safeguards:
  - O(N) substring scanning (bytes `in` + str.find) instead of backtracking regex on
    large base64-laden JSONL files.
  - Filters automated / harness / approval-assessment / handoff boilerplate and past
    `$ssot-retro` / `/ssot-retro` self-sessions.
  - Expands T3 Code side-chat turn-0 "User message:" wrapper and <assistant_citations>
    inline critique comments.
  - Separates first-principles audit catches ([AUDIT]) from workflow/phrasing feedback ([FB]).

Usage:
  python3 extract_ssot_feedback.py 2026-12-01 2026-12-15 --md-out ~/.config/ssot-retro/last_extract.md
  python3 extract_ssot_feedback.py --selftest
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import tempfile
import time
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))

SIGNAL_BYTES = [
    b"ssot-craft",
    b"research-craft",
    b"understanding-deck",
    b"storyline-craft",
    b"explanation-deck",
    b"contract.py",
    b"compose_design.py",
    b"paginate.py",
    b"reconcile.py",
    b"viewer.py",
    b"facts.yaml",
    b"thesis.yaml",
    b"render_views.py",
    b"01_study_guide.md",
    b"02_pitch_outline.md",
    b"03_qa_drill.md",
    b"outline.md",
    b"domain_pack",
    b"scope_decisions",
    b"cross_links",
    b"owned_by_human",
    b"draft_by_ai",
    b"speaker_cue",
    "口頭試問".encode(),
    "暗記フック".encode(),
    "理解用".encode(),
    "説明用".encode(),
    "自分の言葉".encode(),
    "第一原理".encode(),
]

USER_SSOT_RE = re.compile(
    r"ssot-craft|research-craft|understanding-deck|storyline-craft|explanation-deck|"
    r"contract\.py|compose_design\.py|paginate\.py|validate\.py|reconcile\.py|viewer\.py|"
    r"facts\.yaml|thesis\.yaml|render_views\.py|01_study_guide|02_pitch_outline|03_qa_drill|"
    r"outline\.md|domain_pack|scope_decisions|cross_links|boundary_rule|design_ref|G[1-7]\b|"
    r"owned_by_human|draft_by_ai|calibrating|source of truth|SSOT|"
    r"口頭試問|暗記フック|第一原理|理解用.*説明用|理解するための資料|説明する(?:ため)?の資料|"
    r"正本.*View|自分の言葉.*(?:確定|語|落と|暗記)",
    re.I,
)

AUDIT_HINT_RE = re.compile(
    r"第一原理|計算式|2倍づけ|二倍づけ|配賦|二重計上|ダブルカウント|ノイズ|一次資料|裏付け|根拠|"
    r"具体的にどう|実態|未検証|DD確認|矛盾|混乱|ズレ|ずれ|検算|年換算|定常ベース|上限|"
    r"どういうこと|合ってる|おかしい|本当か|データ.*ない|"
    r"DESIGN_REF|BACKBONE|ENTITY_COV|EMPTY_BRANCH|ORPHAN_FACT|PLACEHOLDER|SCOPE_DECISION|READING_ORDER",
    re.I,
)

FEEDBACK_HINT_RE = re.compile(
    r"直し|修正|変えて|変更|違う|じゃなくて|分かりにく|わかりにく|覚えにく|覚えやす|暗記|語れ|腹落ち|"
    r"質問.*多|長すぎ|短く|シンプル|引き算|捨て|削|足し|入れ|抜い|消|やめ|不要|要らな|"
    r"順番|流れ|ストーリー|構成|テンプレ|スキーマ|見づら|見にく|改善|フィードバック|指摘|"
    r"口頭試問|まだ待って|もう少し|もっと|ピンとこない|しっくり",
    re.I,
)

NOISE_PREFIXES = (
    "Automation:",
    "[T3 Code: the agent in T3 thread",
    "Delegated task node:",
    "This session is being continued",
    "[Request interrupted",
    "Caveat:",
    "# AGENTS.md",
    "<INSTRUCTIONS>",
    "<environment_context>",
    "<permissions",
    "<local-command-",
    "<command-name>",
    "<task-notification",
    "Background (from the session that started this one):",
    "Another Claude session sent a message:",
    "The following is the Codex agent history",
    "Context handoff (",
    "[Historical user;",
    "Update on pull request #",
)

SIDE_CHAT_USER_MSG_RE = re.compile(
    r"You are in a side chat beside the main thread.*?User message:\s*\n(.*)",
    re.S | re.I,
)
USER_REQ_RE = re.compile(r"<user_request>(.*?)</user_request>", re.S)
T3_INST_RE = re.compile(r"<t3_code_instructions>.*?</t3_code_instructions>", re.S)
RUNTIME_RE = re.compile(r"<runtime_info>.*?</runtime_info>", re.S)
CITATIONS_RE = re.compile(r"<assistant_citations>(.*?)</assistant_citations>", re.S)
ATTACHED_IMG_RE = re.compile(r'\[Attached image "[^"]*" is saved at:\s*([^\]]+?)\]')
T3_IMG_CTX_RE = re.compile(r'<context kind="image"[^>]*>.*?attachmentId:\s*(\S+)', re.S)
RETRO_SELF_RE = re.compile(r"^\s*[$／/]ssot-retro\b", re.I)

SSOT_ARTIFACTS = (
    "facts.yaml",
    "thesis.yaml",
    "render_views.py",
    "01_study_guide.md",
    "02_pitch_outline.md",
    "03_qa_drill.md",
    "contract.py",
    "compose_design.py",
    "paginate.py",
    "validate.py",
    "reconcile.py",
    "viewer.py",
    "outline.md",
    "research.html",
    "understanding/index.html",
)


def extract_attached_images(raw: str) -> list[str]:
    imgs: list[str] = []
    if not raw or not isinstance(raw, str):
        return imgs
    for m in ATTACHED_IMG_RE.finditer(raw):
        p = m.group(1).strip()
        if p and p not in imgs:
            imgs.append(p)
    if not imgs:
        for m in T3_IMG_CTX_RE.finditer(raw):
            aid = m.group(1).strip()
            cand = os.path.expanduser(f"~/.t3/userdata/attachments/{aid}.png")
            if cand not in imgs:
                imgs.append(cand)
    return imgs


def has_signal_bytes(raw: bytes) -> bool:
    for s in SIGNAL_BYTES:
        if s in raw:
            return True
    return False


def extract_ssot_artifacts(text: str) -> list[str]:
    """O(N) safe detection of SSOT artifact filenames using str.find()."""
    return [name for name in SSOT_ARTIFACTS if text.find(name) != -1]


def strip_leading_system_reminders(t: str) -> str:
    t = t.lstrip()
    while t.startswith("<system-reminder>"):
        end = t.find("</system-reminder>")
        if end == -1:
            break
        t = t[end + len("</system-reminder>") :].lstrip()
    return t


def unwrap_user_text(raw: str) -> str:
    if not raw or not isinstance(raw, str):
        return ""
    if len(raw) > 60000:
        raw = raw[:60000]
    t = strip_leading_system_reminders(raw).strip()
    m = USER_REQ_RE.search(t)
    if m:
        t = m.group(1).strip()
    else:
        t = T3_INST_RE.sub("", t)
        t = RUNTIME_RE.sub("", t)
        t = re.split(r"</USER_REQUEST>|<ADDITIONAL_METADATA>", t)[0]
        t = re.sub(r"^<USER_REQUEST>\s*", "", t.strip()).strip()
    t = re.split(r"</USER_REQUEST>|<ADDITIONAL_METADATA>|<t3_context\b", t)[0].strip()

    sm = SIDE_CHAT_USER_MSG_RE.search(t)
    if sm:
        t = sm.group(1).strip()
    elif t.startswith("You are in a side chat beside the main thread"):
        return ""

    cm = CITATIONS_RE.search(t)
    if cm:
        body = cm.group(1)
        arr_start = body.find("[")
        comments: list[str] = []
        if arr_start != -1:
            try:
                cites = json.loads(body[arr_start:])
                for c in cites:
                    cit = c.get("citation") or {}
                    if cit.get("comment"):
                        q = " ".join((cit.get("text") or "").split())[:50]
                        comments.append(f"> 「{q}」→ {cit['comment']}")
            except Exception:
                pass
        prefix = re.sub(r"\[assistant-quote-\d+\]", "", t[: cm.start()]).strip()
        t = (prefix + ("\n" if prefix and comments else "") + "\n".join(comments)).strip()

    t = t.strip()
    if not t:
        return ""
    for p in NOISE_PREFIXES:
        if t.startswith(p):
            return ""
    if "<INSTRUCTIONS>" in t[:300] or "<environment_context>" in t[:300]:
        return ""
    if t.startswith("<") and not t.startswith("<pasted_content"):
        return ""
    return t


def parse_ts(ts_str: str | None) -> datetime | None:
    if not ts_str:
        return None
    try:
        return datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
    except Exception:
        return None


def classify_turn(idx: int, txt: str, is_side_chat: bool) -> str:
    if idx == 0 and not is_side_chat:
        return "Initial"
    if AUDIT_HINT_RE.search(txt):
        return "AUDIT"
    if FEEDBACK_HINT_RE.search(txt):
        return "FB"
    return "Msg"


def is_retro_self_session(turns: list[tuple]) -> bool:
    if not turns:
        return False
    first_txt = turns[0][1] if len(turns[0]) >= 2 else ""
    return bool(RETRO_SELF_RE.match(first_txt or ""))


def scan_claude(start_utc: datetime, end_utc: datetime, root: str | None = None) -> list[dict]:
    sessions = []
    pattern = os.path.join(root, "*.jsonl") if root else os.path.expanduser("~/.claude/projects/*/*.jsonl")
    for path in glob.glob(pattern):
        if datetime.fromtimestamp(os.path.getmtime(path), timezone.utc) < start_utc:
            continue
        try:
            raw_bytes = open(path, "rb").read()
        except OSError:
            continue
        if not has_signal_bytes(raw_bytes):
            continue
        text_all = raw_bytes.decode("utf-8", errors="ignore")
        artifacts = extract_ssot_artifacts(text_all)
        turns = []
        cwd = ""
        sid = os.path.basename(path).replace(".jsonl", "")
        for line in text_all.splitlines():
            if '"type":"user"' not in line and '"type": "user"' not in line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            if not cwd and d.get("cwd"):
                cwd = d.get("cwd")
            if d.get("type") != "user" or d.get("isMeta") or d.get("isSidechain"):
                continue
            ts = parse_ts(d.get("timestamp"))
            if not ts or not (start_utc <= ts < end_utc):
                continue
            content = (d.get("message") or {}).get("content")
            if isinstance(content, str):
                raw_str = content
                text = unwrap_user_text(content)
            elif isinstance(content, list):
                parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
                raw_str = "\n".join(parts)
                text = unwrap_user_text(raw_str)
            else:
                raw_str = ""
                text = ""
            if text:
                turns.append((ts.astimezone(JST), text, extract_attached_images(raw_str)))
        if turns and (USER_SSOT_RE.search("\n".join(t for _, t, _ in turns)) or len(artifacts) >= 2):
            sessions.append(
                {
                    "agent": "claude",
                    "sid": sid[:12],
                    "cwd": cwd,
                    "is_side_chat": False,
                    "artifacts": artifacts,
                    "turns": turns,
                }
            )
    return sessions


def scan_codex(start_utc: datetime, end_utc: datetime, root: str | None = None) -> list[dict]:
    sessions = []
    pattern = os.path.join(root, "*.jsonl") if root else os.path.expanduser("~/.codex/sessions/*/*/*/*.jsonl")
    for path in glob.glob(pattern):
        if datetime.fromtimestamp(os.path.getmtime(path), timezone.utc) < start_utc:
            continue
        try:
            raw_bytes = open(path, "rb").read()
        except OSError:
            continue
        if not has_signal_bytes(raw_bytes):
            continue
        text_all = raw_bytes.decode("utf-8", errors="ignore")
        artifacts = extract_ssot_artifacts(text_all)
        turns = []
        seen_texts: set[tuple[str, str]] = set()
        cwd = ""
        sid = os.path.basename(path).replace(".jsonl", "")
        for line in text_all.splitlines():
            if (
                "session_meta" not in line
                and "user_message" not in line
                and '"role":"user"' not in line
                and '"role": "user"' not in line
            ):
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            t = d.get("type")
            p = d.get("payload") or {}
            if t == "session_meta" and isinstance(p, dict):
                cwd = p.get("cwd") or cwd
                continue
            ts = parse_ts(d.get("timestamp"))
            if not ts or not (start_utc <= ts < end_utc):
                continue
            raw = ""
            if t == "event_msg" and isinstance(p, dict) and p.get("type") == "user_message":
                raw = p.get("message") or ""
            elif t == "response_item" and isinstance(p, dict) and p.get("type") == "message" and p.get("role") == "user":
                parts = [c.get("text", "") for c in (p.get("content") or []) if isinstance(c, dict) and c.get("type") == "input_text"]
                raw = "\n".join(parts)
            text = unwrap_user_text(raw)
            if text:
                key = (ts.isoformat()[:19], text[:120])
                if key not in seen_texts:
                    seen_texts.add(key)
                    turns.append((ts.astimezone(JST), text, extract_attached_images(raw)))
        if turns and (USER_SSOT_RE.search("\n".join(t for _, t, _ in turns)) or len(artifacts) >= 2):
            sessions.append(
                {
                    "agent": "codex",
                    "sid": sid[-12:],
                    "cwd": cwd,
                    "is_side_chat": False,
                    "artifacts": artifacts,
                    "turns": turns,
                }
            )
    return sessions


def scan_antigravity(
    start_utc: datetime,
    end_utc: datetime,
    exclude_convs: set[str],
    root: str | None = None,
) -> list[dict]:
    sessions = []
    pattern = (
        os.path.join(root, "transcript.jsonl")
        if root
        else os.path.expanduser(
            "~/.t3/userdata/providers/antigravity/*/antigravity-acp/brain/*/.system_generated/logs/transcript.jsonl"
        )
    )
    for path in glob.glob(pattern):
        parts = path.split(os.sep)
        conv_id = parts[-4] if len(parts) >= 4 else "local"
        if conv_id in exclude_convs:
            continue
        if datetime.fromtimestamp(os.path.getmtime(path), timezone.utc) < start_utc:
            continue
        try:
            raw_bytes = open(path, "rb").read()
        except OSError:
            continue
        if not has_signal_bytes(raw_bytes):
            continue
        text_all = raw_bytes.decode("utf-8", errors="ignore")
        artifacts = extract_ssot_artifacts(text_all)
        full_path = path.replace("transcript.jsonl", "transcript_full.jsonl")
        full_lines: list[str] | None = None
        turns = []
        is_side_chat = "side chat beside the main thread" in text_all[:25000].lower()
        for idx, line in enumerate(text_all.splitlines()):
            if "USER_INPUT" not in line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("type") != "USER_INPUT" or d.get("source") != "USER_EXPLICIT":
                continue
            ts = parse_ts(d.get("created_at"))
            if not ts or not (start_utc <= ts < end_utc):
                continue
            raw = d.get("content") or ""
            if "content" in (d.get("truncated_fields") or []) and os.path.exists(full_path):
                if full_lines is None:
                    try:
                        full_lines = open(full_path, encoding="utf-8", errors="ignore").readlines()
                    except OSError:
                        full_lines = []
                if idx < len(full_lines):
                    try:
                        raw = json.loads(full_lines[idx]).get("content") or raw
                    except Exception:
                        pass
            if "side chat beside the main thread" in raw.lower():
                is_side_chat = True
            text = unwrap_user_text(raw)
            if text:
                turns.append((ts.astimezone(JST), text, extract_attached_images(raw)))
        if turns and (
            USER_SSOT_RE.search("\n".join(t for _, t, _ in turns))
            or len(artifacts) >= 2
            or (is_side_chat and bool(artifacts))
        ):
            sessions.append(
                {
                    "agent": "antigravity",
                    "sid": conv_id[:12],
                    "cwd": f"side:{conv_id[:8]}" if is_side_chat else f"conv:{conv_id[:8]}",
                    "is_side_chat": is_side_chat,
                    "artifacts": artifacts,
                    "turns": turns,
                }
            )
    return sessions


def run_selftest() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        cdir = os.path.join(tmp, "claude")
        xdir = os.path.join(tmp, "codex")
        adir = os.path.join(tmp, "ag")
        os.makedirs(cdir)
        os.makedirs(xdir)
        os.makedirs(adir)

        ts1 = "2026-12-10T01:00:00Z"
        ts2 = "2026-12-10T01:10:00Z"

        with open(os.path.join(cdir, "sess1.jsonl"), "w", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {
                        "type": "user",
                        "timestamp": ts1,
                        "cwd": "/tmp/work",
                        "message": {"content": "ssot-craftでfacts.yamlとthesis.yamlを作って口頭試問したい"},
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            f.write(
                json.dumps(
                    {
                        "type": "user",
                        "timestamp": ts2,
                        "cwd": "/tmp/work",
                        "message": {"content": "<system-reminder>ignore</system-reminder>質問が多すぎるので1問ずつにして"},
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            f.write(
                json.dumps(
                    {"type": "user", "isMeta": True, "timestamp": ts2, "cwd": "/tmp/work", "message": {"content": "meta noise"}},
                    ensure_ascii=False,
                )
                + "\n"
            )

        with open(os.path.join(xdir, "rollout-1.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "session_meta", "timestamp": ts1, "payload": {"cwd": "/tmp/cx"}}, ensure_ascii=False) + "\n")
            f.write(
                json.dumps(
                    {
                        "type": "event_msg",
                        "timestamp": ts1,
                        "payload": {"type": "user_message", "message": "thesis.yamlの暗記フックを短くして render_views.py 回して"},
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            f.write(
                json.dumps(
                    {
                        "type": "event_msg",
                        "timestamp": ts2,
                        "payload": {"type": "user_message", "message": "The following is the Codex agent history ..."},
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )

        ag_turn0 = (
            "<USER_REQUEST><t3_code_instructions>inst</t3_code_instructions>"
            "<user_request>You are in a side chat beside the main thread.\n"
            "Use t3_thread_read on thread 1234 to see live state.\n\n"
            "User message:\n02_pitch_outline.md の引き算を見直したい"
            "</user_request><runtime_info>rt</runtime_info></USER_REQUEST>"
        )
        ag_content = (
            "<USER_REQUEST><t3_code_instructions>inst</t3_code_instructions>"
            '<user_request>[assistant-quote-1] 第一原理まで戻って説明して [Attached image "img.png" is saved at: /tmp/sample.png]\n'
            '<assistant_citations>[{"id":"assistant-quote-1","citation":{"text":"年換算×2","comment":"これ2倍づけのノイズじゃない？配賦基準もズレてる"}}]</assistant_citations>'
            "</user_request><runtime_info>rt</runtime_info></USER_REQUEST>"
        )
        with open(os.path.join(adir, "transcript.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": ts1, "content": ag_turn0}, ensure_ascii=False) + "\n")
            f.write(json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": ts2, "content": ag_content}, ensure_ascii=False) + "\n")

        s_utc = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)
        e_utc = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)
        res = []
        res.extend(scan_claude(s_utc, e_utc, cdir))
        res.extend(scan_codex(s_utc, e_utc, xdir))
        res.extend(scan_antigravity(s_utc, e_utc, set(), adir))

        assert len(res) == 3, f"expected 3 sessions, got {len(res)}"
        assert len(res[0]["turns"]) == 2, f"claude turns mismatch: {res[0]['turns']}"
        assert classify_turn(1, res[0]["turns"][1][1], False) == "FB"
        assert len(res[1]["turns"]) == 1, f"codex noise not filtered: {res[1]['turns']}"
        assert res[2]["is_side_chat"] is True, "side chat not detected"
        assert len(res[2]["turns"]) == 2, f"side-chat turn 0 dropped: {res[2]['turns']}"
        assert "02_pitch_outline.md の引き算を見直したい" in res[2]["turns"][0][1]
        assert "これ2倍づけのノイズじゃない？" in res[2]["turns"][1][1]
        assert classify_turn(1, res[2]["turns"][1][1], True) == "AUDIT"
        assert res[2]["turns"][1][2] == ["/tmp/sample.png"]
        assert is_retro_self_session([(s_utc, "$ssot-retro", [])]) is True
        assert is_retro_self_session([(s_utc, "/ssot-retro 2026-12-01", [])]) is True
        assert is_retro_self_session([(s_utc, "ssot-craftで壁打ちしよう", [])]) is False
        assert has_signal_bytes(b"compose_design.py --pack corporate") is True
        assert USER_SSOT_RE.search("understanding-deck の viewer.py と G7 を確認したい") is not None
        assert classify_turn(1, "ENTITY_COV の下限がズレている", False) == "AUDIT"
        assert "compose_design.py" in extract_ssot_artifacts("ran compose_design.py and reconcile.py")

    print("selftest ok (claude=2 turns [FB], codex=1 turn, antigravity=2 side-chat turns [AUDIT]+citation+img, self-filter ok)")
    return 0


def main() -> int:
    t0 = time.time()
    ap = argparse.ArgumentParser(description="Cross-agent SSOT/oral-exam feedback extractor.")
    ap.add_argument("start", nargs="?", help="YYYY-MM-DD (JST, inclusive)")
    ap.add_argument("end", nargs="?", help="YYYY-MM-DD (JST, inclusive; default today JST)")
    ap.add_argument("--exclude-conv", action="append", default=[], help="Antigravity conversation IDs to exclude")
    ap.add_argument("--min-turns", type=int, default=2, help="Minimum human turns per session (default 2)")
    ap.add_argument("--json-out", default="")
    ap.add_argument("--md-out", default="")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()

    if args.selftest:
        return run_selftest()
    if not args.start:
        ap.error("start date YYYY-MM-DD is required unless --selftest is set")

    end_str = args.end or datetime.now(JST).strftime("%Y-%m-%d")
    start_utc = datetime.strptime(args.start, "%Y-%m-%d").replace(tzinfo=JST).astimezone(timezone.utc)
    end_utc = (datetime.strptime(end_str, "%Y-%m-%d").replace(tzinfo=JST) + timedelta(days=1)).astimezone(timezone.utc)
    if end_utc <= start_utc:
        raise SystemExit("終了日が開始日より前です")

    excl = set(args.exclude_conv)
    all_sessions = []
    all_sessions.extend(scan_claude(start_utc, end_utc))
    all_sessions.extend(scan_codex(start_utc, end_utc))
    all_sessions.extend(scan_antigravity(start_utc, end_utc, excl))

    all_sessions = [
        s
        for s in all_sessions
        if not is_retro_self_session(s["turns"])
        and (
            len(s["turns"]) >= args.min_turns
            or (
                s.get("is_side_chat")
                and any(AUDIT_HINT_RE.search(t) or FEEDBACK_HINT_RE.search(t) for _, t, _ in s["turns"])
            )
        )
    ]

    scored = []
    for s in all_sessions:
        is_side = bool(s.get("is_side_chat"))
        audit_cnt = 0
        fb_cnt = 0
        for i, (_, txt, _) in enumerate(s["turns"]):
            tag = classify_turn(i, txt, is_side)
            if tag == "AUDIT":
                audit_cnt += 1
            elif tag == "FB":
                fb_cnt += 1
        scored.append((audit_cnt, fb_cnt, len(s["turns"]), s))
    scored.sort(key=lambda x: (-(x[0] + x[1]), -x[0], -x[2]))

    by_agent: dict[str, int] = {}
    total_turns = 0
    total_audit = 0
    total_fb = 0
    for audit_cnt, fb_cnt, n, s in scored:
        by_agent[s["agent"]] = by_agent.get(s["agent"], 0) + 1
        total_turns += n
        total_audit += audit_cnt
        total_fb += fb_cnt

    print(f"Done in {time.time() - t0:.2f}s | Window: {args.start} .. {end_str} (JST)")
    print(f"Matched sessions (turns>={args.min_turns} or side-chat signal): {len(scored)} ({by_agent})")
    print(f"Total human turns: {total_turns}, audit catches: {total_audit}, workflow feedback turns: {total_fb}")

    for audit_cnt, fb_cnt, n, s in scored[:25]:
        dt0 = s["turns"][0][0].strftime("%Y-%m-%d")
        snip = " ".join(s["turns"][0][1].split())[:65]
        side_mark = " [side]" if s.get("is_side_chat") else ""
        print(
            f"  [{s['agent']:11}] {dt0} {s['sid']}{side_mark} turns={n:2d} audit={audit_cnt:2d} fb={fb_cnt:2d} | {snip}"
        )

    if args.json_out:
        out_data = [
            {
                "agent": s["agent"],
                "sid": s["sid"],
                "cwd": s["cwd"],
                "is_side_chat": bool(s.get("is_side_chat")),
                "artifacts": s["artifacts"],
                "turn_count": n,
                "audit_count": audit_cnt,
                "feedback_count": fb_cnt,
                "turns": [
                    {
                        "ts": ts.isoformat(),
                        "text": txt,
                        "images": imgs,
                        "tag": classify_turn(i, txt, bool(s.get("is_side_chat"))),
                    }
                    for i, (ts, txt, imgs) in enumerate(s["turns"])
                ],
            }
            for audit_cnt, fb_cnt, n, s in scored
        ]
        os.makedirs(os.path.dirname(os.path.abspath(args.json_out)), exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(out_data, f, ensure_ascii=False, indent=2)

    if args.md_out:
        lines = [
            f"# SSOT × 口頭試問セッション抽出 ({args.start} 〜 {end_str} JST)",
            f"- 対象セッション: {len(scored)} 件 ({by_agent}) / 総本人発言: {total_turns} / 第一原理監査系: {total_audit} / 進行・表現FB系: {total_fb}\n",
        ]
        for audit_cnt, fb_cnt, n, s in scored:
            dt0 = s["turns"][0][0].strftime("%Y-%m-%d %H:%M")
            side_mark = " [side-chat]" if s.get("is_side_chat") else ""
            lines.append(
                f"## [{s['agent']}] {dt0} `{s['sid']}`{side_mark} ({os.path.basename(s['cwd']) or s['cwd']}) — turns:{n}, audit:{audit_cnt}, fb:{fb_cnt}"
            )
            if s["artifacts"]:
                lines.append(f"- Artifacts: {', '.join(s['artifacts'])}")
            for i, (ts, txt, imgs) in enumerate(s["turns"]):
                base_tag = classify_turn(i, txt, bool(s.get("is_side_chat")))
                tag = f"{base_tag}+IMG" if imgs else base_tag
                snip = " ".join(txt.split())[:450]
                lines.append(f"- `{ts.strftime('%m/%d %H:%M')}` **[{tag}]** {snip}")
                for img in imgs:
                    lines.append(f"  - image: `{img}`")
            lines.append("")
        os.makedirs(os.path.dirname(os.path.abspath(args.md_out)), exist_ok=True)
        with open(args.md_out, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
