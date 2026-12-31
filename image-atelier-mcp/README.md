# Image Atelier MCP

ChatGPT で会話した内容をもとに、Windows 上の Image Atelier（IA）から GPT Image API または Qwen-Image-3.5 を呼び出します。生成・編集・再生成は IA のジョブとして記録され、既存の保存先、利用額集計、予算設定が適用されます。対象は個人用の静止画ワークフローです。

v0.5.0では `start-chatgpt.cmd` とローカル用プラグインが `launch_mcp.py` を経由します。MCPサーバーには画像生成用APIキーを渡さず、Web連携に必要な接続情報だけを引き継ぎます。Qwen-Image-3.5は見積もり・生成・編集・履歴・回収に対応します。

<a id="qwen-mcp"></a>
## Qwen-Image-3.5を使う

[実機評価の記録](../image-atelier/docs/QWEN_IMAGE_3_5_PHASE7.md)の02と08は、隔離したローカルMCP経由です。登録済みのChatGPT接続は使っていません。2026年12月31日確認の東京・Globalの公開単価は入力1枚0.007067米ドル、1K出力0.011307米ドル、2K出力0.022613米ドルです。請求額は発行元の明細で確認します。

画像の生成状態と補強の実行結果は別です。`rewrite_status=fallback` の場合は画像が完成していても、指定した補強方式の成功は未確認です。再生成せずに保存済み結果を確認してください。受付不明は自動再送せず、回収可能なタスクは元の接続条件で24時間以内に `ia_recover` を使います。キーが漏えいした場合は発行元で失効させ、明細を確認してください。MCPに画像生成キーは登録しません。

IA v0.8.0とMCP v0.5.0を同じPC、同じOSユーザー、一時フォルダーを共有できる環境で使用します。[専用設定](../image-atelier/docs/QWEN_IMAGE_3_5_SETUP.md)でWindows資格情報を選び、クラウド通信・有料生成・MCPからの有料生成を許可します。IAを起動してから `start-live.bat` でMCPを起動します。OpenAI側の有料設定は不要です。QwenのAPIキーをMCP、プラグイン、チャットに入力しないでください。

### 見積もりを確認してから登録する

1. `ia_get_capabilities` で `chat_identified` と `qwen_cloud.ready`、`mode`、接続先、画像制限を確認します。トップレベルの `provider` と `ready` は従来のGPT Image側の状態です。会話を識別できないクライアントではQwenを使用できません。
2. 新規生成と編集では `model` に `qwen-image-3.5` を明示します。初回の応答は `status=preview`、`submitted=false` で、まだ生成ジョブはありません。モックは外部の添付URLを取得しません。文字だけの新規生成から始め、同じ会話の出力IDを編集・資料に使えます。
3. `quote` の地域・推論範囲・金額、`input_roles` の順序、入力数、出力数、`parameters` の設定を確認します。モックで示す金額は参考額で、実際の課金はありません。プロファイル未設定時は見積額が未確認になります。
4. 実行が承認された範囲内で、同じツールに同じ引数と、見積もりから返った `request_id` と `confirmation` を渡します。条件を変更する場合は新しい依頼IDで見積もりを取り直します。通信障害時は依頼IDを変更せず、既存ジョブを照会してください。
5. `ia_get_status` と `ia_get_result` で進捗と完成画像を確認します。生成の受付が不明なら新しい生成要求を送らないでください。

モックの見積もり例です。別の依頼では新しい `request_id` を使用してください。

```json
{
  "model": "qwen-image-3.5",
  "request_id": "sample-qwen-001",
  "prompt": "A blue balloon above a meadow",
  "width": 1024,
  "height": 1024,
  "n": 1,
  "prompt_extend": false,
  "seed": 0
}
```

### 編集・再生成・回収

- `ia_edit` の `target_id` に同じ会話の完成画像を1枚指定します。厳密な継続編集は `consistent_edit=true`、補強OFF、RGB基準画像1枚です。透過入力のRGB背景色は本人の確認後に `rgb_background` へ指定します。`force_rgba=true` との併用はできません。
- 部分修正では `strokes` を指定します。`guide_from_mask=true` はガイドを画像2に加算し、`composite=true` はIA内だけで局所合成します。参照資料は添付、画像IDの順で、その後にテキストを送ります。役割と対象人物は `reference_roles`、`reference_people` で指定し、モデル向けの最終指示文にも反映します。
- `ia_regenerate` はQwenの完了ジョブから元の条件を復元します。会話・実行モード・接続先と版が変わった場合は停止します。別サービスには自動で切り替えません。元の出力を修正したい場合は `ia_edit` を使います。
- `ia_recover` の `operation=reprocess` は保存済みデータをローカル再処理します。`operation=resume` は同じタスクの結果照会・取得を再開します。新しい生成は行いません。後者には通信許可と回収可能なタスクが必要です。`ia_cancel` は `can_cancel` を確認して使用してください。
- `scope=all` と `allow_other_chat=true` でも別会話のQwen画像を閲覧・再利用できません。Qwen由来の拡大・編集結果も元の会話に限定します。従来の独立したGPT Image・SwinIRの明示的な全体検索は維持しています。
- IAとMCPのローカル連携には、IAの起動中だけ使う照合情報をOSの一時フォルダーに置きます。ブラウザ用の操作トークンだけではMCPの依頼として登録できません。同じOSユーザーのローカル環境と、会話識別情報を渡す接続元を信頼する個人利用向けの構成です。
- `.job-links/qwen-previews` に見積もりと依頼の照合用データ、画像IDを保存します。APIキー・署名付きURL・プロンプト本文は保存しません。会話との対応を保つため、更新時は `.job-links` を維持してください。

## v0.4 系の導入

1. [Image Atelier 本体 v0.8.0](https://github.com/acncagua/image-atelier/releases/tag/v0.8.0) とMCPのWindows用ZIPを同じ親フォルダーに展開します。`image-atelier` で本体のセットアップを済ませ、`start.cmd` で起動してください。
2. Python 3.12 と uv を用意し、`image-atelier-mcp` の `setup.cmd` を実行します。
3. ChatGPT Webで使う場合は [OpenAI公式のtunnel-client](https://github.com/openai/tunnel-client/releases/latest) を入手し、`bin\tunnel-client.exe` に配置します。[Web版の初回登録手順](#web版の初回登録再構築)に進みます。接続用のIDと認証情報は各自のアカウントで用意します。

ローカル実行対応ホストでは、リリースのローカル用プラグインZIPからも利用できます。ホストが uv と Python 3.12 を実行できる環境で、IAの実APIを有効にしてください。

## 登録後に実APIで使う

1. IAを別途起動し、利用するサービスの送信を許可します。
2. [start-live.bat](start-live.bat) をダブルクリックします。MCPと接続用トンネルが起動します。接続中は端末を開いておきます。終了するときはその端末で Ctrl+C を押します。
3. ChatGPTの新しい会話で `@Image Atelier` を選びます。接続だけを試す場合は「ia_get_capabilities で provider と ready だけ確認して」と依頼します。`openai` と `true` なら実APIを使う準備ができています。生成・編集・再生成にはAPI料金が発生します。

**Image Atelier** と **Image Atelier Web** は同じ個人用MCPの10ツールを利用します。更新後はChatGPT側でツールを更新し、`ia_recover` と `ia_generate` のQwen用引数を確認してください。両方に画像の指示文作成、アップスケール、修正履歴の追跡、生成後の視覚確認を行うSkillを登録しています。

v0.2.0では、Web版から接続済みアプリを参照します。旧版で作った `dist\image-atelier-mcp-chatgpt.zip` はトンネルIDの移行に使えます。個人用の登録が完了すると、起動時には `personal-tunnel.local.json` に記録されたIDと現在の関連付けを照合します。

### 初回の保存とキーの更新

初回はローカルMCP用のBearerトークン本体（先頭の `Bearer ` は省略）、トンネル用ランタイムAPIキーの順に入力し、それぞれ Enter を押します。入力中は文字が表示されません。両方の入力が終わると、Windows資格情報マネージャーにトンネルごとにまとめて保存します。同じPC・同じWindowsユーザーでの次回起動は `start-live.bat` のダブルクリックだけです。

キーを更新するときは [set-credentials.bat](set-credentials.bat) をダブルクリックします。新しい値はMCPの次回起動から使われます。Web用の接続ではPC側のトンネルクライアントがローカルMCPにBearerトークンを渡します。

保存先は「資格情報マネージャー」→「Windows 資格情報」→「汎用資格情報」の `ImageAtelierMCP/<トンネルID>` です。保存を解除するには対象の項目を削除します。次回起動時に再入力を求められます。

## Web版の初回登録・再構築

以下は初回登録と別のPCで再構築するときの手順です。PowerShellを `image-atelier-mcp` フォルダーで開いて実行してください。

1. [OpenAI Platform の Tunnels](https://platform.openai.com/settings/organization/tunnels) で本人専用のトンネルを選択します。Tunnels Read + Use 権限を持つランタイム API キーと、ローカルMCP用のランダムな英数字32文字以上のトークンを用意します。画像生成用のAPIキーはIA側で管理します。
2. **トンネルの利用者は画像の取得や有料の生成を実行できます。** 関連付けた組織・ワークスペースでトンネルを使える人が本人だけであることを確認し、次のコマンドを実行します。関連付けのIDが変わると次の起動時に停止します。組織内のメンバー変更はIDの照合では検知できないため、共有へ変更する前にこのMCPを停止してください。

```powershell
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
- 「@Image Atelier さっきの完成版を描き直さずに2倍にアップスケールして、結果を表示して」
- 「@Image Atelier 添付画像を3840×2160に拡大して。縦横比を保ち、足りない部分は透明にして」
- 「@Image Atelier 今の画像を作るのに使ったプロンプトを表示して」
- 「@Image Atelier このチャットで作った直近5件をサムネイル付きで見せて」
- 「@Image Atelier 今の絵から2回前の修正版を見せて。その版から分岐した案も探して」
- 「@Image Atelier 手首だけを直して。修正後に指のつながりと絵全体を確認し、まだ問題があれば追加で1回だけ直して」

[ia-prompt Skill](skills/ia-prompt/SKILL.md) が採用された条件を会話から組み立てます。IA は受け取った `prompt` をそのまま API に渡します。ChatGPT 標準の画像生成が内部で使うプロンプト・設定は取得できません。入力条件をそろえても同一の絵が再現される保証はありません。

### 参考画像を送れない場合

v0.4.1のSkillでは、予定した参考画像を1枚でも生成先に渡せない場合、再添付するか、その画像を使わずに進めるかを生成前に確認します。見た目を文章で補う場合も、今回の依頼について明示的な了承を待ちます。最初から参考画像を使わない依頼はそのまま進めます。この確認はSkillの動作で、MCPを直接呼び出すクライアントには適用されません。

## ローカルでアップスケールする

`ia_upscale` はIAのSwinIRをこのPCのGPUで実行します。元画像を残し、拡大後のPNGをIAの「アップスケール」履歴と設定した保存先に出力します。拡大処理に画像生成APIの料金はかかりません。生成や編集を別途依頼した場合は、その分の料金がかかります。

1. IAの[ローカルSwinIR](../image-atelier/docs/SWINIR.md)を設定します。`ia_get_capabilities` の `upscale.ready` はモデルと専用Pythonの存在、GPUワーカーのエラー有無を示します。実際のGPU動作はIAの「GPU・モデルを診断」で確認できます。
2. `source_id`（画像ID）、`source_job_id`（完成版が1枚のジョブID）、`source`（ChatGPTの添付）のどれか1つを指定します。複数枚の場合は `display_ids` から選んだ1枚の画像IDを使います。
3. `factor` は1倍超〜4倍の小数に対応し、既定は2倍です。1920×1088の2倍は3840×2176になります。幅と高さを指定する場合は倍率を省きます。比率が違う場合は `fit` で透明余白（既定の `pad`）、中央切り抜き（`crop`）、変形（`stretch`）を選べます。
4. 返された拡大ジョブの `job_id` で `ia_get_status` を確認します。処理中は `progress.done` と `progress.total` がタイル数を示します。完了後は `ia_get_result` でプレビューと原寸保存を利用できます。保存先への書き出しだけが失敗した場合は、再推論せずIAの「保存を再試行」を使います。

入力は各辺2048px以下、出力は各辺8192px以下かつ33,554,432画素以下です。出力の各辺は入力の4倍までです。`tile` は32〜512の8の倍数（既定192）、`overlap` は0以上タイル未満（既定8）で、合計4096タイルまでです。指定が上限を超えると登録前に停止します。原寸の転送上限を超えた場合はIAの保存先から取得してください。

## 履歴から修正を続ける

「さっきの絵」の対象が分からないときは、`ia_get_history` で同じ会話のGPT Image完成画像とSwinIRの拡大結果を検索します。既定は新しい順に5件で、`limit` は1〜20件です。候補が複数あるときは画像を見比べて選択します。拡大結果は `operation: "upscale"` で、`target_id` が拡大元の画像IDです。拡大元も履歴にあれば親をたどれます。拡大には生成プロンプトがないため、元の指示文は親ジョブから確認します。

| 探したい内容 | 指定方法 |
| --- | --- |
| この会話の直近の作品 | 引数なし。各ジョブの日時、ID、プロンプトの先頭120文字、画像IDと実寸などを取得 |
| サムネイル | `include_thumbnails: true` で完成画像を最大5枚。画像番号とIDを対応付けて返します |
| 以前の指示や期間 | `query` はプロンプト全文の部分一致。`model` はモデル名。`since` 以上、`before` 未満の日時を時差付きで指定 |
| 編集元をたどる | `job_id` または `asset_id` を指定。起点が `steps_back=0`、親は1、さらに前は2です |
| 別案を見つける | 起点と `direction: "children"` を指定して直接の派生ジョブを取得 |
| 導入前の履歴や別チャットを探す | 本人が範囲を広げるよう依頼した場合だけ `scope: "all"` を指定。同じ会話のジョブを先に返します |

修正元は実際の編集対象の画像IDから探します。参考資料は親に含めません。再生成は元ジョブIDを保存し、局所合成では `display_ids` に完成版を優先します。関連付けのない画像を再添付した場合や、元データが残っていない場合は追跡がそこで止まります。

MCPは [ChatGPTの匿名会話ID](https://developers.openai.com/plugins/reference) と、利用できる場合は匿名ユーザーIDをハッシュ化し、ジョブID・再生成元ID・実行種別との対応を `.job-links` に保存します。設定や画像履歴の本体は引き続きIAが管理します。対応ファイルはGitと配布ZIPに含めません。

導入前・IA画面から直接作った作品は `unassigned`（所属不明）です。会話IDが届かない場合は `chat_identified=false` と空の履歴を返します。別の会話と分かっている画像や、所属を照合できない登録済み画像の編集・参照・再生成は通常の呼び出しでは止まります。別の会話の特定画像を使うことを本人が明示した場合だけ `allow_other_chat: true` を指定します。この例外は別会話のQwen画像やその派生結果には適用されません。

生成・編集・再生成が完了したら、Skillは `inspect_image: true` で縮小画像を取得し、依頼箇所と絵全体を確認します。表示だけの依頼は軽量プレビューを使います。追加生成には本人の指示が必要です。「問題があれば再修正」とだけ指定した場合は追加1回までとし、回数が明示された場合はその上限に従います。視覚確認は細部の完全な検出を保証するものではありません。

## 10個のツール

| ツール | 入力と動作 |
| --- | --- |
| `ia_get_capabilities` | 引数なし。実行モード、ワーカー、対応モデル、寸法・画像数の制限と既定値を返します。`live_configured` は IA のローカル設定を示します。 |
| `ia_get_history` | 同じ会話の画像検索、元ジョブの追跡、派生ジョブの取得、サムネイルの確認。 |
| `ia_generate` | `prompt` が必須。添付の `references`、保存済みの `reference_ids`、各画像の `reference_roles` に対応します。 |
| `ia_edit` | `prompt` と、元絵の `target` または `target_id` が必須。参照画像や `strokes` による部分編集もできます。 |
| `ia_regenerate` | `source_job_id` に完了済みジョブを指定。元の入力、マスク、指示文、設定を復元し、明示された項目だけ変更します。Qwenでは登録時の実行モードと接続条件を維持します。 |
| `ia_upscale` | 画像1枚をローカルSwinIRで拡大。倍率または幅と高さを指定します。 |
| `ia_get_status` | 生成・拡大の `job_id` で進捗確認。`wait_seconds` を指定すると最大20秒待機します。 |
| `ia_get_result` | `job_id` で画像、送信条件、出力ID、生成時間、取得できた使用量・推定料金を返します。1枚に絞るには `asset_id` を指定します。 |
| `ia_recover` | Qwenの保存済み画像の再処理または同一タスクの回収を行います。 |
| `ia_cancel` | 生成は待機中のみ、拡大は実行中も取消要求が可能です。`can_cancel` を確認してください。送信後の課金は取り消せません。 |

新規生成の既定値は GPT Image 2.6 Sunburst、1920×1088、品質 medium、complexity high、PNG 1枚です。編集は元の寸法を優先します。指定時は幅と高さをセットで渡してください。モデルの制約は IA の capabilities に従います。局所合成の `composite` は元画像と同じ出力寸法が必要です。`strokes` は元画像左上からのピクセル座標で、例は `[{"width":40,"points":[[240,150],[320,170]]}]` です。

画像の並びは編集対象、添付した参照画像、IA の参照画像IDの順です。役割は参照画像ごとに指定し、画像に適用する指示はプロンプトにも含めます。添付ファイルは HTTPS の `oaiusercontent.com` とそのサブドメイン、`files.openai.com` から取得できます。期限切れの場合は画像を再添付してください。

実行ごとに新しい `request_id` を付けます。省略時は自動発行されます。同じ依頼を再送するときは同じ ID を使うと、IA の既存ジョブを参照できます。状態が `unknown` なら再送を止め、IAの履歴を確認します。`local_error` で保存済み応答がある場合はIAの再処理を使えます。

### 画像の表示と再取得

v0.2.2では、Webの画像欄へ軽いプレビューを渡し、局所合成した画像は完成版を先に表示します。「合成前を見る」と「完成版に戻る」で、同じジョブの保存済み画像を比較できます。複数枚生成した場合は矢印で切り替えられます。プレビューは長辺1024px以内で、1回分の縮小画像の合計を128KiB以内に調整します。画面の寸法表示はIAの保存画像のサイズです。

原寸で見るときは、**ChatGPTの回答が完了してから「原寸を開く」** を押してください。保存画像を分割して読み込み、SHA-256が一致したら原寸に切り替えます。「全体を表示」でプレビューに戻ります。v0.3.1では分割取得の上限は40MiBです。上限を超える場合はIAの履歴から取得してください。

### iPhone・iPadで原寸を保存・共有する

1. 保存する画像を選び、回答が完了したら「原寸を保存」または「共有」をタップします。事前に「原寸を開く」を押す必要はありません。
2. 「原寸の準備ができました」と表示されたら、同じボタンをもう一度タップします。すでに原寸を読み込んでいる場合は1回で操作できます。
3. 共有メニューが開いたら「画像を保存」「ファイルに保存」、または送るアプリを選びます。元の形式で保管するには「ファイルに保存」を使います。ChatGPTのダウンロード確認が開いた場合は「ダウンロード」を選びます。

表示中の版に対応するPNG・JPEG・WebPの原寸ファイルを渡します。合成前の画像を開いている場合はその画像が対象です。別の画像に切り替えると、次の操作で新しい原寸を取得します。

アプリ内の保存や共有が制限されている場合は原寸画像を表示します。画像を長押しするか、表示される場合は「ChatGPT経由で開く」→「原寸ファイルを開く」を選び、開いた先で保存・共有してください。「ChatGPT経由で開く」を選ぶと原寸画像がChatGPTにアップロードされます。旧プレビューの場合は、会話を開き直すか、同じジョブIDで保存画像の表示を依頼してください。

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

保存・共有の画面テストはPlaywrightのWebKitとMicrosoft Edgeを用意し、`node tests/preview.browser.mjs` を実行します。Playwrightを別の場所から使う場合は `PLAYWRIGHT_MODULE` にモジュールのURLを指定します。共有先とファイル送信はテスト用の模擬実装を使います。
