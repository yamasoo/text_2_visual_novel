"""臉部偵測節點：解碼、推算眼口位置、遮罩、模型找不到時的錯誤，以及（有模型時）真模型能載入並跑完。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from t2vn_scene import detect_nodes as dn  # noqa: E402


class FakeInput:
    name, shape = "images", [1, 3, 640, 640]


class FakeSession:
    """假的 YOLOv8 輸出：(1, 5, N)；在 640×640 的 letterbox 空間放一個臉框（cx, cy, w, h, 分數）。"""

    def __init__(self, dets):
        self.dets = dets

    def get_inputs(self):
        return [FakeInput()]

    def run(self, _names, feed):
        n = 50
        out = np.zeros((1, 5, n), np.float32)
        for i, (cx, cy, w, h, s) in enumerate(self.dets):
            out[0, :, i] = (cx, cy, w, h, s)
        return [out]


def test_decode_maps_back_to_original_fractions():
    rgb = np.zeros((400, 200, 3), np.uint8)                       # 直圖 200×400：scale = 640/400 = 1.6
    hits = dn.detect_faces(rgb, Path("x"), session=FakeSession([(160.0, 320.0, 160.0, 192.0, 0.9)]))
    assert len(hits) == 1
    x0, y0, x1, y1 = hits[0]["box"]                               # x：160±80 → 80..240 /1.6 → 50..150 → /200；y：320±96 → 224..416 /1.6 → 140..260 → /400
    assert (round(x0, 3), round(x1, 3)) == (0.25, 0.75) and (round(y0, 3), round(y1, 3)) == (0.35, 0.65)


def test_threshold_and_nms():
    rgb = np.zeros((640, 640, 3), np.uint8)
    dets = [(300, 300, 100, 100, 0.9), (305, 302, 100, 100, 0.8), (500, 500, 60, 60, 0.1)]
    hits = dn.detect_faces(rgb, Path("x"), threshold=0.3, session=FakeSession(dets))
    assert len(hits) == 1 and hits[0]["score"] == pytest.approx(0.9)      # 重疊的被合併、低分的被丟掉


def test_pick_faces_modes():
    hits = [{"box": [0.1, 0.1, 0.2, 0.2], "score": 0.95}, {"box": [0.5, 0.5, 0.9, 0.9], "score": 0.5}]
    assert dn.pick_faces(hits, dn.WHICH[0]) == [hits[1]]          # 最大
    assert dn.pick_faces(hits, dn.WHICH[1]) == [hits[0]]          # 最高分
    assert dn.pick_faces(hits, dn.WHICH[2]) == hits
    assert dn.pick_faces([], dn.WHICH[0]) == []


def test_part_masks_sit_inside_the_face_in_anime_order():
    faces = [{"box": [0.4, 0.2, 0.6, 0.4], "score": 0.9}]
    m = dn.build_masks((500, 500), faces)
    ys = {k: np.nonzero(m[k] > 0.5)[0] for k in ("eyes", "mouth", "cheeks")}
    assert ys["eyes"].mean() < ys["cheeks"].mean() < ys["mouth"].mean()    # 眼在上、嘴在下
    face = m["face"] > 0.5
    for k in ("eyes", "mouth", "cheeks"):
        assert not ((m[k] > 0.5) & ~face).any()
    assert 0.0 < (m["eyes"] > 0.5).mean() < (face.mean())


def fake_torch(monkeypatch):
    """測試環境不一定裝了 torch：節點只用 from_numpy 與 [None, ...]，用 numpy 假裝。"""
    import types

    stub = types.SimpleNamespace(from_numpy=lambda a: np.asarray(a), zeros=lambda shape: np.zeros(shape, np.float32))
    monkeypatch.setitem(sys.modules, "torch", stub)
    return stub


def test_node_without_model_explains_what_to_do(tmp_path, monkeypatch):
    torch = fake_torch(monkeypatch)
    monkeypatch.chdir(tmp_path)
    node = dn.T2VNFaceDetect()
    with pytest.raises(dn.FaceDetectError, match="model.onnx"):
        node.run(torch.zeros((1, 64, 64, 3)), dn.NO_MODEL, dn.WHICH[0], 0.3)


def test_node_outputs_shapes_with_fake_detector(tmp_path, monkeypatch):
    torch = fake_torch(monkeypatch)
    monkeypatch.chdir(tmp_path)
    model = tmp_path / "models" / "anime_face" / "model.onnx"
    model.parent.mkdir(parents=True)
    model.write_bytes(b"x")
    monkeypatch.setattr(dn, "detect_faces", lambda rgb, path, threshold=0.3, **k: [{"box": [0.3, 0.2, 0.6, 0.5], "score": 0.9}])
    out = dn.T2VNFaceDetect().run(torch.zeros((1, 120, 80, 3)), "model.onnx", dn.WHICH[0], 0.3, 0.02)
    face, eyes, mouth, cheeks, boxes, count = out
    assert face.shape == eyes.shape == mouth.shape == cheeks.shape == (1, 120, 80) and count == 1
    assert json.loads(boxes) == [[0.3, 0.2, 0.6, 0.5]] and float(eyes.max()) > 0.5


REAL = ROOT / "models" / "anime_face" / "model.onnx"


@pytest.mark.skipif(not REAL.is_file(), reason="沒有本機臉框模型")
def test_real_model_loads_and_runs_on_a_blank_image():
    rgb = np.full((480, 320, 3), 200, np.uint8)
    assert dn.detect_faces(rgb, REAL) == []                       # 空白圖沒有臉，但模型要能載入、輸出形狀要解得開
