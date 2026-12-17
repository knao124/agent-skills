---
name: skill-evolve
description: Use this skill when iteratively evolving, hardening, or upgrading one or more Agent Skills through a closed-loop benchmark and independent adversarial evaluation cycle — e.g., "スキルを自律ループで進化させたい", "独立レビューと複数案件ベンチマークでPASSまで磨いて", or "run a closed-loop skill evolution with generalization tests and ship-gate verification". Orchestrates Anchor -> Cross-Domain Generalization -> Synthetic Edge benchmarks, fresh read-only child-session adversarial grading (never self-grading), two-loop defect promotion into mechanical gates/tests, ledger-enforced exit gates, and hygiene-scanned PR shipping. Do not use for mining past session logs retrospectively (use ssot-retro / pptx-retro), coordinating GitHub sub-issues (use issue-commander), short multi-turn text consultations (use codex-consult), or one-off normal skill execution.
license: MIT
---

# skill-evolve: ベンチマーク駆動・独立敵対評価によるスキル自律進化ループ

任意の Agent Skill（単一スキル／複数連携スキル群）を、**実データによる 3 層ベンチマーク** と **独立・読み取り専用の子セッション敵対評価** の閉ループで反復改善し、欠陥を機械ゲート・回帰テストへ昇格させながら、過学習と機密混入を防いで無条件 `PASS` まで仕上げるメタスキル。

## 適用境界（他スキルとの使い分け）

| スキル | 目的 | `skill-evolve` との違い |
|---|---|---|
| `skill-evolve` | **能動的なスキル進化ループ**（実装→ベンチマーク生成→独立子セッション敵対評価→機械ゲート昇格→汎化検証→出荷） | 本スキル。台帳と終了ゲートで `PASS` まで回す |
| `ssot-retro` / `pptx-retro` | **過去セッションログの受動的振り返り**（ユーザー指摘の抽出・匿名化・改善候補提案） | ログ発掘が主目的。ベンチマーク再生成や独立敵対採点ループは行わない |
| `issue-commander` | **GitHub 親イシューの並行開発司令塔**（サブイシュー単位のスレッド分担） | 機能開発の進行管理。スキル品質ルーブリックや汎化ゲートは持たない |
| `codex-consult` | **短期のテキスト壁打ち**（設計・レビューの 2〜3 往復相談） | テキスト助言のみ。成果物再生成・PNG 目視検査・台帳ゲートを伴わない |

単発バグ修正や通常のスキル実行にも本スキルは使わない。

## 設計原則（厳守）

1. **自己採点の禁止（Never Self-Grade）**：実装・生成を行ったセッション（Builder）は絶対に合格判定しない。毎回 **新規・読み取り専用の独立子セッション** に敵対評価を委譲する（`self`/`builder`/`author`/`parent`/`same` トークンを含む複合 `reviewer_id` も台帳が機械拒否する）。
2. **元データ保護と隔離出力**：ベンチマーク対象の既存案件フォルダは **読み取り専用** とし、生成物は必ず隔離された新規出力先（例：`work/evolve/<case>/run_<n>/`）へ出す。
3. **二層ループ昇格則（Two-Loop Promotion）**：根本原因がスキル側にある欠陥をベンチマーク案件側だけパッチして終わらせない。必ず抽象スキル側を直し、強制力ラダーの上位へ昇格させる。
4. **0-WARN Lint 盲信の禁止**：スライド・図表・UI・Web など視覚成果物を含むスキルは、自動 lint が 0 WARN でも **PNG レンダリング目視検査** を必須とする。
5. **機密・過学習のゼロ許容**：汎用スキル・テスト・ドキュメントへ実案件の社名・人名・実数値・ローカル絶対パスを一切持ち込まない。出荷前に `hygiene-scan` で機械検査する。

## 6 フェーズ実行プロトコル

台帳 CLI は本スキル同梱の `scripts/evolve_ledger.py`（パス例：`skills/skill-evolve/scripts/evolve_ledger.py`）を使用する。

### Phase 1: Plan & Scope（計画・台帳初期化）

1. 対象スキル群・成功条件・3 層ベンチマーク構成を定義する（詳細基準は [references/rubric-and-gates.md](references/rubric-and-gates.md)）：
   - **Tier 1: Anchor Case**（基準となる代表ケース 1 件。例：`Case A (Anchor)`）
   - **Tier 2: Cross-Domain Generalization Suite**（構造・業種・入力形式が対照的な実ケース **2 件以上**。例：`Case B (Non-Listed Manufacturing)`、`Case C (Multi-Store Service)`。元データは読み取り専用、出力は隔離ディレクトリ）
   - **Tier 3: Synthetic Out-of-Domain / Edge Probes**（未知ドメイン・極端入力・不正スキーマ等を検証する合成プローブ）
2. 5 評価軸（既定 5 軸またはカスタム `--axis`）・最大ラウンド数（既定 `5`）・汎化移行平均点閾値（既定 `7.5`）・最低汎化ケース数（`--min-generalization-cases` 既定 `2`、単一ドメイン専用スキルに限り明示的に `0` を指定可）を確定し、台帳を初期化する（既存 `--state` の上書きは `--force` 未指定時に fail-closed で拒否される）：

```bash
python3 skills/skill-evolve/scripts/evolve_ledger.py init \
  --state work/evolve/ledger.json \
  --skill <target-skill-1> --skill <target-skill-2> \
  --anchor "Case A (Anchor)" \
  --generalization "Case B (Non-Listed Manufacturing)" \
  --generalization "Case C (Multi-Store Service)" \
  --max-rounds 5 --anchor-min-avg 7.5 --min-generalization-cases 2
```

### Phase 2: Implement & Benchmark（Builder 実装・ベンチマーク生成）

1. 対象スキル（`SKILL.md` / `references/` / `scripts/` / `assets/` / `tests/`）を改修する。複数モジュールにまたがる場合は `/swarm` 等で **ファイル所有権が重複しない** 並列担当を切り、共有スクリプトは決定論的に同期（SHA-256 一致確認）する。
2. 改修済みスキルパイプラインを通して対象ベンチマークの成果物をクリーン生成し、全自動テスト・バリデータを通す。

### Phase 3: Independent Adversarial Child-Session Evaluation（独立敵対評価）

[references/evaluator-brief-template.md](references/evaluator-brief-template.md) のテンプレートを使い、**新規・読み取り専用の独立子セッション** を起動して評価を依頼する：

- **T3 Code 環境**：`orchestrator_capabilities` で利用可能プロバイダ／モデルを確認後、`delegate_task` で独立子セッションを起動する（大規模案件では子セッション内で 3 役割の読み取り専用 critic worker を並列化してもよい）。
- **T3 Code 以外の環境**：ファイル書き込み権限を与えない独立 reviewer サブエージェントまたは新規別スレッドを起動する。

評価者に次の **5 つの必須検査** を課す：
1. 全自動テスト・スキーマ検証・バリデータ実行
2. `/tmp` 上での動的バイパス実証プローブ（機械ゲートを悪意ある入力で突破できないか検証）
3. 視覚成果物（PPTX / PDF / UI / Web）がある場合の **必須 PNG 目視検査**
4. 一次資料に対する事実・数値整合のスポット確認
5. 過学習および機密情報漏洩の衛生監査

評価結果 JSON（5 軸スコア `0..10`・`verdict`・`findings` [`P0`/`P1`/`P2`, `scope: "skill"|"case"`, 任意推奨 `promoted_to`]・前回 P0/P1 全件の `dispositions` [`FIXED`/`PARTIAL`/`STILL_OPEN`]）を受領し、台帳へ記録する（自己評価系 ID・未解消 P0/P1 付き `PASS`・`max_rounds` 超過は CLI が fail-closed で拒否する；ユーザー承認後の追加ラウンドのみ `--allow-over-max` を明示する）：

```bash
python3 skills/skill-evolve/scripts/evolve_ledger.py record-round \
  --state work/evolve/ledger.json \
  --input work/evolve/round_1.json
```

### Phase 4: Two-Loop Promotion Rule（二層ループ昇格）

受領した `findings` を帰属別に切り分け、評価ラウンド本体は不変のまま維持する：
- **`[Abstract Skill Fix]`（`scope: "skill"`）**：根本原因がスキル仕様・スクリプト・テンプレートにあるもの。案件側の一時回避で済ませず、次の **強制力ラダー** の可能な限り上位へ昇格させる：
  `doc`（文章ルール明確化） → `gate` / `lint`（機械ゲート・スキーマ・linter 検査） → `test`（負の敵対回帰テスト＋正の対照テスト） → `parity`（共有スクリプト SHA-256 一致検査）
- 実際の昇格処置は Builder が `record-promotion` で台帳トップレベルへ記録する（`render-summary` に反映される）：

```bash
python3 skills/skill-evolve/scripts/evolve_ledger.py record-promotion \
  --state work/evolve/ledger.json \
  --finding <finding-id> --promoted-to <gate|lint|test|doc|parity|none> \
  --note "<追加したゲート・テスト・対策の要約>"
```

- **`[Benchmark Case Fix]`（`scope: "case"`）**：ベンチマーク固有データ・入力整備のみに起因するもの。隔離出力側のみ修正する。

### Phase 5: Phase Progression & Exit Gates（段階拡張と終了ゲート）

1. **Anchor 収束 → Generalization 拡張ゲート**：Anchor Case で反復し、次のゲートが exit `0`（0 P0・`verdict != "FAIL"`・`visual_check in {"pass", "na"}`・テスト／衛生／read-only 通過・平均 `>= anchor_min_avg`）になるまで汎化スイートへ広げない：

```bash
python3 skills/skill-evolve/scripts/evolve_ledger.py check-gate \
  --state work/evolve/ledger.json --target generalization
```

2. **Generalization Suite + Synthetic Edge Probes**：対照ドメイン 2 件以上と合成エッジプローブを実行し、見つかった汎化欠陥を過学習なしで汎用スキルへ還流して再評価する。
3. **出荷ゲート（Unconditional `PASS`）**：全構成ケース（Anchor + 最低要件を満たす全 Generalization Case）を網羅し、平均スコア `>= anchor_min_avg`・0 P0 / 0 P1・過去 P0/P1 全件 `FIXED` で次が exit `0` になれば完了：

```bash
python3 skills/skill-evolve/scripts/evolve_ledger.py check-gate \
  --state work/evolve/ledger.json --target ship
```

4. **打ち切り条件**：`max-rounds`（既定 5）到達、または改善幅が収穫逓減プラトーに達した場合は自動継続せず、残存課題とトレードオフをユーザーへ明示して判断を仰ぐ（追加継続が承認された場合のみ `record-round --allow-over-max` を使う）。

### Phase 6: Safe Shipping & Handover（安全な出荷・同期・引き継ぎ）

1. 機密・過学習の最終スキャンとリポジトリ全体の検証を実行する（`--builtin-patterns` はドメイン非依存のパス・秘密鍵のみを検査するため、案件名・社名・業界固有語句は必ず `--terms-file` / `--term` へ渡す）：

```bash
python3 skills/skill-evolve/scripts/evolve_ledger.py hygiene-scan \
  --paths skills/<target-skill> tests \
  --terms-file work/evolve/forbidden_terms.txt \
  --git-diff main --repo . --builtin-patterns
python3 skills/skill-evolve/scripts/evolve_ledger.py --selftest
```

2. リポジトリ固有の検証コマンド（例：`scripts/test-all.sh`、`scripts/validate-skills.sh`）をすべて通す。
3. **feature ブランチ** でクリーンにコミットし PR を作成する（**マージはユーザーが明示的に指示した場合のみ**）。
4. ローカルの各エージェント環境へ同期する（例：`scripts/sync-skills.sh`）。
5. 進捗と Before/After の定量推移をレポート化する（必要に応じ差分 PPTX デッキの元原稿としても利用可能）：

```bash
python3 skills/skill-evolve/scripts/evolve_ledger.py render-summary \
  --state work/evolve/ledger.json --out work/evolve/summary.md
```

## リファレンス

- 独立子セッション評価ブリーフ雛形・JSON 出力スキーマ：[references/evaluator-brief-template.md](references/evaluator-brief-template.md)
- 5 軸採点ルーブリック・ゲート条件・二層昇格ラダー：[references/rubric-and-gates.md](references/rubric-and-gates.md)
