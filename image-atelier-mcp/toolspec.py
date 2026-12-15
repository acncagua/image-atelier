"""Image Atelier の MCP ツール定義。ChatGPT の添付ファイルは最上位で受け取る。"""

from mcp import types

VIEW_URI = "ui://image-atelier/preview-v2.html"
LEGACY_VIEW_URI = "ui://image-atelier/preview-v1.html"
VIEW_TYPE = "text/html;profile=mcp-app"
INSTRUCTIONS = (
    "Image Atelier（IA）の画像生成・編集専用。会話の確定事項と画像ごとの役割を含む最終指示文を"
    "prompt にまとめる。ia_get_capabilities で接続先と寸法を確認。新規は ia_generate、元絵を修正する"
    "場合は ia_edit、同じ入力で再生成する場合は ia_regenerate。各実行は別の request_id を使い、"
    "通信再試行時だけ同じ ID を使う。受け取った job_id で ia_get_status を確認し、完了後に"
    " ia_get_result に job_id だけを渡して完成版を表示する。合成前の画像は明示的に依頼された場合のみ指定。"
    "表示時に画像ファイルを再作成しない。unknown 時は自動再送しない。mock は試験画像と明示する。"
)


def obj(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required),
            "additionalProperties": False}


def array(items, maximum, description):
    return {"type": "array", "items": items, "maxItems": maximum, "description": description}


def integer(minimum, maximum, description):
    return {"type": "integer", "minimum": minimum, "maximum": maximum, "description": description}


ID = {"type": "string", "pattern": "^(?:[0-9a-f]{32}|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})$"}
FILE = obj({
    "download_url": {"type": "string", "maxLength": 16384},
    "file_id": {"type": "string", "minLength": 1, "maxLength": 512},
    "mime_type": {"type": "string"},
    "file_name": {"type": "string"},
}, ("download_url", "file_id"))

OPTIONS = {
    "model": {"type": "string", "description": "ia_get_capabilities にある GPT Image モデル名。"},
    "width": integer(16, 3840, "幅。高さと一緒にピクセル単位で指定。"),
    "height": integer(16, 3840, "高さ。幅と一緒にピクセル単位で指定。"),
    "quality": {"type": "string", "enum": ["auto", "low", "medium", "high", "xhigh", "max"]},
    "complexity": {"type": "string", "enum": ["low", "medium", "high"],
                   "description": "モデルが対応する場合のみ指定。"},
    "format": {"type": "string", "enum": ["png", "jpeg", "webp"]},
    "n": integer(1, 4, "生成枚数。既定は1枚。"),
}
REQUEST = {
    "request_id": {"type": "string", "pattern": "^[a-zA-Z0-9_-]{8,96}$",
                   "description": "実行単位の一意なID。通信再試行時は同じIDを再利用。省略時に自動発行。"},
    "prompt": {"type": "string", "minLength": 1, "maxLength": 32000,
               "description": "APIへそのまま送る最終指示文。各画像の役割・変更点・維持条件も含める。"},
    **OPTIONS,
}
INPUTS = {
    "references": array(FILE, 8, "Chatの添付画像。編集対象を含め最大8枚。"),
    "reference_ids": array(ID, 8, "IAの画像ID。添付した参照画像の後ろにこの順で追加。"),
    "reference_roles": array({"type": "string", "enum": ["reference", "face", "body", "style", "outfit"]},
                             8, "添付→IDの順に参照画像ごとに1つ。省略時はreference。"),
}
POINT = {"type": "array", "items": {"type": "number", "minimum": 0, "maximum": 40000000},
         "minItems": 2, "maxItems": 2}
STROKE = obj({
    "width": {"type": "number", "minimum": 1, "maximum": 1000},
    "points": {**array(POINT, 10000, "元画像の左上を原点としたピクセル座標 [x,y] の列。"), "minItems": 1},
    "erase": {"type": "boolean"},
}, ("width", "points"))
EDIT = {
    "target": {**FILE, "description": "Chatの編集対象画像。target_idとのいずれか1つ。"},
    "target_id": {**ID, "description": "IAの編集対象画像ID。"},
    "strokes": array(STROKE, 2000, "マスクの筆跡。省略時は通常編集。"),
    "composite": {"type": "boolean", "description": "マスク外を元絵で合成。元絵と同じ寸法が必要。"},
    "feather": {"type": "number", "minimum": 0, "maximum": 100,
                "description": "局所合成時のマスク境界のぼかし幅。"},
}


def tool(name, title, description, schema, *, write=False, files=(), view=False):
    meta = {}
    if files:
        meta["openai/fileParams"] = list(files)
    if view:
        meta.update({"ui": {"resourceUri": VIEW_URI}, "openai/outputTemplate": VIEW_URI})
    return types.Tool(
        name=name, title=title, description=description, inputSchema=schema, _meta=meta,
        annotations=types.ToolAnnotations(
            readOnlyHint=not write, destructiveHint=name == "ia_cancel",
            openWorldHint=bool(files), idempotentHint=not write,
        ),
    )


TOOLS = [
    tool("ia_get_capabilities", "IAの設定を確認", "利用可能なGPT Imageの設定、解像度制限、接続状態と実行モードを取得。",
         obj({})),
    tool("ia_generate", "イラストを生成", "IAで新規生成。参照画像も指定可能。実APIでは課金される。job_idを返す。",
         obj({**REQUEST, **INPUTS}, ("prompt",)), write=True, files=("references",)),
    tool("ia_edit", "画像を編集", "IAで元画像を編集。画像1は編集対象、画像2以降は参照資料。実APIでは課金される。",
         obj({**REQUEST, **INPUTS, **EDIT}, ("prompt",)), write=True, files=("target", "references")),
    tool("ia_regenerate", "条件を復元して再生成",
         "以前の入力・プロンプト・設定を復元し指定項目だけ変更。出力画像の修正にはia_editを使う。実APIでは課金される。",
         obj({"source_job_id": ID, **REQUEST}, ("source_job_id",)), write=True),
    tool("ia_get_status", "進捗を確認", "IAのジョブ状態を取得。処理中は最大20秒待機できる。結果不明時の自動再送は禁止。",
         obj({"job_id": ID, "wait_seconds": integer(0, 20, "終了まで待機する秒数の上限。既定は0。")}, ("job_id",))),
    tool("ia_get_result", "生成画像を表示",
         "保存済みの完成画像を表示。通常はjob_idだけ指定。Webではプレビュー内で原寸も開けます。添付リンクの作成は不要。",
         obj({"job_id": ID, "asset_id": {**ID, "description": "特定の1枚だけを取得。局所合成後はcompositeが完成版。"},
              "original": {"type": "boolean", "description": "直接接続用の原寸取得。Webでは表示欄から原寸を読み込む。"},
              "inspect_image": {"type": "boolean", "description": "画像の視覚的な分析を依頼された時だけtrue。表示だけなら省略。"},
              "image_part": integer(0, 127, "原寸表示ボタンの内部取得用。会話から指定しない。")},
             ("job_id",)), view=True),
    tool("ia_cancel", "待機ジョブを取り消す", "指定した待機中のジョブを取り消す。送信開始後は取消不可。",
         obj({"job_id": ID}, ("job_id",)), write=True),
]
