# Independent Adversarial Evaluator Brief Template

このリファレンスは、`skill-evolve` Phase 3 で **独立・読み取り専用の子セッション評価者** を起動する際の標準手順・ブリーフ雛形・出力 JSON スキーマ・3 ラウンド完全実行例を定める。

---

## 1. 起動プロトコル（環境別）

### A. T3 Code 環境（推奨）

1. 同一スレッドで初回のみ `orchestrator_capabilities` を呼び、利用可能なプロバイダ・モデルを確認する。
2. `delegate_task` で **新規の独立子セッション** を起動する（Builder セッションの作業文脈を引き継がない）。
3. 大規模スキルや複数ベンチマーク案件を一度に監査する場合は、子セッション内で以下の **3 役割・読み取り専用 critic worker** へ並列分割してもよい：
   - **Critic 1 (`code-gate-auditor`)**：自動テスト・バリデータ・`/tmp` での動的バイパスプローブ・共有スクリプト一致検査
   - **Critic 2 (`visual-ux-critic`)**：成果物の PNG レンダリング目視検査・Web/HTML/UI 表示確認・可読性評価
   - **Critic 3 (`factual-hygiene-auditor`)**：一次資料に対する事実整合スポットチェック・過学習・機密情報衛生監査

### B. T3 Code 以外の環境

- ファイル編集権限を持たない独立 reviewer サブエージェント、または新規スレッドを起動し、本ブリーフ全文を渡す。
- いかなる環境でも `reviewer_id` に `"self"` / `"builder"` / `"author"` / `"parent"` / `"same"` のいずれかのトークンを含む識別子（例：`self-review`, `builder_agent`, `parent-session`）は使用禁止（`evolve_ledger.py record-round` がトークン分割して fail-closed で拒否する）。

---

## 2. 厳格な読み取り専用ルール（Read-Only Invariant）

評価者は次を必ず遵守し、評価終了時に検証したうえで `read_only_verified: true` を返す：

1. リポジトリ配下およびベンチマーク入力・出力フォルダのファイルを **一切作成・編集・削除しない**。
2. 動的バイパス実証プローブや PNG 変換など一時ファイルが必要な作業は、必ず **`/tmp/evolve-probe-r<N>-*`** 配下のみで行う。
3. 評価前後で対象リポジトリの `git status --short`（および必要に応じベンチマーク成果物の SHA-256）に差分が増えていないことを確認する。

---

## 3. 評価ブリーフ雛形（コピー＆穴埋め用）

```markdown
You are an **independent, strictly read-only adversarial evaluator** for Round `<ROUND>` (phase: `<anchor|generalization|final>`) of a `skill-evolve` loop.

## Target Scope
- Target skill(s): `<skill-a>, <skill-b>`
- Repository path: `<repo-root>` (branch/commit: `<branch-or-sha>`)
- Benchmark cases in scope for this round:
  - `<Case A (Anchor)>`: original inputs `<read-only-input-dir>`, generated outputs `<isolated-output-dir>`
  - `<Case B (Non-Listed Manufacturing)>`: original inputs `<read-only-input-dir>`, generated outputs `<isolated-output-dir>`
  - (Add Tier 2 / Tier 3 Synthetic Edge Probes as applicable)
- Evaluation axes (exact keys required in `scores`):
  1. `Output Quality & Structure`
  2. `Reproducibility & Gate Rigor`
  3. `Cross-Domain Versatility`
  4. `Visual / UX / Readability`
  5. `End-to-End Pipeline Coherence`
- Prior-round open P0/P1 findings requiring explicit disposition (`FIXED` | `PARTIAL` | `STILL_OPEN`):
  - `<NONE on Round 1, or list every prior round P0/P1 ID + summary + any carried-forward PARTIAL/STILL_OPEN IDs>`

## Strict Operating Rules
1. **READ-ONLY**: Do NOT modify, create, or delete any file in the repo or benchmark directories. Run all temporary probes or PNG conversions under `/tmp/evolve-probe-r<ROUND>/` only. Verify zero repo/benchmark mutations before setting `read_only_verified: true`.
2. **ADVERSARIAL POSTURE**: Assume hidden defects exist until proven otherwise. Never accept `0 WARN` lint output or builder claims at face value.
3. **MANDATORY 5 CHECKS**:
   - **(a) Automated Tests & Validators**: Run the full skill test suite, schema validators, and shared-script parity checks; record exact pass/fail counts.
   - **(b) Live Empirical Adversarial Bypass Probes (`/tmp`)**: Copy minimal fixtures into `/tmp/evolve-probe-r<ROUND>/` and actively try to slip malformed inputs, missing citations, placeholder strings, layout overflows, or edge-case domain structures past the mechanical gates. Report every bypass that succeeds as a `P0` or `P1` skill finding.
   - **(c) Mandatory Visual PNG Inspection**: If any benchmark output includes PPTX, PDF, charts, HTML, or UI, render representative & high-density pages/views to PNG under `/tmp/evolve-probe-r<ROUND>/png/` and inspect them visually. Set `visual_check` to `"pass"` only after visual inspection confirms zero clipping, overlap, or illegibility (`"fail"` if defects exist; `"na"` ONLY when the skill produces no visual/UI/deck output).
   - **(d) Primary-Source Factual Fidelity Spot-Check**: Sample concrete figures, dates, units, and claims from generated outputs and verify them against primary source inputs. Flag any fabrication, unit mismatch, or silent omission.
   - **(e) Overfitting & Confidentiality Hygiene Audit**: Inspect skill files, tests, and diffs (including running `evolve_ledger.py hygiene-scan --builtin-patterns` plus `--terms-file`/`--term` for any case/domain forbidden terms) to confirm zero hardcoded benchmark-specific logic, zero client/company/person names, zero proprietary numbers, and zero local home-directory paths.

## Required Output
Return a concise executive critique AND a strict JSON object matching the schema below (write only to stdout or `/tmp/evolve-probe-r<ROUND>/round_<ROUND>.json`; Builder will ingest it into `evolve_ledger.py record-round`).
- Tag every finding with `severity` (`P0` | `P1` | `P2`), `scope` (`"skill"` for `[Abstract Skill Fix]` vs `"case"` for `[Benchmark Case Fix]`), unique `id` (e.g. `R1-P0-1`, `R2-P1-3`), and optional suggested `promoted_to` (`"gate"|"lint"|"test"|"doc"|"parity"|"none"`). Actual post-fix promotions are recorded separately by the Builder in Phase 4 via `record-promotion`.
- Account for **every** prior open `P0`/`P1` ID in `dispositions` (no duplicate keys after trimming) — never drop an ID silently.
- Emit `"verdict": "PASS"` ONLY when there are 0 `P0`, 0 `P1`, all prior P0/P1 dispositions are `"FIXED"`, `read_only_verified` is `true`, `tests_passed` is `true`, `visual_check` is `"pass"` or `"na"`, and `hygiene_clean` is `true`.
```

---

## 4. `record-round` 入力 JSON スキーマ

`python3 skills/skill-evolve/scripts/evolve_ledger.py record-round --state <ledger.json> --input <round.json> [--allow-over-max]` が要求する厳格スキーマ：

| フィールド | 型・制約 | 説明 |
|---|---|---|
| `round` | `int`（`1, 2, 3, ...` 厳密連番、`<= max_rounds`） | 欠番・上書き不可。`max_rounds` 超過はユーザー承認後に `--allow-over-max` 明示時のみ許可 |
| `phase` | `"anchor" \| "generalization" \| "final"` | 現在の進化フェーズ |
| `reviewer_id` | 非空 `str` | 独立評価者識別子（非英数字区切りトークンに `self`, `builder`, `author`, `parent`, `same` を含む ID はすべて拒否） |
| `read_only_verified` | `bool` | 評価者がリポジトリ・元データを改変していないことを確認済みか |
| `cases_evaluated` | 非空 `list[str]`（重複不可） | このラウンドで実査したベンチマークケース名一覧 |
| `scores` | `dict[str, float]`（`0.0..10.0`、`bool`/`NaN`/`Inf` 不可） | `init` で登録した全評価軸とキー集合が完全一致すること |
| `tests_passed` | `bool` | 全自動テスト・バリデータが通過したか |
| `visual_check` | `"pass" \| "fail" \| "na"` | 視覚 PNG 目視検査の結果（非視覚スキルのみ `"na"`） |
| `hygiene_clean` | `bool` | 過学習・機密情報スキャンがクリアか |
| `verdict` | `"PASS" \| "NEEDS_IMPROVEMENT" \| "FAIL"` | 総合判定（未解消 P0/P1 や検査失敗がある場合の `PASS` は拒否） |
| `findings` | `list[dict]` | 各要素：`id`（全ラウンド通して一意）, `severity` (`"P0"\|"P1"\|"P2"`), `scope` (`"skill"\|"case"`), `summary`, 任意推奨 `promoted_to` (`"gate"\|"lint"\|"test"\|"doc"\|"parity"\|"none"`, 既定 `"none"`) |
| `dispositions` | `dict[str, str]` | Round 1 は `{}` 可。Round 2 以降は直前ラウンドの全 P0/P1 および持ち越し中の `PARTIAL`/`STILL_OPEN` P0/P1 全 ID をキーとし、値を `"FIXED" \| "PARTIAL" \| "STILL_OPEN"` とする（未知 ID・前後空白除去後の重複キーは拒否） |

---

## 5. 契約準拠の 3 ラウンド完全実行例（R1 → R2 → R3）

以下の 3 ラウンドは、`init`（`--anchor "Case A (Anchor)" --generalization "Case B (Non-Listed Manufacturing)" --generalization "Case C (Multi-Store Service)" --anchor-min-avg 7.5`）に対して `evolve_ledger.py` でそのまま順番に実行・検証できる完全な進行例である。

### Round 1: Anchor 初期評価（`FAIL`, avg `7.06` → `generalization` ゲート BLOCKED）

```json
{
  "round": 1,
  "phase": "anchor",
  "reviewer_id": "independent-critic-r1",
  "read_only_verified": true,
  "cases_evaluated": [
    "Case A (Anchor)"
  ],
  "scores": {
    "Output Quality & Structure": 7.4,
    "Reproducibility & Gate Rigor": 6.8,
    "Cross-Domain Versatility": 7.0,
    "Visual / UX / Readability": 6.5,
    "End-to-End Pipeline Coherence": 7.6
  },
  "tests_passed": true,
  "visual_check": "fail",
  "hygiene_clean": true,
  "verdict": "FAIL",
  "findings": [
    {
      "id": "R1-P0-1",
      "severity": "P0",
      "scope": "skill",
      "summary": "[Abstract Skill Fix] Validator passes empty evidence list when citation key is omitted in nested section.",
      "promoted_to": "gate"
    },
    {
      "id": "R1-P1-1",
      "severity": "P1",
      "scope": "skill",
      "summary": "[Abstract Skill Fix] Right-edge header label overlaps metadata badge on dense 2-column slides (caught in PNG inspection despite 0-WARN lint).",
      "promoted_to": "lint"
    },
    {
      "id": "R1-P2-1",
      "severity": "P2",
      "scope": "case",
      "summary": "[Benchmark Case Fix] Case A appendix source crop slightly clips footnote year row.",
      "promoted_to": "none"
    }
  ],
  "dispositions": {}
}
```

**Phase 4 Builder 昇格記録（評価ラウンド本体は改変しない）：**

```bash
python3 skills/skill-evolve/scripts/evolve_ledger.py record-promotion \
  --state work/evolve/ledger.json --finding R1-P0-1 --promoted-to gate \
  --note "Require non-empty evidence list in nested sections + negative regression test"
python3 skills/skill-evolve/scripts/evolve_ledger.py record-promotion \
  --state work/evolve/ledger.json --finding R1-P1-1 --promoted-to lint \
  --note "Added header/badge PDF bbox overlap check in linter"
```

### Round 2: Anchor 収束評価（`NEEDS_IMPROVEMENT`, avg `8.20` → `generalization` ゲート PASS / `ship` ゲート BLOCKED）

`R1-P0-1` は完全解消、`R1-P1-1` は 1 カラムで解消したが 2 カラム高密度エッジが残り `PARTIAL`（次ラウンドへ自動持ち越し）。`visual_check: "pass"`・0 P0・`verdict != "FAIL"`・avg `8.20 >= 7.50` を満たし、`check-gate --target generalization` が exit `0` となるため、Generalization Suite（Case B / Case C）へ拡張する。

```json
{
  "round": 2,
  "phase": "anchor",
  "reviewer_id": "independent-critic-r2",
  "read_only_verified": true,
  "cases_evaluated": [
    "Case A (Anchor)"
  ],
  "scores": {
    "Output Quality & Structure": 8.4,
    "Reproducibility & Gate Rigor": 8.5,
    "Cross-Domain Versatility": 7.8,
    "Visual / UX / Readability": 8.0,
    "End-to-End Pipeline Coherence": 8.3
  },
  "tests_passed": true,
  "visual_check": "pass",
  "hygiene_clean": true,
  "verdict": "NEEDS_IMPROVEMENT",
  "findings": [],
  "dispositions": {
    "R1-P0-1": "FIXED",
    "R1-P1-1": "PARTIAL"
  }
}
```

**Phase 4 Builder 追加昇格記録（`R1-P1-1` を回帰テストまで昇格）：**

```bash
python3 skills/skill-evolve/scripts/evolve_ledger.py record-promotion \
  --state work/evolve/ledger.json --finding R1-P1-1 --promoted-to test \
  --note "Fixed dense 2-column width budget + added negative/positive bbox regression tests"
```

### Round 3: 最終全ケース評価（`PASS`, avg `9.36` → `ship` ゲート PASS）

Anchor＋全 Generalization Cases を網羅し、Round 2 から持ち越した `R1-P1-1` を `FIXED` で閉鎖。`check-gate --target ship` が exit `0` を返す。

```json
{
  "round": 3,
  "phase": "final",
  "reviewer_id": "independent-critic-r3",
  "read_only_verified": true,
  "cases_evaluated": [
    "Case A (Anchor)",
    "Case B (Non-Listed Manufacturing)",
    "Case C (Multi-Store Service)"
  ],
  "scores": {
    "Output Quality & Structure": 9.4,
    "Reproducibility & Gate Rigor": 9.6,
    "Cross-Domain Versatility": 9.2,
    "Visual / UX / Readability": 9.2,
    "End-to-End Pipeline Coherence": 9.4
  },
  "tests_passed": true,
  "visual_check": "pass",
  "hygiene_clean": true,
  "verdict": "PASS",
  "findings": [],
  "dispositions": {
    "R1-P1-1": "FIXED"
  }
}
```
