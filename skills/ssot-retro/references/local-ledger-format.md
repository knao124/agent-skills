# ローカル設定 ＆ 改善台帳フォーマット（`~/.config/ssot-retro/`）

生ログ・案件固有メモ・改善台帳は **ローカル専用ディレクトリ `~/.config/ssot-retro/`** にのみ保存し、GitHub へは一切コミットしない。

## 1. `~/.config/ssot-retro/config.json`

```json
{
  "generic_repo": "/path/to/agent-skills",
  "company_repos": [
    {
      "name": "example-company-skills",
      "path": "/path/to/company-repo",
      "scope_hint": "会社固有のドメイン構成・業界DDチェック観点"
    }
  ],
  "default_window_days": 14
}
```

## 2. `~/.config/ssot-retro/improvement-ledger.md`

```markdown
# ssot-retro 改善台帳

## セッション推移サマリ

| 回 | 実施日 | 対象期間 (JST) | 対象テーマ数 | owned_by_human 率 | 第一原理キャッチ件数 | 対話詰まり指摘数 | 主な反映先 |
| :-: | --- | --- | :-: | :-: | :-: | :-: | --- |
| 1 | YYYY-MM-DD | YYYY-MM-DD〜YYYY-MM-DD | 2 | 75% | 4 | 3 | render_views.py / dialogue-protocol.md |

## 導入ルール効き目トラッカー

| ID | 導入回 | 区分 | 抽象ルール要約 | 反映先 | 判定予定 | 判定 | 備考 |
| --- | :-: | --- | --- | --- | --- | --- | --- |
| SR-01 | 1 | 層2汎用 | 第一原理ツッコミ時は次ラウンドへ進まず一次資料監査する | dialogue-protocol.md | 2週間後 | 判定不能 | 次回セッションで観察 |
```

### 判定基準
- **`残す`**：導入後のセッションで再発が 0、または明確に理解・暗記・監査精度が向上
- **`戻す候補`**：2 回連続で再発（強制力不足→層 1 昇格検討）、または対話のテンポを損なうノイズ過多
- **`判定不能`**：該当条件のセッションがまだ十分に起きていない（次回へ持ち越し）
