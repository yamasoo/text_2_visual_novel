"""圖文差分 AVG：建立（圖／文字）、計畫驗證與退回規則版、局部重繪只改框內、一般向／成人向分開封裝。"""
from __future__ import annotations

import io
import json

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageFilter
from PIL.PngImagePlugin import PngInfo

from t2vn import avg_lab
from t2vn.llm import ReplayLLM
from tests.visual_lab.test_visual_lab import FakeBackend, env  # noqa: F401  (pytest fixture)

PARAMS = ("holding, holding weapon, sword, katana, fighting stance, sparks, newest, masterpiece\n"
          "Negative prompt: lowres, watermark\nSteps: 8, Sampler: ER SDE, Seed: 1, Size: 896x1152")


def png_with_prompt(size=(640, 480)) -> bytes:
    image = Image.new("RGB", size, (90, 60, 50))
    ImageDraw.Draw(image).rectangle((200, 100, 440, 400), fill=(200, 190, 180))
    info = PngInfo()
    info.add_text("parameters", PARAMS)
    buffer = io.BytesIO()
    image.save(buffer, "PNG", pnginfo=info)
    return buffer.getvalue()


GOOD_PLAN = {
    "mood": "battle_dusk", "particle": "sparks", "aspect": "landscape",
    "diffs": [
        {"id": "fierce", "group": "expression", "label": "戰意", "box": [0.35, 0.25, 0.65, 0.5], "prompt": "angry, clenched teeth", "strength": 0.65},
        {"id": "torn", "group": "state", "label": "破損", "box": [0.4, 0.65, 0.6, 0.8], "prompt": "torn clothes", "rating": "r18"},
        {"id": "bad", "group": "nope", "label": "x", "box": [0, 0, 1, 1], "prompt": "x"},
        {"id": "tiny", "group": "stage", "label": "x", "box": [0.1, 0.1, 0.102, 0.102], "prompt": "x"},
    ],
    "script": [
        {"speaker": "旁白", "text": "刀出鞘。", "camera": "full", "fx": "slash"},
        {"speaker": "劍客", "text": "來吧！", "camera": "nowhere", "set": {"expression": ["fierce"], "state": ["ghost"]}, "talk": True,
         "fx": [{"type": "muzzle", "x": 2, "y": -1}, "boom"], "mood": "not_a_mood"},
        {"speaker": "旁白", "text": "", "camera": "full"},
        {"speaker": "旁白", "text": "破損。", "set": {"state": ["torn"]}},
    ],
}


def test_create_reads_prompt_and_classifies(env):
    config, _, work, _ = env
    meta = avg_lab.create(config, work, name="Sword Duel", image=png_with_prompt())
    assert meta["id"] == "sword_duel" and meta["mode"] == "image" and meta["size"] == [640, 480]
    assert "katana" in meta["prompt"]["positive"] and meta["info"]["genre"] == "sword"
    assert (work / "avg" / "sword_duel" / "source.png").is_file()
    assert avg_lab.create(config, work, name="Sword Duel", image=png_with_prompt())["id"] == "sword_duel_2"
    with pytest.raises(avg_lab.AvgError):
        avg_lab.create(config, work)


def test_plan_is_validated(env):
    config, _, work, _ = env
    avg_lab.create(config, work, name="a", image=png_with_prompt())
    meta = avg_lab.make_plan(config, work, "a", ReplayLLM([GOOD_PLAN]), rating="r18")
    plan = meta["plan"]
    assert plan["source"] == "llm" and plan["llm_error"] == ""
    assert [d["id"] for d in plan["diffs"]] == ["fierce", "torn"] and plan["diffs"][1]["rating"] == "r18"
    steps = plan["script"]
    assert len(steps) == 3                               # 空白句被丟掉
    assert steps[1]["camera"] == "full" and "mood" not in steps[1]   # 非法鏡頭、氣氛被收斂
    assert steps[1]["set"] == {"expression": ["fierce"]}             # 不存在的差分被略過
    assert steps[1]["fx"] == {"type": "muzzle", "x": 1.0, "y": 0.0}  # 座標夾住、未知特效丟掉


def test_llm_failure_falls_back_to_rules(env):
    config, _, work, _ = env
    avg_lab.create(config, work, name="a", image=png_with_prompt())
    for llm in (ReplayLLM(["not json"]), ReplayLLM([{"script": [{"text": "只有一句"}]}]), ReplayLLM([])):
        plan = avg_lab.make_plan(config, work, "a", llm)["plan"]
        assert plan["source"] == "rules" and plan["llm_error"] and plan["diffs"] == [] and len(plan["script"]) == 4
    assert avg_lab.make_plan(config, work, "a", None)["plan"]["source"] == "rules"


def test_diff_only_changes_inside_box_and_builds_separate_html(env):
    config, _, work, _ = env
    avg_lab.create(config, work, name="a", image=png_with_prompt())
    avg_lab.make_plan(config, work, "a", ReplayLLM([GOOD_PLAN]), rating="r18")
    result = avg_lab.generate_diffs(config, work, FakeBackend(), "a", seed=3)
    assert sorted(result["generated"]) == ["fierce", "torn"] and not result["failed"]
    folder = work / "avg" / "a"
    base = Image.open(folder / "source.png").convert("RGB")
    out = Image.open(folder / "diff_fierce.png").convert("RGB")
    assert out.size == base.size
    box = GOOD_PLAN["diffs"][0]["box"]
    cx, cy = int((box[0] + box[2]) / 2 * 640), int((box[1] + box[3]) / 2 * 480)
    assert out.getpixel((cx, cy)) == (255, 0, 0)
    left, top, right, bottom = ImageChops.difference(base, out).getbbox()
    assert left > box[0] * 640 - 40 and right < box[2] * 640 + 40 and top > box[1] * 480 - 40 and bottom < box[3] * 480 + 40
    meta = avg_lab.build(config, work, "a")
    assert meta["built"]["r18"] is True
    normal = avg_lab.html_file(work, "a").read_text(encoding="utf-8")
    adult = avg_lab.html_file(work, "a", adult=True).read_text(encoding="utf-8")
    assert "l_state_torn" not in normal and "l_state_torn" in adult      # 一般向 HTML 完全不含 r18 差分
    assert "l_expression_fierce" in normal and "l_expression_fierce" in adult
    cfg = json.loads((folder / "scene.json").read_text(encoding="utf-8"))
    assert [g["id"] for g in cfg["groups"]] == ["expression"]
    assert cfg["script"][1]["set"] == {"expression": "fierce"}


def test_text_mode_generates_base_then_builds(env):
    config, _, work, _ = env
    meta = avg_lab.create(config, work, name="Mecha", text="夕陽下的巨型機甲舉起機槍")
    assert meta["mode"] == "text" and meta["size"] is None
    plan_in = {"mood": "battle_dusk", "particle": "smoke", "image_prompt": "mecha, robot, gun, sunset", "aspect": "landscape",
               "script": [{"text": "機甲舉槍。", "fx": "lockon"}, {"text": "開火。", "fx": "muzzle"}]}
    avg_lab.make_plan(config, work, "mecha", ReplayLLM([plan_in]))
    with pytest.raises(avg_lab.AvgError):
        avg_lab.build(config, work, "mecha")                              # 還沒有底圖
    backend = FakeBackend()
    meta = avg_lab.generate_base(config, work, backend, "mecha", seed=5)
    assert meta["size"] == [1024, 1024] and "mecha, robot, gun, sunset" in json.dumps(backend.graphs[0])
    meta = avg_lab.build(config, work, "mecha")
    assert meta["built"]["r18"] is False and not (work / "avg" / "mecha" / "avg_r18.html").exists()
    assert "const CFG" in avg_lab.html_file(work, "mecha").read_text(encoding="utf-8")


def test_file_access_is_restricted(env):
    config, _, work, _ = env
    avg_lab.create(config, work, name="a", image=png_with_prompt())
    assert avg_lab.avg_file(work, "a/source.png").is_file()
    for bad in ("../x.png", "a/avg.json", "a/../a/source.png", "A/source.png"):
        with pytest.raises(avg_lab.AvgError):
            avg_lab.avg_file(work, bad)
    with pytest.raises(avg_lab.AvgError):
        avg_lab.avg_dir(work, "../evil")


def test_api_flow(env):
    import base64
    from fastapi.testclient import TestClient
    config, book_id, work, app = env
    client = TestClient(app, base_url="http://127.0.0.1:7866")
    base = f"/api/books/{book_id}/avg"
    assert client.get(base).json()["items"] == []
    created = client.post(base, json={"name": "Duel", "image_b64": base64.b64encode(png_with_prompt()).decode()})
    assert created.status_code == 200 and created.json()["id"] == "duel"
    planned = client.post(f"{base}/duel/plan", json={"use_llm": False}).json()
    assert planned["plan"]["source"] == "rules"
    edited = client.put(f"{base}/duel/plan", json={"diffs": GOOD_PLAN["diffs"], "script": GOOD_PLAN["script"]})
    unconfirmed = client.post(f"{base}/duel/diffs", json={"ids": ["fierce"]})
    assert unconfirmed.status_code == 400 and "確認" in unconfirmed.json()["error"]
    edited = client.put(f"{base}/duel/plan", json={"diffs": GOOD_PLAN["diffs"], "script": GOOD_PLAN["script"], "boxes_confirmed": True})
    assert edited.status_code == 200 and edited.json()["plan"]["source"] == "edited" and len(edited.json()["plan"]["diffs"]) == 2
    job = client.post(f"{base}/duel/diffs", json={"ids": ["fierce"]})
    assert job.status_code == 200
    import time
    for _ in range(50):
        if (work / "avg" / "duel" / "diff_fierce.png").is_file():
            break
        time.sleep(0.1)
    assert (work / "avg" / "duel" / "diff_fierce.png").is_file()
    built = client.post(f"{base}/duel/build").json()
    assert built["built"]["html"] == "avg.html" and built["built"]["r18"] is False
    assert client.get(f"{base}/duel/html").headers["content-type"].startswith("text/html")
    assert client.get(f"{base}/duel/html?adult=true").status_code >= 400
    assert client.get(f"{base}/file", params={"path": "duel/source.png"}).status_code == 200
    assert client.get(f"{base}/file", params={"path": "duel/avg.json"}).status_code >= 400
    bad = client.post(base, json={})
    assert bad.status_code >= 400


def _prepared(env, rating):
    config, _, work, _ = env
    avg_lab.create(config, work, name="a", image=png_with_prompt())
    avg_lab.make_plan(config, work, "a", ReplayLLM([GOOD_PLAN]), rating=rating)
    avg_lab.generate_diffs(config, work, FakeBackend(), "a", seed=3)
    avg_lab.build(config, work, "a")
    return config, work


def test_renpy_export_separates_adult_files(env, tmp_path):
    from t2vn import avg_export
    config, work = _prepared(env, "r18")
    project = tmp_path / "proj"
    (project / "game").mkdir(parents=True)
    result = avg_export.export_avg(config, work, "a", project)
    game = project / "game"
    assert result["label"] == "avg_a" and result["r18_label"] == "avg_a_r18"
    normal = (game / "avg_a.rpy").read_text(encoding="utf-8")
    adult = (game / "avg_a_r18.rpy").read_text(encoding="utf-8")
    assert "layeredimage avg_a:" in normal and "label avg_a:" in normal and "torn" not in normal and "avg_r18" not in normal
    assert "attribute torn:" in adult and "avg_r18/a/diff_torn.png" in adult and "avg/a/diff_fierce.png" in adult
    assert "define avg_flash" not in normal and (game / "avg_common.rpy").is_file()
    assert (game / "avg/a/diff_fierce.png").is_file() and not (game / "avg/a/diff_torn.png").exists()
    assert (game / "avg_r18/a/diff_torn.png").is_file()
    assert 'with vpunch' in normal or 'with hpunch' in normal            # slash → hpunch
    assert '"劍客" "來吧！"' in normal and "return" in normal


def test_renpy_export_without_adult_removes_stale_file(env, tmp_path):
    from t2vn import avg_export
    config, work = _prepared(env, "all")
    (work / "avg" / "a" / "diff_torn.png").unlink()
    avg_lab.build(config, work, "a")
    game = tmp_path / "proj" / "game"
    game.mkdir(parents=True)
    (game / "avg_a_r18.rpy").write_text("# stale", encoding="utf-8")
    result = avg_export.export_avg(config, work, "a", tmp_path / "proj")
    assert result["r18_label"] is None and not (game / "avg_a_r18.rpy").exists()
    with pytest.raises(avg_export.AvgExportError):
        avg_export.export_avg(config, work, "a", tmp_path / "nowhere")


def test_camera_view_clamps_inside_image():
    from t2vn import avg_export
    assert avg_export.camera_view({"x": 0.5, "y": 0.5, "zoom": 1.0}, (1920, 1080)) == (0, 0, 1.0)
    x, y, z = avg_export.camera_view({"x": 0.0, "y": 0.0, "zoom": 2.0}, (1920, 1080))
    assert (x, y, z) == (0, 0, 2.0)
    x, y, _ = avg_export.camera_view({"x": 1.0, "y": 1.0, "zoom": 2.0}, (1920, 1080))
    assert (x, y) == (-1920, -1080)


def test_export_route(env, tmp_path):
    from fastapi.testclient import TestClient
    from t2vn import export_studio
    config, _, work, app = env
    book_id = env[1]
    avg_lab.create(config, work, name="a", image=png_with_prompt())
    avg_lab.make_plan(config, work, "a", ReplayLLM([GOOD_PLAN]), rating="r18")
    avg_lab.generate_diffs(config, work, FakeBackend(), "a", seed=3)
    avg_lab.build(config, work, "a")
    client = TestClient(app, base_url="http://127.0.0.1:7866")
    url = f"/api/books/{book_id}/avg/a/export"
    assert client.post(url).status_code == 400                       # 專案還沒建
    project = tmp_path / "proj"
    (project / "game").mkdir(parents=True)
    export_studio.save_settings(config, work, book_id, "", str(project))
    done = client.post(url).json()
    assert done["label"] == "avg_a" and (project / "game" / "avg_a.rpy").is_file()


def test_big_boxes_dropped_and_prompt_is_local():
    meta = {"size": [640, 480], "info": {}}
    raw = dict(GOOD_PLAN)
    raw["diffs"] = [{"id": "wide", "group": "stage", "label": "遠景", "box": [0, 0, 1, 1], "prompt": "full body"},
                    {"id": "eyes", "group": "expression", "label": "閉眼", "box": [0.4, 0.2, 0.6, 0.3], "prompt": "closed eyes", "strength": 0.95}]
    plan = avg_lab.validate_plan(raw, meta)
    assert [d["id"] for d in plan["diffs"]] == ["eyes"] and plan["diffs"][0]["strength"] == avg_lab.MAX_STRENGTH
    assert plan["dropped"] and "wide" in plan["dropped"][0] and plan["boxes_confirmed"] is False
    prompt = avg_lab._diff_prompt("holding sheath, fighting stance, 1girl, black hair, masterpiece, standing in ruined city", {"prompt": "closed eyes"})
    assert prompt == "closed eyes, 1girl, black hair, masterpiece"


def test_nonhuman_genre_locks_prompt():
    prompt = avg_lab._diff_prompt("1girl, masterpiece", {"prompt": "glowing sensor"}, "mecha")
    assert prompt.startswith("glowing sensor, mecha, robot, no_humans")
    assert "face" in avg_lab._diff_negative("lowres", "mecha") and avg_lab._diff_negative("lowres", "sword") == "lowres"
    messages = avg_lab.build_messages({"prompt": {"positive": "mecha"}, "info": {"genre": "mecha", "label": "機器人"}, "size": [896, 1152]})
    assert "不是人" in messages[1]["content"]


def test_region_fx_for_robots_not_faces():
    plan_in = {"mood": "battle_day", "particle": "dust", "diffs": [
        {"id": "eye", "group": "expression", "label": "眼", "box": [0.4, 0.1, 0.5, 0.15], "prompt": "glowing eye"},
        {"id": "arm", "group": "state", "label": "手", "box": [0.2, 0.4, 0.4, 0.6], "prompt": "raised arm"}],
        "script": [{"text": "起", "fx": "lockon"}, {"text": "說", "talk": True, "fx": {"type": "glow", "spot": "spot1"}},
                   {"text": "砍", "fx": {"type": "flare", "spot": "nope"}}, {"text": "完", "fx": "impact"}]}
    meta = {"size": [640, 480], "info": {"genre": "mecha"}, "spots": [{"id": "spot1", "box": [0.4, 0.1, 0.46, 0.14], "color": "#33ffcc", "label": "x"}]}
    plan = avg_lab.validate_plan(plan_in, meta)
    assert [d["id"] for d in plan["diffs"]] == ["arm"] and any("機器人沒有表情" in t for t in plan["dropped"])
    assert plan["script"][1]["fx"] == {"type": "glow", "spot": "spot1"}
    assert "fx" not in plan["script"][2]           # 指到不存在的光點 → 丟掉
    auto = avg_lab.validate_plan({k: v for k, v in plan_in.items() if k != "script"} | {"script": [{"text": "a", "talk": True}, {"text": "b", "fx": "impact"}]}, meta)
    avg_lab.auto_region_fx(auto, "mecha")
    assert auto["script"][0]["fx"] == {"type": "glow", "spot": "spot1"} and auto["script"][1]["fx"][-1]["type"] == "flare"


def test_spots_detected_and_resolved_in_manifest(env):
    config, _, work, _ = env
    image = Image.new("RGB", (640, 480), (60, 70, 90))
    ImageDraw.Draw(image).rectangle((300, 100, 330, 120), fill=(40, 255, 200))
    out = io.BytesIO()
    image.save(out, "PNG")
    meta = avg_lab.create(config, work, name="bot", image=out.getvalue())
    box = meta["spots"][0]["box"]
    assert box[0] < 300 / 640 < box[2] and box[1] < 110 / 480 < box[3] and meta["spots"][0]["color"].lower().startswith("#2")
    avg_lab.make_plan(config, work, "bot", None)
    loaded = avg_lab.load(work, "bot")
    loaded["info"]["genre"] = "mecha"
    folder = avg_lab.avg_dir(work, "bot")
    manifest = avg_lab.manifest_for(loaded | {"plan": {**loaded["plan"], "script": [{"text": "a", "fx": {"type": "glow", "spot": "spot1"}}, {"text": "b"}]}}, folder, adult=False)
    fx = manifest["script"][0]["fx"]
    assert fx["type"] == "glow" and fx["box"] == box and fx["color"].lower().startswith("#2")


def _brush_png(size=(640, 480), box=(280, 120, 360, 200)) -> bytes:
    image = Image.new("L", size, 0)
    ImageDraw.Draw(image).polygon([(box[0], box[1] + 30), (box[0] + 60, box[1]), (box[2], box[3] - 30), (box[0] + 20, box[3])], fill=255)   # 斜的區域
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def test_brush_region_is_used_for_inpaint(env):
    config, _, work, _ = env
    avg_lab.create(config, work, name="a", image=png_with_prompt())
    avg_lab.make_plan(config, work, "a", ReplayLLM([GOOD_PLAN]), rating="all")
    meta = avg_lab.save_diff_mask(config, work, "a", "fierce", _brush_png())
    box = next(d["box"] for d in meta["plan"]["diffs"] if d["id"] == "fierce")
    assert box[0] < 280 / 640 and box[2] > 340 / 640 and meta["plan"]["boxes_confirmed"] is False
    assert avg_lab.mask_ids(work, "a") == ["fierce"]
    avg_lab.generate_diffs(config, work, FakeBackend(), "a", ["fierce"], seed=1)
    base = Image.open(work / "avg" / "a" / "source.png").convert("RGB")
    out = Image.open(work / "avg" / "a" / "diff_fierce.png").convert("RGB")
    region = Image.open(work / "avg" / "a" / "diff_fierce_mask.png").convert("L")
    changed = ImageChops.difference(base, out).convert("L").point(lambda v: 255 if v > 0 else 0)
    outside = ImageChops.multiply(changed, region.filter(ImageFilter.MaxFilter(31)).point(lambda v: 0 if v > 0 else 255))
    # 斜的區域外面大致不動（羽化邊緣允許少數像素）
    assert not outside.getbbox()                                                      # 畫的區域（加羽化）以外完全不動
    assert changed.getbbox() is not None and sum(1 for v in region.getdata() if v) < 480 * 640 * 0.25
    with pytest.raises(avg_lab.AvgError):
        avg_lab.save_diff_mask(config, work, "a", "fierce", Image.new("L", (640, 480), 255).tobytes() and _full_png())
    # 手動改框 → 舊的區域作廢
    new = [dict(d, box=[0.1, 0.1, 0.2, 0.2]) if d["id"] == "fierce" else d for d in GOOD_PLAN["diffs"]]
    avg_lab.update_plan(config, work, "a", {"diffs": new})
    assert avg_lab.mask_ids(work, "a") == []


def _full_png() -> bytes:
    out = io.BytesIO()
    Image.new("L", (640, 480), 255).save(out, "PNG")
    return out.getvalue()


def _subject_mask_png(size=(640, 480)) -> bytes:
    image = Image.new("L", size, 0)
    ImageDraw.Draw(image).rectangle((200, 100, 440, 400), fill=255)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def test_subject_cutout_plate_and_moves(env):
    pytest.importorskip("cv2")
    config, _, work, _ = env
    avg_lab.create(config, work, name="a", image=png_with_prompt())
    avg_lab.make_plan(config, work, "a", ReplayLLM([GOOD_PLAN]), rating="all")
    avg_lab.save_subject_mask(config, work, "a", _subject_mask_png())
    pose = Image.new("RGBA", (640, 480), (0, 0, 0, 0))
    ImageDraw.Draw(pose).rectangle((250, 60, 400, 400), fill=(255, 200, 0, 255))
    buf = io.BytesIO(); pose.save(buf, "PNG")
    avg_lab.save_pose(config, work, "a", "raised", buf.getvalue())
    with pytest.raises(avg_lab.AvgError):
        avg_lab.save_pose(config, work, "a", "flat", png_with_prompt())            # 沒有透明背景
    meta = avg_lab.build(config, work, "a")
    folder = work / "avg" / "a"
    plate = Image.open(folder / "subject_plate.png").convert("RGB")
    assert plate.getpixel((320, 250)) != (200, 190, 180)                             # 主體原位置已補成背景
    cut = Image.open(folder / "subject_main.png")
    assert cut.getpixel((320, 250))[3] == 255 and cut.getpixel((50, 50))[3] == 0
    scene = json.loads((folder / "scene.json").read_text(encoding="utf-8"))
    assert [p["id"] for p in scene["subject"]["actors"][0]["poses"]] == ["main", "raised"]
    fx_steps = [s for s in scene["script"] if s.get("fx")]
    assert any(s.get("move") for s in fx_steps)                                      # 斬擊／槍口自動配動作
    html = avg_lab.html_file(work, "a").read_text(encoding="utf-8")
    assert '"subject"' in html and "subj_main_raised" in html
    avg_lab.clear_subject(config, work, "a")
    avg_lab.build(config, work, "a")
    assert "subject" not in json.loads((folder / "scene.json").read_text(encoding="utf-8"))


def test_move_validation():
    assert avg_lab._clean_move("slash_down") == "slash_down"
    assert avg_lab._clean_move("fly") is None
    assert avg_lab._clean_move({"dx": 9, "rot": -99, "scale": "x"}) == {"dx": 0.4, "rot": -45.0}


def test_weapon_foe_anchors_and_sfx(env):
    pytest.importorskip("cv2")
    config, _, work, _ = env
    avg_lab.create(config, work, name="a", image=png_with_prompt())
    avg_lab.make_plan(config, work, "a", ReplayLLM([GOOD_PLAN]), rating="all")
    avg_lab.save_subject_mask(config, work, "a", _subject_mask_png())
    sword = Image.new("L", (640, 480), 0)
    ImageDraw.Draw(sword).rectangle((420, 60, 470, 220), fill=255)           # 武器：和主體（200..440）在握把處重疊
    sb = io.BytesIO(); sword.save(sb, "PNG")
    avg_lab.save_subject_mask(config, work, "a", sb.getvalue(), actor="weapon")
    foe = Image.new("L", (640, 480), 0)
    ImageDraw.Draw(foe).rectangle((500, 150, 620, 420), fill=255)
    fb = io.BytesIO(); foe.save(fb, "PNG")
    avg_lab.save_subject_mask(config, work, "a", fb.getvalue(), actor="foe")
    avg_lab.update_plan(config, work, "a", {"anchors": {"tip": [0.7, 0.1], "muzzle": [2, -1], "bad id": [0.1, 0.1]}})
    meta = avg_lab.load(work, "a")
    assert meta["plan"]["anchors"] == {"tip": [0.7, 0.1], "muzzle": [1.0, 0.0]}
    avg_lab.build(config, work, "a")
    folder = work / "avg" / "a"
    scene = json.loads((folder / "scene.json").read_text(encoding="utf-8"))
    actors = {a["id"]: a for a in scene["subject"]["actors"]}
    assert set(actors) == {"main", "weapon", "foe"} and actors["weapon"]["parent"] == "main"
    assert 0.6 < actors["weapon"]["pivot"][0] < 0.72                     # 轉軸在握把（武器和主體重疊處），不是畫面中央
    main = Image.open(folder / "subject_main.png")
    assert main.getpixel((445, 100))[3] == 0                            # 武器從主體裡扣掉
    steps = scene["script"]
    slash = steps[0]
    assert slash["sfx"] == "slash" and slash["moves"]["weapon"] == "swing_down" and slash["move"] == "slash_down"
    assert slash["fx"] == {"type": "slash", "ax": 0.7, "ay": 0.1}      # 有刀尖定位點就打在刀尖
    muz = steps[1]
    assert muz["fx"][0] if isinstance(muz["fx"], list) else muz["fx"]
    mz = muz["fx"][0] if isinstance(muz["fx"], list) else muz["fx"]
    assert mz["type"] == "muzzle" and "ax" not in mz and "x" in mz         # 劇本明確給了座標就照劇本，不套定位點
    assert avg_lab.subject_info(work, "a")["has_weapon"] and avg_lab.subject_info(work, "a")["has_foe"]
    avg_lab.clear_subject(config, work, "a", "mask_weapon")
    assert not avg_lab.subject_info(work, "a")["has_weapon"]
    avg_lab.save_pose(config, work, "a", "foe__down", _pose_png())
    assert "foe__down" in avg_lab.subject_info(work, "a")["poses"]


def _pose_png() -> bytes:
    pose = Image.new("RGBA", (640, 480), (0, 0, 0, 0))
    ImageDraw.Draw(pose).rectangle((500, 250, 620, 420), fill=(255, 0, 0, 255))
    out = io.BytesIO(); pose.save(out, "PNG")
    return out.getvalue()


# ───────────── 表情特寫小分鏡 ─────────────

CLOSEUP_PLAN = {
    "mood": "battle_dusk", "particle": "smoke", "aspect": "landscape",
    "closeups": [
        {"id": "cold_eyes", "label": "冷眼", "view": "side", "emotion": "cold", "mood": "glare", "size": "large", "side": "left"},
        {"id": "shock", "view": "front", "emotion": "surprised", "mood": "shock"},
        {"id": "bad", "view": "front", "emotion": "nope"},
        {"id": "cold_eyes", "view": "front", "emotion": "calm"},
        {"id": "pinned", "view": "down", "emotion": "sad", "mood": "inner", "style": "slant", "pos": [0.9, 2.0]},
    ],
    "script": [
        {"text": "她看著他。", "camera": "full", "closeup": "cold_eyes"},
        {"text": "……", "camera": "full", "closeup": "missing"},
        {"text": "什麼。", "camera": "full", "closeup": "shock"},
    ],
}


def test_closeups_validated_and_resolved_by_rules():
    plan = avg_lab.validate_plan(dict(CLOSEUP_PLAN), {"size": [640, 480], "info": {}})
    assert [c["id"] for c in plan["closeups"]] == ["cold_eyes", "shock", "pinned"]            # 壞的、重複的丟掉
    assert plan["closeups"][2]["pos"] == [0.9, 1.0] and plan["closeups"][2]["style"] == "slant"
    assert [s.get("closeup") for s in plan["script"]] == ["cold_eyes", None, "shock"]          # 不存在的 id 拿掉
    c = {c["id"]: c for c in plan["closeups"]}
    band = avg_lab.resolve_closeup(c["cold_eyes"], None)
    assert band["style"] == "band" and band["x"] == 0.5 and band["size"] == 1.0                 # glare → 橫帶
    full = avg_lab.resolve_closeup(c["shock"], None)
    assert full["style"] == "full" and full["shake"] is True
    pinned = avg_lab.resolve_closeup(c["pinned"], None)
    assert pinned["style"] == "slant" and (pinned["x"], pinned["y"]) == (0.9, 1.0)              # 手動位置優先
    plain = {"id": "a", "label": "a", "view": "front", "emotion": "calm", "mood": "calm", "size": "medium", "side": "auto", "extra": ""}
    assert avg_lab.resolve_closeup(plain, (0.3, 0.2))["x"] > 0.5                                # 臉在左，框放右邊
    assert avg_lab.resolve_closeup(plain, (0.8, 0.2))["x"] < 0.5                                # 臉在右，框放左邊


def test_closeup_prompt_keeps_identity_drops_pose():
    text = avg_lab._closeup_prompt(
        "from side, dutch angle, holding cigarette, katana, navel, standing, 1girl, nekomata okayu, purple hair, purple eyes, masterpiece, hololive",
        {"view": "front", "emotion": "cold", "extra": "rain"})
    assert text.startswith("close-up, portrait, face focus, solo, simple background, plain background, front view, looking at viewer, cold stare")
    for kept in ("1girl", "nekomata okayu", "purple hair", "masterpiece", "hololive", "rain"):
        assert kept in text
    for dropped in ("katana", "navel", "standing", "dutch angle", "cigarette"):
        assert dropped not in text
    assert "simple background" in text and "solo" in text
    crowded = avg_lab._closeup_prompt("1girl, 1boy, multiple girls, 2girls, crowd, red hair", {"view": "front", "emotion": "calm", "extra": ""})
    for gone in ("multiple girls", "2girls", "crowd"):
        assert gone not in crowded
    assert "red hair" in crowded
    left = avg_lab.closeup_gaze({"style": "corner", "x": 0.2, "y": 0.5}, "side")
    assert left == ["facing right", "looking to the right"]
    assert avg_lab.closeup_gaze({"style": "slant", "x": 0.8, "y": 0.7}, "front") == ["looking to the left", "looking up"]
    assert avg_lab.closeup_gaze({"style": "corner", "x": 0.5, "y": 0.1}, "front") == ["looking down"]
    assert avg_lab.closeup_gaze({"style": "band", "x": 0.5, "y": 0.1}, "front") == []


def test_closeup_generate_build_and_stale_on_edit(env):
    config, _, work, _ = env
    avg_lab.create(config, work, name="Cu", image=png_with_prompt())
    plan_in = {**CLOSEUP_PLAN, "closeups": CLOSEUP_PLAN["closeups"][:2],
               "script": [{"text": "看。", "closeup": "cold_eyes"}, {"text": "咦。", "closeup": "shock"}]}
    avg_lab.make_plan(config, work, "cu", ReplayLLM([plan_in]))
    meta = avg_lab.load(work, "cu")
    assert len(meta["plan"]["closeups"]) == 2
    backend = FakeBackend(color=(30, 160, 90))
    result = avg_lab.generate_closeups(config, work, backend, "cu", ["cold_eyes"], seed=3)
    assert result["generated"] == ["cold_eyes"] and avg_lab.closeup_ids(work, "cu") == ["cold_eyes"]
    assert "close-up, portrait, face focus, solo, simple background, plain background, from side, profile, cold stare" in json.dumps(backend.graphs[0])
    assert "background characters" in json.dumps(backend.graphs[0])
    avg_lab.build(config, work, "cu")
    scene = json.loads((work / "avg" / "cu" / "scene.json").read_text(encoding="utf-8"))
    assert [c["id"] for c in scene["closeups"]] == ["cold_eyes"]                                # 沒生成圖的 shock 不進封裝
    assert [s.get("closeup") for s in scene["script"]] == ["cold_eyes", None]
    html = avg_lab.html_file(work, "cu").read_text(encoding="utf-8")
    assert '"closeup_cold_eyes"' in html and '"style": "band"' in html
    edited = avg_lab.load(work, "cu")["plan"]
    for c in edited["closeups"]:
        if c["id"] == "cold_eyes":
            c["size"] = "small"                                                                 # 只改大小：圖還在
    avg_lab.update_plan(config, work, "cu", edited)
    assert avg_lab.closeup_ids(work, "cu") == ["cold_eyes"]
    for c in edited["closeups"]:
        if c["id"] == "cold_eyes":
            c["emotion"] = "angry"                                                              # 改情緒：舊圖作廢
    avg_lab.update_plan(config, work, "cu", edited)
    assert avg_lab.closeup_ids(work, "cu") == []


def test_expression_and_state_box_limits():
    meta = {"size": [640, 480], "info": {}}
    raw = dict(GOOD_PLAN)
    raw["diffs"] = [{"id": "face", "group": "expression", "label": "臉", "box": [0.1, 0.0, 0.55, 0.26], "prompt": "smile"},
                    {"id": "cig", "group": "state", "label": "菸", "box": [0.1, 0.0, 0.54, 0.26], "prompt": "no smoke"},
                    {"id": "eyes", "group": "expression", "label": "眼", "box": [0.4, 0.2, 0.55, 0.3], "prompt": "closed eyes"}]
    plan = avg_lab.validate_plan(raw, meta)
    assert [d["id"] for d in plan["diffs"]] == ["eyes"]
    assert any("表情特寫" in m for m in plan["dropped"]) and any("特效" in m for m in plan["dropped"])


def test_tiny_eye_region_is_accepted(env):
    config, _, work, _ = env
    avg_lab.create(config, work, name="Tiny", image=png_with_prompt((896, 1152)))
    plan = dict(GOOD_PLAN)
    plan["diffs"] = [{"id": "blink", "group": "expression", "label": "閉眼", "box": [0.45, 0.2, 0.5, 0.22], "prompt": "closed eyes"}]
    avg_lab.make_plan(config, work, "tiny", ReplayLLM([plan]))
    mask = Image.new("L", (896, 1152), 0)
    ImageDraw.Draw(mask).ellipse((430, 240, 446, 248), fill=255)                       # 約 16×8 像素：只佔整張圖的 0.01%
    buffer = io.BytesIO()
    mask.save(buffer, "PNG")
    meta = avg_lab.save_diff_mask(config, work, "tiny", "blink", buffer.getvalue())
    assert meta["plan"]["diffs"][0]["box"][0] < 430 / 896


def test_advanced_fx_params_are_validated_and_anchored():
    raw = {"script": [{"text": "斬", "fx": [
        {"type": "wave", "dir": "left", "color": "red", "power": 9, "n": 99, "text": "x", "evil": 1},
        {"type": "onomato", "text": "  ドン！<b>\n轟轟轟轟轟轟轟轟轟轟  ", "color": "#ff0000", "dir": "diagonal"},
        {"type": "tracer", "to": "hit", "dur": 0.01},
        "delayed_cut", "hitstop", "impactframe", "no_such_fx"]}, {"text": "完"}]}
    meta = {"size": [100, 100], "plan": {}}
    plan = avg_lab.validate_plan(raw, meta)
    fx = plan["script"][0]["fx"]
    assert [f["type"] if isinstance(f, dict) else f for f in fx] == ["wave", "onomato", "tracer", "delayed_cut", "hitstop", "impactframe"]
    wave, ono, tr = fx[0], fx[1], fx[2]
    assert wave["dir"] == "left" and wave["color"] == "red" and wave["power"] == 2.0 and wave["n"] == 6 and "evil" not in wave
    assert "<" not in ono["text"] and "\n" not in ono["text"] and len(ono["text"]) <= avg_lab.FX_TEXT_MAX
    assert "color" not in ono and "dir" not in ono                      # 不在白名單的顏色／方向丟掉
    assert tr["dur"] == 0.15


def test_advanced_fx_resolve_default_anchors_and_target():
    cg = avg_lab._cg()[1]
    for fid in ("wave", "delayed_cut", "multislash", "pierce", "impactframe", "hitstop", "zoompunch", "shockwave", "crack", "chain",
                "motionblur", "radialblur", "chroma", "tracer", "shield", "lightning", "flame", "onomato", "banner",
                "vignette", "letterbox", "focus", "mono", "tilt", "aura", "snuff", "frost", "burn"):
        assert fid in cg.ACTION_FX_IDS
    for fid in ("aura", "snuff", "frost", "burn"):
        assert fid in avg_lab.REGION_FX                                 # 狀態類要指到光效區域
    anchors = {"tip": [0.7, 0.1], "muzzle": [0.2, 0.6], "hit": [0.5, 0.5]}
    assert avg_lab._with_target({"type": "tracer", "ax": 0.2, "ay": 0.6}, "hit", anchors)["bx"] == 0.5
    assert "to" not in avg_lab._with_target({"type": "wave", "to": "hit"}, "hit", anchors)


def test_plan_without_diffs_when_user_opts_out(env):
    config, _, work, _ = env
    avg_lab.create(config, work, name="a", image=png_with_prompt())
    meta = avg_lab.make_plan(config, work, "a", ReplayLLM([GOOD_PLAN]), with_diffs=False)
    plan = meta["plan"]
    assert plan["with_diffs"] is False and plan["diffs"] == []
    assert all("set" not in st for st in plan["script"])
    again = avg_lab.update_plan(config, work, "a", {"script": plan["script"]})["plan"]
    assert again["with_diffs"] is False and again["diffs"] == []        # 編輯其他欄位不會把差分變回來
    msgs = avg_lab.build_messages(avg_lab.load(work, "a"), "all", False)
    assert "不要差分" in msgs[1]["content"]


def test_renpy_export_carries_closeups_and_new_fx(env, tmp_path):
    from t2vn import avg_export
    config, _, work, _ = env
    avg_lab.create(config, work, name="Cu", image=png_with_prompt())
    plan_in = {**CLOSEUP_PLAN, "closeups": CLOSEUP_PLAN["closeups"][:2],
               "script": [{"text": "看。", "closeup": "cold_eyes", "fx": ["wave", {"type": "onomato", "text": "斬！"}]},
                          {"text": "咦。", "closeup": "shock", "fx": [{"type": "banner", "text": "斬鐵閃"}, "impactframe", "hitstop", {"type": "delayed_cut", "delay": 0.5}, "tracer"]},
                          {"text": "完。"}]}
    avg_lab.make_plan(config, work, "cu", ReplayLLM([plan_in]))
    avg_lab.generate_closeups(config, work, FakeBackend(color=(30, 160, 90)), "cu", None, seed=3)
    avg_lab.build(config, work, "cu")
    project = tmp_path / "proj"
    (project / "game").mkdir(parents=True)
    avg_export.export_avg(config, work, "cu", project)
    game = project / "game"
    rpy = (game / "avg_cu.rpy").read_text(encoding="utf-8")
    assert (game / "avg/cu/closeup_cold_eyes.png").is_file()
    assert 'image avg_cu_cu_cold_eyes = "avg/cu/closeup_cold_eyes.png"' in rpy
    assert "show avg_cu_cu_cold_eyes at avg_cu_cu_cold_eyes_t zorder 10" in rpy
    assert "hide avg_cu_cu_cold_eyes" in rpy and "show avg_cu_cu_shock" in rpy and rpy.count("hide avg_cu_cu_shock") >= 1
    assert "with hpunch" in rpy and "{size=150}{b}斬！{/b}{/size}" in rpy and "斬鐵閃" in rpy
    assert "with avg_flash_dark" in rpy and "pause 0.14" in rpy and "pause 0.50" in rpy
    assert "瀏覽器版特效 tracer" in rpy
    assert "transform avg_pop" in (game / "avg_common.rpy").read_text(encoding="utf-8")


def test_plan_matches_schema_file():
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((__import__("pathlib").Path(__file__).resolve().parents[2] / "schema" / "avg_plan.schema.json").read_text(encoding="utf-8"))
    meta = {"size": [896, 1152], "info": {"genre": "sword", "mood": "day", "particle": "none"}}
    for raw in (GOOD_PLAN, CLOSEUP_PLAN):
        plan = avg_lab.validate_plan(raw, meta)
        plan["with_diffs"] = True
        jsonschema.validate(plan, schema)


def test_delete_generated_images_keeps_plan_and_masks(env):
    config, _, work, _ = env
    meta = avg_lab.create(config, work, name="Del", image=png_with_prompt())
    folder = avg_lab.avg_dir(work, meta["id"])
    for name in ("diff_fierce.png", "diff_fierce_mask.png", "diff_torn.png", "closeup_c1.png"):
        (folder / name).write_bytes(b"x")
    assert avg_lab.diff_ids(work, meta["id"]) == ["fierce", "torn"]
    avg_lab.delete_generated(config, work, meta["id"], "diff", "fierce")
    assert not (folder / "diff_fierce.png").exists() and (folder / "diff_fierce_mask.png").exists() and (folder / "diff_torn.png").exists()
    avg_lab.delete_generated(config, work, meta["id"], "diff")
    assert not (folder / "diff_torn.png").exists() and (folder / "diff_fierce_mask.png").exists()
    avg_lab.delete_generated(config, work, meta["id"], "closeup", "c1")
    assert not (folder / "closeup_c1.png").exists()
    with pytest.raises(avg_lab.AvgError):
        avg_lab.delete_generated(config, work, meta["id"], "diff", "../x")
    with pytest.raises(avg_lab.AvgError):
        avg_lab.delete_generated(config, work, meta["id"], "source")


def test_cutout_edge_takes_inner_colour_not_background():
    base = Image.new("RGB", (400, 300), (255, 255, 255))           # 白背景
    ImageDraw.Draw(base).rectangle((100, 80, 300, 220), fill=(200, 60, 20))
    hard = Image.new("L", base.size, 0)
    ImageDraw.Draw(hard).rectangle((97, 77, 303, 223), fill=255)   # 遮罩比物體大 3px，邊緣會吃到白色
    cut = avg_lab._cutout(base, hard)
    rgb, alpha = cut.convert("RGB"), cut.getchannel("A")
    for x, y in ((100, 150), (299, 150), (200, 80), (200, 219)):
        if alpha.getpixel((x, y)) > 8:
            r, g, b = rgb.getpixel((x, y))
            assert g < 120 and b < 120, (x, y, (r, g, b))
