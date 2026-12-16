---
name: ssot-retro
description: Use this skill when reviewing past ssot-craft, SSOT-to-View, oral-exam, or first-principles-audit sessions across Claude Code, Codex, and Antigravity to extract human feedback, workflow friction, and data/logic catches, abstract them into reusable rules, templates, or contract/validator checks, classify them into generic (agent-skills) vs company-specific repositories, and update the local improvement ledger. Do not use for running a live ssot-craft session or creating SSOT files for a new topic (use ssot-craft instead).
license: MIT
---

# ssot-retro: 調査・SSOT × 理解・説明セッションの振り返り抽出・ルール抽象化・自己改善ループ

複数社・複数案件横断で行った調査・口頭試問・資料構成セッション（Claude Code / Codex / Antigravity）から **ユーザー自身の詰まり・口頭試問へのフィードバック・第一原理監査で見抜いたモデル/集計の歪み・ロジックツリー設計や閲覧体験の不備** を抽出し、機密情報を完全に脱色したうえで **3 層 × 2 スコープ** に分類・提案し、現行の 6 スキル契約群（`research-craft` / `ssot-craft` / `understanding-deck` / `storyline-craft` / `explanation-deck` / `pptx-craft`）および旧形式の `facts.yaml` / `thesis.yaml` / `render_views.py` を継続的に育てる振り返りスキル。

## 設計原則

1. **提案止まり（承認前にリポジトリを書き換えない）**：抽出・抽象化・分類・既存照合まで行い、ユーザーが採否を決めた候補だけを反映する。
2. **機密情報の完全隔離**：
   - 生の抽出ログ・案件名付き数値・匿名化前の事例メモ（`case-notes/`）は **ローカル専用ディレクトリ `~/.config/ssot-retro/`** のみに置き、GitHub には一切置かない。
   - リポジトリ（`knao124/agent-skills` や会社専用リポジトリ）へ反映するルール本文・パック・テンプレート・コメント・テストデータには、実案件の社名・人名・実数値・機密 URL を絶対に含めない。
3. **一次情報で裏取りする**：提案前に必ず現行の 6 スキル群（`SKILL.md`、`references/*.schema.yaml`、`assets/packs/`、`scripts/{contract,validate,compose_design,paginate,reconcile,viewer}.py`）および旧 `render_views.py`、会社専用リポジトリを grep し、「未記載」か「書いてあるのに破られた（強制力不足→層 1 の機械ゲート G1〜G7 昇格や対話手順の具体化が必要）」かを区別する。
4. **効き目を台帳で追う**：`~/.config/ssot-retro/improvement-ledger.md` に 1 テーマあたりの `owned_by_human` 達成率・第一原理監査での SSOT 修正件数・機械ゲート（G1〜G7）検出件数・対話上の詰まり件数・ルール判定（`残す` / `戻す候補` / `判定不能`）を記録し、空文化・過重化したルールを削る。

## 3 層 × 2 スコープ分類マトリクス

判断軸は「この発見・改善を次回以降、AI との対話やスクリプトで再現できるか」と「全社汎用か、特定会社・領域固有か」。

| 区分 | 内容 | 反映先 |
|---|---|---|
| **層 1：機械検査・契約・生成（汎用）** | 同じ台帳・入出力に対して毎回機械判定・自動整形できる改善（G1〜G7 ゲート追加、プレースホルダ検出、反証整合、孤立事実検出、N階層ページング・Web ビューア改善、旧 `render_views.py` 検査） | `knao124/agent-skills/skills/{ssot-craft,research-craft,understanding-deck,storyline-craft,explanation-deck}/scripts/{contract,validate,compose_design,paginate,reconcile,viewer,web}.py` |
| **層 2：宣言的パック・スキーマ・対話プロトコル（汎用）** | 全社・全テーマで再現できるドメインパック、事業モデルオーバーレイ、口頭試問の問い方、第一原理監査観点、スキーマ規約、理解用・説明用連携手順 | `knao124/agent-skills/skills/{research-craft,ssot-craft,understanding-deck,storyline-craft,explanation-deck}/SKILL.md`、`references/`、`assets/packs/` |
| **層 2：会社・領域固有オーバーレイ／監査観点（会社専用）** | 特定会社固有のドメイン構成・意思決定フォーマット・業界固有の DD/KPI 監査項目 | `~/.config/ssot-retro/config.json` に登録された会社専用リポジトリ |
| **層 3：案件固有の判断** | 今回の相手・案件条件・一回限りの事業判断 | **焼かない**（明示的に除外リストへ残す） |

## 手順（7 ステップ）

### Step 1: 個人設定と対象期間の確認

1. `~/.config/ssot-retro/config.json` を読む（無ければ [references/local-ledger-format.md](references/local-ledger-format.md) に沿って作成を提案する）。
2. 対象期間（JST）を決める：引数指定があればそれを使い、省略時は「前回の振り返り日（`improvement-ledger.md` の最新日付）の翌日〜今日」、初回は「直近 14 日または 30 日」とする。

### Step 2: 3 エージェント横断でセッションログを抽出する

cwd で絞らず、ローカルの Claude Code / Codex / Antigravity ログを横断抽出する。

```bash
python3 scripts/extract_ssot_feedback.py <開始 YYYY-MM-DD> <終了 YYYY-MM-DD> \
  --md-out ~/.config/ssot-retro/last_extract.md
```

- 実行中のこのセッション自身は `--exclude-conv <自分のID>` で除外する。
- `extract_ssot_feedback.py` は system-reminder・tool_result・自動化プロンプト・過去の `$ssot-retro` 実行セッションを自動除外し、v2.0 の 6 スキル契約群（`research-craft` / `ssot-craft` / `understanding-deck` / `storyline-craft` / `explanation-deck` / `contract.py` / `compose_design.py` / `paginate.py` / `validate.py` / `reconcile.py` / `viewer.py` / G1〜G7）と旧形式（`facts.yaml` / `thesis.yaml` / `render_views.py`）の両方を捕捉する。T3 Code の `<assistant_citations>` インラインツッコミ・サイドチャット由来の指摘・画像添付（`+IMG`）も展開する。
- 発言には `[AUDIT]`（第一原理・数値・根拠・ゲート違反のツッコミ）、`[FB]`（対話ペース・設計構造・暗記・表現・手順への指摘）、`[Msg]` を自動タグ付けする。

### Step 3: シグナルのクラスタリングと脱色・抽象化

抽出された Markdown を上から精読し、`+IMG` が付いた添付画像も必要に応じ確認したうえで、次の 4 シグナルを束ねる（**2 回以上反復したパターン、または重大なモデル歪み・設計破綻を見抜いた第一原理ツッコミを最優先**）：

1. **第一原理監査で見抜いた AI / モデル側の歪み**（機械的年換算ノイズ、配賦基準の不一致、根拠データ欠落、二重計上、反証放置など）
2. **設計・口頭試問の進め方への詰まり・改善要望**（構成主体の抜け漏れ、Tier 配分の歪み、1 回の質問数が多すぎる、暗記フックが長すぎる、自分の言葉より AI の教科書フレームが勝ってしまう等）
3. **スキーマ / パック / 機械ゲート（G1〜G7）/ 閲覧版（`tree.html` / `viewer.html` / 理解用・説明用デッキ）の使いにくさ**（足りないフィールド、コンテナ枝や `cross_links` の視認性不足、パックの偏り・過学習など）
4. **会社・領域固有の定型ドメインや監査観点**

> **連携メモ**：スライドの視覚デザイン・レイアウト崩れ・`pptx_lint.py` 検査・図表表現に関する改善は、`pptx-retro` 側へ切り分ける。

各束から **社名・個人名・実数値・案件固有の文脈を完全に削除** し、「いつ・どのテーマでも成立する 1〜2 文の抽象ルール／監査観点／機械検査案」に言語化する。

### Step 4: 既存ルールとの一次照合

候補ごとに、現行の 6 スキル群（`SKILL.md`, `references/`, `scripts/`, `assets/packs/`）および `config.json` に登録された会社専用リポジトリを grep して状態を確認する：
- **新規（未記載）**：grep 0 件。新しく追加する候補。
- **既存だが再発（効いていない）**：既に書いてあるのに破られた。表現の具体化、対話テンプレートへの組み込み、または層 2 → 層 1（`contract.py` / `validate.py` / `compose_design.py` / `paginate.py` / `reconcile.py`）への昇格を提案する。
- **既対応**：期間中にすでに反映済み。再提案しない。

### Step 5: グループ分けして提案を返す

次の 5 グループに分けてユーザーへ提示する：
- **A. 層 1（機械検査・契約・生成スクリプトへ追加）**
- **B. 層 2・汎用（`knao124/agent-skills/skills/` のパック・スキーマ・`SKILL.md` へ反映）**
- **C. 層 2・会社専用（対象リポジトリと具体パスを明示）**
- **D. 既存ルールの再発・見直し（戻す候補／層 1 昇格候補）**
- **E. 層 3（焼かない：案件固有判断として明示的に除外）**

各候補には「1. 区分 / 2. 抽象化ルール案 / 3. 根拠（匿名化した傾向・反復回数） / 4. 反映先ファイル / 5. 期待効果と副作用・過負荷リスク」を添える。

### Step 6: 承認された候補のみを反映する

ユーザーが承認した項目だけを、対象リポジトリの **新規ブランチ** に実装する：
- 6 スキル契約群を変更した場合は、`tests/test_research.py` / `tests/test_v2_gates.py` および共有スクリプト一致チェックを通す。
- 旧 `render_views.py` を変更した場合は、`python3 scripts/render_views.py --selftest` のパスを確認する。
- `agent-skills` を変更した場合は、`scripts/validate-skills.sh --skip-gh`（または全検証）を通し、diff に機密情報（社名・人名・実数値等）が 1 文字も混入していないことを最終検査する。

### Step 7: ローカル改善台帳と匿名化事例メモを更新する

1. `~/.config/ssot-retro/improvement-ledger.md` に今回の対象期間・対象テーマ数・`owned_by_human` 達成率・第一原理監査キャッチ件数・追加したルールと判定予定日を記録する。
2. 前回以前に追加したルールの再発状況を確認し、`残す`（再発 0 または改善）／`戻す候補`（2 回連続で再発または対話ノイズ過多）／`判定不能` を更新する。
3. 今後も回帰確認したい典型的な歪みパターンや詰まり事例があれば、ユーザー確認のうえ `~/.config/ssot-retro/case-notes/`（ローカル専用・Git 管理外）へ保存する。
