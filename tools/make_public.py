"""產生公開版：兩張 public_ 開頭的 workflow（只用 ComfyUI 內建節點、Manga-Screentone、本節點包），以及可獨立發佈的節點包資料夾。

    python tools/make_public.py <輸出資料夾>      # 例如 public/，會產生 public/ComfyUI-wallpaper-engine/

public_sprite_scene_auto.json              Anima 生成透明立繪＋背景→自動特效→動態場景 HTML（立繪也單獨存成 RGBA PNG）
public_whole_image_auto.json              畫圖→人物遮罩＋深度→動態場景 HTML（全自動，不處理頭髮眼口）
public_whole_image_manual.json            現成的圖＋手塗頭髮／眼／口／衣服遮罩（衣服預設靜音）→ 動態場景 HTML
"""
import json
import shutil
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_scene_workflows import Graph, check, mk_node as _mk_node, note as _note  # noqa: E402
from public_i18n import LANGS, NOTES, FILES, SUFFIX, tr  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
UNET, CLIP, CLIPTYPE, VAE = "anima-preview.safetensors", "qwen_3_06b_base.safetensors", "lumina2", "qwen_image_vae.safetensors"
RGBA_VAE, RGBA_LORA = "anima_rgba_vae.safetensors", "anima_rgba_lora.safetensors"
NEG = ("worst quality, bad quality, very displeasing, (extra arms:1.5), (extra legs:1.5), (extra digit:1.5), bad hands, jpeg, watermark, "
       "username, score_1, score_2, score_3, score_4, score_5, border, frame, text, logo, speech bubble")
LANG = {"v": "zh-TW"}


def set_lang(lang):
    assert lang in LANGS, lang
    LANG["v"] = lang


def note_text(key):
    t = NOTES[key][LANG["v"]]
    f = FILES[LANG["v"]]
    for k, v in (("{UNET}", UNET), ("{CLIP}", CLIP), ("{VAE}", VAE)):
        f = f.replace(k, v)
    return t.replace("{FILES}", f).replace("{RGBA_LORA}", RGBA_LORA).replace("{RGBA_VAE}", RGBA_VAE)


WE_TITLES = {"faces_auto": ("單圖動態場景（自動偵測臉部眼口）", "Single-image Animated Scene (auto face detection)", "単一画像の動くシーン（顔検出で目口を自動）"),
             "faces": ("單圖動態場景（自動遮罩＋眼口）", "Single-image Animated Scene (auto mask + eyes & mouth)", "単一画像の動くシーン（自動マスク＋目口）"),
             "sprite": ("立繪＋背景 動態場景", "Sprite + Background Animated Scene", "立ち絵＋背景 動くシーン"),
             "auto": ("整張圖 動態場景（全自動）", "Whole Image Animated Scene (auto)", "一枚絵 動くシーン（全自動）"),
             "manual": ("整張圖 動態場景（手動遮罩）", "Whole Image Animated Scene (hand-painted masks)", "一枚絵 動くシーン（手動マスク）")}


def we_title(key):
    return WE_TITLES[key][("zh-TW", "en", "ja").index(LANG["v"])]


CUR = {"sec": "", "lane": 0, "col": None}


def section(name, lane=0):
    """之後建立的節點都歸到這個區段（會被一個底色方框框住）；lane 是區段內的橫列。"""
    CUR["sec"], CUR["lane"], CUR["col"] = name, lane, None


def lane(i):
    CUR["lane"] = i


def col(i):
    """強制把之後的節點放在區段的第 i 欄（用來排成一橫列）；col(None) 取消。"""
    CUR["col"] = i


def _track(g, n):
    g.__dict__.setdefault("meta", {})[n["id"]] = (CUR["sec"], CUR["lane"], CUR["col"])
    return n


def mk_node(g, *a, **k):
    return _track(g, _mk_node(g, *a, **k))


def note(g, *a, **k):
    return _track(g, _note(g, *a, **k))


def blank(title):
    return {"id": str(uuid.uuid4()), "revision": 0, "last_node_id": 0, "last_link_id": 0, "nodes": [], "links": [], "groups": [],
            "config": {}, "extra": {"title": title}, "version": 0.4}


def widgets_in(*names):
    return [(n, "COMBO" if n in ("unet_name", "weight_dtype", "clip_name", "type", "device", "vae_name", "lora_name", "sampler_name", "scheduler", "target") else "STRING", True)
            for n in names]


def loaders(g, x, y, vae_name, rgba=False):
    un = mk_node(g, "UNETLoader", (x, y), (300, 90), widgets=[UNET, "default"], inputs=widgets_in("unet_name", "weight_dtype"), outputs=[("MODEL", "MODEL")])
    cl = mk_node(g, "CLIPLoader", (x, y + 130), (300, 110), widgets=[CLIP, CLIPTYPE, "default"], inputs=widgets_in("clip_name", "type", "device"), outputs=[("CLIP", "CLIP")])
    vl = mk_node(g, "VAELoader", (x, y + 280), (300, 70), widgets=[vae_name], inputs=widgets_in("vae_name"), outputs=[("VAE", "VAE")],
                 title="VAE（RGBA）" if rgba else None)
    model = un
    if rgba:
        lo = mk_node(g, "LoraLoaderModelOnly", (x, y + 390), (300, 90), widgets=[RGBA_LORA, 1.0],
                     inputs=[("model", "MODEL"), ("lora_name", "COMBO", True), ("strength_model", "FLOAT", True)], outputs=[("MODEL", "MODEL")], title="RGBA LoRA")
        g.link(un["id"], 0, lo["id"], 0, "MODEL")
        model = lo
    ms = mk_node(g, "ModelSamplingAuraFlow", (x + 340, y), (260, 70), widgets=[5],
                 inputs=[("model", "MODEL"), ("shift", "FLOAT", True)], outputs=[("MODEL", "MODEL")])
    g.link(model["id"], 0, ms["id"], 0, "MODEL")
    return un, cl, vl, ms


def text(g, cl, x, y, value, title):
    n = mk_node(g, "CLIPTextEncode", (x, y), (400, 170), widgets=[value], inputs=[("clip", "CLIP"), ("text", "STRING", True)],
                outputs=[("CONDITIONING", "CONDITIONING")], title=title)
    g.link(cl["id"], 0, n["id"], 0, "CLIP")
    return n


def sampler(g, x, y, model, pos, neg, latent, steps=30, cfg=4.0, denoise=1.0, title=None):
    ks = mk_node(g, "KSampler", (x, y), (300, 260), widgets=[0, "randomize", steps, cfg, "er_sde", "simple", denoise],
                 inputs=[("model", "MODEL"), ("positive", "CONDITIONING"), ("negative", "CONDITIONING"), ("latent_image", "LATENT"),
                         ("seed", "INT", True), ("steps", "INT", True), ("cfg", "FLOAT", True), ("sampler_name", "COMBO", True),
                         ("scheduler", "COMBO", True), ("denoise", "FLOAT", True)], outputs=[("LATENT", "LATENT")], title=title)
    for i, src in enumerate((model, pos, neg, latent)):
        g.link(src["id"], 0, ks["id"], i, ("MODEL", "CONDITIONING", "CONDITIONING", "LATENT")[i])
    return ks


def decode(g, x, y, ks, vae):
    dc = mk_node(g, "VAEDecode", (x, y), (200, 50), inputs=[("samples", "LATENT"), ("vae", "VAE")], outputs=[("IMAGE", "IMAGE")])
    g.link(ks["id"], 0, dc["id"], 0, "LATENT")
    g.link(vae["id"], 0, dc["id"], 1, "VAE")
    return dc


def latent(g, x, y, w, h):
    return mk_node(g, "EmptySD3LatentImage", (x, y), (260, 110), widgets=[w, h, 1],
                   inputs=[("width", "INT", True), ("height", "INT", True), ("batch_size", "INT", True)], outputs=[("LATENT", "LATENT")])


def save(g, x, y, src, prefix, title=None):
    sv = mk_node(g, "SaveImage", (x, y), (320, 300), widgets=[prefix], inputs=[("images", "IMAGE"), ("filename_prefix", "STRING", True)], title=title)
    g.link(src["id"], 0, sv["id"], 0, "IMAGE")
    return sv


# ───────────── 自動排版：節點不重疊、同欄左對齊、同列頂端對齊、間距一致、每個區段一個底色方框 ─────────────
GAP, PAD, TITLE_H, SEC_GAP, NODE_TITLE = 60, 40, 56, 90, 30
SEC_COLORS = ["#3f789e", "#a1309b", "#88A", "#6a8f4e", "#b58b2a"]
FIXED = {"LoadImage": (340, 440), "SaveImage": (340, 400), "PreviewImage": (340, 400), "MaskPreview": (340, 400), "PreviewAny": (420, 200),
         "CLIPTextEncode": (420, 230), "KSampler": (330, 320), "EmptySD3LatentImage": (300, 150)}


def _cjk(ch):
    return ord(ch) > 0x2E80


def est_size(n):
    t = n["type"]
    if t == "Note":
        txt = (n.get("widgets_values") or [""])[0]
        w = 560
        cap = (w - 40) / 7.6
        lines = sum(max(1, -(-int(sum(2 if _cjk(c) else 1 for c in ln)) // int(cap))) for ln in txt.split("\n"))
        return w, 70 + 24 * lines
    links_in = sum(1 for i in n["inputs"] if "widget" not in i)
    wid = len(n.get("widgets_values") or [])
    w, h = FIXED.get(t, (340 if t.startswith("T2VN") else 320, 0))
    h = max(h, 44 + 22 * max(links_in, len(n["outputs"])) + 32 * wid + 16)
    title = n.get("title") or t
    w = max(w, min(sum(15 if _cjk(c) else 8.5 for c in title) + 100, 480))
    return int(w), int(h)


def layout(g, order):
    d = g.d
    nodes = {n["id"]: n for n in d["nodes"]}
    meta = g.meta
    d["groups"] = []
    for n in d["nodes"]:                                  # 先換語言，再依文字長度估尺寸
        if n.get("title"):
            n["title"] = tr(n["title"], LANG["v"])
    plans, maxw = [], 0
    for si, sec in enumerate(order):
        ids = sorted(i for i, m in meta.items() if m[0] == sec)
        assert ids, "區段沒有節點：" + sec
        for i in ids:
            nodes[i]["size"] = list(est_size(nodes[i]))
        pred = {i: set() for i in ids}
        succ = {i: set() for i in ids}
        for l in d["links"]:
            o, t = l[1], l[3]
            if o in pred and t in pred and o != t:
                pred[t].add(o)
                succ[o].add(t)
        depth = {}

        def dep(i):
            if i not in depth:
                depth[i] = 1 + max((dep(p) for p in pred[i]), default=-1)
            return depth[i]

        for i in ids:
            dep(i)
        for i in ids:                                    # 純來源節點盡量靠近使用它的節點（例如提示詞貼著取樣器）
            if not pred[i] and succ[i]:
                depth[i] = min(depth[x] for x in succ[i]) - 1
        for i in ids:
            if meta[i][2] is not None:
                depth[i] = meta[i][2]
        ranks = {dv: k for k, dv in enumerate(sorted(set(depth.values())))}
        cells = {}
        for i in ids:
            cells.setdefault((meta[i][1], ranks[depth[i]]), []).append(i)
        ncol = len(ranks)
        colw = [max(nodes[i]["size"][0] for (ln, c), v in cells.items() if c == k for i in v) for k in range(ncol)]
        colx = [sum(colw[:k]) + GAP * k for k in range(ncol)]
        lanes = sorted({ln for ln, _ in cells})
        lane_h = {ln: max(sum(nodes[i]["size"][1] + NODE_TITLE for i in v) + GAP * (len(v) - 1) for (l2, c), v in cells.items() if l2 == ln) for ln in lanes}
        lane_y, acc = {}, 0
        for ln in lanes:
            lane_y[ln] = acc
            acc += lane_h[ln] + GAP
        plans.append((sec, cells, colx, lane_y, sum(colw) + GAP * (ncol - 1), acc - GAP))
        maxw = max(maxw, plans[-1][4])
    y = 0
    for si, (sec, cells, colx, lane_y, cw, ch) in enumerate(plans):
        for (ln, c), v in cells.items():
            yy = y + TITLE_H + lane_y[ln]
            for i in v:
                n = nodes[i]
                n["pos"] = [PAD + colx[c], yy + NODE_TITLE]
                yy += n["size"][1] + NODE_TITLE + GAP
        h = TITLE_H + ch + PAD
        d["groups"].append({"id": si + 1, "title": tr(sec, LANG["v"]), "bounding": [0, y, cw + 2 * PAD, h], "color": SEC_COLORS[si % len(SEC_COLORS)],
                            "font_size": 24, "flags": {}})
        y += h + SEC_GAP


# ───────────── 其他輸出（預設全部靜音；只有 HTML 預設啟用）─────────────
OUT_SEC = "其他輸出（預設全部靜音，要用時選取後按 Ctrl+M 解除）"


def outputs_block(g, html, preview, title):
    """MP4／GIF／單張 PNG／Wallpaper Engine。html 是輸出 html_path 的節點（第 0 個輸出）；preview 是產生預覽圖的節點。全部 mode=2（靜音）。"""
    section(OUT_SEC)
    for i, (fmt, ttl) in enumerate((("mp4", "輸出 MP4 影片（無縫循環）"), ("gif", "輸出 GIF 動圖（無縫循環）"), ("still", "輸出單張 PNG"))):
        col(i)
        n = mk_node(g, "T2VN_SceneRender", (0, 0), (340, 210), widgets=[fmt, 12.0, 30, 1920, 1080, ""], mode=2,
                    inputs=[("html_path", "STRING", False), ("format", "COMBO", True), ("seconds", "FLOAT", True), ("fps", "INT", True), ("width", "INT", True),
                            ("height", "INT", True), ("browser_path", "STRING", True, 7)], outputs=[("output_path", "STRING")], title=ttl + "（靜音）")
        g.link(html["id"], 0, n["id"], 0, "STRING")
    col(3)
    we = mk_node(g, "T2VN_SceneExportWE", (0, 0), (340, 160), widgets=[title, ""], mode=2,
                 inputs=[("html_path", "STRING", False), ("title", "STRING", True), ("preview", "IMAGE", False, 7), ("projects_dir", "STRING", True, 7)],
                 outputs=[("wallpaper_engine_dir", "STRING")],
                 title="匯出 Wallpaper Engine 專案（靜音）")
    g.link(html["id"], 0, we["id"], 0, "STRING")
    g.link(preview["id"], 0, we["id"], 2, "IMAGE")
    col(None)


def build_inputs():
    return [("background", "IMAGE"), ("name", "STRING", True), ("preset", "COMBO", True), ("mood", "COMBO", True), ("wind_level", "INT", True),
            ("sun_x", "FLOAT", True), ("sun_y", "FLOAT", True), ("feet_x", "FLOAT", True), ("feet_y", "FLOAT", True), ("character_height", "FLOAT", True),
            ("export_wallpaper_engine", "BOOLEAN", True), ("maps", "IMAGE", False, 7), ("character", "IMAGE", False, 7), ("character_mask", "MASK", False, 7),
            ("lab_folder", "STRING", True, 7), ("character_position", "COMBO", True, 7), ("pose", "COMBO", True, 7), ("character_width", "FLOAT", True, 7),
            ("clean_character", "BOOLEAN", True, 7)]


# ───────────── 1. 立繪＋背景 → 動態場景（全自動）─────────────
def make_sprite_scene():
    d = blank("public_sprite_scene_auto")
    g = Graph(d)
    section("1 模型")
    un, cl, vl, ms = loaders(g, 0, 0, RGBA_VAE, rgba=True)
    vl2 = mk_node(g, "VAELoader", (0, 0), (300, 70), widgets=[VAE], inputs=widgets_in("vae_name"), outputs=[("VAE", "VAE")], title="VAE（一般，背景用）")
    ms2 = mk_node(g, "ModelSamplingAuraFlow", (0, 0), (260, 70), widgets=[5], inputs=[("model", "MODEL"), ("shift", "FLOAT", True)], outputs=[("MODEL", "MODEL")],
                  title="模型取樣設定（背景，不套 RGBA LoRA）")
    g.link(un["id"], 0, ms2["id"], 0, "MODEL")
    section("2 立繪（透明背景）")
    pos = text(g, cl, 640, 0, "newest, score_7_up, masterpiece, best quality, 1girl, solo, full body, standing, looking at viewer, transparent background",
               "正向提示詞（描述人物）")
    neg = text(g, cl, 640, 210, NEG + ", ground shadow, floor, background, scenery", "負向提示詞")
    lt = latent(g, 640, 420, 768, 1536)
    ks = sampler(g, 1080, 0, ms, pos, neg, lt, title="取樣（立繪）")
    dc = decode(g, 1420, 0, ks, vl)
    sv = save(g, 1420, 100, dc, "sprite/%date:yyyy-MM-dd%/sprite", "存檔（RGBA 透明 PNG，可直接當立繪）")
    pv = mk_node(g, "PreviewImage", (1780, 100), (320, 300), inputs=[("images", "IMAGE")], title="預覽（立繪）")
    g.link(dc["id"], 0, pv["id"], 0, "IMAGE")
    section("3 背景（不含人物）")
    pos2 = text(g, cl, 0, 0, "newest, score_7_up, masterpiece, best quality, no humans, scenery, bedroom interior, wide shot, detailed background, beautiful lighting",
                "正向提示詞（背景）")
    neg2 = text(g, cl, 0, 0, NEG + ", 1girl, person, character", "負向提示詞（背景）")
    lt2 = latent(g, 0, 0, 1360, 768)
    ks2 = sampler(g, 0, 0, ms2, pos2, neg2, lt2, title="取樣（背景）")
    dc2 = decode(g, 0, 0, ks2, vl2)
    up = mk_node(g, "ImageScale", (0, 0), (300, 130), widgets=["lanczos", 1920, 1080, "disabled"],
                 inputs=[("image", "IMAGE"), ("upscale_method", "COMBO", True), ("width", "INT", True), ("height", "INT", True), ("crop", "COMBO", True)],
                 outputs=[("IMAGE", "IMAGE")], title="放大到 1920×1080")
    g.link(dc2["id"], 0, up["id"], 0, "IMAGE")
    save(g, 0, 0, up, "scene/background/%date:yyyy-MM-dd%/background", "存檔（背景）")
    section("4 組合 → 自動特效 → 動態場景")
    dm = mk_node(g, "MangaDepthMask", (0, 0), (330, 110), widgets=["depth_anything_v2_small/model.onnx", True],
                 inputs=[("image", "IMAGE"), ("model", "COMBO", True), ("auto_download", "BOOLEAN", True)], outputs=[("MASK", "MASK")], title="背景深度（Depth Anything V2 Small）")
    mi = mk_node(g, "MaskToImage", (0, 0), (200, 50), inputs=[("mask", "MASK")], outputs=[("IMAGE", "IMAGE")], title="深度 → 圖")
    mp = mk_node(g, "T2VN_SceneMaps", (0, 0), (300, 110), widgets=[False],
                 inputs=[("background", "IMAGE"), ("guess_water", "BOOLEAN", True), ("depth", "IMAGE", False, 7)], outputs=[("maps", "IMAGE")], title="場景地圖")
    bd = mk_node(g, "T2VN_SceneBuild", (0, 0), (340, 400),
                 widgets=["scene_sprite", "晴·光塵 | clear", "依預設", -1, 0.9, 0.05, 0.58, 0.935, 0.82, False, "", "自訂 | custom", "站 | stand", 0.0, True],
                 inputs=build_inputs(), outputs=[("html_path", "STRING"), ("wallpaper_engine_dir", "STRING")], title="場景組裝（背景＋立繪＋特效）")
    ph = mk_node(g, "PreviewAny", (0, 0), (420, 110), inputs=[("source", "*")], outputs=[("STRING", "STRING")], title="HTML 路徑")
    slot = lambda n_: [i[0] for i in build_inputs()].index(n_)
    g.link(up["id"], 0, dm["id"], 0, "IMAGE")
    g.link(dm["id"], 0, mi["id"], 0, "MASK")
    g.link(up["id"], 0, mp["id"], 0, "IMAGE")
    g.link(mi["id"], 0, mp["id"], 2, "IMAGE")
    g.link(up["id"], 0, bd["id"], 0, "IMAGE")
    g.link(mp["id"], 0, bd["id"], slot("maps"), "IMAGE")
    g.link(dc["id"], 0, bd["id"], slot("character"), "IMAGE")
    g.link(bd["id"], 0, ph["id"], 0, "STRING")
    outputs_block(g, bd, up, we_title("sprite"))
    section("說明")
    note(g, note_text("sprite"), (0, 0), (640, 340), title="說明")
    layout(g, ["說明", "1 模型", "2 立繪（透明背景）", "3 背景（不含人物）", "4 組合 → 自動特效 → 動態場景", OUT_SEC])
    return d


# ───────────── 2. 整張圖 → 動態場景 ─────────────
def build_whole_inputs():
    return [("image", "IMAGE"), ("config", "T2VN_CONFIG"), ("name", "STRING", True), ("character_mask", "MASK", False, 7), ("maps", "IMAGE", False, 7),
            ("mask_grow", "INT", True, 7), ("mask_feather", "FLOAT", True, 7), ("mask_max_cover", "FLOAT", True, 7), ("motion_mask", "MASK", False, 7),
            ("motion_blur", "INT", True, 7), ("eyes_image", "IMAGE", False, 7), ("eye_mask", "MASK", False, 7), ("mouth_image", "IMAGE", False, 7),
            ("mouth_mask", "MASK", False, 7), ("motion_strength", "FLOAT", True, 7), ("root_fix_percent", "FLOAT", True, 7)]


def load_image(g, pos, title, mode=0):
    return mk_node(g, "LoadImage", pos, (320, 340), widgets=["example.png", "image"], mode=mode,
                   inputs=[("image", "COMBO", True), ("upload", "IMAGEUPLOAD", True)], outputs=[("IMAGE", "IMAGE"), ("MASK", "MASK")], title=title)


def scene_block(g, img, ox, oy, name):
    """人物遮罩（自動）＋深度（自動）＋場景設定／地圖／整張圖組裝＋HTML 路徑。img 是產生 IMAGE 的節點。"""
    pm = mk_node(g, "MangaPersonMask", (ox, oy), (330, 110), widgets=["anime_seg/isnetis.onnx", True],
                 inputs=[("image", "IMAGE"), ("model", "COMBO", True), ("auto_download", "BOOLEAN", True)], outputs=[("MASK", "MASK")], title="人物遮罩（ISNet 動漫人物）")
    dm = mk_node(g, "MangaDepthMask", (ox, oy + 160), (330, 110), widgets=["depth_anything_v2_small/model.onnx", True],
                 inputs=[("image", "IMAGE"), ("model", "COMBO", True), ("auto_download", "BOOLEAN", True)], outputs=[("MASK", "MASK")], title="深度（Depth Anything V2 Small）")
    mi = mk_node(g, "MaskToImage", (ox + 360, oy + 160), (200, 50), inputs=[("mask", "MASK")], outputs=[("IMAGE", "IMAGE")], title="深度 → 圖")
    cfg = mk_node(g, "T2VN_SceneConfig", (ox + 600, oy), (340, 262), widgets=["晴·光塵 | clear", "依預設", -1, 0.9, 0.05, False, "自動（直圖完整顯示、橫圖填滿） | auto"],
                  inputs=[("preset", "COMBO", True), ("mood", "COMBO", True), ("wind_level", "INT", True), ("sun_x", "FLOAT", True), ("sun_y", "FLOAT", True),
                          ("export_wallpaper_engine", "BOOLEAN", True), ("fit_mode", "COMBO", True)], outputs=[("config", "T2VN_CONFIG")], title="場景設定（預設／氣氛／風）")
    mp = mk_node(g, "T2VN_SceneMaps", (ox + 600, oy + 270), (300, 110), widgets=[False],
                 inputs=[("background", "IMAGE"), ("guess_water", "BOOLEAN", True), ("depth", "IMAGE", False, 7)], outputs=[("maps", "IMAGE")], title="場景地圖")
    bd = mk_node(g, "T2VN_SceneBuildWhole", (ox + 980, oy), (340, 300), widgets=[name, 8, 1.0, 0.95, 12, 1.0, 4.0],
                 inputs=build_whole_inputs(), outputs=[("html_path", "STRING"), ("wallpaper_engine_dir", "STRING")], title="場景組裝（整張圖）")
    pv = mk_node(g, "PreviewAny", (ox + 1360, oy), (420, 110), inputs=[("source", "*")], outputs=[("STRING", "STRING")], title="HTML 路徑")
    slot = lambda n: [i[0] for i in build_whole_inputs()].index(n)
    for n_ in (pm, dm):
        g.link(img["id"], 0, n_["id"], 0, "IMAGE")
    g.link(dm["id"], 0, mi["id"], 0, "MASK")
    g.link(img["id"], 0, mp["id"], 0, "IMAGE")
    g.link(mi["id"], 0, mp["id"], 2, "IMAGE")
    g.link(img["id"], 0, bd["id"], 0, "IMAGE")
    g.link(cfg["id"], 0, bd["id"], 1, "T2VN_CONFIG")
    g.link(pm["id"], 0, bd["id"], slot("character_mask"), "MASK")
    g.link(mp["id"], 0, bd["id"], slot("maps"), "IMAGE")
    g.link(bd["id"], 0, pv["id"], 0, "STRING")
    return bd, slot


def refine(g, x, y, whole_img, mask_node, title, mode=0):
    n = mk_node(g, "T2VN_MaskRefine", (x, y), (300, 170), widgets=["顏色相近（擴張＋收緊）", 24.0, 24, 2], mode=mode,
                inputs=[("image", "IMAGE"), ("mask", "MASK"), ("mode", "COMBO", True), ("tolerance", "FLOAT", True), ("grow", "INT", True), ("smooth", "INT", True)],
                outputs=[("mask", "MASK")], title=title)
    g.link(whole_img["id"], 0, n["id"], 0, "IMAGE")
    g.link(mask_node["id"], 1, n["id"], 1, "MASK")
    return n


def face_chain(g, x, y, whole_img, eye_mask, mouth_mask, target, prompt, model, cl, vae, neg, mode=0, neg_extra="", denoise=0.7, grow=16):
    """轉正裁切 → 重繪（只改遮罩區域）→ 貼回。回傳 paste 節點。"""
    fc = mk_node(g, "T2VN_FaceCrop", (x, y), (300, 200), widgets=[target, 0.5, 512, 999.0], mode=mode,
                 inputs=[("image", "IMAGE"), ("eye_mask", "MASK"), ("target", "COMBO", True), ("padding", "FLOAT", True), ("size", "INT", True),
                         ("mouth_mask", "MASK", False, 7), ("angle", "FLOAT", True, 7)],
                 outputs=[("crop", "IMAGE"), ("crop_mask", "MASK"), ("face_info", "T2VN_FACE")], title="臉部轉正裁切（%s）" % target)
    g.link(whole_img["id"], 0, fc["id"], 0, "IMAGE")
    g.link(eye_mask["id"], 1, fc["id"], 1, "MASK")
    g.link(mouth_mask["id"], 1, fc["id"], 5, "MASK")
    enc = mk_node(g, "VAEEncode", (x + 340, y), (200, 50), mode=mode, inputs=[("pixels", "IMAGE"), ("vae", "VAE")], outputs=[("LATENT", "LATENT")])
    g.link(fc["id"], 0, enc["id"], 0, "IMAGE")
    g.link(vae["id"], 0, enc["id"], 1, "VAE")
    gm = mk_node(g, "GrowMask", (x + 340, y + 80), (200, 80), widgets=[grow, True], mode=mode,
                 inputs=[("mask", "MASK"), ("expand", "INT", True), ("tapered_corners", "BOOLEAN", True)], outputs=[("MASK", "MASK")], title="擴張重繪範圍")
    g.link(fc["id"], 1, gm["id"], 0, "MASK")
    nm = mk_node(g, "SetLatentNoiseMask", (x + 580, y), (220, 60), mode=mode, inputs=[("samples", "LATENT"), ("mask", "MASK")], outputs=[("LATENT", "LATENT")])
    g.link(enc["id"], 0, nm["id"], 0, "LATENT")
    g.link(gm["id"], 0, nm["id"], 1, "MASK")
    pt = text(g, cl, x + 340, y + 200, prompt, "重繪提示詞（%s）" % target)
    pt["mode"] = mode
    if neg_extra:
        neg = text(g, cl, x + 340, y + 400, NEG + ", " + neg_extra, "負向提示詞（%s：不要反光／牙齒／過大開口）" % target)
        neg["mode"] = mode
    ks = sampler(g, x + 580, y + 100, model, pt, neg, nm, steps=24, cfg=4.0, denoise=denoise, title="重繪（%s）" % target)
    ks["mode"] = mode
    dc = decode(g, x + 900, y + 100, ks, vae)
    dc["mode"] = mode
    fp = mk_node(g, "T2VN_FacePaste", (x + 900, y + 190), (260, 140), widgets=[3.0, 2], mode=mode,
                 inputs=[("original", "IMAGE"), ("edited", "IMAGE"), ("face_info", "T2VN_FACE"), ("feather", "FLOAT", True), ("grow", "INT", True),
                         ("paste_mask", "MASK", False, 7)], outputs=[("image", "IMAGE"), ("blend_mask", "MASK")], title="臉部貼回（%s）" % target)
    g.link(whole_img["id"], 0, fp["id"], 0, "IMAGE")
    g.link(dc["id"], 0, fp["id"], 1, "IMAGE")
    g.link(fc["id"], 2, fp["id"], 2, "T2VN_FACE")
    g.link(fc["id"], 1, fp["id"], 5, "MASK")
    return fp


# ───────────── 2a. 整張圖（全自動：畫圖到效果）─────────────
def make_whole_auto():
    d = blank("public_whole_image_auto")
    g = Graph(d)
    section("1 生成完成圖")
    un, cl, vl, ms = loaders(g, 0, 0, VAE)
    pos = text(g, cl, 640, 0, "newest, score_7_up, masterpiece, best quality, 1girl, solo, lying on bed, bedroom, wide shot, detailed background, beautiful lighting",
               "正向提示詞（人物＋場景）")
    neg = text(g, cl, 640, 210, NEG, "負向提示詞")
    lt = latent(g, 640, 420, 1360, 768)
    ks = sampler(g, 1080, 0, ms, pos, neg, lt)
    dc = decode(g, 1420, 0, ks, vl)
    up = mk_node(g, "ImageScale", (1420, 100), (300, 130), widgets=["lanczos", 1920, 1080, "disabled"],
                 inputs=[("image", "IMAGE"), ("upscale_method", "COMBO", True), ("width", "INT", True), ("height", "INT", True), ("crop", "COMBO", True)],
                 outputs=[("IMAGE", "IMAGE")], title="放大到 1920×1080")
    g.link(dc["id"], 0, up["id"], 0, "IMAGE")
    save(g, 1760, 0, up, "scene/whole/%date:yyyy-MM-dd%/whole", "存檔（完成圖）")
    section("2 人物遮罩／深度（自動）→ 場景組裝")
    bd, _ = scene_block(g, up, 0, 760, "scene_whole")
    outputs_block(g, bd, up, we_title("auto"))
    section("說明")
    note(g, note_text("auto"), (0, 0), (640, 340), title="說明")
    layout(g, ["說明", "1 生成完成圖", "2 人物遮罩／深度（自動）→ 場景組裝", OUT_SEC])
    return d


# ───────────── 2b. 整張圖（全手動遮罩：頭髮／眼／口／衣服）─────────────
def make_whole_manual():
    d = blank("public_whole_image_manual")
    g = Graph(d)
    section("4 重繪用模型")
    un, cl, vl, ms = loaders(g, 0, 2100, VAE)
    neg = text(g, cl, 640, 2100, NEG, "負向提示詞（重繪用）")
    section("1 完成圖 → 人物遮罩／深度（自動）→ 場景組裝")
    src = load_image(g, (0, 0), "完成圖（只選圖，不用塗）")
    bd, slot = scene_block(g, src, 420, 0, "scene_whole_manual")
    section("2 手塗頭髮／衣服 → 色彩精修 → 擺動遮罩", 0)
    hair = load_image(g, (0, 480), "【頭髮】遮罩（MaskEditor 塗）")
    lane(1)
    clo = load_image(g, (0, 1620 + 40), "【衣服】遮罩（預設靜音）", mode=2)
    section("3 手塗眼睛／嘴 → 眼口重繪", 0)
    eye = load_image(g, (0, 860), "【眼睛】遮罩（MaskEditor 塗）")
    lane(1)
    mou = load_image(g, (0, 1240), "【嘴】遮罩（MaskEditor 塗）")
    section("2 手塗頭髮／衣服 → 色彩精修 → 擺動遮罩", 0)
    mn = mk_node(g, "T2VN_MotionMask", (420, 480), (320, 260), widgets=["只用自動", 0.0, 0, 0, 0.0],
                 inputs=[("mode", "COMBO", True), ("auto_mask", "MASK", False, 7), ("paint_mask", "MASK", False, 7), ("skin_mask", "MASK", False, 7),
                         ("protect_mask", "MASK", False, 7), ("extra_mask", "MASK", False, 7), ("person_mask", "MASK", False, 7),
                         ("min_area_percent", "FLOAT", True, 7), ("shrink", "INT", True, 7), ("feather", "INT", True, 7), ("edge_band_percent", "FLOAT", True, 7)],
                 outputs=[("motion_mask", "MASK")], title="擺動遮罩＝頭髮 ＋ 衣服（手塗，不做自動猜測）")
    rh = refine(g, 780, 440, src, hair, "頭髮：色彩精修（粗塗即可）")
    lane(1)
    rc = refine(g, 780, 640, src, clo, "衣服：色彩精修（隨衣服靜音）", mode=2)
    lane(0)
    g.link(rh["id"], 0, mn["id"], 1, "MASK")
    g.link(rc["id"], 0, mn["id"], 5, "MASK")
    g.link(mn["id"], 0, bd["id"], slot("motion_mask"), "MASK")
    mpv = mk_node(g, "MaskPreview", (1120, 440), (260, 220), inputs=[("mask", "MASK")], title="擺動遮罩預覽（白＝會動）")
    g.link(mn["id"], 0, mpv["id"], 0, "MASK")
    section("3 手塗眼睛／嘴 → 眼口重繪", 0)
    f1 = face_chain(g, 420, 860, src, eye, mou, "眼睛", "newest, masterpiece, best quality, 1girl, closed eyes, eyes closed, eyelashes", ms, cl, vl, neg)
    lane(1)
    f2 = face_chain(g, 420, 1240, src, eye, mou, "嘴", "newest, masterpiece, best quality, 1girl, mouth slightly open, small parted lips, matte lips, flat shading, soft shadow, small mouth opening", ms, cl, vl, neg,
                    neg_extra="wide open mouth, big open mouth, shouting, teeth, tongue, saliva, wet lips, glossy lips, lip gloss, shiny, specular highlight, reflection, glare", denoise=0.5, grow=8)
    g.link(f1["id"], 0, bd["id"], slot("eyes_image"), "IMAGE")
    g.link(f1["id"], 1, bd["id"], slot("eye_mask"), "MASK")
    g.link(f2["id"], 0, bd["id"], slot("mouth_image"), "IMAGE")
    g.link(f2["id"], 1, bd["id"], slot("mouth_mask"), "MASK")
    outputs_block(g, bd, src, we_title("manual"))
    section("說明")
    note(g, note_text("manual"), (0, 0), (640, 340), title="說明")
    layout(g, ["說明", "1 完成圖 → 人物遮罩／深度（自動）→ 場景組裝", "2 手塗頭髮／衣服 → 色彩精修 → 擺動遮罩", "3 手塗眼睛／嘴 → 眼口重繪", "4 重繪用模型", OUT_SEC])
    return d


# ───────────── 區域重繪（任何形狀，不轉正）：單圖眼口、AVG 差分、動作戲主體切出 ─────────────
def region_chain(g, x, y, src, mask_node, part, prompt, model, cl, vae, neg, denoise=0.6, only_changes=False, neg_extra="", mode=0, mask_slot=1):
    """區域裁切 → 重繪（只改遮罩區域）→ 區域貼回。回傳貼回節點（輸出 0＝圖，1＝區域遮罩）。part 是標題裡的部位名。"""
    rc = mk_node(g, "T2VN_RegionCrop", (x, y), (320, 200), widgets=[2.6, 1024, 256, 0.06], mode=mode,
                 inputs=[("image", "IMAGE"), ("mask", "MASK"), ("padding_scale", "FLOAT", True), ("size", "INT", True), ("min_side", "INT", True, 7), ("feather", "FLOAT", True, 7)],
                 outputs=[("crop", "IMAGE"), ("crop_mask", "MASK"), ("region_info", "T2VN_REGION")], title="區域裁切（%s）" % part)
    g.link(src["id"], 0, rc["id"], 0, "IMAGE")
    g.link(mask_node["id"], mask_slot, rc["id"], 1, "MASK")
    enc = mk_node(g, "VAEEncode", (x + 340, y), (200, 50), mode=mode, inputs=[("pixels", "IMAGE"), ("vae", "VAE")], outputs=[("LATENT", "LATENT")])
    g.link(rc["id"], 0, enc["id"], 0, "IMAGE")
    g.link(vae["id"], 0, enc["id"], 1, "VAE")
    nm = mk_node(g, "SetLatentNoiseMask", (x + 580, y), (220, 60), mode=mode, inputs=[("samples", "LATENT"), ("mask", "MASK")], outputs=[("LATENT", "LATENT")])
    g.link(enc["id"], 0, nm["id"], 0, "LATENT")
    g.link(rc["id"], 1, nm["id"], 1, "MASK")
    pt = text(g, cl, x + 340, y + 200, prompt, "重繪提示詞（%s）" % part)
    pt["mode"] = mode
    if neg_extra:
        neg = text(g, cl, x + 340, y + 400, NEG + ", " + neg_extra, "負向提示詞（%s：不要反光／牙齒／過大開口）" % part)
        neg["mode"] = mode
    ks = sampler(g, x + 580, y + 100, model, pt, neg, nm, steps=24, cfg=4.0, denoise=denoise, title="重繪（%s）" % part)
    ks["mode"] = mode
    dc = decode(g, x + 900, y + 100, ks, vae)
    dc["mode"] = mode
    rp = mk_node(g, "T2VN_RegionPaste", (x + 900, y + 190), (300, 130), widgets=[only_changes, 0.1], mode=mode,
                 inputs=[("original", "IMAGE"), ("edited", "IMAGE"), ("region_info", "T2VN_REGION"), ("only_changes", "BOOLEAN", True), ("change_threshold", "FLOAT", True)],
                 outputs=[("image", "IMAGE"), ("blend_mask", "MASK")], title="區域貼回（%s）" % part)
    g.link(src["id"], 0, rp["id"], 0, "IMAGE")
    g.link(dc["id"], 0, rp["id"], 1, "IMAGE")
    g.link(rc["id"], 2, rp["id"], 2, "T2VN_REGION")
    return rp


MOUTH_NEG = "wide open mouth, big open mouth, shouting, teeth, tongue, saliva, wet lips, glossy lips, lip gloss, shiny, specular highlight, reflection, glare"
MOUTH_PROMPT = ("newest, masterpiece, best quality, 1girl, mouth slightly open, small parted lips, matte lips, flat shading, soft shadow, small mouth opening")


# ───────────── 3a. 單圖動態場景＋眼口（全自動遮罩＋筆刷眼口）─────────────
def make_single_faces():
    d = blank("public_single_scene_faces")
    g = Graph(d)
    section("4 重繪用模型")
    un, cl, vl, ms = loaders(g, 0, 1500, VAE)
    neg = text(g, cl, 640, 1500, NEG, "負向提示詞（重繪用）")
    section("1 完成圖 → 人物遮罩／深度（自動）→ 場景組裝")
    src = load_image(g, (0, 0), "完成圖（只選圖，不用塗）")
    bd, slot = scene_block(g, src, 420, 0, "scene_single_faces")
    section("3 手塗眼睛／嘴 → 區域重繪", 0)
    eye = load_image(g, (0, 0), "【眼睛】遮罩（MaskEditor 塗）")
    lane(1)
    mou = load_image(g, (0, 480), "【嘴】遮罩（MaskEditor 塗）")
    lane(0)
    f1 = region_chain(g, 420, 0, src, eye, "眼睛", "newest, masterpiece, best quality, 1girl, closed eyes, eyes closed, eyelashes", ms, cl, vl, neg,
                      denoise=0.7, only_changes=True)
    lane(1)
    f2 = region_chain(g, 420, 480, src, mou, "嘴", MOUTH_PROMPT, ms, cl, vl, neg, denoise=0.5, neg_extra=MOUTH_NEG)
    g.link(f1["id"], 0, bd["id"], slot("eyes_image"), "IMAGE")
    g.link(f1["id"], 1, bd["id"], slot("eye_mask"), "MASK")
    g.link(f2["id"], 0, bd["id"], slot("mouth_image"), "IMAGE")
    g.link(f2["id"], 1, bd["id"], slot("mouth_mask"), "MASK")
    outputs_block(g, bd, src, we_title("faces"))
    section("說明")
    note(g, note_text("single_faces"), (0, 0), (640, 340), title="說明")
    layout(g, ["說明", "1 完成圖 → 人物遮罩／深度（自動）→ 場景組裝", "3 手塗眼睛／嘴 → 區域重繪", "4 重繪用模型", OUT_SEC])
    return d


# ───────────── 3a'. 單圖動態場景＋眼口（臉部偵測，完全不用塗）─────────────
def make_single_faces_auto():
    d = blank("public_single_scene_faces_auto")
    g = Graph(d)
    section("4 重繪用模型")
    un, cl, vl, ms = loaders(g, 0, 700, VAE)
    neg = text(g, cl, 640, 700, NEG, "負向提示詞（重繪用）")
    section("1 完成圖 → 人物遮罩／深度（自動）→ 場景組裝")
    src = load_image(g, (0, 0), "完成圖（只選圖，不用塗）")
    bd, slot = scene_block(g, src, 420, 0, "scene_single_faces_auto")
    section("3 臉部偵測 → 眼睛／嘴 → 區域重繪", 0)
    fd = mk_node(g, "T2VN_FaceDetect", (0, 0), (340, 230), widgets=["model.onnx", "最大的臉", 0.307, 0.01, True],
                 inputs=[("image", "IMAGE"), ("model", "COMBO", True), ("which", "COMBO", True), ("threshold", "FLOAT", True), ("feather", "FLOAT", True, 7),
                         ("auto_download", "BOOLEAN", True, 7)],
                 outputs=[("face_mask", "MASK"), ("eyes_mask", "MASK"), ("mouth_mask", "MASK"), ("cheeks_mask", "MASK"), ("face_boxes", "STRING"), ("face_count", "INT")],
                 title="臉部偵測（動漫：自動找出眼睛、嘴）")
    g.link(src["id"], 0, fd["id"], 0, "IMAGE")
    lane(1)
    pv = mk_node(g, "MaskPreview", (0, 0), (260, 220), inputs=[("mask", "MASK")], title="眼睛位置預覽（白＝會被重繪）")
    g.link(fd["id"], 1, pv["id"], 0, "MASK")
    lane(0)
    f1 = region_chain(g, 420, 0, src, fd, "眼睛", "newest, masterpiece, best quality, 1girl, closed eyes, eyes closed, eyelashes", ms, cl, vl, neg,
                      denoise=0.7, only_changes=True, mask_slot=1)
    lane(1)
    f2 = region_chain(g, 420, 480, src, fd, "嘴", MOUTH_PROMPT, ms, cl, vl, neg, denoise=0.5, neg_extra=MOUTH_NEG, mask_slot=2)
    g.link(f1["id"], 0, bd["id"], slot("eyes_image"), "IMAGE")
    g.link(f1["id"], 1, bd["id"], slot("eye_mask"), "MASK")
    g.link(f2["id"], 0, bd["id"], slot("mouth_image"), "IMAGE")
    g.link(f2["id"], 1, bd["id"], slot("mouth_mask"), "MASK")
    outputs_block(g, bd, src, we_title("faces_auto"))
    section("說明")
    note(g, note_text("single_faces_auto"), (0, 0), (640, 340), title="說明")
    layout(g, ["說明", "1 完成圖 → 人物遮罩／深度（自動）→ 場景組裝", "3 臉部偵測 → 眼睛／嘴 → 區域重繪", "4 重繪用模型", OUT_SEC])
    return d


# ───────────── 3b. 局部重繪 → 差分圖（AVG 差分、表情差分）─────────────
def make_region_diff():
    d = blank("public_region_diff")
    g = Graph(d)
    section("4 重繪用模型")
    un, cl, vl, ms = loaders(g, 0, 0, VAE)
    neg = text(g, cl, 640, 0, NEG, "負向提示詞（重繪用）")
    section("1 圖＋要重繪的地方（MaskEditor 塗）", 0)
    src = load_image(g, (0, 0), "原圖")
    lane(1)
    msk = load_image(g, (0, 480), "【差分區域】遮罩（MaskEditor 塗）")
    section("2 局部重繪 → 差分圖", 0)
    rp = region_chain(g, 0, 0, src, msk, "差分區域", "newest, masterpiece, best quality, 1girl, smile, gentle smile", ms, cl, vl, neg, denoise=0.6)
    save(g, 1260, 0, rp, "scene/region/%date:yyyy-MM-dd%/diff", "存檔（差分圖：只有區域被換掉）")
    section("3 透明圖層（RGBA 圖層）", 0)
    inv = mk_node(g, "InvertMask", (1260, 460), (200, 50), inputs=[("mask", "MASK")], outputs=[("MASK", "MASK")], title="區域遮罩反相（給透明度用）")
    g.link(rp["id"], 1, inv["id"], 0, "MASK")
    ja = mk_node(g, "JoinImageWithAlpha", (1500, 460), (260, 60), inputs=[("image", "IMAGE"), ("alpha", "MASK")], outputs=[("IMAGE", "IMAGE")], title="合成透明圖層（RGBA）")
    g.link(rp["id"], 0, ja["id"], 0, "IMAGE")
    g.link(inv["id"], 0, ja["id"], 1, "MASK")
    save(g, 1800, 460, ja, "scene/region/%date:yyyy-MM-dd%/layer", "存檔（RGBA 圖層：區域以外透明）")
    section("說明")
    note(g, note_text("region_diff"), (0, 0), (640, 340), title="說明")
    layout(g, ["說明", "1 圖＋要重繪的地方（MaskEditor 塗）", "2 局部重繪 → 差分圖", "3 透明圖層（RGBA 圖層）", "4 重繪用模型"])
    return d


# ───────────── 3c. 主體切出（動作戲：主體／武器／對手）─────────────
def make_subject_cutout():
    d = blank("public_subject_cutout")
    g = Graph(d)
    section("1 圖 → 主體遮罩（自動）", 0)
    src = load_image(g, (0, 0), "完成圖（只選圖，不用塗）")
    pm = mk_node(g, "MangaPersonMask", (420, 0), (330, 110), widgets=["anime_seg/isnetis.onnx", True],
                 inputs=[("image", "IMAGE"), ("model", "COMBO", True), ("auto_download", "BOOLEAN", True)], outputs=[("MASK", "MASK")], title="人物遮罩（ISNet 動漫人物）")
    g.link(src["id"], 0, pm["id"], 0, "IMAGE")
    section("2 手塗武器／對手遮罩（預設靜音）", 0)
    wp = load_image(g, (0, 0), "【武器】遮罩（預設靜音）", mode=2)
    lane(1)
    fo = load_image(g, (0, 480), "【對手】遮罩（預設靜音）", mode=2)
    section("3 切出 → 存檔", 0)
    sc = mk_node(g, "T2VN_SubjectCutout", (0, 0), (340, 220), widgets=[0.0066],
                 inputs=[("image", "IMAGE"), ("main_mask", "MASK"), ("weapon_mask", "MASK", False, 7), ("foe_mask", "MASK", False, 7), ("fill_grow", "FLOAT", True, 7)],
                 outputs=[("plate", "IMAGE"), ("main_rgba", "IMAGE"), ("weapon_rgba", "IMAGE"), ("foe_rgba", "IMAGE"), ("weapon_pivot", "STRING")], title="主體切出（主體／武器／對手）")
    g.link(src["id"], 0, sc["id"], 0, "IMAGE")
    g.link(pm["id"], 0, sc["id"], 1, "MASK")
    g.link(wp["id"], 1, sc["id"], 2, "MASK")
    g.link(fo["id"], 1, sc["id"], 3, "MASK")
    prefix = "scene/subject/%date:yyyy-MM-dd%/"
    lane(0)
    for i, (slot_, name, ttl, mode) in enumerate(((0, "plate", "存檔（補好的背景）", 0), (1, "main", "存檔（主體 RGBA）", 0), (2, "weapon", "存檔（武器 RGBA，預設靜音）", 2), (3, "foe", "存檔（對手 RGBA，預設靜音）", 2))):
        sv = mk_node(g, "SaveImage", (400, 0), (320, 300), widgets=[prefix + name], mode=mode, inputs=[("images", "IMAGE"), ("filename_prefix", "STRING", True)], title=ttl)
        g.link(sc["id"], slot_, sv["id"], 0, "IMAGE")
        lane(i)
    lane(4)
    pv = mk_node(g, "PreviewAny", (400, 0), (420, 110), inputs=[("source", "*")], outputs=[("STRING", "STRING")], title="武器轉軸（握把位置 x,y）")
    g.link(sc["id"], 4, pv["id"], 0, "STRING")
    section("說明")
    note(g, note_text("subject_cutout"), (0, 0), (640, 340), title="說明")
    layout(g, ["說明", "1 圖 → 主體遮罩（自動）", "2 手塗武器／對手遮罩（預設靜音）", "3 切出 → 存檔"])
    return d


# ───────────── 節點包 ─────────────
PACK = "ComfyUI-wallpaper-engine"
PUBLIC_NAMES = {
    "T2VN_SceneMaps": "Scene Maps / 場景地圖 / シーンマップ",
    "T2VN_SceneBuild": "Scene Build (Background + Character) / 場景組裝（背景＋角色）/ シーン組み立て（背景＋キャラ）",
    "T2VN_SceneConfig": "Scene Config / 場景設定 / シーン設定",
    "T2VN_SceneBuildWhole": "Scene Build (Whole Image) / 場景組裝（整張圖）/ シーン組み立て（一枚絵）",
    "T2VN_SceneRender": "Scene Render (Video/GIF/Image) / 場景渲染 / シーンレンダリング",
    "T2VN_SceneExportWE": "Export Wallpaper Engine Project / 匯出 Wallpaper Engine 專案 / Wallpaper Engine 出力",
    "T2VN_MotionMask": "Motion Mask Cleanup / 擺動遮罩整理 / 揺れマスク整理",
    "T2VN_FaceCrop": "Face Crop (Upright) / 臉部轉正裁切 / 顔の正立切り出し",
    "T2VN_FacePaste": "Face Paste / 臉部貼回 / 顔の貼り戻し",
    "T2VN_MaskRefine": "Mask Color Refine / 遮罩色彩精修 / マスク色精密化",
    "T2VN_RegionCrop": "Region Crop (any shape) / 區域裁切（任意形狀）/ 領域の切り出し（任意の形）",
    "T2VN_RegionPaste": "Region Paste (diff image / eyes & mouth) / 區域貼回（差分圖、眼口）/ 領域の貼り戻し（差分画像・目口）",
    "T2VN_FaceDetect": "Face Detect (anime: face / eyes / mouth / cheeks masks) / 臉部偵測（動漫：臉、眼、口、臉頰遮罩）/ 顔検出（アニメ：顔・目・口・頬マスク）",
    "T2VN_SubjectCutout": "Subject Cutout (subject / weapon / foe) / 主體切出（主體、武器、對手）/ 被写体の切り抜き（本体・武器・相手）",
}
INIT = '''"""ComfyUI-wallpaper-engine：把背景、人物與特效組成動態場景（單檔 WebGL2 HTML、Wallpaper Engine 專案、可無縫循環的影片）。"""
from .nodes import NODE_CLASS_MAPPINGS as _ALL

PUBLIC = %s
NODE_CLASS_MAPPINGS = {k: v for k, v in _ALL.items() if k in PUBLIC}
NODE_DISPLAY_NAME_MAPPINGS = dict(PUBLIC)
__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]
'''
REQ = """# ComfyUI 本來就有 numpy、Pillow、torch。其餘：
scipy
# 臉部偵測節點（T2VN_FaceDetect）需要；其他節點不需要。通常已隨 ComfyUI 的其他節點裝好：
onnxruntime
# 遮罩／臉部節點與場景清理還需要 opencv（刻意不自動安裝，避免蓋掉你已經裝的 opencv-python）：
#   pip install opencv-python-headless
# 渲染 MP4／GIF／PNG 另外需要：pip install playwright（再 playwright install chromium）與系統的 ffmpeg
"""
PYPROJECT = """[project]
name = "comfyui-wallpaper-engine"
description = "Turn a picture, or a background + transparent character, into a looping animated scene: parallax, god rays, mist, particles, wind, blinking and talking. Outputs a single-file WebGL2 HTML, a Wallpaper Engine project, or seamless MP4 / GIF. Hair / clothes sway with hand-painted or color-refined masks, and lying poses work (face rotated upright for eye / mouth repaint). 動態場景・Wallpaper Engine 桌布・眨眼說話 / 動く壁紙・まばたき・口パク"
version = "0.1.0"
license = { file = "LICENSE" }
requires-python = ">=3.10"
dependencies = []
classifiers = [
  "Operating System :: OS Independent",
]

[project.urls]
Repository = "https://github.com/yamasoo/ComfyUI-wallpaper-engine"
Documentation = "https://github.com/yamasoo/ComfyUI-wallpaper-engine#readme"
"Bug Tracker" = "https://github.com/yamasoo/ComfyUI-wallpaper-engine/issues"

[tool.comfy]
PublisherId = "yamasoo"
DisplayName = "Wallpaper Engine Scene"
"""
LICENSE_TXT = """MIT License

Copyright (c) 2026 yamasoo

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

The models used by the example workflows (Anima, Manga-Screentone's mask models, ...)
are NOT covered by this license; each has its own license.
"""
GITIGNORE = "__pycache__/\n*.py[cod]\n.pytest_cache/\n"
COMFYIGNORE = "# 發佈到 Comfy Registry 時不打包（.gitignore 的語法）\n.github/\n__pycache__/\n*.py[cod]\n"
PUBLISH_ACTION = """name: Publish to Comfy registry
on:
  workflow_dispatch:
  push:
    branches:
      - main
    paths:
      - "pyproject.toml"
permissions:
  issues: write
jobs:
  publish-node:
    name: Publish Custom Node to registry
    runs-on: ubuntu-latest
    if: ${{ github.repository_owner == 'yamasoo' }}
    env:
      HAS_TOKEN: ${{ secrets.REGISTRY_ACCESS_TOKEN != '' }}
    steps:
      - name: Check registry token
        if: ${{ env.HAS_TOKEN != 'true' }}
        run: echo "::warning::REGISTRY_ACCESS_TOKEN secret is not set; skipping publish. Add it in Settings > Secrets and variables > Actions."
      - name: Check out code
        if: ${{ env.HAS_TOKEN == 'true' }}
        uses: actions/checkout@v4
      - name: Publish Custom Node
        if: ${{ env.HAS_TOKEN == 'true' }}
        uses: Comfy-Org/publish-node-action@main
        with:
          personal_access_token: ${{ secrets.REGISTRY_ACCESS_TOKEN }}
"""


BUILDERS = [("public_sprite_scene_auto", make_sprite_scene), ("public_whole_image_auto", make_whole_auto), ("public_whole_image_manual", make_whole_manual),
            ("public_single_scene_faces", make_single_faces), ("public_single_scene_faces_auto", make_single_faces_auto), ("public_region_diff", make_region_diff), ("public_subject_cutout", make_subject_cutout)]


def build_all():
    """回傳 {檔名: workflow}，3 張 × 3 語言（en 無後綴、zh-TW、ja）。"""
    out = {}
    for lang in LANGS:
        set_lang(lang)
        for base, fn in BUILDERS:
            out[base + SUFFIX[lang] + ".json"] = fn()
    set_lang("zh-TW")
    return out


def make_pack(out: Path):
    pack = out / PACK
    if pack.exists():
        shutil.rmtree(pack)
    (pack / "example_workflows").mkdir(parents=True)
    for f in ("nodes.py", "face_nodes.py", "detect_nodes.py", "scene_core.py", "template.html", "render.py"):
        shutil.copy2(ROOT / "t2vn_scene" / f, pack / f)
    (pack / "__init__.py").write_text(INIT % json.dumps(PUBLIC_NAMES, ensure_ascii=False, indent=4), encoding="utf-8")
    for f in ("README.md", "README.en.md", "README.ja.md"):
        shutil.copy2(ROOT / "tools" / "pack_readme" / f, pack / f)
    (pack / "requirements.txt").write_text(REQ, encoding="utf-8")
    (pack / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    (pack / "LICENSE").write_text(LICENSE_TXT, encoding="utf-8")
    (pack / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
    (pack / ".comfyignore").write_text(COMFYIGNORE, encoding="utf-8")
    (pack / ".github" / "workflows").mkdir(parents=True)
    (pack / ".github" / "workflows" / "publish_action.yml").write_text(PUBLISH_ACTION, encoding="utf-8")
    ok = True
    for name, d in build_all().items():
        ok &= check(d, name)
        text_ = json.dumps(d, ensure_ascii=False, indent=1)
        (pack / "example_workflows" / name).write_text(text_, encoding="utf-8")
        (out / name).write_text(text_, encoding="utf-8")
    return ok


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    sys.exit(0 if make_pack(out) else 1)
