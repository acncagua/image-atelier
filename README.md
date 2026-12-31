# Image Atelier

Windows向けのローカル画像生成・編集UIです。OpenAI Images API、Qwen-Image-3.5のクラウドAPI、ComfyUI経由のSDXL・Qwen等の生成・編集、タグ補完、StrataとのVRAM共有、役割付き参照資料、マスクと局所合成、比較、履歴、予算管理に対応します。

## ダウンロード

| 配布物 | 用途 | 導入手順 |
| --- | --- | --- |
| [Image Atelier v0.8.0](https://github.com/acncagua/image-atelier/releases/tag/v0.8.0) | Windowsで画像を生成・編集する本体。ビルド済み画面を同梱 | [IAのREADME](image-atelier/README.md) |
| [Image Atelier MCP v0.5.0](https://github.com/acncagua/image-atelier/releases/tag/mcp-v0.5.0) | 起動中のIAとChatGPTやローカルMCPクライアントを接続する追加機能 | [MCPのREADME](image-atelier-mcp/README.md) |

本体だけで画像の生成・編集ができます。MCPも使う場合は両方のWindows用ZIPを同じ場所に展開し、`image-atelier` と `image-atelier-mcp` を並べます。

IA v0.8.0とMCP v0.5.0でQwen-Image-3.5に対応しました。[接続と有料生成の設定](image-atelier/docs/QWEN_IMAGE_3_5_SETUP.md)を済ませると、送信前に画像と料金を確認し、生成・編集・結果回収ができます。

IA v0.7.1ではジョブ履歴の更新を差分取得に変更し、応答が遅いときも同じジョブの状態を確認できるようにしました。MCP v0.4.1のSkillは参考画像を送れない場合に生成前に確認します。

IA v0.7.0ではGPT Image 2.6の生成設定とアニメーションGIF、Qwen Image 2.1 Turbo、LoRA、プロンプト入力パネルを追加しました。

MCP v0.4.0では、ChatGPTから「さっきの画像を2倍に拡大して」と依頼できます。[ローカルのSwinIRでアップスケール](image-atelier-mcp/README.md#ローカルでアップスケールする)し、元の画像を残してPNGを保存します。拡大処理に画像生成APIの料金はかかりません。

同じ会話の履歴から拡大元や修正前の画像をたどれます。プレビューの「原寸を保存」と「共有」は拡大後の画像にも使えます。[iPhone・iPadでの保存と共有の手順](image-atelier-mcp/README.md#iphoneipadで原寸を保存共有する)も参照してください。

ローカルモデルの設定と試験条件は[ComfyUI準備・検証記録](image-atelier/docs/COMFYUI_SETUP.md)を参照してください。

APIキーは `image-atelier/config.local.json` または環境変数 `OPENAI_API_KEY` でローカルに設定します。APIキー設定、画像、履歴DB、出力、ローカル試験スクリプトはリポジトリに含めません。

初期設定は外部APIを呼ばないモックです。実APIの利用には別途API料金が発生します。
