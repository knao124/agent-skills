# Scoring Rubric, Promotion Ladder & Exit Gates

このリファレンスは、`skill-evolve` で用いる **5 軸採点ルーブリック**、**3 層ベンチマーク設計基準**、**二層ループ昇格ラダー**、および **`evolve_ledger.py` が強制するゲート条件** を定義する。

---

## 1. 既定 5 評価軸と 0〜10 アンカールーブリック

`evolve_ledger.py init` で `--axis` を省略した場合、以下の 5 軸が既定設定される（対象スキル固有の観点が必要な場合のみ `--axis` で上書きし、同一ループ内では軸集合を変更しない）。

| 評価軸（正確なキー名） | `9.0 – 10.0`（出荷水準） | `7.5 – 8.9`（良好・軽微修正のみ） | `5.0 – 7.4`（要改善） | `0.0 – 4.9`（重大欠陥） |
|---|---|---|---|---|
| `Output Quality & Structure` | 論理・構造・一次根拠整合が破綻なく、欠落・重複・矛盾ゼロ | 主要構造は健全だが軽微な表現揺れや小粒な情報不足あり | 構成の抜け漏れ、未定義略語、根拠紐付け不足が散見 | 出力破綻、事実捏造、必須セクション欠落 |
| `Reproducibility & Gate Rigor` | 全ゲートが fail-closed で動作し、動的 `/tmp` バイパス試行を全件阻止、共有スクリプト一致 | 主要ゲートは機能するが周辺エッジケースで 1〜2 件すり抜け余地あり | ルールが文章止まりで機械検査が不足、再実行で出力が揺れる | テスト失敗、ゲート未実装、または自明な不正入力を通過 |
| `Cross-Domain Versatility` | Anchor＋対照 2 案件以上＋合成エッジで過学習なく同品質を再現 | 2 案件では機能するが 3 案件目や未知ドメインで手動補正が要る | 特定業種・特定形式への暗黙依存が残り他案件で品質低下 | Anchor 専用に過学習し別ドメインで破綻 |
| `Visual / UX / Readability` | PNG 目視検査で重なり・切れ・潰れゼロ、情報階層・導線が明快（非視覚スキルは CLI/Markdown 可読性で評価） | 視覚・可読性はおおむね良好だが高密度ページに軽微な詰まりあり | 0-WARN lint でも目視ではみ出し・重なり・視認性低下を確認 | 読解不能な崩れ、壊れたリンク、または必須目視検査未実施 |
| `End-to-End Pipeline Coherence` | 単一コマンド／明確手順で初期入力から最終成果物・検証まで一貫し、工程間ドリフトゼロ | 概ね一貫するが一部手動ステップや中間ファイル不整合が残る | 工程間でスキーマ・用語・スクリプト版が乖離 | パイプライン完走不可、または手順どおりに再現不能 |

---

## 2. 重要度（Severity）・帰属（Scope）・処置（Disposition）

### 重要度定義
- **`P0`（Blocker）**：データ破壊、事実捏造、セキュリティ／機密漏洩、自動テスト失敗、必須機械ゲートのバイパス成功、パイプライン完走不能、重大な視覚崩壊。**1 件でも残れば `generalization` / `ship` ともに不可**。
- **`P1`（Significant Defect）**：再現性の高い品質欠陥、過学習兆候、PNG 目視で見つかった文字重なり・クリップ、汎化ケースでの構造破綻、未対応の境界条件。**1 件でも残れば `ship`（無条件 `PASS`）不可**。
- **`P2`（Minor Polish）**：軽微な体裁・語調・余白微調整・非致命的改善提案。`PASS` のブロッカーにはしないが、次期改善候補として記録する。

### 帰属タグ（`scope`）
- **`scope: "skill"`（`[Abstract Skill Fix]`）**：スキル本文・テンプレート・スクリプト・スキーマ・テスト側の汎用欠陥。必ず汎用スキル側を改修し、二層昇格ラダーへ載せる。
- **`scope: "case"`（`[Benchmark Case Fix]`）**：ベンチマーク用入力整備や個別ケース固有設定のミス。汎用スキルへ過学習させず隔離出力側のみ直す。

### 過去指摘の処置（`dispositions`）
Round 2 以降、評価者は **直前ラウンドの全 P0/P1** および **それ以前から持ち越した `PARTIAL` / `STILL_OPEN` の全 P0/P1** に対して、次のいずれかを必ず明示する（未記載＝サイレントドロップ、未知 ID、空白トリム後の重複キーはすべて `evolve_ledger.py` がエラーで拒否する）：
- `FIXED`：実テスト・プローブ・目視で完全解消を確認
- `PARTIAL`：一部のみ改善したが再発条件または周辺エッジが残存（次ラウンドへ自動持ち越し）
- `STILL_OPEN`：未修正または修正が空振り（次ラウンドへ自動持ち越し）

---

## 3. 二層ループ昇格ラダー（Two-Loop Promotion Ladder）

評価者が Phase 3 で記録する `findings[].promoted_to` は **任意の推奨昇格先**（未指定時は `"none"`）であり、記録済みの評価ラウンド自体は **不変（immutable）** とする。
Phase 4 で Builder が実際に修正・昇格を完了したら、評価ラウンドを書き換えず **`record-promotion`** で実績を記録する：

```bash
python3 skills/skill-evolve/scripts/evolve_ledger.py record-promotion \
  --state work/evolve/ledger.json \
  --finding <finding-id> \
  --promoted-to <gate|lint|test|doc|parity|none> \
  --note "<追加した検査・回帰テスト・同期の内容>"
```

記録された実績は台帳のトップレベル `promotions` に保持され、`render-summary` に表示される。

| 昇格段階 | `--promoted-to` 値 | 内容 | 昇格判断の目安 |
|---|---|---|---|
| Level 0 | `none` | 未昇格（ケース固有修正など） | Phase 4 では `scope: "case"` のみ許容（Phase 3 評価者 JSON の未推奨既定値としても使用） |
| Level 1 | `doc` | `SKILL.md` / `references/` のルール・例示明確化 | 機械判定不能な判断指針・対話手順 |
| Level 2 | `gate` / `lint` | スキーマ検証・契約ゲート・linter ルール追加（例：PDF bbox 重なり検査、必須キー検証） | 同一入力に対し決定論的に NG 判定できる全欠陥 |
| Level 3 | `test` | **負の敵対回帰テスト**（修正前なら落ちるバイパス入力）＋**正の対照テスト**の追加 | Level 2 で追加した全ゲート・修正した全 P0/P1 |
| Level 4 | `parity` | 複数スキル間の共有スクリプト SHA-256 一致検査・統合 CI フック追加 | 複数スキルが共有スクリプト・共通契約を持つ場合 |

> **原則**：「ルールに書いてあったのに破られた」`scope: "skill"` 欠陥は `doc` の言い換えだけで終わらせず、必ず `gate` / `lint` ＋ `test` へ昇格させる。

---

## 4. 3 層ベンチマーク設計マトリクス

| Tier | 名称 | 件数目安 | 設計要件 |
|---|---|---|---|
| Tier 1 | **Anchor Case** | 1 件 | スキルの主要機能をフル exercised する基準ケース（例：`Case A (Anchor)`）。初期収束と回帰基準に使う |
| Tier 2 | **Cross-Domain Generalization Suite** | **2 件以上**（既定 `--min-generalization-cases 2`） | 業種・組織形態・入力ファイル構造・データ密度が Anchor と明確に対照的な実ケース（例：`Case B (Non-Listed Manufacturing)`、`Case C (Multi-Store Service)`）。**元フォルダは読み取り専用**、出力は隔離された新規ディレクトリへ生成 |
| Tier 3 | **Synthetic Out-of-Domain / Edge Probes** | 2〜5 本 | 未知ドメイン・極端に薄い／厚い入力・不正 YAML/JSON・欠損フィールド・境界長テキスト等を `/tmp` で流す合成プローブ |

---

## 5. `evolve_ledger.py` が強制する不変条件とゲート基準

### 共通の不変条件（Fail-Closed）
- **`init` の上書き保護**：`--state` が既に存在する場合は `--force` なしでの初期化を拒否する。
- **`--min-generalization-cases`**：既定 `2`（`>= 0`）。単一ドメイン専用スキルに限り明示的に `0` を設定できる。
- **`reviewer_id` トークン検査**：`reviewer_id` を非英数字でトークン分割し、`self` / `builder` / `author` / `parent` / `same` のいずれかを含む複合 ID（例：`self-review`, `builder_agent`, `parent-session`）もすべて拒否する。
- **`max_rounds` 強制**：`round > max_rounds` の `record-round` は拒否する。ユーザー承認を得た追加継続時のみ `--allow-over-max` を明示指定する。
- **改ざん台帳の拒否**：`state.json` 読み込み時に全ラウンド・スコア・不変条件を再検証し、改ざん・破損があれば exit `2` で fail-closed 停止する。

### A. Generalization 移行ゲート（`check-gate --target generalization`）
以下を **すべて** 満たすときのみ `allowed: true`（exit `0`）：
1. 最低 1 ラウンド記録済み（`len(rounds) >= 1`）
2. 最新ラウンドに `P0` 指摘が `0` 件（かつ過去 P0 の未解消持ち越しが `0` 件）
3. 最新ラウンドの `verdict != "FAIL"`
4. `read_only_verified == true`、`tests_passed == true`、`visual_check in {"pass", "na"}`、`hygiene_clean == true`
5. `anchor_case` が最新ラウンドの `cases_evaluated` に含まれている
6. `avg_score >= anchor_min_avg`（既定 `7.5`）

### B. 出荷ゲート（`check-gate --target ship` — 無条件 `PASS`）
以下を **すべて** 満たすときのみ `allowed: true`（exit `0`）：
1. 最低 1 ラウンド記録済み
2. 最新ラウンドの `verdict == "PASS"`
3. 最新ラウンドに `P0` が `0` 件 かつ `P1` が `0` 件
4. 過去の全 P0/P1 の処置がすべて `"FIXED"`（持ち越し未解消ゼロ）
5. `read_only_verified == true`、`tests_passed == true`、`visual_check in {"pass", "na"}`、`hygiene_clean == true`
6. `avg_score >= anchor_min_avg`
7. `len(generalization_cases) >= min_generalization_cases`（既定 `2`）
8. `anchor_case` **および** `generalization_cases` に登録された **全ケース** が最新ラウンドの `cases_evaluated` に含まれている

### C. 上限到達・収穫逓減時の打ち切りルール
- `round >= max_rounds`（既定 `5`）に到達した場合、または直近 2 ラウンド連続で平均スコア改善が `< 0.2` かつ残存 P1 が構造的トレードオフ（例：速度 vs 厳格度）である場合は、無制限にループを回さず停止する。
- 停止時は `render-summary` で推移表を出力し、残存 P1・原因・選択肢をユーザーへ提示して判断（要件緩和／追加ラウンド承認の上で `--allow-over-max` 継続／別アプローチ切替）を仰ぐ。

---

## 6. 過学習・機密情報衛生チェックリスト

出荷前に必ず `hygiene-scan` を実行し、`clean: true`（exit `0`）を確認する：

```bash
python3 skills/skill-evolve/scripts/evolve_ledger.py hygiene-scan \
  --paths skills/<target-skill> tests \
  --terms-file work/evolve/forbidden_terms.txt \
  --git-diff main --repo . --builtin-patterns
```

確認観点：
- **`--builtin-patterns`（ドメイン非依存のみ）**：ローカルホームパス（Unix `/Users/<user>/`・`/home/<user>/`、Windows `C:\Users\<user>\` 大小文字非区別）、AWS キー（`AKIA...`）、GitHub トークン（`gh[pousr]_...` / `github_pat_...`）、OpenAI / Anthropic API キー（`sk-...`）、PEM 秘密鍵ヘッダ（`-----BEGIN ... PRIVATE KEY-----`）のみを汎用検査する。他ドメインで誤検知を起こす業界固有語句は含めない。
- **`--terms-file` / `--term`（案件・領域固有の禁止語）**：実案件の社名・ブランド名・担当者名・プロジェクトコード・実数値・特定ドメイン固有のバイアス語句（例：特定業界・取引立場に偏った表現）は、必ず `--terms-file` または `--term` で明示指定して検査する。
- **`--git-diff` の検査範囲**：単一リファレンス指定時は tracked な追加行に加えて untracked（未追跡かつ非 ignore）ファイルも検査する。`-` で始まるフラグ様文字列は fail-closed で拒否される。
- **過学習ゼロ**：特定ベンチマークのファイル名・章立て・固有略語に依存した分岐コードやプロンプト記述が存在しないこと。
