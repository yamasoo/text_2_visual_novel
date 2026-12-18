"""本機端點的安全閘：ComfyUI 位址白名單、模型清單要 POST、本機引擎只能啟動設定檔或偵測到的執行檔。"""
from fastapi.testclient import TestClient

from t2vn import server as server_mod
from t2vn.llm import ReplayLLM
from t2vn.server import create_app
from tests.studio.test_studio import imported


def _client(tmp_path):
    config, _ = imported(tmp_path)
    return TestClient(create_app(config, llm_factory=lambda: ReplayLLM([])), base_url="http://127.0.0.1:7866")


def test_comfyui_models_requires_post(tmp_path):
    http = _client(tmp_path)
    assert http.get("/api/settings/comfyui/models").status_code == 405


def test_comfyui_models_rejects_foreign_base_url(tmp_path):
    http = _client(tmp_path)
    r = http.post("/api/settings/comfyui/models", json={"base_url": "http://example.com:8188"})
    assert r.status_code == 400
    assert "本機" in r.json()["error"]


def test_comfyui_models_accepts_loopback_and_uses_backend(tmp_path, monkeypatch):
    called = {}

    class FakeBackend:
        def __init__(self, url):
            called["url"] = url

        def models(self):
            return {"lora": ["a"]}

    monkeypatch.setattr(server_mod.art_gen, "VendorBackend", FakeBackend)
    http = _client(tmp_path)
    r = http.post("/api/settings/comfyui/models", json={"base_url": "http://127.0.0.1:8188"})
    assert r.status_code == 200 and r.json() == {"lora": ["a"]}
    assert called["url"] == "http://127.0.0.1:8188"


def test_comfyui_test_rejects_foreign_base_url(tmp_path):
    http = _client(tmp_path)
    r = http.post("/api/settings/comfyui/test", json={"base_url": "http://169.254.169.254"})
    assert r.status_code == 400


def test_llama_start_rejects_unknown_bin_path(tmp_path):
    http = _client(tmp_path)
    r = http.post("/api/runtime/llama/start", json={"engine": "llama", "bin_path": str(tmp_path / "fake" / "llama-server.exe"),
                                                   "model_path": str(tmp_path / "m.gguf")})
    assert r.status_code == 400
    assert "執行檔" in r.json()["error"]


def test_llama_start_rejects_unknown_bat_path(tmp_path):
    http = _client(tmp_path)
    r = http.post("/api/runtime/llama/start", json={"bat_path": str(tmp_path / "evil.bat")})
    assert r.status_code == 400
    assert "啟動器" in r.json()["error"]
