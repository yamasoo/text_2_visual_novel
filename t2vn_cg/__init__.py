"""t2vn_cg: 差分圖 AVG 場景（含事件 CG／NSFW 動態演出）單檔 HTML 封裝引擎。

獨立於 t2vn_scene，不改動現有動態場景模組。
"""
from .cg_core import (
    DEFAULT_MANIFEST_NAME,
    build_cg_html,
    build_demo,
    extract_diff_patch,
    init_manifest,
    load_manifest,
    pack_folder,
)

__all__ = [
    "DEFAULT_MANIFEST_NAME",
    "build_cg_html",
    "build_demo",
    "extract_diff_patch",
    "init_manifest",
    "load_manifest",
    "pack_folder",
]
