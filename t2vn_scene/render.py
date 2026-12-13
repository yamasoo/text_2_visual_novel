"""把動態場景 HTML 逐格渲染成影片／動圖／PNG 序列／單張圖。

需要：pip install playwright（用電腦上已安裝的 Chrome 或 Edge，不必另外下載瀏覽器）與 ffmpeg（影片與動圖才需要）。

    python render.py scene.html --seconds 12 --fps 30 --size 1920x1080 --format mp4 webm gif webp
    python render.py scene.html --format still --at 3.0        # 單張 PNG
    python render.py scene.html --format frames                # PNG 序列

循環輸出：每一格的時間是 i/fps，總長 = 秒數，最後一格接回第一格是連續的（粒子、風擺、霧、水波、眨眼都對齊週期）。
"""
from __future__ import annotations

import argparse
import base64
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
from pathlib import Path


def launch(p, software=False, exe=None):
    args = ["--ignore-gpu-blocklist"]
    if software:
        args += ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--no-sandbox"]
    else:
        args += ["--enable-gpu-rasterization"]
    if exe:
        return p.chromium.launch(executable_path=exe, args=args)
    last = None
    for kw in ({"channel": "chrome"}, {"channel": "msedge"}, {}):
        try:
            return p.chromium.launch(args=args, **kw)
        except Exception as e:  # noqa: BLE001
            last = e
    raise SystemExit(f"找不到可用的 Chrome／Edge／Chromium：{last}\n可以用 --browser 指定瀏覽器執行檔，或執行 `python -m playwright install chromium`。")


def encode(frames: Path, out_base: Path, fps: int, fmts: list[str], crf: int):
    ff = shutil.which("ffmpeg")
    if not ff:
        raise SystemExit("找不到 ffmpeg，影片與動圖需要它（https://ffmpeg.org）。PNG 序列與單張圖不需要。")
    src = ["-framerate", str(fps), "-i", str(frames / "%05d.png")]
    outs = []
    for f in fmts:
        if f == "mp4":
            o = out_base.with_suffix(".mp4")
            cmd = [ff, "-y", *src, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", str(crf), "-preset", "medium", "-movflags", "+faststart", str(o)]
        elif f == "webm":
            o = out_base.with_suffix(".webm")
            cmd = [ff, "-y", *src, "-c:v", "libvpx-vp9", "-pix_fmt", "yuv420p", "-b:v", "0", "-crf", str(crf + 4), "-row-mt", "1", str(o)]
        elif f == "gif":
            o = out_base.with_suffix(".gif")
            vf = "fps=%d,scale=960:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=192[p];[b][p]paletteuse=dither=bayer:bayer_scale=4" % min(fps, 20)
            cmd = [ff, "-y", *src, "-vf", vf, "-loop", "0", str(o)]
        elif f == "webp":
            o = out_base.with_suffix(".webp")
            cmd = [ff, "-y", *src, "-vf", "scale=1280:-1:flags=lanczos", "-c:v", "libwebp", "-lossless", "0", "-q:v", "80", "-loop", "0", "-an", str(o)]
        elif f == "apng":
            o = out_base.with_suffix(".apng")
            cmd = [ff, "-y", *src, "-vf", "scale=1280:-1:flags=lanczos", "-plays", "0", "-f", "apng", str(o)]
        else:
            continue
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        outs.append(o)
    return outs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("html")
    ap.add_argument("--out", help="輸出檔名（不含副檔名），預設與 HTML 同資料夾同名")
    ap.add_argument("--format", nargs="+", default=["mp4"], choices=["mp4", "webm", "gif", "webp", "apng", "frames", "still"])
    ap.add_argument("--seconds", type=float, default=12.0, help="循環長度（秒）")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--size", default="1920x1080")
    ap.add_argument("--at", type=float, default=3.0, help="still 用：截圖的時間點（秒）")
    ap.add_argument("--crf", type=int, default=18, help="mp4 品質（越小越好，預設 18）")
    ap.add_argument("--preset"), ap.add_argument("--mood"), ap.add_argument("--wind", type=int)
    ap.add_argument("--particles", help="逗號分隔，例如 sakura,dust")
    ap.add_argument("--density", type=float)
    ap.add_argument("--seed", type=int)
    ap.add_argument("--talk", action="store_true", help="角色說話（嘴一直開合）")
    ap.add_argument("--browser", help="瀏覽器執行檔路徑（預設自動找 Chrome／Edge）")
    ap.add_argument("--software-gl", action="store_true", help="沒有 GPU 時用軟體 WebGL（很慢）")
    a = ap.parse_args(argv)

    from playwright.sync_api import sync_playwright

    html = Path(a.html).resolve()
    w, h = (int(v) for v in a.size.lower().split("x"))
    loop = a.seconds
    q = {"manual": "1", "ui": "0", "loop": f"{loop:g}"}
    for k in ("preset", "mood", "wind", "particles", "density", "seed"):
        v = getattr(a, k)
        if v is not None:
            q[k] = str(v)
    if a.talk:
        q["talk"] = "1"
    url = html.as_uri() + "?" + urllib.parse.urlencode(q)
    base = Path(a.out) if a.out else html.with_suffix("")
    base.parent.mkdir(parents=True, exist_ok=True)
    n = max(1, round(loop * a.fps))

    with sync_playwright() as p:
        br = launch(p, a.software_gl, a.browser)
        pg = br.new_page(viewport={"width": w, "height": h}, device_scale_factor=1)
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(url)
        try:
            pg.wait_for_function("window.__ready===true", timeout=120000)
        except Exception:
            raise SystemExit("場景沒有載入成功：" + ("; ".join(errs) or "WebGL2 不可用？（可試 --software-gl）"))

        def grab(t):
            return base64.b64decode(pg.evaluate("t=>window.__renderAt(t,'image/png')", t).split(",", 1)[1])

        fmts = a.format
        outs = []
        if "still" in fmts:
            o = base.with_name(base.name + "_still.png")
            o.write_bytes(grab(a.at))
            outs.append(o)
        seq = [f for f in fmts if f in ("mp4", "webm", "gif", "webp", "apng", "frames")]
        if seq:
            tmp = Path(tempfile.mkdtemp(prefix="t2vn_scene_"))
            frames_dir = (base.parent / (base.name + "_frames")) if "frames" in seq else tmp
            frames_dir.mkdir(parents=True, exist_ok=True)
            for i in range(n):
                (frames_dir / f"{i + 1:05d}.png").write_bytes(grab(i / a.fps))
                if i % 30 == 0:
                    print(f"  {i}/{n}", file=sys.stderr, flush=True)
            if "frames" in seq:
                outs.append(frames_dir)
            enc = [f for f in seq if f != "frames"]
            if enc:
                outs += encode(frames_dir, base, a.fps, enc, a.crf)
            if frames_dir == tmp:
                shutil.rmtree(tmp, ignore_errors=True)
        br.close()
    for o in outs:
        print("輸出：", o)
    return outs


if __name__ == "__main__":
    main()
