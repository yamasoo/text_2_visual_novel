"""短篇小說匯入（short_lab）與多幕電子小說 HTML 封裝測試。"""
from __future__ import annotations

import json
import re
from pathlib import Path

from t2vn import short_lab


SAMPLE_CS_JSON = json.dumps({
    "id": "t-demo",
    "title": "短篇測試",
    "messages": [
        {"role": "user", "content": "開始故事"},
        {"role": "assistant", "content": (
            "開場說明。\n\n### 第一步：人物與背景設定\n* 主角 A：長黑髮\n* 主角 B：金髮\n\n"
            "---\n### 第二步：選擇當下的情緒基調\n* A. 選項一\n**請告訴我你的選擇**"
        )},
        {"role": "user", "content": "選 A"},
        {"role": "assistant", "content": (
            "第一段故事正文，氣氛漸漸升溫。\n\n「來了。」主角說道。\n\n"
            "---\n**下一步的走向：**\n* 【選項一】繼續\n**請告訴我你的選擇**"
        )},
        {"role": "user", "content": "繼續"},
        {"role": "assistant", "content": (
            "第二段故事正文，兩人視線交會。\n\n空氣變得安靜下來。\n\n"
            "---\n**下一步的走向：**\n* 【選項二】結束"
        )},
        {"role": "user", "content": "PIXIV"},
        {"role": "assistant", "content": (
            "【PIXIV 投稿設定】\n**Tags (Danbooru Style):**\n"
            "1girl, long_black_hair, bar_counter, dim_lighting, cinematic_lighting"
        )},
    ],
}, ensure_ascii=False)

SAMPLE_CS_MD = """# 短篇 MD 測試

## 你（2026-12-13 10:00）
開始

## 模型（2026-12-13 10:01）
### 第一步：人物與背景設定
* 角色甲：短髮

---
### 第二步：選擇當下的情緒基調
* A. 選項

## 你（2026-12-13 10:02）
選 A

## 模型（2026-12-13 10:02）
這是乾淨的正文第一段。

---
**下一步的走向：**
* 【A】繼續
"""


def test_parse_source_supports_cs_json_md_and_plain():
    r_json = short_lab.parse_source(SAMPLE_CS_JSON, "demo.json")
    assert r_json["source_format"] == "cs_json"
    assert r_json["title"] == "短篇測試"
    assert "人物與背景設定" in r_json["setup_text"]
    assert len(r_json["prose_segments"]) == 2
    assert "下一步的走向" not in r_json["prose"]
    assert "bar_counter" in r_json["reference_tags"]

    r_md = short_lab.parse_source(SAMPLE_CS_MD, "demo.md")
    assert r_md["source_format"] == "cs_md"
    assert r_md["title"] == "短篇 MD 測試"
    assert r_md["prose_segments"] == ["這是乾淨的正文第一段。"]
    assert "下一步的走向" not in r_md["prose"]

    r_plain = short_lab.parse_source("# 純文字標題\n\n第一段。\n\n---\n\n第二段。", "plain.txt")
    assert r_plain["source_format"] == "plain"
    assert r_plain["title"] == "純文字標題"
    assert len(r_plain["prose_segments"]) == 2


def test_compose_scene_prompt_separates_core_tags_and_outfit_override():
    cast_map = {
        "alice": {
            "id": "alice",
            "name": "愛麗絲",
            "core_tags": "1girl, long black hair, mature female",
            "default_outfit": "office lady, tight dress",
        }
    }
    sc1 = {"characters": ["alice"], "outfit_overrides": {}, "crowd_tags": "", "scene_tags": "bar counter, dim lighting"}
    p1 = short_lab.compose_scene_prompt(sc1, cast_map)
    assert "long black hair" in p1 and "tight dress" in p1

    sc2 = {
        "characters": ["alice"],
        "outfit_overrides": {"alice": "disheveled clothes, pulled down dress"},
        "crowd_tags": "faceless male, background people",
        "scene_tags": "bar counter, close-up",
    }
    p2 = short_lab.compose_scene_prompt(sc2, cast_map)
    assert "long black hair" in p2
    assert "tight dress" not in p2
    assert "disheveled clothes" in p2
    assert "faceless male, background people" in p2


def test_short_lab_end_to_end_rules_html_and_promote(tmp_path: Path):
    from t2vn.config import parse_config

    proj = tmp_path / "proj"
    lib = tmp_path / "lib"
    proj.mkdir()
    lib.mkdir()
    config = parse_config({
        "project_root": str(proj),
        "book_library": {"path": str(lib), "access": "read_only"},
        "features": {"adult_mode": True},
    })
    lab_work = config.works_dir / "_lab"
    lab_work.mkdir(parents=True, exist_ok=True)

    meta = short_lab.create(config, lab_work, raw_text=SAMPLE_CS_JSON, filename="demo.json")
    meta = short_lab.make_plan(config, lab_work, meta["id"], llm=None, rating="r18", scene_count=2)
    assert len(meta["plan"]["scenes"]) == 2

    built = short_lab.build_html(config, lab_work, meta["id"])
    assert built["built"]["html"] == "story.html"
    assert built["built"]["r18"] is True

    normal_html = short_lab.html_file(lab_work, meta["id"], adult=False).read_text(encoding="utf-8")
    adult_html = short_lab.html_file(lab_work, meta["id"], adult=True).read_text(encoding="utf-8")
    cfg_norm = json.loads(re.search(r"const CFG = (\{.*?\});", normal_html, re.S).group(1))
    cfg_r18 = json.loads(re.search(r"const CFG = (\{.*?\});", adult_html, re.S).group(1))
    assert cfg_norm["adult_mode"] is False and len(cfg_norm["scenes"]) == 1
    assert cfg_r18["adult_mode"] is True and len(cfg_r18["scenes"]) == 2

    # 一鍵送進圖文差分 AVG（應一併帶入該幕劇本與氣氛）
    sent = short_lab.send_scene_to_avg(config, lab_work, meta["id"], "sc01")
    assert (lab_work / "avg" / sent["avg_id"] / "avg.json").is_file()
    avg_loaded = json.loads((lab_work / "avg" / sent["avg_id"] / "avg.json").read_text(encoding="utf-8"))
    assert avg_loaded.get("plan") and len(avg_loaded["plan"]["script"]) >= 1

    # 一鍵匯入路線 A（寫在 works/<book_id>/，含完整 Studio book.json / cast.json / chapters/index.json，不碰 lib）
    promoted = short_lab.promote_to_book(config, lab_work, meta["id"], book_id="short_demo_book")
    assert promoted["book_id"] == "short_demo_book"
    assert (config.works_dir / "short_demo_book" / "book.json").is_file()
    assert (config.works_dir / "short_demo_book" / "cast.json").is_file()
    assert (config.works_dir / "short_demo_book" / "chapters" / "index.json").is_file()
    assert (config.works_dir / "short_demo_book" / "raw" / "ch001.md").is_file()
    assert (config.works_dir / "short_demo_book" / "short_cast.json").is_file()
    assert len(promoted["avg_scenes"]) == 2
    assert list(lib.iterdir()) == []   # book_library 維持唯讀不變

    # 一鍵匯出 Ren'Py（一般向與成人向分檔）
    exp = short_lab.export_renpy_short(config, lab_work, meta["id"])
    assert exp["label"].startswith("short_") and exp.get("r18_label", "").endswith("_r18")
    assert (Path(exp["game_dir"]) / f"{exp['label']}.rpy").is_file()
    assert (Path(exp["game_dir"]) / f"{exp['r18_label']}.rpy").is_file()


def test_single_scene_portrait_fit_and_adult_fx(tmp_path: Path):
    import io
    from PIL import Image
    from t2vn import single_scene
    from t2vn.config import parse_config

    proj = tmp_path / "proj"
    lib = tmp_path / "lib"
    proj.mkdir()
    lib.mkdir()
    config = parse_config({
        "project_root": str(proj),
        "book_library": {"path": str(lib), "access": "read_only"},
        "features": {"adult_mode": True},
    })
    work = config.works_dir / "_lab"
    work.mkdir(parents=True, exist_ok=True)

    # 832x1152 直式圖
    buf = io.BytesIO()
    Image.new("RGB", (832, 1152), (40, 30, 50)).save(buf, "PNG")
    item = single_scene.create(config, work, "portrait_demo", buf.getvalue())

    # 儲存 jiggle 遮罩並以 NSFW 模式封裝
    mbuf = io.BytesIO()
    Image.new("L", (832, 1152), 255).save(mbuf, "PNG")
    single_scene.save_mask(config, work, item["id"], "jiggle", mbuf.getvalue())

    res = single_scene.build(config, work, item["id"], {"adult_fx": True, "fit_mode": "auto", "rhythm": 2})
    assert res["adult_fx"] is True
    assert res["fit_mode"] == "fit"
    assert res["has_jiggle"] is True
    html = (single_scene.folder(work, item["id"]) / "scene.html").read_text(encoding="utf-8")
    cfg = json.loads(re.search(r"const CFG = (\{.*?\});", html, re.S).group(1))
    assert cfg["adult_mode"] is True
    assert cfg["defaults"]["fit_mode"] == "fit"
    assert cfg["ctrl"]["jiggle"] is True


def test_runtime_probe_status_structure(tmp_path: Path):
    from t2vn import runtime_probe
    from t2vn.config import parse_config

    proj = tmp_path / "proj"
    lib = tmp_path / "lib"
    proj.mkdir()
    lib.mkdir()
    config = parse_config({
        "project_root": str(proj),
        "book_library": {"path": str(lib), "access": "read_only"},
    })
    st = runtime_probe.status(config, force=True)
    assert "gpu" in st and isinstance(st["gpu"]["gpus"], list)
    assert "llama" in st and "ready" in st["llama"]
    assert "comfyui" in st and "ready" in st["comfyui"]


def test_clothing_state_nude_and_mutual_gaze_prompt_rules():
    cast_map = {
        "misaki": {"id": "misaki", "name": "美咲", "core_tags": "1girl, long black hair", "default_outfit": "office lady, tight silk dress"},
        "jack": {"id": "jack", "name": "傑克", "core_tags": "1boy, muscular male", "default_outfit": "camouflage tank top, pants"},
    }
    # 1. 多人互動場（景 1）：自動補互視，負向壓掉 looking at viewer
    sc1 = {"characters": ["misaki", "jack"], "clothing_state": "clothed", "outfit_overrides": {}, "crowd_tags": "", "scene_tags": "bar counter, dim lighting"}
    p1 = short_lab.compose_scene_prompt(sc1, cast_map)
    n1 = short_lab.compose_scene_negative(sc1)
    assert "looking at another" in p1 and "looking at viewer" not in p1
    assert "looking at viewer" in n1

    # 2. 全裸互動場（景 4/5）：男女都不會帶入 default_outfit，負向壓掉衣物
    sc4 = {"characters": ["misaki", "jack"], "clothing_state": "nude", "outfit_overrides": {}, "crowd_tags": "faceless male, multiple boys", "scene_tags": "bar counter, dim lighting"}
    p4 = short_lab.compose_scene_prompt(sc4, cast_map)
    n4 = short_lab.compose_scene_negative(sc4)
    assert "tight silk dress" not in p4 and "camouflage tank top" not in p4
    assert "completely nude" in p4
    assert "fully clothed" in n4 and "looking at viewer" in n4


def test_fallback_plan_produces_distinct_prompts_per_scene():
    segs = [
        "酒吧內霓虹閃爍，兩人剛碰面互相對視。",
        "她解開了幾顆鈕扣，靠在吧檯邊輕聲挑逗。",
        "衣服滑落一半，圍觀群眾竊竊私語。",
        "全身赤裸貼近彼此，激烈交纏。",
    ]
    plan = short_lab._fallback_plan(
        {
            "title": "多幕區隔測試",
            "prose_segments": segs,
            "reference_tags": ["1girl", "ahegao", "tongue_out", "cum", "multiple_boys"],
        },
        rating="r18",
        scene_count=4,
    )
    prompts = [sc["prompt"] for sc in plan["scenes"]]
    assert len(set(prompts)) >= 3, f"expected distinct prompts, got: {prompts}"
    assert "ahegao" not in prompts[0]
    assert plan["scenes"][-1]["clothing_state"] == "nude"


def test_discover_local_runtime_and_stage_llm_settings(tmp_path: Path):
    import yaml
    from t2vn import runtime_probe
    from t2vn.config import parse_config
    from t2vn.settings import apply_settings, read_settings

    disc = runtime_probe.discover_local_runtime(tmp_path)
    assert "bins" in disc and "models" in disc and "launchers" in disc

    proj = tmp_path / "proj"
    lib = tmp_path / "lib"
    proj.mkdir()
    lib.mkdir()
    cfg_path = proj / "config.yaml"
    cfg_path.write_text(yaml.safe_dump({
        "project_root": str(proj),
        "book_library": {"path": str(lib), "access": "read_only"},
    }), encoding="utf-8")

    updated = apply_settings(cfg_path, {
        "stage_llm": {
            "short_plan": {"executor": "llamacpp", "temperature": 0.75},
            "annotate": {"temperature": 0.2},
        }
    })
    assert updated.stage_llm["short_plan"] == {"executor": "llamacpp", "temperature": 0.75}
    assert updated.stage_llm["annotate"] == {"temperature": 0.2}

    view = read_settings(updated, cfg_path)
    assert view["stage_llm"]["short_plan"]["executor"] == "llamacpp"

    # 清空單一階段覆寫
    cleared = apply_settings(cfg_path, {"stage_llm": {"annotate": {}}})
    assert "annotate" not in cleared.stage_llm
    assert "short_plan" in cleared.stage_llm

    # 每模型獨立啟動參數（local_runtime.model_args）讀寫
    rt_saved = apply_settings(cfg_path, {
        "local_runtime": {
            "port": 8081,
            "model_args": {
                "gemma_12b": "-ngl 99 -c 32768 -fa on -np 1",
                "gemma_26b_basalt": "--max-context 32768 --fit-max-tokens",
            },
        }
    })
    assert rt_saved.local_runtime["port"] == 8081
    assert rt_saved.local_runtime["model_args"]["gemma_12b"] == "-ngl 99 -c 32768 -fa on -np 1"
    assert rt_saved.local_runtime["model_args"]["gemma_26b_basalt"] == "--max-context 32768 --fit-max-tokens"
    rt_view = read_settings(rt_saved, cfg_path)
    assert rt_view["local_runtime"]["model_args"]["gemma_12b"] == "-ngl 99 -c 32768 -fa on -np 1"


def test_single_scene_fx_anchors_and_release_vram(tmp_path: Path, monkeypatch):
    import io
    from PIL import Image
    from t2vn import runtime_probe, single_scene
    from t2vn.config import parse_config

    proj = tmp_path / "proj"
    lib = tmp_path / "lib"
    proj.mkdir()
    lib.mkdir()
    config = parse_config({
        "project_root": str(proj),
        "book_library": {"path": str(lib), "access": "read_only"},
        "features": {"adult_mode": True},
    })
    work = config.works_dir / "_lab"
    work.mkdir(parents=True, exist_ok=True)

    buf = io.BytesIO()
    Image.new("RGB", (832, 1152), (30, 30, 40)).save(buf, "PNG")
    item = single_scene.create(config, work, "anchor_demo", buf.getvalue())
    single_scene.build(config, work, item["id"], {
        "adult_fx": True,
        "fx_anchors": {"blush": [0.42, 0.28], "splash": [0.55, 0.62], "loupe": [0.48, 0.72]},
    })
    html = (single_scene.folder(work, item["id"]) / "scene.html").read_text(encoding="utf-8")
    cfg = json.loads(re.search(r"const CFG = (\{.*?\});", html, re.S).group(1))
    assert cfg["defaults"]["fx_anchors"]["blush"] == [0.42, 0.28]
    assert cfg["defaults"]["fx_anchors"]["splash"] == [0.55, 0.62]
    assert cfg["defaults"]["fx_anchors"]["loupe"] == [0.48, 0.72]

    # 驗證 release_vram 優先呼叫 stop_local_engine
    calls = []
    monkeypatch.setattr(runtime_probe, "stop_local_engine", lambda **kw: (calls.append(("llm", kw)), {"ok": True, "stopped": True, "message": "stopped"})[1])
    monkeypatch.setattr(runtime_probe, "probe_comfyui", lambda url: {"ready": False})
    res = runtime_probe.release_vram(config, include_comfy=True)
    assert res["ok"] is True and res["llm_stopped"] is True
    assert calls and calls[0][0] == "llm"


def test_anima_vs_moss_prompt_and_two_stage_segmented_plan(tmp_path: Path):
    from types import SimpleNamespace
    from t2vn.config import parse_config

    cast_map = {
        "alice": {"id": "alice", "name": "愛麗絲", "gender": "female", "core_tags": "1girl, long black hair, mature woman", "default_outfit": "silk dress"},
        "bob": {"id": "bob", "name": "鮑勃", "gender": "male", "core_tags": "1boy, short brown hair, muscular man", "default_outfit": "suit"},
    }
    locs = {"bg_01": {"id": "bg_01", "name": "酒吧", "description": "Dimly lit cocktail bar", "tags": "bar counter, dim lighting"}}
    sc = {
        "id": "sc01",
        "location_id": "bg_01",
        "clothing_state": "clothed",
        "characters": ["alice", "bob"],
        "outfit_overrides": {},
        "crowd_tags": "",
        "scene_tags": "1girl, 2girls, medium shot, talking, looking at viewer",
        "natural_language": "On the left, the black-haired woman leans toward the muscular man on the right.",
    }
    # 1. Anima：移除衝突的 2girls / 重複 1girl 與 looking at viewer，精算 1girl, 1boy, heterosexual
    p_anima = short_lab.compose_scene_prompt(sc, cast_map, engine="anima", locations_map=locs)
    assert "1girl, 1boy, heterosexual" in p_anima
    assert "2girls" not in p_anima
    assert "looking at viewer" not in p_anima
    assert "On the left, the black-haired woman" in p_anima

    # 2. MOSS-Image：輸出結構化 Layout JSON，男女分開綁定左右站位
    p_moss = short_lab.compose_scene_prompt(sc, cast_map, engine="moss", locations_map=locs)
    layout = json.loads(p_moss)
    assert "Dimly lit cocktail bar" in layout["summary"]
    assert len(layout["items"]) == 2
    assert layout["items"][0]["position"] == "left" and "woman" in layout["items"][0]["description"]
    assert layout["items"][1]["position"] == "right" and "man" in layout["items"][1]["description"]

    # 3. 兩階段分段分鏡 + detect_prompt_engine + export_markdown
    proj = tmp_path / "proj"
    lib = tmp_path / "lib"
    proj.mkdir()
    lib.mkdir()
    config = parse_config({
        "project_root": str(proj),
        "book_library": {"path": str(lib), "access": "read_only"},
        "comfyui": {"default_profile": "my_moss", "profiles": {"my_moss": {"kind": "moss"}}},
    })
    assert short_lab.detect_prompt_engine(config) == "moss"
    work = config.works_dir / "_lab"
    work.mkdir(parents=True, exist_ok=True)
    meta = short_lab.create(config, work, raw_text=SAMPLE_CS_JSON, filename="demo.json")

    stage_calls = []

    def fake_llm(messages):
        stage_calls.append(messages[0]["content"])
        if len(stage_calls) == 1:
            return SimpleNamespace(text=json.dumps({
                "aspect": "landscape",
                "cast": list(cast_map.values()),
                "locations": list(locs.values()),
                "scenes": [
                    {"id": "sc01", "title": "酒吧初遇", "summary": "兩人碰面", "location_id": "bg_01", "clothing_state": "clothed", "characters": ["alice", "bob"], "rating": "all"},
                    {"id": "sc02", "title": "眼神交會", "summary": "氣氛升溫", "location_id": "bg_01", "clothing_state": "disheveled", "characters": ["alice", "bob"], "rating": "all"},
                ],
            }, ensure_ascii=False))
        return SimpleNamespace(text=json.dumps({
            "natural_language": f"Scene {len(stage_calls) - 1}: woman on the left talks to man on the right.",
            "scene_tags": "medium shot, eye contact, facing each other",
            "script": [
                {"type": "narration", "speaker": "旁白", "text": "霓虹光映在酒杯上。"},
                {"type": "dialogue", "speaker": "愛麗絲", "text": "「你來了。」", "camera": "face"},
                {"type": "dialogue", "speaker": "鮑勃", "text": "「久等了。」", "camera": "right"},
            ],
        }, ensure_ascii=False))

    out = short_lab.make_plan(config, work, meta["id"], llm=fake_llm, rating="all", scene_count=2)
    assert len(stage_calls) == 3  # 1 次總表 + 2 次逐幕分段
    assert out["plan"]["prompt_engine"] == "moss"
    assert len(out["plan"]["scenes"][0]["script"]) == 3
    assert json.loads(out["plan"]["scenes"][0]["prompt"])["items"][0]["position"] == "left"
    md = short_lab.export_markdown(out)
    assert "## 一、資產總表" in md and "酒吧初遇" in md and "「你來了。」" in md


def test_lab_styles_cutin_lib_and_part_detect(tmp_path: Path):
    import io
    import yaml
    from PIL import Image
    from t2vn import cutin_lib, lab_styles, part_detect
    from t2vn.settings import apply_settings, read_settings

    # 1. 畫風預設（Anima / MOSS）與 config.lab_style 讀寫
    assert "cel shading" in lab_styles.style_prefix("galgame_cel", engine="anima")
    assert "cel shading" in lab_styles.style_prefix("galgame_cel", engine="moss")
    proj = tmp_path / "proj"
    lib = tmp_path / "lib"
    proj.mkdir()
    lib.mkdir()
    cfg_path = proj / "config.yaml"
    cfg_path.write_text(yaml.safe_dump({
        "project_root": str(proj),
        "book_library": {"path": str(lib), "access": "read_only"},
        "features": {"adult_mode": True},
    }), encoding="utf-8")
    cfg = apply_settings(cfg_path, {"lab_style": {"preset": "galgame_cel", "custom_tags": "vivid"}})
    assert cfg.lab_style == {"preset": "galgame_cel", "custom_tags": "vivid"}
    assert read_settings(cfg, cfg_path)["lab_style"]["preset"] == "galgame_cel"

    # 2. 共用小分鏡素材庫（SFW vs R18 隔離 + 上傳 + data URL 封裝）
    work = cfg.works_dir / "_lab"
    work.mkdir(parents=True, exist_ok=True)
    sfw_list = cutin_lib.list_cutins(work, adult_mode=False)
    r18_list = cutin_lib.list_cutins(work, adult_mode=True)
    assert all(not x["adult"] for x in sfw_list)
    assert any(x["id"] == "xray_creampie" for x in r18_list)

    buf = io.BytesIO()
    Image.new("RGB", (256, 256), (220, 120, 160)).save(buf, "PNG")
    up = cutin_lib.upload_cutin(cfg, work, cutin_id="xray_creampie", label="透視斷面", image_bytes=buf.getvalue(), adult=True)
    assert up["has_image"] is True
    assert "xray_creampie" in cutin_lib.cutin_data_urls(work, ["xray_creampie"], adult_mode=True)
    assert "xray_creampie" not in cutin_lib.cutin_data_urls(work, ["xray_creampie"], adult_mode=False)

    # 3. 建議安裝模型清單與部位彈性遮罩生成
    rec_r18 = part_detect.recommended_status(proj, adult_mode=True)
    assert any(m["id"] == "anime_face" for m in rec_r18)
    assert any(m["id"] == "nudenet_320n" and m["can_download"] for m in rec_r18)
    jmask = part_detect.make_jiggle_mask_from_parts((200, 200), {"breast": [[0.3, 0.4, 0.7, 0.6]]})
    assert jmask is not None and jmask.size == (200, 200) and jmask.getbbox() is not None


def test_single_scene_prompt_loop_planner(tmp_path: Path):
    import io
    from types import SimpleNamespace
    from PIL import Image, PngImagePlugin
    from t2vn import single_scene
    from t2vn.config import parse_config

    proj = tmp_path / "proj"
    lib = tmp_path / "lib"
    proj.mkdir()
    lib.mkdir()
    config = parse_config({
        "project_root": str(proj),
        "book_library": {"path": str(lib), "access": "read_only"},
        "features": {"adult_mode": True},
    })
    work = config.works_dir / "_lab"
    work.mkdir(parents=True, exist_ok=True)

    # 帶 PNG metadata parameters 的圖片，自動抽出 prompt 並配對體位
    pnginfo = PngImagePlugin.PngInfo()
    pnginfo.add_text("parameters", "1girl, 1boy, cowgirl position, blushing, sweat\nNegative prompt: lowres")
    buf = io.BytesIO()
    Image.new("RGB", (832, 1152), (40, 30, 50)).save(buf, "PNG", pnginfo=pnginfo)
    item = single_scene.create(config, work, "cowgirl_demo", buf.getvalue())
    assert "cowgirl position" in item["prompt"]

    r_rules = single_scene.plan_loop(config, work, item["id"], llm=None)
    assert r_rules["nsfw_loop"] == "cowgirl"

    # AI 生成專屬多段循環時間軸並封裝進 HTML
    def fake_llm(messages):
        return SimpleNamespace(text=json.dumps({
            "title": "騎乘漸進高潮",
            "phases": [
                {"dur": 3.5, "rhythm": 1, "angle": 90, "amp": 0.014, "breath": 1.3, "climax": False, "fx": ["blush"]},
                {"dur": 2.5, "rhythm": 4, "angle": 90, "amp": 0.024, "breath": 2.2, "climax": True, "fx": ["splash", "rblur"]},
            ],
        }, ensure_ascii=False))

    r_llm = single_scene.plan_loop(config, work, item["id"], llm=fake_llm)
    assert r_llm["source"] == "llm" and r_llm["nsfw_loop"] == "custom_prompt" and len(r_llm["loop_timeline"]) == 2
    single_scene.build(config, work, item["id"], {"adult_fx": True, "nsfw_loop": "custom_prompt"})
    html = (single_scene.folder(work, item["id"]) / "scene.html").read_text(encoding="utf-8")
    cfg = json.loads(re.search(r"const CFG = (\{.*?\});", html, re.S).group(1))
    assert len(cfg["defaults"]["loop_timeline"]) == 2
    assert cfg["defaults"]["loop_title"] == "騎乘漸進高潮"

    # WD14 建議模型清單與共用偵測狀態
    from t2vn import part_detect
    rec = part_detect.recommended_status(proj, adult_mode=True)
    assert any(m["id"] == "wd14_eva02_v3" and m["can_download"] for m in rec)







