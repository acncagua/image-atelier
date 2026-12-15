# Image Atelier MCP

ChatGPT で会話した内容をもとに、Windows 上の Image Atelier（IA）から GPT Image API を呼び出します。生成・編集・再生成は IA のジョブとして記録され、既存の保存先、利用額集計、予算設定が適用されます。対象は個人用の静止画ワークフローです。

## 登録後に実APIで使う

1. IAを別途起動し、実API送信を有効にします。
2. [start-live.bat](start-live.bat) をダブルクリックします。MCPと接続用トンネルが起動します。接続中は端末を開いておきます。終了するときはその端末で Ctrl+C を押します。
3. ChatGPTの新しい会話で `@Image Atelier` を選びます。接続だけを試す場合は「ia_get_capabilities で provider と ready だけ確認して」と依頼します。`openai` と `true` なら実APIを使う準備ができています。生成・編集・再生成にはAPI料金が発生します。

**Image Atelier** は画像の指示文を組み立てるSkillと接続先をまとめたプラグインです。**Image Atelier Web** はその接続先で、7ツールとプレビューを提供します。履歴からの取得にはジョブIDを使います。

v0.2.0では、Web版から接続済みアプリを参照します。旧版で作った `dist\image-atelier-mcp-chatgpt.zip` はトンネルIDの移行に使えます。個人用の登録が完了すると、起動時には `personal-tunnel.local.json` に記録されたIDと現在の関連付けを照合します。

### 初回の保存とキーの更新

初回はローカルMCP用のBearerトークン本体（先頭の `Bearer ` は省略）、トンネル用ランタイムAPIキーの順に入力し、それぞれ Enter を押します。入力中は文字が表示されません。両方の入力が終わると、Windows資格情報マネージャーにトンネルごとにまとめて保存します。同じPC・同じWindowsユーザーでの次回起動は `start-live.bat` のダブルクリックだけです。

キーを更新するときは [set-credentials.bat](set-credentials.bat) をダブルクリックします。新しい値はMCPの次回起動から使われます。Web用の接続ではPC側のトンネルクライアントがローカルMCPにBearerトークンを渡します。

保存先は「資格情報マネージャー」→「Windows 資格情報」→「汎用資格情報」の `ImageAtelierMCP/<トンネルID>` です。保存を解除するには対象の項目を削除します。次回起動時に再入力を求められます。

## Web版の初回登録・再構築

作業先は `D:\Dev\CODEX IMAGE UI\image-atelier-mcp` です。以下は初回登録と別のPCで再構築するときの手順です。登録済みのPCでは上の起動手順を使います。

1. [OpenAI Platform の Tunnels](https://platform.openai.com/settings/organization/tunnels) で本人専用のトンネルを選択します。Tunnels Read + Use 権限を持つランタイム API キーと、ローカルMCP用のランダムな英数字32文字以上のトークンを用意します。画像生成用のAPIキーはIA側で管理します。
2. **トンネルの利用者は画像の取得や有料の生成を実行できます。** 関連付けた組織・ワークスペースでトンネルを使える人が本人だけであることを確認し、次のコマンドを実行します。関連付けのIDが変わると次の起動時に停止します。組織内のメンバー変更はIDの照合では検知できないため、共有へ変更する前にこのMCPを停止してください。

```powershell
Set-Location -LiteralPath 'D:\Dev\CODEX IMAGE UI\image-atelier-mcp'
$env:CONTROL_PLANE_TUNNEL_ID = Read-Host '個人用のトンネルID'
.\start-chatgpt.cmd --bind-personal-tunnel
.\start-chatgpt.cmd
```

3. [ChatGPT のプラグイン](https://chatgpt.com/plugins) で「追加」→「カスタム MCP サーバーを追加」を開きます。名前を「Image Atelier Web」に設定し、接続タイプで「トンネル」を選択して同じIDを入力します。認証は「認証なし」を選び、個人用に作成して接続します。これは上記の専用トンネルを通してローカル認証を行う場合の設定です。
4. 登録したアプリの詳細URLが `/plugins/plugin_asdk_app_…` の形式なら、`plugin_` を除いた `asdk_app_…` がアプリIDです。次のコマンドでSkillと接続済みアプリを関連付けた `dist\image-atelier-mcp-web.zip` を作り、個人用プラグインとして登録します。既存の接続とSkillが使える場合、この操作は不要です。

```powershell
.\.venv\Scripts\python.exe build_plugin.py --app-id (Read-Host '接続済みアプリのID')
```

5. 新しい会話で `@Image Atelier` を選び、モックで動作を確認します。実APIに切り替えるには、モックの端末で Ctrl+C を押し、IAの実API送信を有効にして `start-live.bat` を起動します。

通常起動では環境変数 `IA_MCP_TOKEN`、`CONTROL_PLANE_API_KEY` が設定されている場合、それぞれの値をWindowsの保存済みの値より優先します。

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

### 画像の表示と再取得

v0.2.2では、Webの画像欄へ軽いプレビューを渡し、局所合成した画像は完成版を先に表示します。「合成前を見る」と「完成版に戻る」で、同じジョブの保存済み画像を比較できます。複数枚生成した場合は矢印で切り替えられます。プレビューは長辺1024px以内で、1回分の縮小画像の合計を128KiB以内に調整します。画面の寸法表示はIAの保存画像のサイズです。

原寸で見るときは、**ChatGPTの回答が完了してから「原寸を開く」** を押してください。保存画像を分割して読み込み、SHA-256が一致したら原寸に切り替えます。「全体を表示」でプレビューに戻ります。原寸表示は5,000,000バイトまでです。画像を保存する場合や、上限を超える場合はIAの履歴から原寸ファイルを取得できます。

受信が15秒以上止まった場合や画像を読み込めなかった場合、ジョブIDを受け取っていれば「保存済み画像を再取得」が表示されます。比較と再取得に使うのは読み取り専用の `ia_get_result` です。ChatGPTの応答そのものが中断してボタンが表示されない場合は、IAの履歴でジョブIDを確認し、新しい会話で「@Image Atelier ジョブID ○○ の完成画像を ia_get_result だけで表示して」と依頼できます。

以前の会話で「このファイルを読み込めませんでした」と出る場合は、いったん会話を開き直してください。旧メッセージに添付されたPNGは合成前の画像の場合があります。完成版を確実に表示するには、該当ジョブの `job_id` だけを指定して再取得します。

Web版では `ia_get_result` の通常応答に原寸ファイルを添付せず、`_meta` から表示欄へ画像を渡します。ChatGPTに絵の内容を分析してもらう場合は `inspect_image: true` で縮小画像も渡せます。表示欄は `image_part` を使って保存画像を取得します。直接接続のMCPクライアントでは `asset_id` と `original: true` で原寸を取得できます。

## 別の環境に導入する

- Windows で [IA](../image-atelier/README.md)、Python 3.12、uv を用意し、`setup.cmd` を実行します。MCP の依存関係はこのフォルダー専用の `.venv` に入ります。
- トンネルを使う場合は [OpenAI 公式配布元](https://github.com/openai/tunnel-client/releases/latest) から Windows 版を取得し、`bin\tunnel-client.exe` に配置するか PATH に追加します。
- ローカル実行対応ホストには `dist\image-atelier-mcp-local.zip` を使えます。こちらは stdio で IA の実 API に接続します。Web版のSkill付きプラグインは接続済みアプリのIDを参照します。
- 認証付き HTTPS の転送先がある場合は `IA_MCP_TOKEN` を設定し、`.\.venv\Scripts\python.exe ia_mcp.py --http --live` で起動します。`127.0.0.1:18796/mcp` へ転送し、Host はローカルの宛先に合わせ、Authorization ヘッダーを引き継ぎます。`build_plugin.py --url` に実際の HTTPS エンドポイントを指定すると、この接続用の ZIP を作れます。接続を許可した相手は同じIAの予算と画像にアクセスできるため、個人利用向けです。
- サーバーを更新したらMCPを再起動します。ツール定義の変更時はChatGPTの「Image Atelier Web」の設定から「ツールを更新」を実行します。IA 本体側は `127.0.0.1:18791` を使います。

## 開発用の確認

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -v
```

テストは専用の一時フォルダーと動的ポートで IA を起動します。API リクエストの検査にはメモリー内の代替応答を使います。添付配信と ChatGPT の認証は実環境での接続確認が必要です。
