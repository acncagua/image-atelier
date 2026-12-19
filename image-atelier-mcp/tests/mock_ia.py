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
fake_api = "--fake-api" in sys.argv
if fake_api:
    core.openai_client = fake_openai_client
    core.api_key = ia_server.api_key = lambda: "local-test-only"

with socket.socket() as listener:
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    runner = Path(__file__).resolve().parents[2] / "image-atelier/tests/fake_upscale_runner.py"
    app = ia_server.create_app(folder, mock_gate=None if fake_api else threading.Event(), port=port,
                               gpu_runner=runner if "--real-swinir" not in sys.argv else None)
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
