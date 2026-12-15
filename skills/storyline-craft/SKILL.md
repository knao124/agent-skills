---
name: storyline-craft
license: MIT
description: Use this skill when the user requests the following. 調査結果や本人の考えを、特定の聞き手にどう説明するかを組み立てる。説明の筋の見直し、反論の検討、口頭練習にも使う。
---
# 聞き手別に主張と根拠の関係を文章にする

`data.claims`を検討し、伝える順を`data.order`に記す。聞き手ごとに単独で読めるMarkdownを返す。

## 記入するファイル

依頼文と素材から自分で[入力例](examples/input.yaml)に沿って`input.yaml`を作る。依頼者にYAMLの手書きを求めない。誰が誰に何をしたかを自然な日本語で書く。[出力のひな形](assets/output.template.yaml)を作業先に複製し、`output.yaml`を埋める。記入後の形は[出力例](examples/output.yaml)で確認する。

[入力の型](references/input.schema.yaml)と[出力の型](references/output.schema.yaml)で`required`は必須欄、`$defs`は繰り返し使う型。`schema_version`は契約の版。日付と版は引用符で囲む。同じ文書は`id`を維持し、改訂時には`revision`を更新する。`input_id`と`input_revision`は入力から転記する。出力に独立した本文の版がある場合は出力の版と合わせる。原資料と旧版を保存する。実際の案件では入出力の`example`を`false`にする。作例の検査結果や承認を流用しない。

`access`には公開・社内・限定のいずれかを入れる。機密情報、関係する出典や派生値を許可範囲外に出さない。未取得の値を推測やゼロで埋めない。依頼を特定する必須項目すら分からない場合だけ、[入力不足の例](examples/blocked-input.yaml)のように`data`の代わりに`unresolved`に依頼文と不足欄を記す。このときは入力不足だけを返す。

## 本人の考えと調べた内容を分ける

`audience`に聞き手、`purpose`に何を理解してほしいか、判断を求めるならその内容を入れる。`author_note`は本人の言葉を保つ。材料は`materials`か`evidence`に入れる。本人のメモだけでも始められる。資料を読んだ事実から本人の結論を推定しない。

## 論点を埋める

1. 聞き手の疑問に対する一文の答えを`statement`に書く。`owner`は本人・AI案・提供原稿、`basis`は事実・解釈・仮説から選ぶ。発案者と採否を混同しない。
2. 根拠が台帳にあれば`evidence_id`と`evidence_revision`を保存し、各主張の`fact_ids`に根拠を結ぶ。文書から始めた場合は`citation`に資料名、版、箇所を記す。根拠がなければ仮説とする。
3. 未使用の記録を含め、最も強い反論や別の説明を探す。`counterargument`に反論、`limits`に本文から落とせない条件、`revise_if`に撤回や修正の条件を書く。不明な箇所は`gaps`に問いと必要な証拠を残す。
4. `decision`は検討中、採用、保留、撤回から選ぶ。採用には本人の指示や合意した箇所を`approval`に示す。保留と撤回には`reason`を記し、履歴の中だけに残す。AIの見解を勝手に本人の採用としない。
5. 説明に使う主張を`order`に並べる。聞き手に前提の説明が要る場合は先に置く。`feedback`があれば指摘に関係する主張と前提を再点検する。他の聞き手向けの論点や出典は変えない。
6. 誰が何を述べ、どこまでが事実で何が未確定かを書く。依頼があれば複数案、想定問答、口頭練習に展開する。初見の人が主張と撤回条件を説明できるか確かめる。

## 声に出して確かめる

`uv run --script scripts/text.py input.yaml output.yaml` で説明と検討の記録を生成する。口頭練習では原稿を閉じて聞き手の最も強い反論に答え、答えが変わる条件を確認する。根拠を示せない主張は採用せず、問いに戻す。

## 返す前に検査する

`files`には実際に作成した付属ファイルの形式と場所を記す。付属ファイルがなければ空配列にする。`checks`には検査内容、結果、根拠を記す。検査できなかったものは未実施とする。`remaining`には残った疑問と作業を記す。

依頼された成果物がそろい、必要な検査を通ったら`state: 完了`とする。未解決の問いを正しく記録できれば、それだけで未完成とはしない。確認待ち・入力不足・要修正のときは[未完了の例](examples/blocked.yaml)に従い、`usable`に使える範囲、`resume_when`に再開条件を記す。確定できる中身がなければ`data`を省略できる。

このスキルのディレクトリで、作業先のファイルを指定して検査する。

```sh
uv run --script scripts/validate.py /path/to/input.yaml /path/to/output.yaml
```

生成後は同じコマンドに `--check-files` を付けて付属ファイルを確認する。原文の意味、閲覧権限、本人の承認は個別に確かめる。成果物と検査結果を呼び出し元に返す。送付の許可は別に扱う。
