"""v1.6.2 短篇小說匯入（short_lab）多幕 MiniMax 動畫＋串接完整短片測試。"""
from __future__ import annotations

import io
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image
from starlette.testclient import TestClient

from t2vn import short_lab, single_scene, video_stitch
from t2vn.config import parse_config
from t2vn.server import create_app


def _png_bytes(size=(640, 360), color=(40, 70, 110)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def _make_config(tmp_path: Path):
    lib = tmp_path / "lib"
    lib.mkdir(exist_ok=True)
    proj = tmp_path / "proj"
    proj.mkdir(exist_ok=True)
    return parse_config(
        {
            "project_root": str(proj),
            "book_library": {"path": str(lib), "access": "read_only"},
            "features": {"adult_mode": True},
            "books": [],
        },
        base_dir=tmp_path,
    )


def _fake_object_info() -> dict:
    return {
        "MiniMaxH3ReferenceToVideo": {"input": {"required": {}, "optional": {}}},
        "MiniMaxH3ImageToVideo": {"input": {"required": {}, "optional": {}}},
        "MiniMaxH3AddGuide": {"input": {"required": {}, "optional": {}}},
        "CreateVideo": {"input": {"required": {}, "optional": {}}},
        "SaveVideo": {"input": {"required": {}, "optional": {}}},
        "UNETLoader": {"input": {"required": {"unet_name": [["minimax/minimax_h3_ref2va_pruned_int8_convrot.safetensors"]]}}},
        "CLIPLoaderGGUF": {"input": {"required": {"clip_name": [["MiniMax-H3-TextEncoder-Qwen3VL-32B-11.5G_vis.gguf"]]}}},
        "VAELoader": {
            "input": {
                "required": {
                    "vae_name": [[
                        "minimax_h3_video_vae_int8_convrot.safetensors",
                        "minimax_h3_audio_vae_fp32.safetensors",
                    ]]
                }
            }
        },
        "LoraLoaderModelOnly": {"input": {"required": {"lora_name": [["minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16.safetensors"]]}}},
        "VAEDecodeTiled": {"input": {"required": {}}},
    }


class _FakeMinimaxBackend:
    def __init__(self) -> None:
        self.uploaded: list[str] = []
        self.workflows: list[dict] = []

    def object_info(self) -> dict:
        return _fake_object_info()

    def upload(self, data: bytes, filename: str) -> str:
        assert data.startswith(b"\x89PNG")
        self.uploaded.append(filename)
        return f"t2vn_minimax/{filename}"

    def run_video(self, workflow: dict, should_stop) -> list[tuple[str, bytes]]:
        assert not should_stop()
        self.workflows.append(workflow)
        return [(".mp4", b"\x00\x00\x00\x18ftypmp42fake-short-scene")]


def _setup_short_with_images(tmp_path: Path):
    cfg = _make_config(tmp_path)
    work = cfg.works_dir / "_lab"
    work.mkdir(parents=True, exist_ok=True)
    raw = "# 測試短篇\n\n第一幕，兩人在吧檯輕聲交談。\n\n---\n\n第二幕，氣氛漸漸升溫，彼此靠近。\n\n---\n\n第三幕，窗外夜雨落下，兩人相視微笑。"
    meta = short_lab.create(cfg, work, raw_text=raw, filename="demo.txt")
    meta = short_lab.make_plan(cfg, work, meta["id"], llm=None, rating="r18", scene_count=3)
    folder = short_lab.short_dir(work, meta["id"])
    for sc in meta["plan"]["scenes"]:
        (folder / f"scene_{sc['id']}.png").write_bytes(_png_bytes((640, 360)))
    return cfg, work, meta


def test_save_scene_video_config_and_suggest_motion(tmp_path: Path):
    cfg, work, meta = _setup_short_with_images(tmp_path)
    short_id = meta["id"]

    # 儲存單幕動畫設定
    saved = short_lab.save_scene_video_config(
        cfg, work, short_id, "sc01",
        {"duration_sec": 5, "motion_preset": "lean_in", "motion_pace": "slow", "subject_action": "smiles softly"},
    )
    assert saved["video"]["duration_sec"] == 5
    assert saved["video"]["audio_mode"] == "off"
    assert saved["video"]["motion_preset"] == "lean_in"
    assert saved["video"]["subject_action"] == "smiles softly"

    # update_plan 應保留既有 scene["video"] 設定，且向下相容舊幕次
    loaded = short_lab.load(work, short_id)
    updated = short_lab.update_plan(cfg, work, short_id, {"aspect": "landscape"})
    assert updated["plan"]["scenes"][0]["video"]["motion_preset"] == "lean_in"
    assert "video" not in updated["plan"]["scenes"][1]

    # suggest_scene_motion 應能對一般與成人幕產生英文建議
    sug_sfw = short_lab.suggest_scene_motion({
        "rating": "all",
        "scene_tags": "bar counter, talking",
        "script": [{"type": "dialogue", "speaker": "主角", "text": "安靜一下。", "camera": "face"}],
    })
    assert sug_sfw["motion_preset"] == "gentle_idle"
    assert "speaks naturally" in sug_sfw["subject_action"]
    assert "pushes in" in sug_sfw["camera_note"]

    sug_r18 = short_lab.suggest_scene_motion({
        "rating": "r18",
        "clothing_state": "nude",
        "scene_tags": "intimate, blush",
        "script": [{"type": "narration", "speaker": "旁白", "text": "律動加快", "rhythm": 3, "fx": "shake"}],
    })
    assert sug_r18["motion_preset"] == "forward_back"
    assert sug_r18["motion_pace"] == "fast"
    assert sug_r18["camera_intensity"] == "handheld"


def test_generate_scene_videos_resume_and_stop(tmp_path: Path):
    cfg, work, meta = _setup_short_with_images(tmp_path)
    short_id = meta["id"]
    fake = _FakeMinimaxBackend()

    # 模擬在第 1 幕完成後觸發 should_stop
    def stop_after_one() -> bool:
        return len(fake.workflows) >= 1

    res1 = short_lab.generate_scene_videos(
        cfg, work, short_id,
        backend=fake,
        should_stop=stop_after_one,
    )
    assert res1["generated"] == ["sc01"]
    assert res1["stopped"] is True
    assert len(fake.workflows) == 1
    # 確認預設靜音（無 decode_audio）且不釘尾幀（只有 guide_1 frame_idx=0）
    assert "decode_audio" not in fake.workflows[0]
    assert fake.workflows[0]["guide_1"]["inputs"]["frame_idx"] == 0
    assert "guide_2" not in fake.workflows[0]

    # 斷點續跑：再次整批執行應略過已完成的 sc01，只算 sc02 與 sc03
    res2 = short_lab.generate_scene_videos(cfg, work, short_id, backend=fake)
    assert res2["skipped"] == ["sc01"]
    assert res2["generated"] == ["sc02", "sc03"]
    assert res2["stopped"] is False
    assert len(fake.workflows) == 3

    vids = short_lab.list_videos(work, short_id)
    assert {v["name"] for v in vids} == {"scene_sc01.mp4", "scene_sc02.mp4", "scene_sc03.mp4"}

    # 路徑安全檢查
    with pytest.raises(short_lab.ShortError):
        short_lab.video_file_path(work, short_id, "../short.json")
    with pytest.raises(short_lab.ShortError):
        short_lab.video_file_path(work, short_id, "scene_sc01.exe")


def test_concat_short_video_and_server_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg, work, meta = _setup_short_with_images(tmp_path)
    short_id = meta["id"]

    def fake_subprocess_run(cmd, **kwargs):
        if "ffprobe" in cmd[0]:
            payload = json.dumps({
                "streams": [{"codec_type": "video", "width": 640, "height": 352, "avg_frame_rate": "24/1"}],
                "format": {"duration": "4.0"},
            })
            return SimpleNamespace(returncode=0, stdout=payload, stderr="")
        out_file = Path(cmd[-1])
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_bytes(b"\x00\x00\x00\x18ftypmp42full-short-video")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(video_stitch, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(video_stitch, "find_ffprobe", lambda: "ffprobe")
    monkeypatch.setattr(video_stitch.subprocess, "run", fake_subprocess_run)
    monkeypatch.setattr(single_scene, "VendorMinimaxBackend", lambda base_url, timeout=3600: _FakeMinimaxBackend())

    app = create_app(cfg, llm_factory=lambda *a, **kw: None)
    with TestClient(app, base_url="http://127.0.0.1:7866") as client:
        # 1. 取得動作建議並存單幕設定
        r_sug = client.get(f"/api/lab/short/{short_id}/scene/sc01/video-suggest")
        assert r_sug.status_code == 200
        assert "subject_action" in r_sug.json()["suggestion"]

        r_cfg = client.post(
            f"/api/lab/short/{short_id}/scene/sc01/video-config",
            json={"duration_sec": 4, "audio_mode": "off", "motion_preset": "gentle_idle"},
        )
        assert r_cfg.status_code == 200
        assert r_cfg.json()["video"]["duration_sec"] == 4

        # 2. 批次生成全部幕次 MP4
        r_gen = client.post(f"/api/lab/short/{short_id}/videos/generate", json={"turbo": True})
        assert r_gen.status_code == 200
        gid = r_gen.json()["id"]
        final = None
        for _ in range(60):
            st = client.get(f"/api/fe-jobs/{gid}").json()
            if st.get("status") in ("done", "error", "stopped"):
                final = st
                break
            time.sleep(0.05)
        assert final is not None and final.get("status") == "done", final
        assert final["result"]["generated"] == ["sc01", "sc02", "sc03"]

        # 3. 合併完整短片 MP4
        r_cat = client.post(
            f"/api/lab/short/{short_id}/videos/concat",
            json={"transition": "crossfade", "crossfade_sec": 0.35, "fps": 24},
        )
        assert r_cat.status_code == 200
        cid = r_cat.json()["id"]
        c_final = None
        for _ in range(60):
            st = client.get(f"/api/fe-jobs/{cid}").json()
            if st.get("status") in ("done", "error", "stopped"):
                c_final = st
                break
            time.sleep(0.05)
        assert c_final is not None and c_final.get("status") == "done", c_final
        full_file = c_final["result"]["file"]
        assert full_file.startswith("short_full_3scenes_")
        assert full_file.endswith(".mp4")

        # 4. 預覽／下載端點與短篇詳細頁 videos 清單
        r_vid = client.get(f"/api/lab/short/{short_id}/video?name={full_file}")
        assert r_vid.status_code == 200
        assert r_vid.headers["content-type"] == "video/mp4"

        r_meta = client.get(f"/api/lab/short/{short_id}")
        assert r_meta.status_code == 200
        assert any(v["name"] == full_file and v["kind"] == "full" for v in r_meta.json()["videos"])


class _FakeSherpaTts:
    """假的本機 Sherpa-TTS：回傳 0.25 秒 22050Hz 單聲道 16-bit PCM 靜音 WAV。"""

    def __init__(self):
        self.calls: list[tuple[str, int, float]] = []

    def wav_bytes(self, text: str, speaker_id: int = 0, speed: float = 1.0) -> bytes:
        import io
        import wave

        self.calls.append((text, speaker_id, speed))
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(22050)
            wf.writeframes(b"\x00\x00" * 5512)
        return buf.getvalue()


def test_generate_scene_tts_and_extend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg, work, meta = _setup_short_with_images(tmp_path)
    short_id = meta["id"]
    fake_tts = _FakeSherpaTts()

    # 1. Sherpa-TTS：尚無底片 MP4 時，仍能成功產出合併後的 .wav，並回報 extended=False
    r1 = short_lab.generate_scene_tts_and_extend(
        cfg, work, short_id, "sc01",
        engine="sherpa", speaker_id=3, speed=1.1, tts=fake_tts, gap_sec=0.25,
    )
    assert r1["extended"] is False
    assert r1["voice_file"] == "scene_sc01_voice.wav"
    assert r1["voice_engine"] == "sherpa"
    assert r1["line_count"] >= 1
    assert len(fake_tts.calls) == r1["line_count"]
    assert fake_tts.calls[0][1] == 3
    wav_path = short_lab.audio_file_path(work, short_id, "scene_sc01_voice.wav")
    assert wav_path.is_file() and wav_path.stat().st_size > 44

    # 2. edge-tts 自動男/女/旁白分聲線（用 fake edge_synth 免連網）
    edge_calls: list[tuple[str, str, str]] = []

    def fake_edge_synth(text: str, voice: str, rate: str) -> bytes:
        edge_calls.append((text, voice, rate))
        return fake_tts.wav_bytes(text, speaker_id=0, speed=1.0)

    meta_e = short_lab.load(work, short_id)
    meta_e["plan"]["cast"] = [
        {"id": "c1", "name": "林晚", "gender": "female"},
        {"id": "c2", "name": "顧沉", "gender": "male"},
    ]
    meta_e["plan"]["scenes"][0]["script"] = [
        {"speaker": "旁白", "text": "夜色低垂。"},
        {"speaker": "林晚", "text": "你來了。"},
        {"speaker": "顧沉", "text": "嗯，我來了。"},
    ]
    short_lab._save(cfg, work, meta_e)

    r_edge = short_lab.generate_scene_tts_and_extend(
        cfg, work, short_id, "sc01",
        engine="edge_tts", speed=1.1, edge_synth=fake_edge_synth,
    )
    k_nar, k_lin, k_gu = "旁白", "林晚", "顧沉"
    assert r_edge["voice_engine"] == "edge_tts"
    assert r_edge["voice_map"][k_nar] == short_lab._EDGE_NARRATOR_VOICE
    assert r_edge["voice_map"][k_lin] in short_lab._EDGE_FEMALE_VOICES
    assert r_edge["voice_map"][k_gu] in short_lab._EDGE_MALE_VOICES
    assert len({v for v in r_edge["voice_map"].values()}) == 3
    assert all(rate == "+10%" for _, _, rate in edge_calls)

    # 2b. CosyVoice 3 ComfyUI 工作流（用 fake cosyvoice3_backend + monkeypatch _audio_bytes_to_wav_24k 免連 ComfyUI）
    short_lab.save_voice_ref(cfg, work, short_id, "narrator", "sc01_08_00002.flac", b"fLaC-nar", shared=True)
    short_lab.save_voice_ref(cfg, work, short_id, "moxiu", "sc01_09_02_00001.flac", b"fLaC-mx", shared=True)
    short_lab.save_voice_cast(cfg, work, short_id, {
        k_nar: {"ref_file": "narrator.flac", "speed": 1.05},
        k_lin: {"ref_file": "moxiu.flac", "speed": 1.0},
    })

    class _FakeCosyVoice3Backend:
        def __init__(self):
            self.uploads: list[str] = []
            self.workflows: list[dict] = []

        def upload_reference(self, path: Path, name: str) -> str:
            self.uploads.append(name)
            return f"t2vn_voice_refs/{name}"

        def run(self, workflow: dict, should_stop) -> list[tuple[str, bytes]]:
            self.workflows.append(workflow)
            return [(".flac", b"fake-flac-bytes")]

    fake_cv3 = _FakeCosyVoice3Backend()
    monkeypatch.setattr(video_stitch, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(
        short_lab,
        "_audio_bytes_to_wav_24k",
        lambda data, suffix, exe: fake_tts.wav_bytes("x", speaker_id=0, speed=1.0),
    )
    r_cv3 = short_lab.generate_scene_tts_and_extend(
        cfg, work, short_id, "sc01",
        engine="cosyvoice3", cosyvoice3_backend=fake_cv3,
    )
    assert r_cv3["voice_engine"] == "cosyvoice3"
    assert r_cv3["voice_map"][k_nar] == "narrator"
    assert r_cv3["voice_map"][k_lin] == "moxiu"
    assert len(fake_cv3.workflows) == 3
    assert fake_cv3.workflows[0]["3"]["inputs"]["speed"] == 1.05
    assert fake_cv3.workflows[0]["3"]["class_type"] == "FL_CosyVoice3_ZeroShot"
    assert len(fake_cv3.uploads) == 3

    # 確認 video_has_audio=True 時，BGM 會與既有人聲 amix 並循環
    mux_cmd = video_stitch.build_mux_audio_cmd(
        "full.mp4", "out.mp4", bgm_audio="bgm.mp3", bgm_volume=0.25, video_has_audio=True
    )
    assert "-stream_loop" in mux_cmd
    assert any("amix=inputs=2" in str(a) for a in mux_cmd)

    # 確認過長台詞會自動依標點切分（保留工具函式正確性）
    long_line = "魔殿的燈火昏暗而黏稠，空氣中混雜著沉香與劣質酒氣，還有一種讓修道者感到生理不適的、屬於魔修們的腥燥氣息，壓抑得令人窒息。"
    chunks = short_lab._split_tts_clauses(long_line, max_chars=28)
    assert len(chunks) >= 2
    assert "".join(chunks) == long_line
    assert chunks[-1].endswith("令人窒息。")

    # 3. 已有底片 MP4 時：自動呼叫 pingpong 延展並混音產生 scene_sc01_ext.mp4
    mp4_path = short_lab.short_dir(work, short_id) / short_lab.VIDEOS_DIR / "scene_sc01.mp4"
    mp4_path.parent.mkdir(parents=True, exist_ok=True)
    mp4_path.write_bytes(b"\x00\x00\x00\x18ftypmp42fake")

    def fake_subprocess_run(cmd, **kwargs):
        if "ffprobe" in cmd[0]:
            payload = json.dumps({
                "streams": [{"codec_type": "video", "width": 640, "height": 352, "avg_frame_rate": "24/1"}],
                "format": {"duration": "4.0"},
            })
            return SimpleNamespace(returncode=0, stdout=payload, stderr="")
        out_file = Path(cmd[-1])
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_bytes(b"\x00\x00\x00\x18ftypmp42extended-with-voice")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(video_stitch, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(video_stitch, "find_ffprobe", lambda: "ffprobe")
    monkeypatch.setattr(video_stitch.subprocess, "run", fake_subprocess_run)

    r2 = short_lab.generate_scene_tts_and_extend(
        cfg, work, short_id, "sc01",
        engine="sherpa", speaker_id=0, speed=1.0, mode="pingpong", tts=fake_tts,
    )
    assert r2["extended"] is True
    assert r2["file"] == "scene_sc01_ext.mp4"
    assert (mp4_path.parent / "scene_sc01_ext.mp4").is_file()

    # 確認短篇 metadata 已保存 voice_file 與 extended_file
    reloaded = short_lab.load(work, short_id)
    sc01 = next(s for s in reloaded["plan"]["scenes"] if s["id"] == "sc01")
    assert sc01["video"]["voice_file"] == "scene_sc01_voice.wav"
    assert sc01["video"]["extended_file"] == "scene_sc01_ext.mp4"

    # 路徑安全檢查
    with pytest.raises(short_lab.ShortError):
        short_lab.audio_file_path(work, short_id, "../short.json")
    with pytest.raises(short_lab.ShortError):
        short_lab.audio_file_path(work, short_id, "scene_sc01.exe")


def test_voice_roster_and_save_voice_cast(tmp_path: Path):
    cfg, work, meta = _setup_short_with_images(tmp_path)
    short_id = meta["id"]

    short_lab.save_voice_ref(cfg, work, short_id, "narrator", "sc01_08_00002.flac", b"fLaC-nar", shared=True)
    short_lab.save_voice_ref(cfg, work, short_id, "moxiu", "sc01_09_02_00001.flac", b"fLaC-mx", shared=True)
    short_lab.save_voice_ref(cfg, work, short_id, "mojiang", "sc01_04_01_00001.flac", b"fLaC-mj", shared=True)

    meta_e = short_lab.load(work, short_id)
    meta_e["plan"]["scenes"][0]["script"] = [
        {"speaker": "旁白", "text": "魔殿燈火昏暗。"},
        {"speaker": "魔修", "text": "閣下何人？"},
    ]
    meta_e["plan"]["scenes"][1]["script"] = [
        {"speaker": "魔將", "text": "退下！"},
        {"speaker": "路人甲", "text": "快逃啊！"},
    ]
    short_lab._save(cfg, work, meta_e)

    k_nar, k_mx, k_mj, k_lr = "旁白", "魔修", "魔將", "路人甲"
    roster_data = short_lab.build_voice_roster(work, short_id)
    by_spk = {r["speaker"]: r for r in roster_data["roster"]}
    assert by_spk[k_nar]["status"] == "bound" and by_spk[k_nar]["ref_file"] == "narrator.flac"
    assert by_spk[k_mx]["status"] == "bound" and by_spk[k_mx]["ref_file"] == "moxiu.flac"
    assert by_spk[k_mj]["status"] == "bound" and by_spk[k_mj]["ref_file"] == "mojiang.flac"
    assert by_spk[k_lr]["status"] == "missing"
    assert {item["file"] for item in roster_data["voice_library"]} == {"narrator.flac", "moxiu.flac", "mojiang.flac"}

    saved = short_lab.save_voice_cast(cfg, work, short_id, {
        k_lr: {"ref_file": "moxiu.flac", "speed": 1.15},
    })
    by_spk2 = {r["speaker"]: r for r in saved["roster"]}
    assert by_spk2[k_lr]["status"] == "bound"
    assert by_spk2[k_lr]["ref_file"] == "moxiu.flac"
    assert by_spk2[k_lr]["speed"] == 1.15

    # 路徑安全檢查
    with pytest.raises(short_lab.ShortError):
        short_lab.voice_ref_file_path(work, short_id, "../short.json")
