"""IA本体のテストモードを隔離した保存先と動的ポートで起動する。"""

import base64
from contextlib import contextmanager
import json
import socket
import sys
import threading
from pathlib import Path

import httpx
import uvicorn
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "image-atelier"))
import core
import server as ia_server
import local_config
import qwen_cloud
from imaging import png


@contextmanager
def fake_openai_client(**options):
    # IAが実際に組み立てたHTTPリクエストを受ける。ネットワークには送らない。
    def reply(request):
        assert request.headers["authorization"] == "Bearer local-test-only"
        if request.url.path == "/v1/images/generations":
            body = json.loads(request.content)
            (folder / "generation.json").write_text(json.dumps(body), encoding="utf-8")
            if body["prompt"] == "timeout":
                raise httpx.ReadTimeout("test")
        else:
            assert request.url.path == "/v1/images/edits"
            (folder / "edit.bin").write_bytes(request.content)
        raw = png(Image.new("RGB", (1024, 1024), "#63a796"))
        return httpx.Response(200, json={
            "data": [{"b64_json": base64.b64encode(raw).decode("ascii")}],
            "usage": {"input_tokens": 10, "output_tokens": 100,
                      "input_tokens_details": {"text_tokens": 10, "image_tokens": 0}},
        })
    with httpx.Client(transport=httpx.MockTransport(reply), trust_env=False) as client:
        yield client, {}

folder = Path(sys.argv[1])
local_config.CONFIG_PATH=folder/'empty-config.json'
fake_qwen = '--fake-qwen' in sys.argv
if fake_qwen:
    keys={}
    qwen_cloud.credentials.read=keys.get
    qwen_cloud.credentials.write=keys.__setitem__

    def fake_reply(request):
        if request.method=='POST':
            with (folder/'qwen-requests').open('a',encoding='utf-8') as f:
                f.write('submit\n')
            return httpx.Response(200,json={'output':{'task_id':'private-task'}})
        if request.url.host=='dashscope-result-sz.oss-cn-shenzhen.aliyuncs.com':
            assert 'authorization' not in request.headers
            return httpx.Response(200,content=png(Image.new('RGB',(512,512),'orange')))
        return httpx.Response(200,json={
            'output':{'task_id':'private-task','task_status':'SUCCEEDED','rewrite_status':'fallback','choices':[{'message':{'content':[
                {'image':'https://dashscope-result-sz.oss-cn-shenzhen.aliyuncs.com/example.png?Signature=private'}]}}]},
            'usage':{'input_image_count':1,'output_image_count':1,'output_width':512,'output_height':512}})

qwen_cloud.save_config(folder,qwen_cloud.Config(),
                       qwen_cloud.Profile('modelstudio','ap-northeast-1','global','ws-example','test','windows'),
                       qwen_cloud.Permissions(fake_qwen,fake_qwen,fake_qwen),
                       new_key='sk-dummy-mcp-only' if fake_qwen else '')
fake_api = "--fake-api" in sys.argv
if fake_api:
    core.openai_client = fake_openai_client
    core.api_key = ia_server.api_key = lambda: "local-test-only"

with socket.socket() as listener:
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    runner = Path(__file__).resolve().parents[2] / "image-atelier/tests/fake_upscale_runner.py"
    app = ia_server.create_app(folder, mock_gate=None if fake_api else threading.Event(), port=port,
                               qwen_mcp_live=fake_qwen,
                               gpu_runner=runner if "--real-swinir" not in sys.argv else None)
    if fake_qwen:
        app.state.store.cloud.http.transport=httpx.MockTransport(fake_reply)
    if "--real-swinir" not in sys.argv:
        model = folder / "mock-swinir.pth"
        model.write_text("normal", encoding="utf-8")
        app.state.gpu.configure({"python": sys.executable, "model": str(model)})
    app.state.store.set_settings({"output": str(folder / "exports"), "live": fake_api})
    config = uvicorn.Config(app, log_level="warning", access_log=False)
    server = uvicorn.Server(config)

    def shutdown_on_eof():
        sys.stdin.buffer.read(1)
        server.should_exit = True

    threading.Thread(target=shutdown_on_eof, daemon=True).start()
    print(port, flush=True)
    server.run(sockets=[listener])
    app.state.store.db.close()
