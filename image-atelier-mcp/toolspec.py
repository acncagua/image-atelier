"""Image Atelier の MCP ツール定義。ChatGPT の添付ファイルは最上位で受け取る。"""

from mcp import types

VIEW_URI = "ui://image-atelier/preview-v3.html"
LEGACY_VIEW_URIS = ("ui://image-atelier/preview-v1.html", "ui://image-atelier/preview-v2.html")
VIEW_TYPE = "text/html;profile=mcp-app"
INSTRUCTIONS = (
    "Image Atelier（IA）で生成・編集する。『前の画像』のIDが不明なら ia_get_history でこの会話だけを検索。"
    "他の会話やIA全体の最新作に自動で切り替えない。候補が曖昧なら画像を確認してユーザーに選んでもらう。"
    "ia_get_capabilities で設定を確認。会話の確定事項と資料の役割を prompt にまとめ、"
    "新規は ia_generate、元絵の修正は ia_edit、元の条件で再生成は ia_regenerate。"
    "Qwen-Image-3.5はmodel=qwen-image-3.5を明示し、初回の見積もりで送信先・枚数・金額を確認。"
    "承認後に同じ条件・request_idとconfirmationを渡す。別会話の利用不可。回収はia_recover、再生成しない。"
    "今の絵を保った拡大・高解像度化には ia_upscale を使う。ローカルSwinIRの準備状態は upscale.ready で確認。"
    "有料の再生成へ自動で切り替えない。"
    "実行ごとに固有の request_id を使い、通信再試行時だけ同じIDを維持する。ia_get_status で完了を確認後、"
    "生成・編集・拡大結果は ia_get_result(job_id, inspect_image=true) の完成画像を実際に見て点検。"
    "表示だけなら job_id だけを渡す。追加の有料修正はユーザーの許可範囲内だけ。unknown 時は再送禁止。"
    "mock は試験画像と明示する。"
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

QWEN_MODEL = "qwen-image-3.5"
QWEN_FIELDS = {
    "auto_size": {"type":"boolean","description":"出力寸法はモデルに任せ、2Kで見積もる。"},
    "seed": {"type":["integer","null"],"minimum":0,"maximum":2147483647,"description":"nullでランダム。"},
    "prompt_extend": {"type":"boolean","description":"プロンプト補強。"},
    "prompt_extend_mode": {"type":"string","enum":["direct","agent"]},
    "enable_thinking": {"type":"boolean"},
    "watermark": {"type":"boolean"},
    "consistent_edit": {"type":"boolean","description":"元画像を使う継続編集。force_rgbaと排他。"},
    "force_rgba": {"type":"boolean","description":"透過PNGの強制出力。"},
    "experimental_multi": {"type":"boolean","description":"複数画像での継続編集を明示的に選ぶ。"},
    "rgb_background": {"type":"string","pattern":"^#[0-9A-Fa-f]{6}$","description":"同意済みのRGB合成色。"},
    "guide_from_mask": {"type":"boolean","description":"着色ガイドを画像2として追加。入力1枚分の料金。"},
}
OPTIONS = {
    "model": {"type": "string", "description": "GPT Imageモデル名またはqwen-image-3.5。Qwenの初回は見積もり。"},
    "width": integer(16, 5792, "幅と高さをセットで指定。制限はモデルごとに確認。"),
    "height": integer(16, 5792, "高さ。幅とセットで指定。"),
    "quality": {"type": "string", "enum": ["auto", "low", "medium", "high", "xhigh", "max"]},
    "complexity": {"type": "string", "enum": ["low", "medium", "high"],
                   "description": "モデルが対応する場合のみ指定。"},
    "format": {"type": "string", "enum": ["png", "jpeg", "webp"]},
    "n": integer(1, 6, "生成枚数。Qwenは6枚まで、GPT Imageは4枚まで。"),
}
REQUEST = {
    "request_id": {"type": "string", "pattern": "^[a-zA-Z0-9_-]{8,96}$",
                   "description": "実行単位の一意なID。通信再試行時は同じIDを再利用。省略時に自動発行。"},
    "prompt": {"type": "string", "minLength": 1, "maxLength": 32000,
               "description": "APIへそのまま送る最終指示文。各画像の役割・変更点・維持条件も含める。"},
    "allow_other_chat": {"type": "boolean",
                         "description": "他のチャットの特定画像を使うようユーザーが明示したときのみtrue。"},
    **OPTIONS,
    **QWEN_FIELDS,
    "confirmation": {"type":"string","pattern":"^[a-f0-9]{64}$","description":"Qwen見積もり確認後に同じ条件でのみ指定。"},
}
HISTORY = {
    "scope": {"type": "string", "enum": ["chat", "all"], "default": "chat",
              "description": "chatはこの会話のみ。allはユーザーがIA全体の検索を明示したとき専用。同一会話を優先。"},
    "limit": {**integer(1, 20, "返すジョブ数。既定5件。"), "default": 5},
    "job_id": {**ID, "description": "修正履歴をたどる起点のジョブID。"},
    "asset_id": {**ID, "description": "起点の出力画像ID。job_idとの併用不可。"},
    "direction": {"type": "string", "enum": ["ancestors", "children"],
                  "description": "起点がある場合、ancestorsは起点から1つずつ過去へ、childrenは直接派生した版を列挙。"},
    "query": {"type": "string", "minLength": 1, "maxLength": 200, "description": "指示文の部分一致検索。"},
    "model": {"type": "string", "minLength": 1, "maxLength": 100},
    "since": {"type": "string", "maxLength": 40, "description": "この時刻以降。タイムゾーン付きISO 8601。"},
    "before": {"type": "string", "maxLength": 40, "description": "この時刻より前。タイムゾーン付きISO 8601。"},
    "include_thumbnails": {"type": "boolean", "description": "画像を見分けるため先頭から最大5枚の縮小画像も取得。"},
}
INPUTS = {
    "references": array(FILE, 10, "添付画像。元画像・ガイド込みでQwenは10枚、GPT Imageは8枚まで。"),
    "reference_ids": array(ID, 10, "IAの画像ID。添付した参照画像の後ろにこの順で追加。"),
    "reference_roles": array({"type": "string", "enum": ["reference", "face", "body", "style", "outfit",
                             "background","pose","composition","lighting","palette"]},
                             10, "添付→IDの順に参照画像ごとに1つ。省略時はreference。"),
    "reference_people": array({"type":"string","maxLength":240},10,"Qwenの参照画像ごとの対象人物。"),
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
UPSCALE = {
    "source_id": {**ID, "description": "拡大元のIA画像ID。通常は完成版のdisplay_idsから1枚選ぶ。"},
    "source_job_id": {**ID, "description": "完成画像が1枚だけの元ジョブID。複数枚ならsource_idで選ぶ。"},
    "source": {**FILE, "description": "Chatの添付画像を1枚だけ拡大。"},
    "factor": {"type": "number", "exclusiveMinimum": 1, "maximum": 4,
               "description": "倍率。寸法指定と併用不可。両方省略時は2倍。"},
    "width": integer(1, 8192, "拡大後の幅。高さと組で指定。"),
    "height": integer(1, 8192, "拡大後の高さ。幅と組で指定。"),
    "fit": {"type": "string", "enum": ["pad", "crop", "stretch"],
            "description": "寸法指定時の比率調整。既定padは透明余白、cropは中央切り抜き、stretchは変形。"},
    "tile": {**integer(32, 512, "処理タイルの辺。8の倍数。既定192。"), "multipleOf": 8},
    "overlap": integer(0, 511, "タイルの重なり。tile未満。既定8。"),
    "request_id": REQUEST["request_id"],
    "allow_other_chat": REQUEST["allow_other_chat"],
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
    tool("ia_get_capabilities", "IAの設定を確認", "GPT Image・Qwenの設定、接続状態、ローカルSwinIRの準備状態と寸法制限を取得。",
         obj({})),
    tool("ia_get_history", "このチャットの画像履歴を確認",
         "前回の画像・修正元・別の版を探す。通常は引数なしで同じチャットのGPT Image・Qwen・拡大結果を新しい順に取得。"
         "起点指定で親子関係を追跡。見つからないときは他チャットの画像を推測せず、対象を確認する。",
         obj(HISTORY)),
    tool("ia_generate", "イラストを生成", "IAで新規生成。Qwenは初回に見積もり、確認後にjob_idを返す。実APIでは課金される。",
         obj({**REQUEST, **INPUTS}, ("prompt",)), write=True, files=("references",)),
    tool("ia_edit", "画像を編集", "画像1は編集対象、ガイド使用時は画像2がガイド、以降は参照資料。Qwenの初回は見積もり。実APIでは課金される。",
         obj({**REQUEST, **INPUTS, **EDIT}, ("prompt",)), write=True, files=("target", "references")),
    tool("ia_regenerate", "条件を復元して再生成",
         "以前の入力・プロンプト・設定を復元し指定項目だけ変更。出力画像の修正にはia_editを使う。実APIでは課金される。",
         obj({"source_job_id": ID, **REQUEST}, ("source_job_id",)), write=True),
    tool("ia_upscale", "画像をアップスケール",
         "元絵をローカルGPUのSwinIRで拡大して別のPNGに保存。API料金なし。source_id、source_job_id、sourceのいずれか1つ。"
         "倍率（既定2倍）または幅と高さを指定。返されたjob_idでia_get_status、ia_get_resultを使う。",
         obj(UPSCALE), write=True, files=("source",)),
    tool("ia_get_status", "進捗を確認", "生成・拡大ジョブの状態を取得。処理中は最大20秒待機できる。結果不明時の自動再送は禁止。",
         obj({"job_id": ID, "wait_seconds": integer(0, 20, "終了まで待機する秒数の上限。既定は0。")}, ("job_id",))),
    tool("ia_get_result", "生成画像を表示",
         "保存済みの完成画像を表示。通常はjob_idだけ指定。表示欄の「原寸を保存」「共有」で元ファイルを扱えます。添付リンクの作成は不要。",
         obj({"job_id": ID, "asset_id": {**ID, "description": "特定の1枚だけを取得。局所合成後はcompositeが完成版。"},
              "original": {"type": "boolean", "description": "直接接続用の原寸取得。Webでは表示欄から原寸を読み込む。"},
              "inspect_image": {"type": "boolean", "description": "画像の視覚的な分析を依頼された時だけtrue。表示だけなら省略。"},
              "image_part": integer(0, 127, "原寸表示ボタンの内部取得用。会話から指定しない。")},
             ("job_id",)), view=True),
    tool("ia_recover", "Qwen結果を回収", "同じ会話のQwenジョブで保存済み画像を再処理、または元のタスクを再照会する。新規生成なし。",
         obj({"job_id":ID,"operation":{"type":"string","enum":["reprocess","resume"]}},
             ("job_id","operation")), write=True),
    tool("ia_cancel", "ジョブを取り消す", "IA待機中、または対応するQwenクラウドの待機中。ローカル拡大は実行中も取消要求が可能。can_cancelを参照。",
         obj({"job_id": ID}, ("job_id",)), write=True),
]
