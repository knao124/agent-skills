---
name: pptx-retro
description: Use this skill when reviewing past PowerPoint (.pptx), investment-committee, or report-creation sessions across Claude Code, Codex, and Antigravity to extract human feedback, abstract recurring critiques into reusable rules or lint checks, classify them into generic (agent-skills) vs company-specific repositories, and update the local improvement ledger. Do not use for creating a new PPTX deck (use pptx-craft instead).
license: MIT
---

# pptx-retro: PPTX 作成の指摘ログ抽出・ルール抽象化・自己改善ループ

複数社・複数フォルダ横断で行った PPTX 資料作成セッション（Claude Code / Codex / Antigravity）から **ユーザー自身の修正指示・ダメ出し** を抽出し、機密情報を完全に脱色したうえで **3 層 × 2 スコープ** に分類・提案し、ルールと機械検査（`pptx_lint.py`）を継続的に育てる振り返りスキル。

## 設計原則

1. **提案止まり（承認前にリポジトリを書き換えない）**：抽出・抽象化・分類・既存照合まで行い、ユーザーが採否を決めた候補だけを反映する。
2. **機密情報の完全隔離**：
   - 生の抽出ログ・案件名付き数値・ダメ出しスライドの PNG 画像（`bad-slide-cases/`）は **ローカル専用ディレクトリ `~/.config/pptx-retro/`** のみに置き、GitHub には一切置かない。
   - リポジトリ（`knao124/agent-skills` や会社専用リポジトリ）へ反映するルール本文・コメント・テストデータには、実案件の社名・人名・実数値・機密 URL を絶対に含めない。
3. **一次情報で裏取りする**：提案前に必ず現行の `pptx-craft`（`references/`・`scripts/pptx_lint.py`）および会社専用リポジトリを grep し、「未記載」か「書いてあるのに破られた（強制力不足→層 1 昇格や表現強化が必要）」かを区別する。
4. **効き目を台帳で追う**：`~/.config/pptx-retro/improvement-ledger.md` に 1 資料あたりの指摘回数・再発件数・ルール判定（`残す` / `戻す候補` / `判定不能`）を記録し、肥大化・空文化したルールを削る。

## 3 層 × 2 スコープ分類マトリクス

判断軸は「この指摘を次回以降、自分以外（AI）が再現できるか」と「全社汎用か、特定会社固有か」。

| 区分 | 内容 | 反映先 |
|---|---|---|
| **層 1：機械検査（汎用）** | 同じ入力に必ず同じ判定が出せる欠陥（文字過密・残骸語・配色・符号・はみ出し・敬称） | `knao124/agent-skills/skills/pptx-craft/scripts/pptx_lint.py` |
| **層 2：チェックリスト/観点（汎用）** | 全社・全資料種別で再現できる構成・論理・日本語・図表・工程の原則 | `knao124/agent-skills/skills/pptx-craft/SKILL.md` または `references/` |
| **層 2：チェックリスト/観点（会社専用）** | 特定会社固有の章立て・テンプレート・財務指標・IR/社外語彙（例：トライアイズの投資委員会規約） | `~/.config/pptx-retro/config.json` に登録された会社専用リポジトリ（例：`triis-dev/smart-company-ai`） |
| **層 3：案件固有の判断** | 今回の相手・案件条件・一回限りの経営判断 | **焼かない**（明示的に除外リストへ残す） |

## 手順（7 ステップ）

### Step 1: 個人設定と対象期間の確認

1. `~/.config/pptx-retro/config.json` を読む（無ければ作成を提案する）。
2. 対象期間（JST）を決める：引数指定があればそれを使い、省略時は「前回の振り返り日（`improvement-ledger.md` の最新日付）の翌日〜今日」、初回は「直近 14 日または 30 日」とする。

### Step 2: 3 エージェント横断で指摘ログを抽出する

cwd で絞らず、ローカルの Claude Code / Codex / Antigravity ログを横断抽出する。

```bash
python3 scripts/extract_pptx_feedback.py <開始 YYYY-MM-DD> <終了 YYYY-MM-DD> \
  --md-out ~/.config/pptx-retro/last_extract.md
```

- 実行中のこのセッション自身は `--exclude-conv <自分のID>` で除外する。
- `extract_pptx_feedback.py` は system-reminder・tool_result・自動化プロンプト・承認評価履歴を自動除外し、T3 Code の `<assistant_citations>` コメント・サイドチャット由来の指摘・画像添付（`[FB+IMG]`＋ローカル画像パス）も抽出する。

### Step 3: 指摘シグナルのクラスタリングと脱色・抽象化

抽出された Markdown を上から精読し、**`[FB+IMG]` / `[Msg+IMG]` が付いた添付スクショも開いて画像上の指摘を確認** したうえで、次のシグナルを束ねる（**2 回以上反復した指摘を最優先**）：
1. **反復する修正指示・ダメ出し**（「主語が不明」「1 枚に詰めすぎ」「slop っぽい」「箇条書きから先に」等）
2. **2 フェーズ運用・2 層スライド構造・図表選定の詰まり**（Phase ①の Atomic 1 事実/1 疑問の粒度崩れ、棚上げ疑問 `open_question` の管理漏れ、`chart-patterns.md` 不適合・3 秒で読めない図表、Phase ②での理解用 PPTX 単純圧縮や引用元 Atomic/Synthesis との数値ズレ、口頭試問を経ない AI 仮置きストーリーの直出し等）
3. **毎回手動で与えている工程指示**（モデル指定・独立レビュー指示・PDF 出力指示など）
4. **実物崩れ・読解不能の指摘**（表とグラフの不一致、図の矢印切れ、PDF 化時のズレ等）
5. **会社固有の語彙・構成・計算式の訂正**

> **連携メモ**：指摘の本質が `ssot/facts.yaml` / `thesis.yaml` のスキーマや口頭試問・第一原理監査の手順にある場合は、`ssot-retro` 側の対象候補として切り分ける。

各束から **社名・個人名・実数値・案件固有の文脈を完全に削除** し、「いつ・どの資料でも成立する 1〜2 文の抽象ルール」に言語化する。

### Step 4: 既存ルールとの一次照合

候補ごとに、`pptx-craft`（`SKILL.md`, `references/`, `scripts/pptx_lint.py`）および `config.json` に登録された会社専用リポジトリを grep して状態を確認する：
- **新規（未記載）**：grep 0 件。新しく追加する候補。
- **既存だが再発（効いていない）**：既に書いてあるのに破られた。表現の曖昧さを直すか、層 2 → 層 1（`pptx_lint.py`）への昇格を提案する。
- **既対応**：期間中にすでに反映済み。再提案しない。

### Step 5: グループ分けして提案を返す

次の 5 グループに分けてユーザーへ提示する：
- **A. 層 1（機械検査 `pptx_lint.py` へ追加）**
- **B. 層 2・汎用（`knao124/agent-skills/skills/pptx-craft/` へ反映）**
- **C. 層 2・会社専用（対象リポジトリと具体パスを明示）**
- **D. 既存ルールの再発・見直し（戻す候補／層 1 昇格候補）**
- **E. 層 3（焼かない：案件固有判断として明示的に除外）**

各候補には「①区分 ②抽象化ルール案 ③根拠（匿名化した傾向・反復回数） ④反映先ファイル ⑤期待効果と誤検知リスク」を添える。

### Step 6: 承認された候補のみを反映する

ユーザーが承認した項目だけを、対象リポジトリの **新規ブランチ** に実装する：
- `pptx_lint.py` を変更した場合は、`python3 scripts/pptx_lint.py --selftest` のパスと、可能なら実 PPTX への誤検知確認を行う。
- 会社専用リポジトリへ反映する際は、機密情報（社名・数値等）が 1 文字も混入していないことを diff で最終検査する。

### Step 7: ローカル改善台帳と回帰ケースを更新する

1. `~/.config/pptx-retro/improvement-ledger.md` に今回の対象期間・対象資料数・平均指摘件数・追加したルールと判定予定日を記録する。
2. 前回以前に追加したルールの再発状況を確認し、`残す`（再発 0 または改善）／`戻す候補`（2 回連続で再発またはノイズ過多）／`判定不能` を更新する。
3. 特に再発を防ぎたい強いダメ出しスライドがあれば、ユーザー確認のうえ PNG と NG 理由を `~/.config/pptx-retro/bad-slide-cases/`（ローカル専用・Git 管理外）へ保存し、次回のルール変更時の回帰テスト資産にする。
