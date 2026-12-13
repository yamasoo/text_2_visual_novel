"""t2vn_scene：把「背景＋角色＋特效」組成動態場景（單檔 HTML／Wallpaper Engine／影片）。

當 ComfyUI 自訂節點用：把這個資料夾連到 ComfyUI/custom_nodes/t2vn_scene（見 install_comfy.bat）。
也可以不開 ComfyUI，直接 `python scene_core.py build ...` 與 `python render.py ...`。
"""
try:
    from .nodes import NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS
except ImportError:          # 被當成腳本資料夾而不是套件時（例如 pytest 收集），略過節點註冊
    NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS = {}, {}

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]
