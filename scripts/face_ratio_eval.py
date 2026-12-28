# -*- coding: utf-8 -*-
"""干净的头身比例指标（不依赖 GrabCut 背景抠图）：
用 DWPose 面部双眼关键点间距 eye_d 作头部尺度基准，计算躯干长/瞳距、腿长/瞳距、腿长/躯干长。
仅在关键点置信度 >=0.45 时采纳，避免假点。参考白模指标由剪影人框直接喂 dw-ll 得 COCO-133 原始点。
用法: python face_ratio_eval.py <manifest.json> <out_metrics.json> [--ref <白模png>]
"""
import sys, json
from pathlib import Path
import numpy as np
from PIL import Image

sys.path.insert(0, r"D:\ZaoXiang\scripts")
sys.path.insert(0, r"D:\ZaoXiang\app\pydeps")
import local_pose_eval as L

_DET = None


def det():
    global _DET
    if _DET is None:
        _DET = L.get_detector()
    return _DET


def gen_face_ratio(path):
    with Image.open(path) as im:
        rgb = im.convert("RGB")
        scale = min(1.0, 800.0 / max(rgb.size))
        sm = rgb.resize((round(rgb.width * scale), round(rgb.height * scale)))
    poses = det().detect_poses(np.asarray(sm))
    if not poses:
        return {"pose_ok": False}
    best = max(poses, key=lambda p: sum(k[2] for k in p.body.keypoints if k is not None))
    kp = L.extract_pts(best.body)
    Hs = sm.height
    P = lambda i: np.array([kp[i, 0] / Hs, kp[i, 1] / Hs])
    d = lambda a, b: float(np.hypot(a[0] - b[0], a[1] - b[1]))
    if not all(kp[i, 2] >= 0.45 for i in [1, 2, 5, 8, 11, 14, 15]):
        return {"pose_ok": False}
    ed = max(d(P(14), P(15)), 1e-5)
    sh = (P(2) + P(5)) / 2
    hip = (P(8) + P(11)) / 2
    t_e = d(sh, hip) / ed
    o = {"pose_ok": True, "eye_d": round(ed, 4), "torso_eye": round(t_e, 2),
         "neckY": round(float(sh[1]), 3), "hipY": round(float(hip[1]), 3)}
    if kp[10, 2] >= 0.45 and kp[13, 2] >= 0.45:
        l_e = d(hip, (P(10) + P(13)) / 2) / ed
        o["leg_eye"] = round(l_e, 2)
        o["leg_tor"] = round(l_e / max(t_e, 1e-5), 2)
        o["ankY"] = round(float((P(10)[1] + P(13)[1]) / 2 / Hs), 3)
    return o


def ref_white_face_ratio(path):
    import white_skel_extract as W
    from custom_controlnet_aux.dwpose.wholebody import inference_onnx_pose
    arr = np.asarray(Image.open(path).convert("RGB"))
    Hs, Ws = arr.shape[:2]
    mn, mx = arr.min(axis=2).astype(int), arr.max(axis=2).astype(int)
    sil = ~((mn > 218) & ((mx - mn) < 16))
    ys, xs = np.where(sil)
    x1, x2, y1, y2 = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
    bx = np.array([[max(0, int(x1 - (x2 - x1) * 0.05)), max(0, int(y1 - (y2 - y1) * 0.04)),
                    min(Ws, int(x2 + (x2 - x1) * 0.05)), min(Hs, int(y2 + (y2 - y1) * 0.04)), 1.0]], dtype=np.float32)
    kp, sc = inference_onnx_pose(W._get_session(), bx, arr[:, :, ::-1].copy(), W._INPUT_SIZE, dtype=W._DTYPE)
    k, c = kp[0], sc[0]
    P = lambda i: np.array([k[i, 0] / Hs, k[i, 1] / Hs])
    d = lambda a, b: float(np.hypot(a[0] - b[0], a[1] - b[1]))
    ed = max(d(P(1), P(2)), 1e-5)
    sh = (P(5) + P(6)) / 2
    hip = (P(11) + P(12)) / 2
    t_e = d(sh, hip) / ed
    o = {"pose_ok": True, "eye_d": round(ed, 4), "torso_eye": round(t_e, 2),
         "neckY": round(float(sh[1]), 3), "hipY": round(float(hip[1]), 3)}
    if c[15] >= 0.45 and c[16] >= 0.45:
        l_e = d(hip, (P(15) + P(16)) / 2) / ed
        o["leg_eye"] = round(l_e, 2)
        o["leg_tor"] = round(l_e / max(t_e, 1e-5), 2)
        o["ankY"] = round(float((P(15)[1] + P(16)[1]) / 2 / Hs), 3)
    return o


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    mpath, opath = Path(sys.argv[1]), Path(sys.argv[2])
    ref_extra = {}
    if "--ref" in sys.argv:
        rp = sys.argv[sys.argv.index("--ref") + 1]
        ref_extra["ref"] = ref_white_face_ratio(rp)
    items = json.loads(mpath.read_text(encoding="utf-8"))
    GAL = Path(r"D:\ZaoXiang\gallery")
    out = []
    for it in items:
        r = gen_face_ratio(GAL / it["filename"])
        r.update({"key": it.get("key"), "id": it.get("id"), "angle": it.get("angle"), "seed": it.get("seed")})
        out.append(r)
    Path(opath).write_text(json.dumps({"extra": ref_extra, "items": out}, ensure_ascii=False, indent=2), encoding="utf-8")
    for k, v in ref_extra.items():
        print("REF", k, v)
    for r in out:
        print(json.dumps(r, ensure_ascii=False))
