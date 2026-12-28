# -*- coding: utf-8 -*-
"""本地 CPU 白模透视/头身比/泛白度指标工具（隐私护栏：不联网、不上传、不输出提示词）。
用法：python cam_persp_joints.py <manifest.json> <out.json>
manifest 每项需含 key, filename, bg_clean(可选，默认 True)。
"""
import json, sys
from pathlib import Path
import numpy as np
from PIL import Image

sys.path.insert(0, r"D:\ZaoXiang\scripts")
import local_pose_eval as L
import cam_persp_sil as S

GAL = Path(r"D:\ZaoXiang\gallery")


def dist(a, b):
    return float(np.hypot(a[0] - b[0], a[1] - b[1]))


def kp_stats_from_xy(kp, height_px, min_cf=0.35):
    """kp: Nx3 (x_px, y_px, cf)，按图高归一化计算结构指标（参考与生成图用同一公式）。"""
    cf_ok = kp[:, 2] >= min_cf

    def P(i):
        return np.array([kp[i, 0] / height_px, kp[i, 1] / height_px])

    need = [1, 2, 5, 8, 11]
    if not all(cf_ok[i] for i in need):
        return {"pose": False}
    sh_mid = (P(2) + P(5)) / 2
    hip_mid = (P(8) + P(11)) / 2
    torso = dist(sh_mid, hip_mid)
    out = {
        "pose": True,
        "shW": round(dist(P(2), P(5)), 3),
        "neckY": round(float(sh_mid[1]), 3),
        "hipY": round(float(hip_mid[1]), 3),
        "torso": round(torso, 3),
    }
    if cf_ok[10] and cf_ok[13]:
        ank_mid = (P(10) + P(13)) / 2
        out["leg_tor"] = round(dist(hip_mid, ank_mid) / max(torso, 1e-4), 3)
        out["ankY"] = round(float(ank_mid[1]), 3)
    ear_idx = [i for i in (16, 17) if cf_ok[i]]
    if ear_idx:
        ear_mid = sum((P(i) for i in ear_idx), np.zeros(2)) / len(ear_idx)
        out["ear_sh"] = round(dist(ear_mid, sh_mid) / max(torso, 1e-4), 3)
    return out


def white_ref_joint_metrics(path):
    import white_skel_extract as W
    from custom_controlnet_aux.dwpose.wholebody import inference_onnx_pose
    with Image.open(path) as im:
        arr = np.asarray(im.convert("RGB"))
    H, W_ = arr.shape[:2]
    mn, mx = arr.min(axis=2).astype(int), arr.max(axis=2).astype(int)
    sil = ~((mn > 218) & ((mx - mn) < 16))
    ys, xs = np.where(sil)
    x1, x2, y1, y2 = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
    bx1, by1 = max(0, int(x1 - (x2 - x1) * 0.05)), max(0, int(y1 - (y2 - y1) * 0.04))
    bx2, by2 = min(W_, int(x2 + (x2 - x1) * 0.05)), min(H, int(y2 + (y2 - y1) * 0.04))
    det = np.array([[bx1, by1, bx2, by2, 1.0]], dtype=np.float32)
    sess = W._get_session()
    kp, sc = inference_onnx_pose(sess, det, arr[:, :, ::-1].copy(), W._INPUT_SIZE, dtype=W._DTYPE)
    k = kp[0]
    ki = np.concatenate((k, sc[0][:, None]), axis=-1)
    # 官方 remap
    import numpy as _np
    neck = _np.mean(ki[[5, 6]], axis=0)
    neck[2] = 1.0 if (ki[5, 2] > 0.3 and ki[6, 2] > 0.3) else 0.0
    nki = _np.insert(ki, 17, neck, axis=0)
    mmpose_idx = [17, 6, 8, 10, 7, 9, 12, 14, 16, 13, 15, 2, 1, 4, 3]
    openpose_idx = [1, 2, 3, 4, 6, 7, 8, 9, 10, 12, 13, 14, 15, 16, 17]
    nki[openpose_idx] = nki[mmpose_idx]
    # OpenPose-18: 8=rhip 11=lhip（上方官方 mmpose 映射对应索引 8=右髋、11=左髋——验证：mmpose_idx[7]=9(right hip), [10]=12(left hip)）
    return kp_stats_from_xy(nki[:18], H)


def joint_metrics(path):
    with Image.open(path) as im:
        rgb = im.convert("RGB")
        sm = rgb.resize((min(640, rgb.width), round(rgb.height * min(640, rgb.width) / rgb.width)))
        arr = np.asarray(rgb, dtype=np.uint8)
    mean_lum = float(arr.mean())
    dark_frac = float((arr.max(axis=2) < 60).mean())
    h_, w_ = arr.shape[:2]
    cs = max(12, min(h_, w_) // 25)
    corners = np.concatenate([arr[:cs, :cs].reshape(-1, 3), arr[:cs, -cs:].reshape(-1, 3),
                              arr[-cs:, :cs].reshape(-1, 3), arr[-cs:, -cs:].reshape(-1, 3)], axis=0)
    bg_lum = float(corners.mean())
    poses = L.get_detector().detect_poses(np.asarray(sm))
    if not poses:
        return {"mean_lum": round(mean_lum, 1), "bg_lum": round(bg_lum, 1), "dark_frac": round(dark_frac, 3), "pose": False}
    best = max(poses, key=lambda p: sum(k[2] for k in p.body.keypoints if k is not None))
    kp = L.extract_pts(best.body)  # x,y,cf
    scale_x = 1.0 / sm.width
    # 过滤低置信度点（避免 (0,0) 假点）
    cf_ok = kp[:, 2] >= 0.45
    kp_xy = np.column_stack([kp[:, 0] * scale_x, kp[:, 1] * (sm.height / sm.height) / sm.height])
    # 统一按高度归一化坐标（1.0 = 图高）
    kp_n = np.column_stack([kp[:, 0] * scale_x * (sm.width / sm.height), kp[:, 1] / sm.height])
    # 直接用像素差除图高，最清晰不出错
    def P(i):
        return np.array([kp[i, 0] / sm.height, kp[i, 1] / sm.height])  # x 也按高度归一化保持等比

    need = [1, 2, 5, 8, 11]  # neck, rsh, lsh, rhip, lhip
    if not all(cf_ok[i] for i in need):
        return {"mean_lum": round(mean_lum, 1), "bg_lum": round(bg_lum, 1), "dark_frac": round(dark_frac, 3), "pose": False}
    sh_mid = (P(2) + P(5)) / 2
    hip_mid = (P(8) + P(11)) / 2
    torso = dist(sh_mid, hip_mid)
    out = {
        "mean_lum": round(mean_lum, 1), "bg_lum": round(bg_lum, 1),
        "dark_frac": round(dark_frac, 3),
        "pose": True,
        "shW": round(dist(P(2), P(5)), 3),           # 肩宽（图高单位）
        "neckY": round(float(sh_mid[1]), 3),
        "hipY": round(float(hip_mid[1]), 3),
        "torso": round(torso, 3),
    }
    if cf_ok[10] and cf_ok[13]:  # 双踝
        ank_mid = (P(10) + P(13)) / 2
        leg = dist(hip_mid, ank_mid)
        out["leg_tor"] = round(leg / max(torso, 1e-4), 3)
        out["ankY"] = round(float(ank_mid[1]), 3)
    ear_idx = [i for i in (16, 17) if cf_ok[i]]
    if ear_idx:
        ear_mid = sum((P(i) for i in ear_idx), np.zeros(2)) / len(ear_idx)
        out["ear_sh"] = round(dist(ear_mid, sh_mid) / max(torso, 1e-4), 3)  # 头高相对躯干比（透视头大 indicator）
    return out


def run(manifest_path, out_path):
    items = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    out = []
    for it in items:
        p = GAL / it["filename"]
        if not p.is_file():
            continue
        r = {"key": it["key"], "id": it.get("id"), "filename": it["filename"], "bg_clean": it.get("bg_clean", True)}
        r.update(joint_metrics(p))
        if r["bg_clean"]:
            try:
                g = S.gen_profile(p)
                if g:
                    r.update({"bot_head": g["bot_head_ratio"], "head_w": g["head_w"],
                              "bot_w": g["bot_w"], "H_frac": g["H_frac"], "botY": g["H_frac_bot"]})
            except Exception as e:
                r["sil_err"] = str(e)[:80]
        out.append(r)
        print(json.dumps(r, ensure_ascii=False), flush=True)
    Path(out_path).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


if __name__ == "__main__":
    run(sys.argv[1], sys.argv[2])
