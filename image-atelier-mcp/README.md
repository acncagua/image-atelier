# Image Atelier MCP

ChatGPT で会話した内容をもとに、Windows 上の Image Atelier（IA）から GPT Image API を呼び出します。生成・編集・再生成は IA のジョブとして記録され、既存の保存先、利用額集計、予算設定が適用されます。対象は個人用の静止画ワークフローです。

## 登録後に実APIで使う

IAを別途起動し、実API送信を有効にしてから [start-live.bat](start-live.bat) をダブルクリックします。既にモックが動いている場合は、先にMCPの端末で Ctrl+C を押してください。

このバッチはMCPと接続用トンネルを起動します。トンネルIDは `dist\image-atelier-mcp-chatgpt.zip` から読み取ります。接続中は端末を開いておきます。

### 初回の保存とキーの更新

初回はChatGPTのプラグインに登録したBearerトークン本体（先頭の `Bearer ` は省略）、トンネル用ランタイムAPIキーの順に入力し、それぞれ Enter を押します。入力中は文字が表示されません。両方の入力が終わると、Windows資格情報マネージャーにトンネルごとにまとめて保存します。同じPC・同じWindowsユーザーでの次回起動は `start-live.bat` のダブルクリックだけです。

事前に登録するときやキーを更新するときは [set-credentials.bat](set-credentials.bat) をダブルクリックします。既存のトンネル用ZIPがあればIAとMCPの起動状態にかかわらず登録できます。新しい値はMCPの次回起動から使われます。Bearerトークンを変更した場合はChatGPT側の接続にも同じ値を設定してください。

保存先は「資格情報マネージャー」→「Windows 資格情報」→「汎用資格情報」の `ImageAtelierMCP/<トンネルID>` です。保存を解除するには対象の項目を削除します。次回起動時に再入力を求められます。

## この PC で ChatGPT に接続する

作業先は `D:\Dev\CODEX IMAGE UI\image-atelier-mcp` です。初回はモックで接続を確認できます。

1. [OpenAI Platform の Tunnels](https://platform.openai.com/settings/organization/tunnels) で、使う ChatGPT ワークスペースに関連付けた Secure MCP Tunnel を選ぶか作成します。トンネル ID と、実行用の Tunnels Read + Use 権限を持つランタイム API キーを用意します。作成には Tunnels Read + Manage 権限が必要です。
2. プラグインの接続用に、パスワード管理アプリ等でランダムな英数字を32文字以上生成し保管します。この値が Bearer トークンです。画像生成の API キーは IA 側で管理します。認証情報はそれぞれ専用の入力欄に入れます。
3. [IA の起動コマンド](../image-atelier/start.cmd) で IA を起動し、[start-chatgpt.cmd](start-chatgpt.cmd) を開きます。トンネル ID を入力し、初回は上の手順で認証情報を保存します。IA と MCP の端末は使用中開いておきます。
4. [ChatGPT のプラグイン](https://chatgpt.com/plugins) で、作成された `dist\image-atelier-mcp-chatgpt.zip` を個人用にアップロードし、インストールします。接続時の API キー欄には手順2のトークン本体を入力します。プラグインのアップロードやカスタム MCP の接続には、対象アカウントの権限が必要です。
5. 新しい Chat で `@Image Atelier` を選び「モックで1024×1024を2枚生成して、結果を見せて」と依頼します。IA のテストパターンと画像切替ボタンが表示されます。モックも IA の通常の履歴と保存先を使います。
6. 実際に生成するときは MCP の端末を Ctrl+C で止め、IA の設定で実 API 送信を有効にし、以下を実行します。実 API の生成・編集・再生成には API 料金が発生します。

```powershell
Set-Location -LiteralPath 'D:\Dev\CODEX IMAGE UI\image-atelier-mcp'
.\start-live.bat
```

初回のトンネル ID は環境変数 `CONTROL_PLANE_TUNNEL_ID` でも指定できます。通常起動では `IA_MCP_TOKEN`、`CONTROL_PLANE_API_KEY` の各環境変数が設定されている場合、それぞれの値を保存済みの値より優先します。ZIP に含まれるのはプラグイン定義、トンネル ID と認証方式を含む接続設定、Skill の3ファイルです。トンネル ID や Skill を変えたら ZIP を再登録してください。

[Secure MCP Tunnel の公式手順](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels) · [プラグインの構成と認証](https://developers.openai.com/plugins/build/plugins) · [添付ファイルの仕様](https://developers.openai.com/plugins/reference)

## Chat での使い方

- 「@Image Atelier 今まで決めた主人公と街並みで、夕暮れの一枚絵を2048×1152、高画質で生成して」
- 「@Image Atelier 1枚目のコートだけを添付画像の赤いものに替えて。顔と構図は維持」
- 「@Image Atelier 前回と同じ入力で解像度だけ3840×2160にして再生成」
- 「@Image Atelier 今の画像を作るのに使ったプロンプトを表示して」

[ia-prompt Skill](skills/ia-prompt/SKILL.md) が採用された条件を会話から組み立てます。IA は受け取った `prompt` をそのまま API に渡します。ChatGPT 標準の画像生成が内部で使うプロンプト・設定は取得できません。入力条件をそろえても同一の絵が再現される保証はありません。

## 7つのツール

| ツール | 入力と動作 |
| --- | --- |
| `ia_get_capabilities` | 引数なし。実行モード、ワーカー、対応モデル、寸法・画像数の制限と既定値を返します。`live_configured` は IA のローカル設定を示します。 |
| `ia_generate` | `prompt` が必須。添付の `references`、保存済みの `reference_ids`、各画像の `reference_roles` に対応します。 |
| `ia_edit` | `prompt` と、元絵の `target` または `target_id` が必須。参照画像や `strokes` による部分編集もできます。 |
| `ia_regenerate` | `source_job_id` に完了済みジョブを指定。元の入力、マスク、指示文、設定を復元し、明示された項目だけ変更します。実行先は現在の MCP のモードに従います。 |
| `ia_get_status` | `job_id` で進捗確認。`wait_seconds` を指定すると最大20秒待機します。 |
| `ia_get_result` | `job_id` で画像、送信条件、出力ID、生成時間、取得できた使用量・推定料金を返します。1枚に絞るには `asset_id` を指定します。 |
| `ia_cancel` | `job_id` で同じ実行モードの待機中ジョブを取り消します。送信後の課金は取り消せません。 |

新規生成の既定値は GPT Image 2.6 Sunburst、1920×1088、品質 medium、complexity high、PNG 1枚です。編集は元の寸法を優先します。指定時は幅と高さをセットで渡してください。モデルの制約は IA の capabilities に従います。局所合成の `composite` は元画像と同じ出力寸法が必要です。`strokes` は元画像左上からのピクセル座標で、例は `[{"width":40,"points":[[240,150],[320,170]]}]` です。

画像の並びは編集対象、添付した参照画像、IA の参照画像IDの順です。役割は参照画像ごとに指定し、画像に適用する指示はプロンプトにも含めます。添付ファイルは HTTPS の `oaiusercontent.com` とそのサブドメイン、`files.openai.com` から取得できます。期限切れの場合は画像を再添付してください。

実行ごとに新しい `request_id` を付けます。省略時は自動発行されます。同じ依頼を再送するときは同じ ID を使うと、IA の既存ジョブを参照できます。状態が `unknown` なら再送を止め、IAの履歴を確認します。`local_error` で保存済み応答がある場合はIAの再処理を使えます。

プレビューは長辺1024px以内です。`original: true` で1枚を指定すると、5,000,000バイトまで原寸をMCP画像として返せます。大きい場合は縮小版を返し、原寸はIAから取得できます。Chatのウィジェットでは軽量版を表示します。

## 別の環境に導入する

- Windows で [IA](../image-atelier/README.md)、Python 3.12、uv を用意し、`setup.cmd` を実行します。MCP の依存関係はこのフォルダー専用の `.venv` に入ります。
- トンネルを使う場合は [OpenAI 公式配布元](https://github.com/openai/tunnel-client/releases/latest) から Windows 版を取得し、`bin\tunnel-client.exe` に配置するか PATH に追加します。
- ローカル実行対応ホストには `dist\image-atelier-mcp-local.zip` を使えます。こちらは stdio で IA の実 API に接続します。Web の ChatGPT にはトンネル用 ZIP を使用します。
- 認証付き HTTPS の転送先がある場合は `IA_MCP_TOKEN` を設定し、`.\.venv\Scripts\python.exe ia_mcp.py --http --live` で起動します。`127.0.0.1:18796/mcp` へ転送し、Host はローカルの宛先に合わせ、Authorization ヘッダーを引き継ぎます。`build_plugin.py --url` に実際の HTTPS エンドポイントを指定すると、この接続用の ZIP を作れます。接続を許可した相手は同じIAの予算と画像にアクセスできるため、個人利用向けです。
- 実装の更新後はセットアップとZIP作成をやり直してください。本体側は `127.0.0.1:18791` を使います。IA の設定APIやディレクトリを外部へ公開する必要はありません。

## 開発用の確認

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -v
```

テストは専用の一時フォルダーと動的ポートで IA を起動します。API リクエストの検査にはメモリー内の代替応答を使います。添付配信と ChatGPT の認証は実環境での接続確認が必要です。
