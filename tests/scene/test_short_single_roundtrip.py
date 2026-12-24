"""v1.6.3 短篇多幕（short_lab）與單張動態（single_scene）往返精修串接測試。"""
from __future__ import annotations

import base64
import io
import json
import wave
from pathlib import Path

import pytest
from PIL import Image
from starlette.testclient import TestClient

from t2vn import short_lab, single_scene, video_stitch
from t2vn.config import parse_config
from t2vn.server import create_app


def _img_bytes(fmt: str = "PNG", size=(320, 180), color=(30, 80, 140)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, fmt)
    return buf.getvalue()


def _wav_bytes(duration_sec: float = 0.2, rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    nframes = int(rate * duration_sec)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * nframes)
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


def _setup_short(tmp_path: Path, *, with_images: bool = True):
    cfg = _make_config(tmp_path)
    work = cfg.works_dir / "_lab"
    work.mkdir(parents=True, exist_ok=True)
    raw = (
        "# 測試短篇\n\n"
        "第一幕，兩人在吧檯輕聲交談。\n\n---\n\n"
        "第二幕，氣氛漸漸升溫，彼此靠近。\n\n---\n\n"
        "第三幕，窗外夜雨落下，兩人相視微笑。"
    )
    meta = short_lab.create(cfg, work, raw_text=raw, filename="demo.txt")
    meta = short_lab.make_plan(cfg, work, meta["id"], llm=None, rating="r18", scene_count=3)
    if with_images:
        folder = short_lab.short_dir(work, meta["id"])
        for sc in meta["plan"]["scenes"]:
            (folder / f"scene_{sc['id']}.png").write_bytes(_img_bytes("PNG", (320, 180), (40, 70, 110)))
    return cfg, work, meta


def test_replace_scene_image_validates_and_clears_parts(tmp_path: Path):
    cfg, work, meta = _setup_short(tmp_path, with_images=True)
    short_id = meta["id"]

    # 預先寫入舊部位偵測與 built 狀態
    loaded = short_lab.load(work, short_id)
    loaded["plan"]["scenes"][0]["detected_parts"] = {"face": [[0.2, 0.2, 0.5, 0.5]]}
    loaded["plan"]["scenes"][0]["face_box"] = [0.2, 0.2, 0.5, 0.5]
    loaded["built"] = {"html": True}
    short_lab._save(cfg, work, loaded)

    # 上傳 JPEG 替換底圖 → 轉存 PNG 並清除舊部位偵測
    jpg_data = _img_bytes("JPEG", (400, 240), (200, 90, 50))
    res = short_lab.replace_scene_image(cfg, work, short_id, "sc01", jpg_data, filename="new_pose.jpg")
    assert res["scene_id"] == "sc01"
    assert res["file"] == "scene_sc01.png"
    assert res["width"] == 400
    assert res["height"] == 240
    assert res["parts_cleared"] is True

    out_img = short_lab.short_dir(work, short_id) / "scene_sc01.png"
    assert out_img.is_file()
    with Image.open(out_img) as im:
        assert im.size == (400, 240)

    after = short_lab.load(work, short_id)
    assert "detected_parts" not in after["plan"]["scenes"][0]
    assert "face_box" not in after["plan"]["scenes"][0]
    assert after["built"] is None

    # 拒絕空檔與不支援格式
    with pytest.raises(short_lab.ShortError):
        short_lab.replace_scene_image(cfg, work, short_id, "sc01", b"", filename="empty.png")
    with pytest.raises(short_lab.ShortError):
        short_lab.replace_scene_image(cfg, work, short_id, "sc01", jpg_data, filename="bad.gif")


def test_send_scene_to_single_writes_origin_and_keeps_independent_clean(tmp_path: Path):
    cfg, work, meta = _setup_short(tmp_path, with_images=False)
    short_id = meta["id"]

    # 未產圖前送單張應報錯
    with pytest.raises(short_lab.ShortError):
        short_lab.send_scene_to_single(cfg, work, short_id, "sc01")

    # 補圖並設定 video.prompt（應優先於 sc.prompt）
    folder = short_lab.short_dir(work, short_id)
    (folder / "scene_sc01.png").write_bytes(_img_bytes("PNG", (320, 180)))
    short_lab.save_scene_video_config(cfg, work, short_id, "sc01", {"prompt": "gentle breathing in warm bar light"})

    sent = short_lab.send_scene_to_single(cfg, work, short_id, "sc01")
    single_id = sent["single_id"]
    assert sent["url"] == f"#/lab/single/{single_id}"
    assert sent["origin"]["short_id"] == short_id
    assert sent["origin"]["scene_id"] == "sc01"
    assert sent["origin"]["sent_at"]

    single_meta = single_scene.load(work, single_id)
    assert single_meta["prompt"] == "gentle breathing in warm bar light"
    assert single_meta["origin"]["short_id"] == short_id
    assert single_meta["origin"]["scene_id"] == "sc01"

    # short.json 應記錄 source_single_id
    short_after = short_lab.load(work, short_id)
    assert short_after["plan"]["scenes"][0]["video"]["source_single_id"] == single_id

    # 獨立建立的單張專案不應包含 origin（向下相容）
    indep = single_scene.create(cfg, work, "independent_art", _img_bytes("PNG"))
    assert "origin" not in indep


def test_import_video_triggers_needs_reextend_and_reuse_voice_clears_it(tmp_path: Path, monkeypatch):
    cfg, work, meta = _setup_short(tmp_path, with_images=True)
    short_id = meta["id"]
    sent = short_lab.send_scene_to_single(cfg, work, short_id, "sc01")
    single_id = sent["single_id"]

    rdir = single_scene.folder(work, single_id) / single_scene.RENDER_DIR
    rdir.mkdir(parents=True, exist_ok=True)
    clip1 = rdir / "minimax_001.mp4"
    clip1.write_bytes(b"\x00\x00\x00\x18ftypmp42clip-one")

    # 第一次回填：尚無 _ext.mp4 → needs_reextend 為 False
    r1 = short_lab.import_scene_video_from_single(
        cfg, work, short_id, "sc01", clip1, single_id=single_id, clip_name=clip1.name
    )
    assert r1["needs_reextend"] is False
    assert r1["source_single_id"] == single_id
    assert r1["source_clip"] == "minimax_001.mp4"
    vdir = short_lab.short_dir(work, short_id) / short_lab.VIDEOS_DIR
    assert (vdir / "scene_sc01.mp4").read_bytes() == b"\x00\x00\x00\x18ftypmp42clip-one"

    # 模擬已有舊延展混音檔與逐句語音快取（無合併 wav，驗證可自動由 lines/ 重組）
    (vdir / "scene_sc01_ext.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42old-ext")
    lines_dir = vdir / "lines"
    lines_dir.mkdir(parents=True, exist_ok=True)
    sc01_lines = [ln for ln in meta["plan"]["scenes"][0]["script"] if str(ln.get("text") or "").strip()]
    for i in range(1, len(sc01_lines) + 1):
        (lines_dir / f"scene_sc01_{i:02d}.wav").write_bytes(_wav_bytes(0.15))

    # 第二次回填新 MP4 → 應觸發 needs_reextend = True
    clip2 = rdir / "minimax_002.mp4"
    clip2.write_bytes(b"\x00\x00\x00\x18ftypmp42clip-two")
    r2 = short_lab.import_scene_video_from_single(
        cfg, work, short_id, "sc01", clip2, single_id=single_id, clip_name=clip2.name
    )
    assert r2["needs_reextend"] is True
    assert (vdir / "scene_sc01.mp4").read_bytes() == b"\x00\x00\x00\x18ftypmp42clip-two"
    after = short_lab.load(work, short_id)
    assert after["plan"]["scenes"][0]["video"]["needs_reextend"] is True
    assert after["plan"]["scenes"][0]["video"]["source_clip"] == "minimax_002.mp4"

    # 重跑延展混音（reuse_voice=True）應直接重用 lines/ 快取並清除 needs_reextend
    seen_voice: list[Path | None] = []

    def _fake_extend(src_mp4, out_path, *, target_sec=None, mode="pingpong", voice_wav=None, pad_sec=0.5):
        seen_voice.append(voice_wav)
        Path(out_path).write_bytes(b"\x00\x00\x00\x18ftypmp42reextended")
        return {"duration_sec": 6.2, "mode": mode}

    monkeypatch.setattr(video_stitch, "extend_video_to_audio", _fake_extend)
    ext_res = short_lab.extend_scene_video(cfg, work, short_id, "sc01", mode="pingpong", reuse_voice=True)
    assert ext_res["reused_voice"] is True
    assert seen_voice and seen_voice[0] is not None and seen_voice[0].name == "scene_sc01_voice.wav"

    cleared = short_lab.load(work, short_id)
    assert cleared["plan"]["scenes"][0]["video"]["needs_reextend"] is False


def test_roundtrip_http_endpoints(tmp_path: Path):
    cfg, work, meta = _setup_short(tmp_path, with_images=False)
    short_id = meta["id"]
    app = create_app(cfg, llm_factory=lambda *a, **kw: None)
    client = TestClient(app, base_url="http://127.0.0.1:7866")

    # 1) GET /api/lab/short/{id} 應包含 has_image 與 negative_prompt
    r_get = client.get(f"/api/lab/short/{short_id}")
    assert r_get.status_code == 200
    sc01 = r_get.json()["plan"]["scenes"][0]
    assert sc01["has_image"] is False
    assert "lowres" in sc01["negative_prompt"]

    # 2) POST /image/upload（base64 data URL）
    b64 = "data:image/png;base64," + base64.b64encode(_img_bytes("PNG", (300, 200), (10, 120, 80))).decode("ascii")
    r_up = client.post(
        f"/api/lab/short/{short_id}/scene/sc01/image/upload",
        json={"filename": "ext_fix.png", "image_b64": b64},
    )
    assert r_up.status_code == 200
    assert r_up.json()["width"] == 300

    # 2b) POST /image/upload（multipart/form-data）
    r_mp = client.post(
        f"/api/lab/short/{short_id}/scene/sc02/image/upload",
        files={"file": ("scene2.webp", _img_bytes("WEBP", (256, 256), (90, 40, 150)), "image/webp")},
    )
    assert r_mp.status_code == 200
    assert r_mp.json()["width"] == 256

    # 3) POST /send-single
    r_send = client.post(f"/api/lab/short/{short_id}/scene/sc01/send-single")
    assert r_send.status_code == 200
    single_id = r_send.json()["single_id"]
    assert r_send.json()["origin"]["short_id"] == short_id

    # 4) 在 single 產出兩個 MP4 後，呼叫 /push-to-short（預設取最新 MP4）
    rdir = single_scene.folder(work, single_id) / single_scene.RENDER_DIR
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / "minimax_a.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42aaa")
    (rdir / "minimax_b.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42bbb")

    vdir = short_lab.short_dir(work, short_id) / short_lab.VIDEOS_DIR
    vdir.mkdir(parents=True, exist_ok=True)
    (vdir / "scene_sc01_ext.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42old")

    r_push = client.post(f"/api/lab/single/{single_id}/push-to-short", json={"clip": "minimax_a.mp4"})
    assert r_push.status_code == 200
    pdata = r_push.json()
    assert pdata["scene_id"] == "sc01"
    assert pdata["source_clip"] == "minimax_a.mp4"
    assert pdata["needs_reextend"] is True
    assert (vdir / "scene_sc01.mp4").read_bytes() == b"\x00\x00\x00\x18ftypmp42aaa"

    # 5) 獨立單張專案無 origin，呼叫 push-to-short 應回 400
    indep = single_scene.create(cfg, work, "solo", _img_bytes("PNG"))
    r_err = client.post(f"/api/lab/single/{indep['id']}/push-to-short", json={})
    assert r_err.status_code == 400
