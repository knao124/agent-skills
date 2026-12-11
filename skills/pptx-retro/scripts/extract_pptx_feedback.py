#!/usr/bin/env python3
"""Cross-agent PPTX / deck / report feedback extractor (O(N) safe).

Scans local session logs without restricting cwd:
  1. Claude Code:  ~/.claude/projects/*/*.jsonl
  2. Codex:        ~/.codex/sessions/**/*.jsonl
  3. Antigravity:  ~/.t3/userdata/providers/antigravity/*/antigravity-acp/brain/*/.system_generated/logs/transcript.jsonl

Design safeguards:
  - O(N) substring scanning (str.find) instead of backtracking regex on large
    base64-laden JSONL files.
  - Filters automated / harness / approval-assessment / handoff boilerplate.
  - Expands T3 Code <assistant_citations> comments where dense user critiques live.
  - Requires deck/PPTX signals in actual human turns (or explicit --include-tool-only)
    so unrelated sessions mentioning a cached .pptx filename in system context are excluded.

Usage:
  python3 extract_pptx_feedback.py 2026-11-26 2026-12-10 --md-out /tmp/extract.md
  python3 extract_pptx_feedback.py --selftest
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))

SIGNAL_BYTES = [
    b'.pptx', b'.potx', b'pptxgen', b'python-pptx', b'ic-template',
    b'deck-structure', b'google.com/presentation',
    '投資委員会'.encode(), 'IC資料'.encode(), 'スライド'.encode(),
    'パワポ'.encode(), 'パワーポイント'.encode(),
    'プレゼン資料'.encode(), '提案資料'.encode(), '報告資料'.encode(),
]

USER_DECK_RE = re.compile(
    r'\.pptx\b|\.potx\b|pptx|スライド|投資委員会|IC資料|プレゼン|パワポ|パワーポイント|google\.com/presentation|'
    r'メインメッセージ|中表紙|表紙|P\.\d+|'
    r'資料.*(?:作|直|修正|確認|見|改善|レビュー|構成|作成)|レポート.*(?:作|直|修正|スライド|pptx|構成)',
    re.I,
)

FEEDBACK_HINT_RE = re.compile(
    r'直し|修正|変えて|変更|違う|じゃなくて|見づら|見にく|読みにく|はみ出|被っ|重な|小さ|大き|フォント|余白|'
    r'レイアウト|配置|揃え|揃っ|詰まっ|文字|情報量|シンプル|分かりやす|わかりやす|結論|構成|順番|流れ|ストーリー|'
    r'表|グラフ|チャート|数字|数値|根拠|出典|単位|トーン|文言|表現|タイトル|見出し|メッセージ|強調|色|配色|'
    r'デザイン|ダサ|微妙|いまいち|もう少し|もっと|減らし|増やし|削|足し|入れ|抜い|消|やめ|不要|要らな|おかしい|'
    r'崩れ|切れ|ズレ|ずれ|改善|フィードバック|指摘|レビュー|再生成|作り直|差し替|反映|スライド|ページ|枚|p\.\d|'
    r'主語|目的語|不自然|敬語|敬称|太字|下線|比喩|slop|Appendix|ファクト|推論',
    re.I,
)

NOISE_PREFIXES = (
    'Automation:',
    '[T3 Code: the agent in T3 thread',
    'Delegated task node:',
    'This session is being continued',
    '[Request interrupted',
    'Caveat:',
    '# AGENTS.md',
    '<INSTRUCTIONS>',
    '<environment_context>',
    '<permissions',
    '<local-command-',
    '<command-name>',
    '<task-notification',
    'Background (from the session that started this one):',
    'Another Claude session sent a message:',
    'The following is the Codex agent history',
    'Context handoff (',
    '[Historical user;',
    'Update on pull request #',
)

SIDE_CHAT_USER_MSG_RE = re.compile(r'You are in a side chat beside the main thread.*?User message:\s*\n(.*)', re.S | re.I)

USER_REQ_RE = re.compile(r'<user_request>(.*?)</user_request>', re.S)
T3_INST_RE = re.compile(r'<t3_code_instructions>.*?</t3_code_instructions>', re.S)
RUNTIME_RE = re.compile(r'<runtime_info>.*?</runtime_info>', re.S)
CITATIONS_RE = re.compile(r'<assistant_citations>(.*?)</assistant_citations>', re.S)
ATTACHED_IMG_RE = re.compile(r'\[Attached image "[^"]*" is saved at:\s*([^\]]+?)\]')
T3_IMG_CTX_RE = re.compile(r'<context kind="image"[^>]*>.*?attachmentId:\s*(\S+)', re.S)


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
            cand = os.path.expanduser(f'~/.t3/userdata/attachments/{aid}.png')
            if cand not in imgs:
                imgs.append(cand)
    return imgs


def has_signal_bytes(raw: bytes) -> bool:
    for s in SIGNAL_BYTES:
        if s in raw:
            return True
    return False


def extract_pptx_names(text: str) -> list[str]:
    """O(N) safe extraction of *.pptx basenames using str.find()."""
    hits: set[str] = set()
    start = 0
    while True:
        idx = text.find('.pptx', start)
        if idx == -1:
            break
        start = idx + 5
        chunk = text[max(0, idx - 120):idx + 5]
        m = re.search(r'[^"\'\\<>\s()\[\]{},;:`|*?$]+?\.pptx$', chunk)
        if m:
            name = os.path.basename(m.group(0))
            if 5 < len(name) <= 100:
                hits.add(name)
        if len(hits) >= 20:
            break
    return sorted(hits)


def strip_leading_system_reminders(t: str) -> str:
    t = t.lstrip()
    while t.startswith('<system-reminder>'):
        end = t.find('</system-reminder>')
        if end == -1:
            break
        t = t[end + len('</system-reminder>'):].lstrip()
    return t


def unwrap_user_text(raw: str) -> str:
    if not raw or not isinstance(raw, str):
        return ''
    if len(raw) > 60000:
        raw = raw[:60000]
    t = strip_leading_system_reminders(raw).strip()
    m = USER_REQ_RE.search(t)
    if m:
        t = m.group(1).strip()
    else:
        t = T3_INST_RE.sub('', t)
        t = RUNTIME_RE.sub('', t)
        t = re.split(r'</USER_REQUEST>|<ADDITIONAL_METADATA>', t)[0]
        t = re.sub(r'^<USER_REQUEST>\s*', '', t.strip()).strip()
    t = re.split(r'</USER_REQUEST>|<ADDITIONAL_METADATA>|<t3_context\b', t)[0].strip()

    # R-05: T3 Code side-chat turn 0 wraps the real human prompt after "User message:\n"
    sm = SIDE_CHAT_USER_MSG_RE.search(t)
    if sm:
        t = sm.group(1).strip()
    elif t.startswith('You are in a side chat beside the main thread'):
        return ''

    cm = CITATIONS_RE.search(t)
    if cm:
        body = cm.group(1)
        arr_start = body.find('[')
        comments: list[str] = []
        if arr_start != -1:
            try:
                cites = json.loads(body[arr_start:])
                for c in cites:
                    cit = c.get('citation') or {}
                    if cit.get('comment'):
                        q = ' '.join((cit.get('text') or '').split())[:45]
                        comments.append(f'> 「{q}」→ {cit["comment"]}')
            except Exception:
                pass
        prefix = re.sub(r'\[assistant-quote-\d+\]', '', t[:cm.start()]).strip()
        t = (prefix + ('\n' if prefix and comments else '') + '\n'.join(comments)).strip()

    t = t.strip()
    if not t:
        return ''
    for p in NOISE_PREFIXES:
        if t.startswith(p):
            return ''
    if '<INSTRUCTIONS>' in t[:300] or '<environment_context>' in t[:300]:
        return ''
    if t.startswith('<') and not t.startswith('<pasted_content'):
        return ''
    return t


def parse_ts(ts_str: str | None) -> datetime | None:
    if not ts_str:
        return None
    try:
        return datetime.fromisoformat(ts_str.replace('Z', '+00:00'))
    except Exception:
        return None


def scan_claude(start_utc: datetime, end_utc: datetime, root: str | None = None) -> list[dict]:
    sessions = []
    pattern = os.path.join(root, '*.jsonl') if root else os.path.expanduser('~/.claude/projects/*/*.jsonl')
    for path in glob.glob(pattern):
        if datetime.fromtimestamp(os.path.getmtime(path), timezone.utc) < start_utc:
            continue
        try:
            raw_bytes = open(path, 'rb').read()
        except OSError:
            continue
        if not has_signal_bytes(raw_bytes):
            continue
        text_all = raw_bytes.decode('utf-8', errors='ignore')
        pptx_hits = extract_pptx_names(text_all)
        turns = []
        cwd = ''
        sid = os.path.basename(path).replace('.jsonl', '')
        for line in text_all.splitlines():
            if '"type":"user"' not in line and '"type": "user"' not in line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            if not cwd and d.get('cwd'):
                cwd = d.get('cwd')
            if d.get('type') != 'user' or d.get('isMeta') or d.get('isSidechain'):
                continue
            ts = parse_ts(d.get('timestamp'))
            if not ts or not (start_utc <= ts < end_utc):
                continue
            content = (d.get('message') or {}).get('content')
            if isinstance(content, str):
                text = unwrap_user_text(content)
            elif isinstance(content, list):
                parts = [b.get('text', '') for b in content if isinstance(b, dict) and b.get('type') == 'text']
                text = unwrap_user_text('\n'.join(parts))
            else:
                text = ''
            if text:
                turns.append((ts.astimezone(JST), text, extract_attached_images(content if isinstance(content, str) else '\n'.join(parts))))
        if turns and USER_DECK_RE.search('\n'.join(t for _, t, _ in turns)):
            sessions.append({
                'agent': 'claude',
                'sid': sid[:12],
                'cwd': cwd,
                'is_side_chat': False,
                'pptx_files': pptx_hits[:10],
                'turns': turns,
            })
    return sessions


def scan_codex(start_utc: datetime, end_utc: datetime, root: str | None = None) -> list[dict]:
    sessions = []
    pattern = os.path.join(root, '*.jsonl') if root else os.path.expanduser('~/.codex/sessions/*/*/*/*.jsonl')
    for path in glob.glob(pattern):
        if datetime.fromtimestamp(os.path.getmtime(path), timezone.utc) < start_utc:
            continue
        try:
            raw_bytes = open(path, 'rb').read()
        except OSError:
            continue
        if not has_signal_bytes(raw_bytes):
            continue
        text_all = raw_bytes.decode('utf-8', errors='ignore')
        pptx_hits = extract_pptx_names(text_all)
        turns = []
        seen_texts: set[tuple[str, str]] = set()
        cwd = ''
        sid = os.path.basename(path).replace('.jsonl', '')
        for line in text_all.splitlines():
            if 'session_meta' not in line and 'user_message' not in line and '"role":"user"' not in line and '"role": "user"' not in line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            t = d.get('type')
            p = d.get('payload') or {}
            if t == 'session_meta' and isinstance(p, dict):
                cwd = p.get('cwd') or cwd
                continue
            ts = parse_ts(d.get('timestamp'))
            if not ts or not (start_utc <= ts < end_utc):
                continue
            raw = ''
            if t == 'event_msg' and isinstance(p, dict) and p.get('type') == 'user_message':
                raw = p.get('message') or ''
            elif t == 'response_item' and isinstance(p, dict) and p.get('type') == 'message' and p.get('role') == 'user':
                parts = [c.get('text', '') for c in (p.get('content') or []) if isinstance(c, dict) and c.get('type') == 'input_text']
                raw = '\n'.join(parts)
            text = unwrap_user_text(raw)
            if text:
                key = (ts.isoformat()[:19], text[:120])
                if key not in seen_texts:
                    seen_texts.add(key)
                    turns.append((ts.astimezone(JST), text, extract_attached_images(raw)))
        if turns and USER_DECK_RE.search('\n'.join(t for _, t, _ in turns)):
            sessions.append({
                'agent': 'codex',
                'sid': sid[-12:],
                'cwd': cwd,
                'is_side_chat': False,
                'pptx_files': pptx_hits[:10],
                'turns': turns,
            })
    return sessions


def scan_antigravity(start_utc: datetime, end_utc: datetime, exclude_convs: set[str], root: str | None = None) -> list[dict]:
    sessions = []
    pattern = (
        os.path.join(root, 'transcript.jsonl')
        if root
        else os.path.expanduser('~/.t3/userdata/providers/antigravity/*/antigravity-acp/brain/*/.system_generated/logs/transcript.jsonl')
    )
    for path in glob.glob(pattern):
        parts = path.split(os.sep)
        conv_id = parts[-4] if len(parts) >= 4 else 'local'
        if conv_id in exclude_convs:
            continue
        if datetime.fromtimestamp(os.path.getmtime(path), timezone.utc) < start_utc:
            continue
        try:
            raw_bytes = open(path, 'rb').read()
        except OSError:
            continue
        if not has_signal_bytes(raw_bytes):
            continue
        text_all = raw_bytes.decode('utf-8', errors='ignore')
        pptx_hits = extract_pptx_names(text_all)
        full_path = path.replace('transcript.jsonl', 'transcript_full.jsonl')
        full_lines: list[str] | None = None
        turns = []
        is_side_chat = 'side chat beside the main thread' in text_all[:25000].lower()
        for idx, line in enumerate(text_all.splitlines()):
            if 'USER_INPUT' not in line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get('type') != 'USER_INPUT' or d.get('source') != 'USER_EXPLICIT':
                continue
            ts = parse_ts(d.get('created_at'))
            if not ts or not (start_utc <= ts < end_utc):
                continue
            raw = d.get('content') or ''
            if 'content' in (d.get('truncated_fields') or []) and os.path.exists(full_path):
                if full_lines is None:
                    try:
                        full_lines = open(full_path, encoding='utf-8', errors='ignore').readlines()
                    except OSError:
                        full_lines = []
                if idx < len(full_lines):
                    try:
                        raw = json.loads(full_lines[idx]).get('content') or raw
                    except Exception:
                        pass
            if 'side chat beside the main thread' in raw.lower():
                is_side_chat = True
            text = unwrap_user_text(raw)
            if text:
                turns.append((ts.astimezone(JST), text, extract_attached_images(raw)))
        if turns and (USER_DECK_RE.search('\n'.join(t for _, t, _ in turns)) or (is_side_chat and pptx_hits)):
            sessions.append({
                'agent': 'antigravity',
                'sid': conv_id[:12],
                'cwd': f'side:{conv_id[:8]}' if is_side_chat else f'conv:{conv_id[:8]}',
                'is_side_chat': is_side_chat,
                'pptx_files': pptx_hits[:10],
                'turns': turns,
            })
    return sessions


def run_selftest() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        cdir = os.path.join(tmp, 'claude')
        xdir = os.path.join(tmp, 'codex')
        adir = os.path.join(tmp, 'ag')
        os.makedirs(cdir)
        os.makedirs(xdir)
        os.makedirs(adir)

        ts1 = '2026-12-10T01:00:00Z'
        ts2 = '2026-12-10T01:10:00Z'

        # Claude fixture
        with open(os.path.join(cdir, 'sess1.jsonl'), 'w', encoding='utf-8') as f:
            f.write(json.dumps({'type': 'user', 'timestamp': ts1, 'cwd': '/tmp/work', 'message': {'content': '投資委員会資料のpptxを作って'}}, ensure_ascii=False) + '\n')
            f.write(json.dumps({'type': 'user', 'timestamp': ts2, 'cwd': '/tmp/work', 'message': {'content': '<system-reminder>ignore</system-reminder>1メインメッセージ1スライドにして'}}, ensure_ascii=False) + '\n')
            f.write(json.dumps({'type': 'user', 'isMeta': True, 'timestamp': ts2, 'cwd': '/tmp/work', 'message': {'content': 'meta noise'}}, ensure_ascii=False) + '\n')

        # Codex fixture (plus approval-assessment noise that should be dropped)
        with open(os.path.join(xdir, 'rollout-1.jsonl'), 'w', encoding='utf-8') as f:
            f.write(json.dumps({'type': 'session_meta', 'timestamp': ts1, 'payload': {'cwd': '/tmp/cx'}}, ensure_ascii=False) + '\n')
            f.write(json.dumps({'type': 'event_msg', 'timestamp': ts1, 'payload': {'type': 'user_message', 'message': 'スライドの日本語を直して sample.pptx'}}, ensure_ascii=False) + '\n')
            f.write(json.dumps({'type': 'event_msg', 'timestamp': ts2, 'payload': {'type': 'user_message', 'message': 'The following is the Codex agent history ...'}}, ensure_ascii=False) + '\n')

        # Antigravity fixture with side-chat turn-0 "User message:" wrapper + citation comment + attached image (R-05)
        ag_turn0 = (
            '<USER_REQUEST><t3_code_instructions>inst</t3_code_instructions>'
            '<user_request>You are in a side chat beside the main thread.\n'
            'Use t3_thread_read on thread 1234 to see live state.\n\n'
            'User message:\n沿革のスライドのメインメッセージを直したい'
            '</user_request><runtime_info>rt</runtime_info></USER_REQUEST>'
        )
        ag_content = (
            '<USER_REQUEST><t3_code_instructions>inst</t3_code_instructions>'
            '<user_request>[assistant-quote-1] スライド直して [Attached image "img.png" is saved at: /tmp/sample.png]\n'
            '<assistant_citations>[{"id":"assistant-quote-1","citation":{"text":"3本柱で推進","comment":"3本柱とかダサいから削って"}}]</assistant_citations>'
            '</user_request><runtime_info>rt</runtime_info></USER_REQUEST>'
        )
        with open(os.path.join(adir, 'transcript.jsonl'), 'w', encoding='utf-8') as f:
            f.write(json.dumps({'type': 'USER_INPUT', 'source': 'USER_EXPLICIT', 'created_at': ts1, 'content': ag_turn0}, ensure_ascii=False) + '\n')
            f.write(json.dumps({'type': 'USER_INPUT', 'source': 'USER_EXPLICIT', 'created_at': ts2, 'content': ag_content}, ensure_ascii=False) + '\n')

        s_utc = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)
        e_utc = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)
        res = []
        res.extend(scan_claude(s_utc, e_utc, cdir))
        res.extend(scan_codex(s_utc, e_utc, xdir))
        res.extend(scan_antigravity(s_utc, e_utc, set(), adir))

        assert len(res) == 3, f'expected 3 sessions, got {len(res)}'
        assert len(res[0]['turns']) == 2, f'claude turns mismatch: {res[0]["turns"]}'
        assert len(res[1]['turns']) == 1, f'codex noise not filtered: {res[1]["turns"]}'
        assert res[2]['is_side_chat'] is True, 'side chat not detected'
        assert len(res[2]['turns']) == 2, f'R-05 side-chat turn 0 dropped: {res[2]["turns"]}'
        assert '沿革のスライドのメインメッセージを直したい' in res[2]['turns'][0][1], f'R-05 turn 0 text missing: {res[2]["turns"][0]}'
        assert '3本柱とかダサいから削って' in res[2]['turns'][1][1], f'citation comment missing: {res[2]["turns"]}'
        assert res[2]['turns'][1][2] == ['/tmp/sample.png'], f'image attachment missing: {res[2]["turns"][1][2]}'
        # R-04: $pptx-retro / /pptx-retro self-session filter unit check
        assert is_retro_self_session([(s_utc, '$pptx-retro', [])]) is True
        assert is_retro_self_session([(s_utc, '/pptx-retro 2026-12-01', [])]) is True
        assert is_retro_self_session([(s_utc, '投資委員会資料のpptxを作って', [])]) is False
        print('selftest ok (claude=2 turns, codex=1 turn, antigravity=2 side-chat turns w/ R-05 turn0 + citation & image, R-04 ok)')
        return 0


RETRO_SELF_RE = re.compile(r'^\s*[$／/]pptx-retro\b', re.I)


def is_retro_self_session(turns: list[tuple]) -> bool:
    """Exclude sessions that were themselves invocations of $pptx-retro / /pptx-retro."""
    if not turns:
        return False
    first_txt = turns[0][1] if len(turns[0]) >= 2 else ''
    return bool(RETRO_SELF_RE.match(first_txt or ''))


def main() -> int:
    t0 = time.time()
    ap = argparse.ArgumentParser(description='Cross-agent PPTX feedback extractor.')
    ap.add_argument('start', nargs='?', help='YYYY-MM-DD (JST, inclusive)')
    ap.add_argument('end', nargs='?', help='YYYY-MM-DD (JST, inclusive; default today JST)')
    ap.add_argument('--exclude-conv', action='append', default=[], help='Antigravity conversation IDs to exclude')
    ap.add_argument('--min-turns', type=int, default=2, help='Minimum human turns per session (default 2)')
    ap.add_argument('--json-out', default='')
    ap.add_argument('--md-out', default='')
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args()

    if args.selftest:
        return run_selftest()
    if not args.start:
        ap.error('start date YYYY-MM-DD is required unless --selftest is set')

    end_str = args.end or datetime.now(JST).strftime('%Y-%m-%d')
    start_utc = datetime.strptime(args.start, '%Y-%m-%d').replace(tzinfo=JST).astimezone(timezone.utc)
    end_utc = (datetime.strptime(end_str, '%Y-%m-%d').replace(tzinfo=JST) + timedelta(days=1)).astimezone(timezone.utc)
    if end_utc <= start_utc:
        raise SystemExit('終了日が開始日より前です')

    excl = set(args.exclude_conv)
    all_sessions = []
    all_sessions.extend(scan_claude(start_utc, end_utc))
    all_sessions.extend(scan_codex(start_utc, end_utc))
    all_sessions.extend(scan_antigravity(start_utc, end_utc, excl))

    # Keep side-chats even with 1 turn when they contain feedback; otherwise apply --min-turns
    # Always exclude past $pptx-retro / /pptx-retro sessions themselves (R-04)
    all_sessions = [
        s for s in all_sessions
        if not is_retro_self_session(s['turns'])
        and (
            len(s['turns']) >= args.min_turns
            or (s.get('is_side_chat') and any(FEEDBACK_HINT_RE.search(t) for _, t, _ in s['turns']))
        )
    ]

    scored = []
    for s in all_sessions:
        fb = sum(
            1 for i, (_, txt, _) in enumerate(s['turns'])
            if (i > 0 or s.get('is_side_chat')) and FEEDBACK_HINT_RE.search(txt)
        )
        scored.append((fb, len(s['turns']), s))
    scored.sort(key=lambda x: (-x[0], -x[1]))

    by_agent: dict[str, int] = {}
    total_turns = 0
    total_fb = 0
    for fb, n, s in scored:
        by_agent[s['agent']] = by_agent.get(s['agent'], 0) + 1
        total_turns += n
        total_fb += fb

    print(f'Done in {time.time() - t0:.2f}s | Window: {args.start} .. {end_str} (JST)')
    print(f'Matched sessions (turns>={args.min_turns} or side-chat fb): {len(scored)} ({by_agent})')
    print(f'Total human turns: {total_turns}, follow-up/side-chat feedback turns: {total_fb}')

    for fb, n, s in scored[:25]:
        dt0 = s['turns'][0][0].strftime('%Y-%m-%d')
        snip = ' '.join(s['turns'][0][1].split())[:65]
        side_mark = ' [side]' if s.get('is_side_chat') else ''
        print(f'  [{s["agent"]:11}] {dt0} {s["sid"]}{side_mark} turns={n:2d} fb={fb:2d} pptx={len(s["pptx_files"])} | {snip}')

    if args.json_out:
        out_data = [
            {
                'agent': s['agent'],
                'sid': s['sid'],
                'cwd': s['cwd'],
                'is_side_chat': bool(s.get('is_side_chat')),
                'pptx_files': s['pptx_files'],
                'turn_count': n,
                'feedback_count': fb,
                'turns': [
                    {
                        'ts': ts.isoformat(),
                        'text': txt,
                        'images': imgs,
                        'is_fb': ((i > 0 or bool(s.get('is_side_chat'))) and bool(FEEDBACK_HINT_RE.search(txt))),
                    }
                    for i, (ts, txt, imgs) in enumerate(s['turns'])
                ],
            }
            for fb, n, s in scored
        ]
        os.makedirs(os.path.dirname(os.path.abspath(args.json_out)), exist_ok=True)
        with open(args.json_out, 'w', encoding='utf-8') as f:
            json.dump(out_data, f, ensure_ascii=False, indent=2)

    if args.md_out:
        lines = [
            f'# PPTX / 資料作成セッション抽出 ({args.start} 〜 {end_str} JST)',
            f'- 対象セッション: {len(scored)} 件 ({by_agent}) / 総本人発言: {total_turns} / 修正指摘系: {total_fb}\n',
        ]
        for fb, n, s in scored:
            dt0 = s['turns'][0][0].strftime('%Y-%m-%d %H:%M')
            side_mark = ' [side-chat]' if s.get('is_side_chat') else ''
            lines.append(f'## [{s["agent"]}] {dt0} `{s["sid"]}`{side_mark} ({os.path.basename(s["cwd"]) or s["cwd"]}) — turns:{n}, fb:{fb}')
            if s['pptx_files']:
                lines.append(f'- PPTX: {", ".join(s["pptx_files"][:6])}')
            for i, (ts, txt, imgs) in enumerate(s['turns']):
                is_fb = (i > 0 or s.get('is_side_chat')) and bool(FEEDBACK_HINT_RE.search(txt))
                base_tag = 'Initial' if (i == 0 and not s.get('is_side_chat')) else ('FB' if is_fb else 'Msg')
                tag = f'{base_tag}+IMG' if imgs else base_tag
                snip = ' '.join(txt.split())[:450]
                lines.append(f'- `{ts.strftime("%m/%d %H:%M")}` **[{tag}]** {snip}')
                for img in imgs:
                    lines.append(f'  - image: `{img}`')
            lines.append('')
        os.makedirs(os.path.dirname(os.path.abspath(args.md_out)), exist_ok=True)
        with open(args.md_out, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines))

    return 0


if __name__ == '__main__':
    raise SystemExit(main())
