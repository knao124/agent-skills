---
name: ssot-craft
license: MIT
description: Use this skill when the user requests the following. 企業などを調査し、調べる問い、原資料の記録、分かった範囲と未確認点を整理する。既存調査の更新、反証の確認、調査結果をたどるローカルWebにも使う。
---
# 問いと原資料を照合して調査結果を埋める

`output.yaml`の`data`に調査ツリー、事実台帳、問い別の回答、要点と読む順を記す。指定時はローカルWebを添える。

## 記入するファイル

依頼文と素材から自分で[入力例](examples/input.yaml)に沿って`input.yaml`を作る。依頼者にYAMLの手書きを求めない。誰が誰に何をしたかを自然な日本語で書く。[出力のひな形](assets/output.template.yaml)を作業先に複製し、`output.yaml`を埋める。記入後の形は[出力例](examples/output.yaml)で確認する。

[入力の型](references/input.schema.yaml)と[出力の型](references/output.schema.yaml)で`required`は必須欄、`$defs`は繰り返し使う型。`schema_version`は契約の版（新規案件は`'2.0'`、既存案件の保守は`'1.0'`も継続利用できる）。日付と版は引用符で囲む。同じ文書は`id`を維持し、改訂時には`revision`を更新する。`input_id`と`input_revision`は入力から転記する。出力に独立した本文の版がある場合は出力の版と合わせる。原資料と旧版を保存する。実際の案件では入出力の`example`を`false`にする。作例の検査結果や承認を流用しない。

`access`には公開・社内・限定のいずれかを入れる。機密情報、関係する出典や派生値を許可範囲外に出さない。未取得の値を推測やゼロで埋めない。依頼を特定する必須項目すら分からない場合だけ、[入力不足の例](examples/blocked-input.yaml)のように`data`の代わりに`unresolved`に依頼文と不足欄を記す。このときは入力不足だけを返す。

## 調査範囲を決める

`subject`に対象、`purpose`に知りたいこと、`scope`に期間と範囲、`as_of`に基準日を入れる。v2.0では`domain_pack`（`general`、`corporate`、`book-synthesis`、`tech-architecture`、`market-industry`等）と必要に応じた`overlays`、`entities_seed`を指定する。資料だけなら読者が知りたい問いを起こす。仮の説明は`hypothesis`、旧台帳は`prior`、持ち込まれた疑問は`gaps`、対象外は`exclude`に置く。設計段階は`mode: 設計`とし、各問いを未調査として必要な資料まで記す。v2.0の`mode: 実査`では設計成果物のIDまたは相対パスを`design_ref`に明記する。

## 出力のdataを埋める

1. `orientation`に対象の要約（`summary`）、分析境界（`boundary`）、全構成主体の一覧（`entities`）を置き、各主体に重要度区分（`tier`: `core` / `supporting` / `minor`）と理由（`tier_reason`）を記す。
2. `branches`にN階層の分類（`id`、`tree`、`parent_id`、`label`、`stop_when`）を置く。子枝を持つ親枝には`split_type`と具体的な`split_axis`（プレースホルダ禁止）を必ず記し、L3以降の親枝には`boundary_rule`（`unit`、`split_example`、`keep_example`）を添える。直接の問いを持たず子枝を束ねるコンテナ枝には`is_container: true`を付ける。子枝も問いも持たない空枝は置かない。
3. `questions`に問いと`branch_id`を置き、何を区別するための確認かを`purpose`に書く。旧目次にない事象を原典から探し、仮の説明を覆す事実があれば問いを進化させ、系譜を`evolved_from`や`tree_changes`に記録する。採用しない必須スロットや保留・除外判断は`scope_decisions`へ明示的に記録する。
4. `sources`に原典の版・該当箇所・原文または参照先を記す。`facts`で対象、指標、期間、定義が一致する再掲をまとめる。誰が誰に何をしたか、予定か決議か実行かを`value`に書く。旧記録は訂正と単位まで再照合する。原本を入手していない場合、依頼者がそう説明したことと実績値を区別し、実績を確認済みにしない。`status`が事実なら確認方法を`verification`に、未検証なら不足を`missing`に記す。伝聞と実績を分ける。どの問いにも紐づかない事実には`unassigned_reason`を記す。
5. 数値は`number`と`unit`に分け、計算値は`calculation`に演算、入力IDと式を残す。差と増減率は前期、当期の順。比率は分母、分子の順。原値で計算し表示時だけ丸める。部門損益を全社調整と突き合わせる。
6. 問いごとに直接の根拠を`refs`、参考を`context`、反証を`counter_refs`に分ける。反証がある問いには`conflict`を添え、`coverage`を`確認済`にしない（反証未解消のまま確認済みにする誤りを防ぐ）。`checked`に調べた範囲、`coverage`に未調査・未確認・一部確認・確認済のいずれかを記す。分かった範囲を`answer`、残る不足に必要な資料を`request`に書く。枝や問いを跨ぐ因果・資金・矛盾関係は`cross_links`で明示する。
7. `highlights`に上位の要点を書く。下位の確認件数だけで上位の答えを決めない。`reading_order`に読む順で問いのIDを並べる。根拠が覆った場合は問い、回答、要点を再点検する。`web: true`ならN階層ツリー・再帰カバレッジ・全体地図・横断リンクをたどれるローカルWeb（HTML）を作る。ページ対応がある場合は`page_links`に同じ調査版の問い、項目名、閲覧可能な文書と版、ページ番号を入れて結ぶ。

別の読み手に分類の漏れ、原典の版、反証と回答の関係を点検してもらう。原典へのリンクと訂正前後を確認する。投資判断は事実に混ぜない。

## 問いの候補を選ぶ（宣言的パックと設計ゲート）

[設計原則](references/research-principles.md)、[境界事例](references/research-cases.md)、[調査設計](references/research-design.md)、[網羅性](references/coverage.md)、および[パックと機械ゲート](references/packs-and-gates.md)を参照する。宣言的パックとオーバーレイの定義は[パックスキーマ](assets/packs/pack.schema.yaml)に従う。

- 汎用テーマ：[汎用パック](assets/packs/general.yaml)（`domain_pack: general`）
- 企業分析：[企業分析パック](assets/packs/corporate.yaml)（`domain_pack: corporate`、中立3ツリー：`全社` / `個別事業` / `個別事象`、Slot 0 `C0_ENTITY_MAP` を必須化）と[企業調査ガイド](references/company-tree.md)
- 書籍・論文統合：[書籍統合パック](assets/packs/book-synthesis.yaml)（`domain_pack: book-synthesis`、参考オーバーレイ：[実務書ガイド](assets/packs/overlays/book/practical-guide.yaml)）
- 技術・システム構成監査：[技術構成パック](assets/packs/tech-architecture.yaml)（`domain_pack: tech-architecture`）
- 市場・産業分析：[市場産業パック](assets/packs/market-industry.yaml)（`domain_pack: market-industry`）
- 事業モデル別オーバーレイ（`assets/packs/overlays/bm/`）：[SMS](assets/packs/overlays/bm/sms.yaml)、[設備賃貸](assets/packs/overlays/bm/lease.yaml)、[受託開発](assets/packs/overlays/bm/projects.yaml)、[SaaS](assets/packs/overlays/bm/saas.yaml)、[製造](assets/packs/overlays/bm/manufacturing.yaml)、[店内飲食](assets/packs/overlays/bm/restaurant.yaml)、[惣菜販売](assets/packs/overlays/bm/deli.yaml)。収益構造と個社の契約条件は分ける。

`mode: 設計` の初回は `scripts/compose_design.py` で設計案とレビュー用の `outline.md` を生成し、依頼者と構成主体・Tier・分割境界を確認してから実査へ進む（`--pack` を明示する場合は `input.yaml` の `domain_pack` と一致させる。`entities.yaml` の書式は[パックと機械ゲート](references/packs-and-gates.md)を参照）。v1.0形式の互換呼び出しには `scripts/design.py` も利用できる。`scripts/web.py` は `--out` で出力HTMLパスを明示できる。

```sh
uv run --script scripts/compose_design.py input.yaml design/output.yaml --overlay bm/saas --entities entities.yaml --outline design/outline.md
uv run --script scripts/web.py input.yaml output.yaml --out research.html
```

訂正後の記録には `supersedes` で旧IDを残し、原典の版を分ける。数値の `value` は数と単位で書く。注記は `notes` に分ける。原典は `location` にURLか相対パスを記す。冊子とPDFのページがずれるときは[目録](examples/catalog.yaml)に印刷上の位置と物理ページを記す。版表示のないページは原本のSHA-256を `sha256` に記す。掲載ページだけを加える場合は `mode: 掲載先更新` とし、`prior` と出力の台帳を完全に一致させる。`page_links` に掲載先PDFの相対パス、版、物理ページを指定して再生成する。

## 返す前に検査する

`files`には実際に作成した付属ファイルの形式と場所を記す。付属ファイルがなければ空配列にする。`checks`には検査内容、結果、根拠を記す。検査できなかったものは未実施とする。`remaining`には残った疑問と作業を記す。

依頼された成果物がそろい、必要な検査（G1〜G7）を通ったら`state: 完了`とする。未解決の問いを正しく記録できれば、それだけで未完成とはしない。確認待ち・入力不足・要修正のときは[未完了の例](examples/blocked.yaml)に従い、`usable`に使える範囲、`resume_when`に再開条件を記す。確定できる中身がなければ`data`を省略できる。

このスキルのディレクトリで、作業先のファイルを指定して検査する。

```sh
uv run --script scripts/validate.py /path/to/input.yaml /path/to/output.yaml
```

生成後は同じコマンドに `--check-files` を付けて付属ファイルを確認する。原文の意味、閲覧権限、本人の承認は個別に確かめる。成果物と検査結果を呼び出し元に返す。送付の許可は別に扱う。
