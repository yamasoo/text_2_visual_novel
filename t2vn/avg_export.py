"""AVG 差分場景 → Ren'Py。

輸出（都在 Ren'Py 專案的 ``game/`` 裡）：

- ``avg_<id>.rpy``       一般向：``layeredimage avg_<id>``、鏡頭用的 transform、``label avg_<id>``（劇本，結尾 return）
- ``avg/<id>/…png``      底圖與一般向差分
- ``avg_<id>_r18.rpy``   成人向（只有計畫裡真的有 r18 差分圖時才產生）：``layeredimage avg_<id>_r18``、``label avg_<id>_r18``
- ``avg_r18/<id>/…png``  成人向差分

要發行一般向版本：刪掉 ``avg_*_r18.rpy`` 與 ``avg_r18/``，其餘不受影響（一般向檔案完全不引用成人向檔案）。
在 VN 劇本裡用 ``call avg_<id>`` 播放。

帶得過去的：鏡頭、氣氛色調、差分、表情特寫（``avg/<id>/closeup_*.png``，型式 corner／round／slant 一律是方框，band 是橫帶，full 是全螢幕）、
閃光／震動類特效（用 Ren'Py 內建 ``hpunch``／``vpunch``／``Fade``）、定格（``pause``）、延遲斬痕、衝擊畫格（黑白閃兩下）、擬聲字與技名橫幅（``show text``）。
帶不過去、會用註解標出來的：粒子（雨、火花…）、需要即時繪圖的特效（方向／放射模糊、色差、斬擊波、光暈、彈道、護盾…）、主體位移與音效。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import avg_lab, export_renpy
from .errors import T2vnError

SCREEN = (1920, 1080)
TINTS = {"night": "#8aa0d8", "battle_night": "#8aa0d8", "rain_night": "#8aa0d8", "indoor_night": "#a8b4e0",
         "dusk": "#ffc890", "battle_dusk": "#ffc890", "candle": "#ffd0a0", "explosion": "#ffe0b0"}
NEUTRAL = "#ffffff"
ID_RE = export_renpy.ID_RE


COMMON = ("# 所有 AVG 場景共用（由 t2vn 圖文差分 AVG 產生）。\n"
          'define avg_flash = Fade(0.08, 0.0, 0.25, color="#ffffff")\n'
          'define avg_flash_dark = Fade(0.05, 0.0, 0.08, color="#000000")\n'
          "\n"
          "transform avg_pop:\n"
          "    truecenter\n"
          "    zoom 0.5 alpha 0.0\n"
          "    easein 0.12 zoom 1.2 alpha 1.0\n"
          "    easeout 0.1 zoom 1.0\n"
          "\n"
          "transform avg_band_in:\n"
          "    xpos 0 ypos 420 xoffset -1920\n"
          "    linear 0.15 xoffset 0\n"
          "\n"
          "transform avg_band_text:\n"
          "    xalign 0.5 ypos 445 alpha 0.0\n"
          "    linear 0.15 alpha 1.0\n")


class AvgExportError(T2vnError):
    """AVG 匯出前就能確定的問題。"""


def _id(value: str, what: str) -> str:
    if not isinstance(value, str) or not ID_RE.match(value):
        raise AvgExportError(f"{what} {value!r} 不是合法的 Ren'Py 名稱（要 [a-z][a-z0-9_]*）")
    return value


def camera_view(cam: dict[str, Any], size: tuple[int, int]) -> tuple[int, int, float]:
    """鏡頭 → (pos_x, pos_y, zoom)：整張圖先縮到「完整放進螢幕」，再依鏡頭中心與倍率放大並夾在圖內。"""
    w, h = size
    base = min(SCREEN[0] / w, SCREEN[1] / h)
    z = base * max(1.0, float(cam.get("zoom") or 1.0))
    pos = []
    for axis, extent, screen in ((0, w, SCREEN[0]), (1, h, SCREEN[1])):
        full = extent * z
        value = cam.get("x" if axis == 0 else "y")
        center = 0.5 if value is None else float(value)
        if full <= screen:
            pos.append(round((screen - full) / 2))
        else:
            pos.append(round(min(0, max(screen - full, screen / 2 - center * full))))
    return pos[0], pos[1], round(z, 4)


def _fx_items(raw: Any) -> list[dict[str, Any]]:
    items = raw if isinstance(raw, list) else [raw]
    out = []
    for item in items:
        t = item.get("type") if isinstance(item, dict) else item
        if isinstance(t, str) and t:
            out.append({**(item if isinstance(item, dict) else {}), "type": t})
    return out


def _fx_types(raw: Any) -> list[str]:
    return [i["type"] for i in _fx_items(raw)]


def _fx_lines(items: list[Any]) -> list[str]:
    lines: list[str] = []
    for item in items:
        if isinstance(item, str):
            item = {"type": item}
        t = item["type"]
        if t in ("muzzle", "flare"):
            lines.append("with avg_flash")
        elif t in ("explosion", "chain"):
            lines += ["with avg_flash", "with vpunch"]
        elif t in ("impact", "shockwave", "crack", "zoompunch"):
            lines.append("with vpunch")
        elif t in ("slash", "wave", "multislash", "pierce"):
            lines.append("with hpunch")
        elif t == "delayed_cut":
            lines += [f"pause {float(item.get('delay') or 0.6):.2f}", "with avg_flash", "with hpunch"]
        elif t == "impactframe":
            lines += ["with avg_flash_dark", "with avg_flash"]
        elif t == "hitstop":
            lines += [f"pause {float(item.get('dur') or 0.14):.2f}", "with vpunch"]
        elif t == "lightning":
            lines += ["with avg_flash", "with avg_flash"]
        elif t == "onomato":
            text = export_renpy.escape_text(str(item.get("text") or "ドン！"))
            lines += [f'show text "{{size=150}}{{b}}{text}{{/b}}{{/size}}" as avg_onomato at avg_pop', "pause 0.6", "hide avg_onomato"]
        elif t == "banner":
            text = export_renpy.escape_text(str(item.get("text") or "必殺"))
            lines += ['show expression Solid("#000000cc", xysize=(1920, 150)) as avg_band at avg_band_in',
                      f'show text "{{size=80}}{{b}}{{i}}{text}{{/i}}{{/b}}{{/size}}" as avg_band_text at avg_band_text',
                      "pause 0.9", "hide avg_band", "hide avg_band_text"]
        elif t in ("glow", "tint", "aura", "snuff", "frost", "burn"):
            lines.append(f"# 區域光效 {t}：Ren'Py 沒有對應，略過（瀏覽器版有）")
        else:
            lines.append(f"# 瀏覽器版特效 {t}：Ren'Py 沒有對應，略過")
    return lines


def _closeup_transform(name: str, c: dict[str, Any]) -> str:
    """表情特寫 → ATL transform（圖是 1024 見方；螢幕 1920×1080）。"""
    style = c.get("style") or "corner"
    if style == "full":
        return f"transform {name}:\n    anchor (0, 0)\n    pos (0, 0)\n    crop (0, 224, 1024, 576)\n    zoom 1.875"
    if style == "band":
        top = round(float(c.get("y") or 0.2) * 1080 - 119)
        return f"transform {name}:\n    anchor (0, 0)\n    pos (0, {top})\n    crop (0, 448, 1024, 127)\n    zoom 1.875"
    px = 1080 * float(c.get("size") or 0.34)
    zoom = round(px / 1024, 4)
    cx, cy = round(float(c.get("x") or 0.8) * 1920), round(float(c.get("y") or 0.25) * 1080)
    tilt = f"\n    rotate {float(c['tilt']):.1f}" if c.get("tilt") else ""
    return f"transform {name}:\n    anchor (0.5, 0.5)\n    pos ({cx}, {cy})\n    zoom {zoom}{tilt}"


def render(manifest: dict[str, Any], size: tuple[int, int], name: str, *, files: dict[str, str], title: str = "") -> str:
    """manifest（avg_lab.manifest_for 的結果）→ rpy 文字。``files``：item id → 相對 game/ 的圖檔路徑。"""
    base_path = files["__base__"]
    out: list[str] = [f"# AVG 場景 {name}（{title}）— 由 t2vn 圖文差分 AVG 產生，重新匯出會覆蓋。", ""]
    if name.endswith("_r18"):
        out += ["# 成人向版本：發行一般向版本時請刪除本檔與 game/avg_r18/。", ""]
    out += [f"layeredimage {name}:", f'    always "{base_path}"']
    attrs_of: dict[str, list[str]] = {}
    for group in manifest["groups"]:
        gid = _id(group["id"], "group id")
        out += ["", f"    group {gid}:"]
        off = f"off_{gid}"
        out += [f"        attribute {off} default:", "            Null()"]
        names = [off]
        for item in group["items"]:
            if not item.get("file"):
                continue
            iid = _id(item["id"], "diff id")
            out += [f"        attribute {iid}:", f'            "{files[iid]}"']
            names.append(iid)
        attrs_of[gid] = names
    out.append("")
    closeups = {c["id"]: c for c in manifest.get("closeups") or [] if c.get("file") and f"closeup_{c['id']}" in files}
    for cid, c in closeups.items():
        _id(cid, "closeup id")
        out += [f'image {name}_cu_{cid} = "{files[f"closeup_{cid}"]}"', ""]

    cams = {c["id"]: c for c in manifest["cameras"]}
    transforms: dict[tuple[str, str, bool], str] = {}

    def transform_for(cam_id: str, mood: str, instant: bool = False) -> str:
        tint = TINTS.get(mood, NEUTRAL)
        key = (cam_id, tint, instant)
        if key not in transforms:
            tname = f"{name}_t{len(transforms)}"
            x, y, z = camera_view(cams.get(cam_id) or cams["full"], size)
            transforms[key] = tname
            move = "" if instant else "ease 0.8 "
            out_transforms.append(f"transform {tname}:\n    anchor (0, 0)\n    {move}pos ({x}, {y}) zoom {z} matrixcolor TintMatrix(\"{tint}\")")
        return transforms[key]

    out_transforms: list[str] = []
    body: list[str] = [f"label {name}:", "    scene black"]
    mood = manifest["defaults"].get("mood") or "day"
    particle = manifest["defaults"].get("particle") or ""
    first = True
    cu_on = None
    for step in manifest["script"]:
        mood = step.get("mood") or mood
        if step.get("particle") is not None and step.get("particle") != particle:
            particle = step.get("particle") or ""
            if particle:
                body.append(f"    # 粒子 {particle}：Ren'Py 沒有對應（之後可用 Movie 迴圈或 SnowBlossom 補）")
        chosen: list[str] = []
        picked = step.get("set") or {}
        for gid, names in attrs_of.items():
            want = picked.get(gid)
            chosen.append(want if want in names else names[0])
        tname = transform_for(step.get("camera") or "full", mood, instant=first)
        verb = "show"
        body.append(f"    {verb} {name} {' '.join(chosen)} at {tname}")
        if first:
            body.append("    with dissolve")
            first = False
        want_cu = step.get("closeup") if step.get("closeup") in closeups else None
        if cu_on and cu_on != want_cu:
            body.append(f"    hide {name}_cu_{cu_on}")
            cu_on = None
        if want_cu and cu_on != want_cu:
            out_transforms.append(_closeup_transform(f"{name}_cu_{want_cu}_t", closeups[want_cu]))
            body.append(f"    show {name}_cu_{want_cu} at {name}_cu_{want_cu}_t zorder 10")
            body.append("    with dissolve")
            if closeups[want_cu].get("shake"):
                body.append("    with hpunch")
            cu_on = want_cu
        body += [f"    {line}" for line in _fx_lines(_fx_items(step.get("fx")))]
        text = str(step.get("text") or "").strip()
        speaker = str(step.get("speaker") or "").strip()
        if text:
            lead = f'"{export_renpy.escape_text(speaker)}" ' if speaker else ""
            body.append(f'    {lead}"{export_renpy.escape_text(text)}"')
        else:
            body.append("    pause 0.8")
    if cu_on:
        body.append(f"    hide {name}_cu_{cu_on}")
    body += ["    hide " + name, "    with dissolve", "    return", ""]
    seen: set[str] = set()
    unique = [t for t in out_transforms if not (t in seen or seen.add(t))]
    return "\n".join(out) + "\n" + "\n\n".join(unique) + "\n\n" + "\n".join(body)


def export_avg(config: Any, work: Path, avg_id: str, project_dir: Path | str) -> dict[str, Any]:
    """把一個 AVG 項目寫進 Ren'Py 專案的 game/。需要已封裝（有底圖與計畫）。"""
    avg_id = _id(avg_id, "AVG id")
    meta = avg_lab.load(work, avg_id)
    if not meta.get("plan"):
        raise AvgExportError("還沒有計畫，請先產生")
    folder = avg_lab.avg_dir(work, avg_id)
    if not (folder / "source.png").is_file():
        raise AvgExportError("還沒有底圖")
    project = Path(project_dir)
    game = project / "game"
    if not game.is_dir():
        raise AvgExportError(f"{project} 裡沒有 game 資料夾；請先用 Ren'Py Launcher 建立專案")
    size = tuple(meta["size"])
    written: list[str] = []

    def put(src: Path, rel: str) -> str:
        export_renpy._copy(config, src, game / rel)
        written.append(rel)
        return rel

    base_rel = put(folder / "source.png", f"avg/{avg_id}/source.png")
    normal = avg_lab.manifest_for(meta, folder, adult=False)
    normal_ids = {i["id"] for g in normal["groups"] for i in g["items"] if i.get("file")}
    files = {"__base__": base_rel}
    for g in normal["groups"]:
        for i in g["items"]:
            if i.get("file"):
                files[i["id"]] = put(folder / i["file"], f"avg/{avg_id}/{i['file']}")
    for c in normal.get("closeups") or []:
        if c.get("file") and (folder / c["file"]).is_file():
            files[f"closeup_{c['id']}"] = put(folder / c["file"], f"avg/{avg_id}/{c['file']}")
    export_renpy._write(config, game / "avg_common.rpy", COMMON)
    written.append("avg_common.rpy")
    rpy = f"avg_{avg_id}.rpy"
    export_renpy._write(config, game / rpy, render(normal, size, f"avg_{avg_id}", files=files, title=meta.get("title") or avg_id))
    written.append(rpy)
    result: dict[str, Any] = {"project": str(project), "label": f"avg_{avg_id}", "r18_label": None, "files": written}

    has_r18 = any(d["rating"] == "r18" and (folder / f"diff_{d['id']}.png").is_file() for d in meta["plan"]["diffs"])
    r18_rpy = game / f"avg_{avg_id}_r18.rpy"
    if has_r18:
        adult = avg_lab.manifest_for(meta, folder, adult=True)
        adult_files = {"__base__": base_rel}
        for g in adult["groups"]:
            for i in g["items"]:
                if not i.get("file"):
                    continue
                adult_files[i["id"]] = files[i["id"]] if i["id"] in normal_ids else put(folder / i["file"], f"avg_r18/{avg_id}/{i['file']}")
        export_renpy._write(config, r18_rpy, render(adult, size, f"avg_{avg_id}_r18", files=adult_files, title=meta.get("title") or avg_id))
        written.append(r18_rpy.name)
        result["r18_label"] = f"avg_{avg_id}_r18"
    elif r18_rpy.exists():
        export_renpy._check_target(config, r18_rpy)
        r18_rpy.unlink()
    return result
