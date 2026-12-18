# Image Atelier

Windows向けのローカル画像生成・編集UIです。OpenAI Images API、ComfyUI経由のSDXL・Qwen等の生成・編集、タグ補完、StrataとのVRAM共有、役割付き参照資料、マスクと局所合成、比較、履歴、予算管理に対応します。

## ダウンロード

| 配布物 | 用途 | 導入手順 |
| --- | --- | --- |
| [Image Atelier v0.7.0](https://github.com/acncagua/image-atelier/releases/tag/v0.7.0) | Windowsで画像を生成・編集する本体。ビルド済み画面を同梱 | [IAのREADME](image-atelier/README.md) |
| [Image Atelier MCP v0.3.1](https://github.com/acncagua/image-atelier/releases/tag/mcp-v0.3.1) | 起動中のIAとChatGPTやローカルMCPクライアントを接続する追加機能 | [MCPのREADME](image-atelier-mcp/README.md) |

本体だけで画像の生成・編集ができます。MCPも使う場合は両方のWindows用ZIPを同じ場所に展開し、`image-atelier` と `image-atelier-mcp` を並べます。

IA v0.7.0ではGPT Image 2.6の生成設定とアニメーションGIF、Qwen Image 2.1 Turbo、LoRA、プロンプト入力パネルを追加しました。

MCP v0.3.1では、ChatGPTのプレビューに「原寸を保存」と「共有」を追加しました。[iPhone・iPadでの保存と共有の手順](image-atelier-mcp/README.md#iphoneipadで原寸を保存共有する)を参照してください。同じ会話の画像履歴から、修正元や別案もたどれます。

ローカルモデルの設定と試験条件は[ComfyUI準備・検証記録](image-atelier/docs/COMFYUI_SETUP.md)を参照してください。

APIキーは `image-atelier/config.local.json` または環境変数 `OPENAI_API_KEY` でローカルに設定します。APIキー設定、画像、履歴DB、出力、ローカル試験スクリプトはリポジトリに含めません。

初期設定は外部APIを呼ばないモックです。実APIの利用には別途API料金が発生します。
