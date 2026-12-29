---
name: codex-workspace-delegate
description: Use this skill when a non-Codex agent (such as Antigravity or Claude) needs to read, search, draft, upload, or update items in Google Drive, Gmail, Slack, or Notion, or when setting up Antigravity global rules so workspace SaaS operations automatically delegate to Codex (gpt-6.2-sol) via delegate_task. Do not use this skill when already running as Codex itself or for pure local repository coding tasks that do not touch Google Drive, Gmail, Slack, or Notion.
license: MIT
---

# Codex Workspace Delegate

## 概要

Antigravity や Claude など Codex 以外のエージェントで作業している際に、Google Drive・Gmail・Slack・Notion の参照や操作が必要になったら、T3 Code の `delegate_task` で Codex（`providerInstanceId: "codex"`, `model: "gpt-6.2-sol"`）へ委譲して進めるための運用スキル。

Codex 側には Gmail・Google Drive・Slack・Notion のアプリコネクタ（`codex_apps.*`）が接続されているため、ローカル CLI の認証スコープ不足やブラウザ未ログインで止まらずに複数社のアカウント（トライアイズ / Ridge Bull / GV 等）を安全に扱える。

## 対象サービスと適用範囲

- 対象：Google Drive、Gmail、Slack、Notion の検索・閲覧・下書き作成・フォルダ作成・ファイルアップロード・ページ更新など
- 対象外：すでに Codex 自身として動作している場合（そのまま自身の `codex_apps.*` コネクタを直接使う）、およびローカルファイルや GitHub のみで完結するコード開発・レビュー

## 手順

### 1. 委譲前の事前確認

1. 同一スレッドで最初の `delegate_task` を呼ぶ前に、`orchestrator_capabilities` を 1 回呼び、`providerInstanceId: "codex"` と `model: "gpt-6.2-sol"` が利用可能であることを確認する。
2. 対象となる会社・アカウント・ワークスペース（例：`kobayashi@triis.co.jp`、`naoki.kobayashi@ridgebull.com` 等）を特定する。曖昧な場合は実行前にユーザーへ確認する。

### 2. `delegate_task` で Codex（`gpt-6.2-sol`）へ委譲する

`target` には次を指定する。

- `providerInstanceId`: `"codex"`
- `driverKind`: `"codex"`
- `model`: `"gpt-6.2-sol"`
- `options`: 複雑な探索や複数サービス連携を含む場合は `{"reasoningEffort": "medium"}`、単純な単発操作はデフォルトまたは `{"reasoningEffort": "low"}`

委譲プロンプト（`task`）には、次の 6 点を必ず含める。

1. **アカウント確認の強制**：最初に接続先プロフィールを確認し、指定した会社・アカウント以外へ絶対に書き込まないこと。
2. **`link_id` 明示の指示**：`codex_apps.*` ツールを呼ぶ際は、ツール定義・システムコンテキストにある非空の `link_id` 引数を必ず指定すること（`link_id` 省略時のエラーで権限不足と誤認しないこと）。
3. **破壊的・外部送信操作の禁止**：メール送信、Slack 投稿、ファイル削除などの取り消せない外部操作はユーザーが明示した範囲に限り、既定では参照・下書き作成・確認にとどめること。
4. **確定本文の一字一句完全一致指定**：メール・Slack・Notion 等へ書き込む確定済みの件名・本文を渡す場合は、「本文案」や「参考文面」と書かず「一字一句変更禁止（完全一致）」と明記し、言い換え・要約・語尾変更・文字の増減を禁止すること。
5. **秘密情報の非記載**：プロンプトにトークンやパスワードを書かず、必要なメール本文やドキュメント内容は Codex 側で対象リソースから直接読み取らせること。
6. **読み戻し検証の要求**：作成・更新・送信した下書き／メッセージ ID、Drive フォルダ URL、格納ファイル一覧、引用や添付の欠落・重複の有無を読み戻して確認させ、確定本文を渡した場合は読み戻した本文全文が指定文面と一字一句完全一致していることまで確認してから報告させること（メール下書きの作成・更新時は、ユーザー報告にそのまま掲載できるよう To / Cc / 件名 / 添付ファイル一覧と読み戻した本文全文も省略せず返させること）。

### 3. 完了後の検証と報告

- 委譲完了後、返された ID・URL・件数・添付や引用の状態に漏れや重複がないか、確定本文を渡した場合は読み戻し全文が指定と一字一句完全一致しているかを確認する。
- 重複作成や引用漏れなど軽微な不備が見つかった場合は、修正用の新しい `delegate_task` で後処理してからユーザーへ最終結果を報告する。
- **メール下書き報告時の全文インライン掲載（必須）**：メール下書きを作成・更新してユーザーへ報告するときは、Gmail の URL やローカルファイルへのリンクだけで済ませず、**必ずチャット本文にも下書きのメタ情報（To / Cc / 件名 / 添付ファイル一覧）と本文全文（原文そのまま・省略禁止）を掲載する**こと（リンクを辿れない環境や状況でもチャット上でそのまま確認できるようにするため）。

## Antigravity グローバルルール（憲章）への導入

Antigravity の全ワークスペースで毎回自動適用するには、同梱テンプレート [assets/antigravity-global-rules.md](assets/antigravity-global-rules.md) を `~/.gemini/config/GEMINI.md` へ配置する。T3 Code 経由の Antigravity を使う場合は、T3 側の `config/GEMINI.md` からも同ファイルへシンボリックリンクを張る。
