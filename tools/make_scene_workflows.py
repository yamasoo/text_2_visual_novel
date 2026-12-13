"""由使用者的 ANIMA-1PHASE_app_sparse_upsampler.app.json 衍生出場景用的四個 workflow。

    python tools/make_scene_workflows.py <ANIMA-1PHASE_app_sparse_upsampler.app.json> <輸出資料夾>

輸出：scene_1_character.app.json（人物，RGBA 透明背景）、scene_2_background.app.json（背景，16:9）、
      scene_3_effects.json（場景組裝：地圖＋特效＋輸出）、scene_all_in_one.json（三者合一）。
改動只限於：人物加 RGBA LoRA／RGBA VAE／尺寸／提示詞，背景改尺寸／提示詞／加放大，存檔改用核心 SaveImage（保留透明度）。
"""
import copy
import json
import sys
import uuid
from pathlib import Path


# ───────────── 小工具 ─────────────
def node_by_id(nodes, i):
    return next(n for n in nodes if n["id"] == i)


def set_widget(node, name_or_idx, value, old=None):
    """改一個 widget 值；同時處理 widgets_values_named 與 properties.models（0.45 模板會把同一個值存多處）。"""
    wv = node["widgets_values"]
    if isinstance(name_or_idx, int):
        idx = name_or_idx
    else:
        idx = list(node["widgets_values_named"]).index(name_or_idx)
    prev = wv[idx]
    wv[idx] = value
    named = node.get("widgets_values_named")
    if named:
        key = list(named)[idx] if isinstance(name_or_idx, int) else name_or_idx
        if key in named:
            named[key] = value
    for m in node.get("properties", {}).get("models", []) or []:
        if m.get("name") == (old or prev):
            m["name"] = value
    return prev


class Graph:
    """頂層圖（links 是 list 格式）"""

    def __init__(self, d):
        self.d = d

    def nid(self):
        self.d["last_node_id"] += 1
        return self.d["last_node_id"]

    def link(self, o, oslot, t, tslot, typ):
        self.d["last_link_id"] += 1
        lid = self.d["last_link_id"]
        self.d["links"].append([lid, o, oslot, t, tslot, typ])
        on, tn = node_by_id(self.d["nodes"], o), node_by_id(self.d["nodes"], t)
        outs = on["outputs"][oslot]
        outs["links"] = (outs.get("links") or []) + [lid]
        tn["inputs"][tslot]["link"] = lid
        return lid

    def unlink(self, lid):
        l = next(x for x in self.d["links"] if x[0] == lid)
        self.d["links"].remove(l)
        on = node_by_id(self.d["nodes"], l[1])
        on["outputs"][l[2]]["links"] = [x for x in on["outputs"][l[2]]["links"] if x != lid] or None
        tn = node_by_id(self.d["nodes"], l[3])
        tn["inputs"][l[4]]["link"] = None

    def remove(self, node):
        for l in list(self.d["links"]):
            if l[1] == node["id"] or l[3] == node["id"]:
                self.unlink(l[0])
        self.d["nodes"].remove(node)


def mk_node(g, typ, pos, size, widgets=None, inputs=(), outputs=(), title=None, mode=0, extra_props=None):
    """inputs: [(name, type, widget?, shape?)]；outputs: [(name, type)]"""
    n = {"id": g.nid(), "type": typ, "pos": list(pos), "size": list(size), "flags": {}, "order": 0, "mode": mode,
         "inputs": [], "outputs": [], "properties": dict({"Node name for S&R": typ}, **(extra_props or {}))}
    for nm, tp, *rest in inputs:
        e = {"name": nm, "type": tp, "link": None}
        if rest and rest[0]:
            e["widget"] = {"name": nm}
        if len(rest) > 1 and rest[1]:
            e["shape"] = rest[1]
        n["inputs"].append(e)
    for nm, tp in outputs:
        n["outputs"].append({"name": nm, "type": tp, "links": None})
    if widgets is not None:
        n["widgets_values"] = widgets
    if title:
        n["title"] = title
    g.d["nodes"].append(n)
    return n


def note(g, text, pos, size=(460, 260), title=None):
    return mk_node(g, "Note", pos, size, widgets=[text], title=title, extra_props={})


def new_workflow_id(d):
    old = d["id"]
    d["id"] = str(uuid.uuid4())
    d["revision"] = 0
    ld = d.get("extra", {}).get("linearData")
    if ld:
        d["extra"]["linearData"] = json.loads(json.dumps(ld).replace(old, d["id"]))


def sg_link(sg, o, oslot, t, tslot, typ):
    sg["state"]["lastLinkId"] += 1
    lid = sg["state"]["lastLinkId"]
    sg["links"].append({"id": lid, "origin_id": o, "origin_slot": oslot, "target_id": t, "target_slot": tslot, "type": typ})
    return lid


# ───────────── 共同改動 ─────────────
KEEP_LINE = "- Weighted tags such as (tag:1.2), unchanged.\n"


def common(d, title, keep_tags):
    g = Graph(d)
    sg = d["definitions"]["subgraphs"][0]
    inst = next(n for n in d["nodes"] if n["type"] == sg["id"])
    sysn = node_by_id(d["nodes"], 112)
    txt = sysn["widgets_values"][0]
    assert KEEP_LINE in txt
    sysn["widgets_values"][0] = txt.replace(KEEP_LINE, KEEP_LINE + f"- These scene tags, if present, verbatim and early: {keep_tags}.\n")
    inst["title"] = title
    sg["name"] = title
    return g, sg, inst


def replace_save(g, d, inst, prefix, image_src=None):
    """拿掉 SaveImageKJ，改用核心 SaveImage（保證保留 RGBA 透明度）。回傳新的 SaveImage 節點。"""
    kj = node_by_id(d["nodes"], 71)
    g.remove(kj)
    save = mk_node(g, "SaveImage", (370, 600), (420, 420), widgets=[prefix], inputs=[("images", "IMAGE")], title="存檔")
    return save


# ───────────── 人物 ─────────────
def make_character(src):
    d = copy.deepcopy(src)
    new_workflow_id(d)
    g, sg, inst = common(d, "Anima 人物（RGBA 透明背景）", "transparent background, full body, standing, solo")
    # 子圖：RGBA LoRA 接在 107 之後、43 之前
    sgn = sg["nodes"]
    lora = {"id": 120, "type": "LoraLoaderModelOnly", "pos": [-25, 300], "size": [340, 90], "flags": {}, "order": 5, "mode": 0,
            "inputs": [{"name": "model", "type": "MODEL", "link": None},
                       {"name": "lora_name", "type": "COMBO", "widget": {"name": "lora_name"}, "link": None},
                       {"name": "strength_model", "type": "FLOAT", "widget": {"name": "strength_model"}, "link": None}],
            "outputs": [{"name": "MODEL", "type": "MODEL", "links": [121]}],
            "properties": {"Node name for S&R": "LoraLoaderModelOnly"},
            "widgets_values": ["ANIMA\\anima_rgba_lora.safetensors", 1.0], "title": "RGBA LoRA（透明背景）"}
    sgn.append(lora)
    sg["state"]["lastNodeId"] = max(sg["state"]["lastNodeId"], 120)
    l121 = next(l for l in sg["links"] if l["id"] == 121)           # 107 → 43
    n107 = node_by_id(sgn, 107)
    new = sg_link(sg, 107, 0, 120, 0, "MODEL")
    n107["outputs"][0]["links"] = [new if x == 121 else x for x in n107["outputs"][0]["links"]]
    lora["inputs"][0]["link"] = new
    l121["origin_id"], l121["origin_slot"] = 120, 0
    # RGBA VAE、負面提示
    vae = node_by_id(sgn, 29)
    set_widget(vae, 0, "anima_rgba_vae.safetensors")
    vae.get("properties", {}).pop("models", None)       # 來源裡殘留的 ae.safetensors 下載提示不適用
    neg = node_by_id(sgn, 35)
    neg["widgets_values"][0] = neg["widgets_values"][0].rstrip().rstrip(",") + ", (shadow, cast shadow, drop shadow, ground shadow, floor shadow:1.6), floor, ground, tiles, background, scenery, border, frame, vignette, text, speech bubble, comic_frame "
    # 尺寸與正向提示
    set_widget(node_by_id(d["nodes"], 57), 1, 768)
    set_widget(node_by_id(d["nodes"], 57), 2, 1536)
    set_widget(node_by_id(d["nodes"], 63), 4, "solo, full body, standing, looking at viewer, transparent background")
    # 存檔
    save = replace_save(g, d, inst, "scene/char/%date:yyyy-MM-dd%/char")
    g.link(inst["id"], 0, save["id"], 0, "IMAGE")
    note(g, "【人物】Anima 透明背景立繪（RGBA）\n"
            "• 基底是 ANIMA-1PHASE_app_sparse_upsampler，只改：加 RGBA LoRA、VAE 換 anima_rgba_vae、尺寸 768×1536、正向加 full body / standing / transparent background、負向加 ground shadow 等。\n"
            "• 需要 loras/ANIMA/anima_rgba_lora.safetensors 與 vae/anima_rgba_vae.safetensors（先跑 anima_rgba_setup\\download_anima_rgba.bat）。\n"
            "• 輸出在 output/scene/char/…（含透明度的 PNG）。要做眨眼／說話請把它送進 VN 視覺實驗室。\n"
            "• 提示詞改左邊的 prompt／wildcard；Upsampler 會保留 transparent background 等場景標籤。",
         (-222, 940), (520, 300), title="說明")
    if d["extra"].get("linearData"):
        d["extra"]["linearData"]["outputs"] = d["extra"]["linearData"]["outputs"] + [str(save["id"])]
    d["last_node_id"] = max(d["last_node_id"], g.d["last_node_id"])
    return d


# ───────────── 背景 ─────────────
def make_background(src):
    d = copy.deepcopy(src)
    new_workflow_id(d)
    g, sg, inst = common(d, "Anima 背景（16:9，無人物）", "no humans, scenery")
    sgn = sg["nodes"]
    neg = node_by_id(sgn, 35)
    neg["widgets_values"][0] = neg["widgets_values"][0].rstrip().rstrip(",") + ", 1girl, 1boy, solo, person, people, human, character, text, logo, speech bubble "
    set_widget(node_by_id(d["nodes"], 57), 1, 1360)
    set_widget(node_by_id(d["nodes"], 57), 2, 768)
    cat = node_by_id(d["nodes"], 63)
    set_widget(cat, 3, "")                       # 角色用的 wildcard 不用在背景
    set_widget(cat, 4, "no humans, scenery, wide shot, detailed background, beautiful lighting")
    up = mk_node(g, "ImageScale", (230, 520), (330, 130), widgets=["lanczos", 1920, 1080, "disabled"],
                 inputs=[("image", "IMAGE"), ("upscale_method", "COMBO", True), ("width", "INT", True), ("height", "INT", True), ("crop", "COMBO", True)],
                 outputs=[("IMAGE", "IMAGE")], title="放大到 1920×1080")
    g.link(inst["id"], 0, up["id"], 0, "IMAGE")
    save = replace_save(g, d, inst, "scene/bg/%date:yyyy-MM-dd%/bg")
    g.link(up["id"], 0, save["id"], 0, "IMAGE")
    note(g, "【背景】Anima 16:9 背景（無人物）\n"
            "• 基底是 ANIMA-1PHASE_app_sparse_upsampler，只改：尺寸 1360×768（約 100 萬像素，Anima 的甜蜜點）、再用 Lanczos 放到 1920×1080、wildcard 清空、正向加 no humans / scenery、負向加人物字。\n"
            "• 動態場景會把光線與影子朝向設在「光源位置」（預設右上）。想讓光線和畫面一致，提示詞可寫 sunlight from upper right（或你要的方向），並在場景組裝節點填 sun_x / sun_y。\n"
            "• 要有水波／雲飄動：水面遮罩要自己畫（G 通道），見 t2vn_scene/README。\n"
            "• 輸出在 output/scene/bg/…",
         (-222, 940), (520, 300), title="說明")
    if d["extra"].get("linearData"):
        d["extra"]["linearData"]["outputs"] = d["extra"]["linearData"]["outputs"] + [str(save["id"])]
    d["last_node_id"] = max(d["last_node_id"], g.d["last_node_id"])
    return d


# ───────────── 整張圖（人物＋場景一次生成） ─────────────
def add_motion(g):
    """整張圖 workflow 加「擺動遮罩」：MangaBodyParts（頭髮＋衣服）→ MaskComposite(add) → T2VN_SceneBuildWhole.motion_mask。
    g＝Graph；已經有 MangaBodyParts 就不重複加。依節點型別找 ImageScale／MangaPersonMask／T2VN_SceneBuildWhole。"""
    ns = g.d["nodes"]
    if any(n["type"] == "MangaBodyParts" for n in ns):
        return
    up = next(n for n in ns if n["type"] == "ImageScale")
    pm = next(n for n in ns if n["type"] == "MangaPersonMask")
    bd = next(n for n in ns if n["type"] == "T2VN_SceneBuildWhole")
    bp = mk_node(g, "MangaBodyParts", (880, 1120), (330, 170), widgets=[True, "anime_face/face_detect_v1.4_s.onnx", True],
                 inputs=[("image", "IMAGE"), ("person_mask", "MASK"), ("use_face_detect", "BOOLEAN", True), ("face_model", "COMBO", True),
                         ("auto_download", "BOOLEAN", True)],
                 outputs=[("skin_mask", "MASK"), ("hair_mask", "MASK"), ("clothes_mask", "MASK"), ("preview", "IMAGE")],
                 title="身體部位（MS：頭髮／衣服／皮膚）")
    mc = mk_node(g, "MaskComposite", (1260, 1120), (260, 110), widgets=[0, 0, "add"],
                 inputs=[("destination", "MASK"), ("source", "MASK"), ("x", "INT", True), ("y", "INT", True), ("operation", "COMBO", True)],
                 outputs=[("MASK", "MASK")], title="頭髮＋衣服 → 擺動遮罩")
    mn = mk_node(g, "T2VN_MotionMask", (1560, 1120), (320, 240), widgets=["手塗∩自動（推薦）", 0.1, 2, 0, 3.0],
                 inputs=[("mode", "COMBO", True), ("auto_mask", "MASK", False, 7), ("paint_mask", "MASK", False, 7), ("skin_mask", "MASK", False, 7), ("protect_mask", "MASK", False, 7), ("person_mask", "MASK", False, 7),
                         ("min_area_percent", "FLOAT", True, 7), ("shrink", "INT", True, 7), ("feather", "INT", True, 7), ("edge_band_percent", "FLOAT", True, 7)],
                 outputs=[("motion_mask", "MASK")], title="擺動遮罩整理（太大就接手塗遮罩）")
    pv = mk_node(g, "MaskPreview", (1560, 1400), (260, 220), inputs=[("mask", "MASK")], title="擺動遮罩預覽（白＝會動）")
    g.link(up["id"], 0, bp["id"], 0, "IMAGE")
    g.link(pm["id"], 0, bp["id"], 1, "MASK")
    g.link(bp["id"], 1, mc["id"], 0, "MASK")
    g.link(bp["id"], 2, mc["id"], 1, "MASK")
    if not any(i["name"] == "motion_mask" for i in bd["inputs"]):
        bd["inputs"].append({"name": "motion_mask", "type": "MASK", "link": None, "shape": 7})
    g.link(mc["id"], 0, mn["id"], 1, "MASK")
    g.link(bp["id"], 0, mn["id"], 3, "MASK")
    g.link(pm["id"], 0, mn["id"], 5, "MASK")
    g.link(mn["id"], 0, bd["id"], [i["name"] for i in bd["inputs"]].index("motion_mask"), "MASK")
    g.link(mn["id"], 0, pv["id"], 0, "MASK")
    note(g, "【眼口與收斂擺動範圍】\n"
            "• 擺動遮罩太大：在 LoadImage 右鍵 Open in MaskEditor，用筆刷塗出只想讓風吹的地方，接到「擺動遮罩整理」的 paint_mask（模式用「手塗∩自動」）。\n"
            "• 眨眼：LoadImage 塗眼睛（、另一個塗嘴）→「臉部轉正裁切」→ 你的重繪（畫閉眼）→「臉部貼回」→ image／blend_mask 接到場景組裝的 eyes_image／eye_mask；嘴同理接 mouth_image／mouth_mask。\n"
            "• 橫躺、側躺不用旋轉：裁切節點會依眼→嘴的連線自動轉正，貼回時轉回去。",
         (1560, 1660), (420, 220), title="說明（眼口）")
    w = bd.setdefault("widgets_values", [])
    defaults = ["scene_whole", 8, 1.0, 0.95, 12]
    bd["widgets_values"] = (w + defaults[len(w):])[:5]


def make_whole(src):
    d = copy.deepcopy(src)
    new_workflow_id(d)
    g, sg, inst = common(d, "Anima 整張圖（人物＋場景，16:9）", "wide shot, detailed background, beautiful lighting")
    neg = node_by_id(sg["nodes"], 35)
    neg["widgets_values"][0] = neg["widgets_values"][0].rstrip().rstrip(",") + ", border, frame, text, logo, speech bubble, comic_frame "
    set_widget(node_by_id(d["nodes"], 57), 1, 1360)
    set_widget(node_by_id(d["nodes"], 57), 2, 768)
    set_widget(node_by_id(d["nodes"], 63), 4, "wide shot, detailed background, beautiful lighting")
    up = mk_node(g, "ImageScale", (230, 520), (330, 130), widgets=["lanczos", 1920, 1080, "disabled"],
                 inputs=[("image", "IMAGE"), ("upscale_method", "COMBO", True), ("width", "INT", True), ("height", "INT", True), ("crop", "COMBO", True)],
                 outputs=[("IMAGE", "IMAGE")], title="放大到 1920×1080")
    g.link(inst["id"], 0, up["id"], 0, "IMAGE")
    save = replace_save(g, d, inst, "scene/whole/%date:yyyy-MM-dd%/whole")
    g.link(up["id"], 0, save["id"], 0, "IMAGE")
    cfg = mk_node(g, "T2VN_SceneConfig", (880, 0), (340, 230), widgets=["晴·光塵 | clear", "依預設", -1, 0.9, 0.05, True, "自動（直圖完整顯示、橫圖填滿） | auto"],
                  inputs=[("preset", "COMBO", True), ("mood", "COMBO", True), ("wind_level", "INT", True), ("sun_x", "FLOAT", True),
                          ("sun_y", "FLOAT", True), ("export_wallpaper_engine", "BOOLEAN", True), ("fit_mode", "COMBO", True)],
                  outputs=[("config", "T2VN_CONFIG")], title="場景設定（預設／氣氛／風）")
    mp = mk_node(g, "T2VN_SceneMaps", (880, 290), (300, 110), widgets=[False],
                 inputs=[("background", "IMAGE"), ("guess_water", "BOOLEAN", True), ("depth", "IMAGE", False, 7)], outputs=[("maps", "IMAGE")], title="場景地圖")
    bd = mk_node(g, "T2VN_SceneBuildWhole", (1260, 0), (340, 250), widgets=["scene_whole", 8, 1.0, 0.95, 12],
                 inputs=[("image", "IMAGE"), ("config", "T2VN_CONFIG"), ("name", "STRING", True), ("character_mask", "MASK", False, 7),
                         ("maps", "IMAGE", False, 7), ("mask_grow", "INT", True, 7), ("mask_feather", "FLOAT", True, 7)],
                 outputs=[("html_path", "STRING"), ("wallpaper_engine_dir", "STRING")], title="場景組裝（整張圖）")
    pv = mk_node(g, "PreviewAny", (1640, 0), (420, 110), inputs=[("source", "*")], outputs=[("STRING", "STRING")], title="HTML 路徑")
    g.link(up["id"], 0, mp["id"], 0, "IMAGE")
    g.link(up["id"], 0, bd["id"], 0, "IMAGE")
    g.link(cfg["id"], 0, bd["id"], 1, "T2VN_CONFIG")
    g.link(mp["id"], 0, bd["id"], 4, "IMAGE")
    g.link(bd["id"], 0, pv["id"], 0, "STRING")
    # MS 的 ComfyUI-Manga-Screentone：動漫人物遮罩（ISNet）與深度（Depth Anything V2 Small），都輸出 MASK
    pm = mk_node(g, "MangaPersonMask", (880, 800), (330, 110), widgets=["anime_seg/isnetis.onnx", True],
                 inputs=[("image", "IMAGE"), ("model", "COMBO", True), ("auto_download", "BOOLEAN", True)], outputs=[("MASK", "MASK")],
                 title="人物遮罩（MS：ISNet 動漫人物）")
    dm = mk_node(g, "MangaDepthMask", (880, 960), (330, 110), widgets=["depth_anything_v2_small/model.onnx", True],
                 inputs=[("image", "IMAGE"), ("model", "COMBO", True), ("auto_download", "BOOLEAN", True)], outputs=[("MASK", "MASK")],
                 title="深度（MS：Depth Anything V2 Small）")
    mi = mk_node(g, "MaskToImage", (1260, 960), (220, 50), inputs=[("mask", "MASK")], outputs=[("IMAGE", "IMAGE")], title="深度遮罩 → 圖")
    g.link(up["id"], 0, pm["id"], 0, "IMAGE")
    g.link(pm["id"], 0, bd["id"], 3, "MASK")
    g.link(up["id"], 0, dm["id"], 0, "IMAGE")
    g.link(dm["id"], 0, mi["id"], 0, "MASK")
    g.link(mi["id"], 0, mp["id"], 2, "IMAGE")
    note(g, "【整張圖】人物和場景一次生成，直接做動態場景\n"
            "• 基底是 ANIMA-1PHASE_app_sparse_upsampler：尺寸 1360×768、放大到 1920×1080，用一般 VAE（不是 RGBA），人物 wildcard 保留。\n"
            "• 人物遮罩與深度用 MS 的 ComfyUI-Manga-Screentone（Manga Person Mask＝ISNet 動漫人物；Manga Depth Mask＝Depth Anything V2 Small），模型見該節點包 models/README。\n"
            "• 不要人物單獨動：把人物遮罩那個節點 Bypass（Ctrl+B），整張圖只做視差、粒子、光線、霧。\n"
            "• 擺動遮罩：身體部位（頭髮＋衣服）→ 場景組裝的 motion_mask，風只吹頭髮和衣服；不要就把 motion_mask 斷開。\n"
            "• 遮罩切不乾淨時，可換成任何輸出 MASK（白＝人物）的節點，例如 Impact Pack 的 SAM。\n"
            "• 躺臥、大比例人物適合這條；直立立繪仍用「人物（RGBA）」那條。\n"
            "• 輸出：output/scene/<name>/<name>.html＋wallpaper_engine 資料夾；整張圖存在 output/scene/whole/…",
         (880, 460), (620, 300), title="說明")
    add_motion(g)
    if d["extra"].get("linearData"):
        d["extra"]["linearData"]["outputs"] = d["extra"]["linearData"]["outputs"] + [str(save["id"])]
    d["last_node_id"] = max(d["last_node_id"], g.d["last_node_id"])
    return d


# ───────────── 特效／組裝 ─────────────
BUILD_INPUTS = [("background", "IMAGE"), ("name", "STRING", True), ("preset", "COMBO", True), ("mood", "COMBO", True),
                ("wind_level", "INT", True), ("sun_x", "FLOAT", True), ("sun_y", "FLOAT", True), ("feet_x", "FLOAT", True),
                ("feet_y", "FLOAT", True), ("character_height", "FLOAT", True), ("export_wallpaper_engine", "BOOLEAN", True),
                ("maps", "IMAGE", False, 7), ("character", "IMAGE", False, 7), ("character_mask", "MASK", False, 7),
                ("lab_folder", "STRING", True, 7)]
BUILD_WIDGETS = ["scene", "晴·光塵 | clear", "依預設", -1, 0.9, 0.05, 0.58, 0.935, 0.82, True, "", "自訂 | custom", True]
LOAD_IN = [("image", "COMBO", True), ("upload", "IMAGEUPLOAD", True)]


def slot(inputs, name):
    return [i[0] for i in inputs].index(name)


def add_effects(g, origin=(0, 0), bg_src=None, char_src=None, with_loaders=True):
    """在圖 g 加上 地圖＋組裝＋預覽（＋渲染）節點，回傳 dict。bg_src/char_src = (節點id, 輸出槽)，沒給就建 LoadImage。"""
    ox, oy = origin
    out = {}
    if with_loaders:
        bg = mk_node(g, "LoadImage", (ox, oy), (320, 330), widgets=["example.png", "image"], inputs=LOAD_IN, outputs=[("IMAGE", "IMAGE"), ("MASK", "MASK")], title="背景圖（場景 workflow 2 的輸出）")
        ch = mk_node(g, "LoadImage", (ox, oy + 380), (320, 330), widgets=["example.png", "image"], inputs=LOAD_IN, outputs=[("IMAGE", "IMAGE"), ("MASK", "MASK")], title="角色圖（透明 PNG；不要角色就保持 Bypass）", mode=4)
        dp = mk_node(g, "LoadImage", (ox, oy + 760), (320, 330), widgets=["example.png", "image"], inputs=LOAD_IN, outputs=[("IMAGE", "IMAGE"), ("MASK", "MASK")], title="深度圖（選用，白＝近；不用就保持 Bypass）", mode=4)
        out.update(bg=bg, ch=ch, dp=dp)
        bg_ref, ch_ref = (bg["id"], 0), (ch["id"], 0)
    else:
        bg_ref, ch_ref = bg_src, char_src
    mp = mk_node(g, "T2VN_SceneMaps", (ox + 380, oy), (300, 110), widgets=[False],
                 inputs=[("background", "IMAGE"), ("guess_water", "BOOLEAN", True), ("depth", "IMAGE", False, 7)], outputs=[("maps", "IMAGE")], title="場景地圖")
    bd = mk_node(g, "T2VN_SceneBuild", (ox + 740, oy), (360, 520), widgets=list(BUILD_WIDGETS), inputs=BUILD_INPUTS,
                 outputs=[("html_path", "STRING"), ("wallpaper_engine_dir", "STRING")], title="場景組裝（背景＋角色＋特效 → HTML）")
    pv_m = mk_node(g, "PreviewImage", (ox + 380, oy + 160), (300, 300), inputs=[("images", "IMAGE")], title="地圖預覽（R 深度／G 水面／B 天空）")
    pv_p = mk_node(g, "PreviewAny", (ox + 1160, oy), (420, 110), inputs=[("source", "*")], outputs=[("STRING", "STRING")], title="HTML 路徑")
    rd = mk_node(g, "T2VN_SceneRender", (ox + 1160, oy + 180), (340, 210), widgets=["mp4", 12.0, 30, 1920, 1080, ""],
                 inputs=[("html_path", "STRING", False), ("format", "COMBO", True), ("seconds", "FLOAT", True), ("fps", "INT", True), ("width", "INT", True), ("height", "INT", True), ("browser_path", "STRING", True, 7)],
                 outputs=[("output_path", "STRING")], title="場景渲染（需要 playwright；預設 Bypass）", mode=4)
    g.link(*bg_ref, mp["id"], 0, "IMAGE")
    g.link(*bg_ref, bd["id"], 0, "IMAGE")
    g.link(mp["id"], 0, bd["id"], slot(BUILD_INPUTS, "maps"), "IMAGE")
    g.link(mp["id"], 0, pv_m["id"], 0, "IMAGE")
    if ch_ref is not None:
        g.link(*ch_ref, bd["id"], slot(BUILD_INPUTS, "character"), "IMAGE")
    if with_loaders:
        g.link(out["ch"]["id"], 1, bd["id"], slot(BUILD_INPUTS, "character_mask"), "MASK")
        g.link(out["dp"]["id"], 0, mp["id"], 2, "IMAGE")
    g.link(bd["id"], 0, pv_p["id"], 0, "STRING")
    g.link(bd["id"], 0, rd["id"], 0, "STRING")
    out.update(maps=mp, build=bd)
    return out


def blank_workflow(title):
    return {"id": str(uuid.uuid4()), "revision": 0, "last_node_id": 0, "last_link_id": 0, "nodes": [], "links": [], "groups": [],
            "config": {}, "extra": {"frontendVersion": "1.42.15", "title": title}, "version": 0.4}


def make_effects():
    d = blank_workflow("場景 3：特效與組裝")
    g = Graph(d)
    out = add_effects(g, (0, 0))
    note(g, "【特效 / 組裝】把背景＋角色＋特效組成動態場景\n"
            "1. 背景圖：選 workflow 2 輸出的圖（output/scene/bg/…，要先複製進 input 資料夾）。\n"
            "2. 角色圖（選用）：透明 PNG，把這個節點取消 Bypass（Ctrl+B）。眨眼／說話層要用 VN 視覺實驗室輸出，改在組裝節點的 lab_folder 填它的資料夾。\n"
            "3. 深度圖（選用）：接 Depth Anything 之類節點的輸出（白＝近），視差會更準；不用就保持 Bypass，改用「越下面越近」的漸層。\n"
            "4. 組裝節點：選預設（櫻吹雪／楓葉／雪／雨／暴風雨／螢火…）、風力 0–5、氣氛；sun_x/sun_y＝光源在背景圖的位置，feet_x/feet_y/character_height＝角色站位。\n"
            "5. 輸出：output/scene/<name>/<name>.html（雙擊可開）；勾 export_wallpaper_engine 另出 Wallpaper Engine 專案。\n"
            "6. 要 MP4／GIF／WebP／PNG 序列：取消「場景渲染」節點的 Bypass（需要在 ComfyUI 的 Python 裝 playwright；影片另需 ffmpeg）。",
         (0, 1130), (700, 330), title="說明")
    return d


# ───────────── 合併 ─────────────
def remap(d, node_off, link_off, y_off, new_sg_id):
    d = copy.deepcopy(d)
    old_sg = d["definitions"]["subgraphs"][0]["id"]
    d["definitions"]["subgraphs"][0]["id"] = new_sg_id
    for n in d["nodes"]:
        if n["type"] == old_sg:
            n["type"] = new_sg_id
        n["id"] += node_off
        n["pos"] = [n["pos"][0], n["pos"][1] + y_off]
        for i in n.get("inputs", []):
            if i.get("link") is not None:
                i["link"] += link_off
        for o in n.get("outputs", []):
            if o.get("links"):
                o["links"] = [x + link_off for x in o["links"]]
    for l in d["links"]:
        l[0] += link_off; l[1] += node_off; l[3] += node_off
    d["last_node_id"] += node_off
    d["last_link_id"] += link_off
    return d


def make_all(char, bg):
    sg_bg_new = str(uuid.uuid4())
    b = remap(bg, 300, 1000, 1700, sg_bg_new)
    d = copy.deepcopy(char)
    d["id"] = str(uuid.uuid4())
    d["definitions"]["subgraphs"] = [d["definitions"]["subgraphs"][0], b["definitions"]["subgraphs"][0]]
    d["nodes"] += b["nodes"]
    d["links"] += b["links"]
    d["last_node_id"] = max(d["last_node_id"], b["last_node_id"])
    d["last_link_id"] = max(d["last_link_id"], b["last_link_id"])
    d["extra"].pop("linearData", None)
    g = Graph(d)
    inst_c = next(n for n in d["nodes"] if n["type"] == d["definitions"]["subgraphs"][0]["id"])
    inst_b = next(n for n in d["nodes"] if n["type"] == sg_bg_new)
    scale = next(n for n in d["nodes"] if n["type"] == "ImageScale")
    out = add_effects(g, (1750, 600), bg_src=(scale["id"], 0), char_src=(inst_c["id"], 0), with_loaders=False)
    note(g, "【合併版】人物（上）＋背景（下）＋組裝（右）一次出齊\n"
            "• 上半是 workflow 1（RGBA 透明人物），下半是 workflow 2（16:9 背景），右邊把兩張圖直接接進「場景組裝」。\n"
            "• 兩邊各有自己的 prompt／wildcard／種子，可以分別改。一次會跑兩張圖，再組成 output/scene/<name>/<name>.html。\n"
            "• 眨眼／說話層沒有包含（那要用 VN 視覺實驗室）；要的話在組裝節點的 lab_folder 填實驗室資料夾（填了就取代接進來的人物圖）。\n"
            "• 影片／動圖輸出：取消「場景渲染」節點的 Bypass（需要 playwright；影片另需 ffmpeg）。",
         (1750, 1180), (620, 260), title="說明")
    return d


# ───────────── 檢查 ─────────────
def check(d, label):
    errs = []
    ids = [n["id"] for n in d["nodes"]]
    if len(ids) != len(set(ids)):
        errs.append("節點 id 重複")
    by = {n["id"]: n for n in d["nodes"]}
    lids = [l[0] for l in d["links"]]
    if len(lids) != len(set(lids)):
        errs.append("link id 重複")
    for lid, o, os_, t, ts, typ in d["links"]:
        if o not in by or t not in by:
            errs.append(f"link {lid} 指向不存在的節點"); continue
        try:
            if lid not in (by[o]["outputs"][os_].get("links") or []):
                errs.append(f"link {lid}：來源節點 {o} 的輸出沒登記")
            if by[t]["inputs"][ts].get("link") != lid:
                errs.append(f"link {lid}：目標節點 {t} 輸入槽 {ts} 沒登記")
        except IndexError:
            errs.append(f"link {lid}：槽位超出範圍")
    for n in d["nodes"]:
        for o in n.get("outputs", []):
            for x in (o.get("links") or []):
                if x not in lids:
                    errs.append(f"節點 {n['id']} 輸出登記了不存在的 link {x}")
        for i in n.get("inputs", []):
            if i.get("link") is not None and i["link"] not in lids:
                errs.append(f"節點 {n['id']} 輸入登記了不存在的 link {i['link']}")
    for sg in d.get("definitions", {}).get("subgraphs", []):
        sids = [n["id"] for n in sg["nodes"]]
        sl = {l["id"]: l for l in sg["links"]}
        if len(sids) != len(set(sids)):
            errs.append(f"子圖 {sg['name']} 節點 id 重複")
        sby = {n["id"]: n for n in sg["nodes"]}
        for l in sl.values():
            for end, key in ((l["origin_id"], "origin_slot"), (l["target_id"], "target_slot")):
                if end > 0 and end not in sby:
                    errs.append(f"子圖 link {l['id']} 指向不存在的節點 {end}")
            if l["target_id"] > 0:
                try:
                    if sby[l["target_id"]]["inputs"][l["target_slot"]].get("link") != l["id"]:
                        errs.append(f"子圖 link {l['id']}：目標輸入沒登記")
                except (KeyError, IndexError):
                    errs.append(f"子圖 link {l['id']}：目標槽位錯誤")
            if l["origin_id"] > 0:
                try:
                    if l["id"] not in (sby[l["origin_id"]]["outputs"][l["origin_slot"]].get("links") or []):
                        errs.append(f"子圖 link {l['id']}：來源輸出沒登記")
                except (KeyError, IndexError):
                    errs.append(f"子圖 link {l['id']}：來源槽位錯誤")
    types = {sg["id"] for sg in d.get("definitions", {}).get("subgraphs", [])}
    for n in d["nodes"]:
        if len(n["type"]) == 36 and n["type"] not in types:
            errs.append(f"節點 {n['id']} 的子圖 {n['type']} 沒有定義")
    print(f"[{label}] 節點 {len(d['nodes'])}、連線 {len(d['links'])}：", "OK" if not errs else errs)
    return not errs


def main():
    src_path, out_dir = Path(sys.argv[1]), Path(sys.argv[2])
    out_dir.mkdir(parents=True, exist_ok=True)
    src = json.loads(src_path.read_text(encoding="utf-8"))
    assert check(src, "來源"), "來源 workflow 本身就通不過檢查，請先確認"
    ch, bg = make_character(src), make_background(src)
    ef, allin = make_effects(), make_all(make_character(src), make_background(src))
    ok = all([check(ch, "1 人物"), check(bg, "2 背景"), check(ef, "3 特效"), check(allin, "合併")])
    for name, d in (("scene_1_character.app.json", ch), ("scene_2_background.app.json", bg), ("scene_3_effects.json", ef), ("scene_all_in_one.json", allin)):
        (out_dir / name).write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
