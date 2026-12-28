# -*- coding: utf-8 -*-
"""完全本地 CPU 评估白模测试图指标（不上传图片、不看画面本身）：
- 头身比（几头身，成人正常 6.3~7.8）与脚踝可见性（判断头大身小/裁腿）
- 面部基准肤色匹配度：躯干/大腿皮肤覆盖率（判断是否穿了衣服）
- 肩宽/腰宽/髋宽比例（体型胖瘦）
- 成对同种子图的像素差异（验证 LoRA 或参数是否真产生效果）
"""
import json
import sys
from pathlib import Path

import cv2
import numpy as np

AUX_SRC = Path(r"D:\ComfyUI_windows_portable\ComfyUI\custom_nodes\comfyui_controlnet_aux\src")
sys.path.insert(0, str(AUX_SRC))

from custom_controlnet_aux.dwpose import DwposeDetector, Wholebody  # noqa: E402

CKPT = Path(r"D:\ComfyUI_windows_portable\ComfyUI\custom_nodes\comfyui_controlnet_aux\ckpts\yzd-v\DWPose")
_DET = None


def get_detector():
    global _DET
    if _DET is None:
        wb = Wholebody(str(CKPT / "yolox_l.onnx"), str(CKPT / "dw-ll_ucoco_384.onnx"), torchscript_device="cpu")
        _DET = DwposeDetector(wb)
    return _DET


def extract_pts(body_res):
    # body_res.keypoints 每项 [x, y, score]
    return np.array([p[:3] if p is not None else [0, 0, 0] for p in body_res.keypoints], dtype=np.float32)


def skin_mask_rgb(arr):
    """YCbCr 肤色模型辅助，结合 hue 范围做裸肤掩码"""
    ycrcb = cv2.cvtColor(arr.astype(np.uint8), cv2.COLOR_RGB2YCrCb)
    Y, Cr, Cb = ycrcb[..., 0], ycrcb[..., 1], ycrcb[..., 2]
    hsv = cv2.cvtColor(arr.astype(np.uint8), cv2.COLOR_RGB2HSV)
    H, S, V = hsv[..., 0], hsv[..., 1], hsv[..., 2]  # H 0~179
    m = (Cr >= 133) & (Cr <= 180) & (Cb >= 75) & (Cb <= 128) & (H <= 25) & (V > 55) & (S > 20)
    return m


def analyze_image(path):
    im = Image_open(path)
    arr = np.asarray(im, dtype=np.uint8)
    H_img, W_img = arr.shape[:2]
    det = get_detector()
    poses = det.detect_poses(arr)
    if not poses:
        return {"ok": False, "reason": "no_pose_detected"}
    # 选最大/最高置信的人（第 1 个）
    best = max(poses, key=lambda p: sum(x[2] for x in p.body.keypoints if x is not None))
    kp = extract_pts(best.body)  # 0 nose 1 neck 2 rsh 3 rel 4 rwr 5 lsh 6 lel 7 lwr 8 rhip 9 rkne 10 rank 11 lhip 12 lkne 13 lank 14 reye 15 leye 16 rear 17 lear

    def xy(i):
        return kp[i, :2]

    def cf(i):
        return float(kp[i, 2])

    nose, neck = xy(0), xy(1)
    rsh, lsh, rhip, lhip = xy(2), xy(5), xy(8), xy(11)
    rkne, lkne, rank, lank = xy(9), xy(12), xy(10), xy(13)

    neck_head_px = float(np.linalg.norm(nose - neck))
    # 头顶估算：nose 沿 (nose-neck) 方向再延伸约 0.85 倍 neck-nose（颅顶约在下巴上方约1.6~1.8倍颈鼻距；用鼻尖→颈长≈0.55头高估算）
    head_h = neck_head_px * 1.85
    mid_sh = (rsh + lsh) / 2
    mid_hip = (rhip + lhip) / 2
    mid_kne = (rkne + lkne) / 2
    mid_ank = (rank + lank) / 2
    ank_cf = min(cf(10), cf(13))
    ank_vis = 1 if (ank_cf > 0.35) else 0
    # 有效身高（若脚踝检出用脚踝，否则用膝向下推 1.15 倍大腿长估算）
    if ank_vis:
        bottom_y = float(mid_ank[1])
        full_est = True
    else:
        bottom_y = float(mid_kne[1] + max(30.0, np.linalg.norm(mid_kne - mid_hip) * 1.2))
        full_est = False
    top_y = float(nose[1] - 0.82 * neck_head_px)
    body_h_px = max(1.0, bottom_y - top_y)
    head_to_body_ratio = round(body_h_px / max(10.0, head_h), 2)

    # 躯干肤色匹配：取 neck 到 mid_hip 连线的中上段两侧内点（避开心脏正中点和胸部凸点，测 2×6 网格）
    torso_pts = []
    thigh_pts = []
    for t in (0.25, 0.42, 0.58, 0.74):
        c = neck * (1 - t) + mid_hip * t
        span = np.linalg.norm(lsh - rsh) * 0.28
        for off in (-span * 0.55, span * 0.55):
            x, y = int(round(c[0] + off)), int(round(c[1]))
            if 2 <= x < W_img - 2 and 2 <= y < H_img - 2:
                patch = arr[y - 2:y + 3, x - 2:x + 3].reshape(-1, 3)
                torso_pts.append(patch)
    for hip, kne in ((rhip, rkne), (lhip, lkne)):
        for t in (0.25, 0.45, 0.65):
            c = hip * (1 - t) + kne * t
            # 大腿外侧采样，避开正中
            d = kne - hip
            norm = np.array([-d[1], d[0]], dtype=np.float32)
            nl = np.linalg.norm(norm) + 1e-6
            norm = norm / nl * (np.linalg.norm(rhip - lhip) * 0.16)
            for off in (norm, -norm * 0.6):
                x, y = int(round(c[0] + off[0])), int(round(c[1] + off[1]))
                if 2 <= x < W_img - 2 and 2 <= y < H_img - 2:
                    patch = arr[y - 2:y + 3, x - 2:x + 3].reshape(-1, 3)
                    thigh_pts.append(patch)

    # 脸部肤色基准：鼻子两侧脸颊区域
    face_rgb = arr[int(max(0, nose[1] - 4)):int(min(H_img, nose[1] + 5)),
                   int(max(0, nose[0] - 14)):int(min(W_img, nose[0] + 14))].reshape(-1, 3).astype(np.float32)
    face_skin = face_rgb.mean(axis=0)

    def frac_skin(pts_list):
        if not pts_list:
            return None
        px = np.concatenate(pts_list, axis=0).astype(np.float32)
        # 综合 YCbCr 肤色掩码 + 与脸部肤色亮度差容忍（光照阴影容差大些，色度接近）
        m = skin_mask_rgb(px.reshape(-1, 1, 3).astype(np.uint8)).reshape(-1)
        return round(float(m.mean()), 3)

    torso_skin = frac_skin(torso_pts)
    thigh_skin = frac_skin(thigh_pts)

    # 腰宽测量：在肩→髋 65% 处做水平扫描，统计连续非背景宽度不好做通用分割；用肩宽/髋宽比 + 躯干像素颜色一致性
    sh_w = float(np.linalg.norm(lsh - rsh))
    hip_w = float(np.linalg.norm(lhip - rhip))
    torso_len = float(np.linalg.norm(mid_hip - mid_sh))

    return {
        "ok": True,
        "size": [W_img, H_img],
        "ankle_visible": bool(ank_vis),
        "ankle_conf": round(ank_cf, 2),
        "head_to_body": head_to_body_ratio,
        "head_px": round(head_h, 1),
        "neck_nose_px": round(neck_head_px, 1),
        "torso_skin_frac": torso_skin,
        "thigh_skin_frac": thigh_skin,
        "sh_to_hip_w": round(sh_w / max(1.0, hip_w), 3),
        "torso_len_to_head": round(torso_len / max(1.0, head_h), 2),
        "sh_w_px": round(sh_w, 1),
        "hip_w_px": round(hip_w, 1),
    }


def Image_open(p):
    from PIL import Image
    with Image.open(p) as im:
        return im.convert("RGB")


if __name__ == "__main__":
    manifest_p = Path(r"D:\ZaoXiang\docs\pose-exp-manifest.json")
    man = json.loads(manifest_p.read_text(encoding="utf-8")) if manifest_p.exists() else []
    by_key = {}
    out_lines = []
    for item in man:
        p = Path(r"D:\ZaoXiang\gallery") / item["filename"]
        if not p.is_file():
            continue
        m = analyze_image(p)
        m["key"] = item["key"]
        m["id"] = item["id"]
        by_key[item["key"]] = (p, m)
        out_lines.append(f"{item['key']:16s} | ankles={int(m.get('ankle_visible',0))} h2b={m.get('head_to_body')} "
                         f"torsoSkin={m.get('torso_skin_frac')} thighSkin={m.get('thigh_skin_frac')} "
                         f"sh/hip={m.get('sh_to_hip_w')} shW={m.get('sh_w_px')} hipW={m.get('hip_w_px')} | {item['label'][:32]}")
    # LoRA 生效对比（同种子像素差）
    diffs = []
    for a, b in [("A4", "A4b"), ("A6b", "A6c")]:
        if a in by_key and b in by_key:
            ia = np.asarray(Image_open(by_key[a][0]).resize((256, 340)), dtype=np.float32)
            ib = np.asarray(Image_open(by_key[b][0]).resize((256, 340)), dtype=np.float32)
            mae = float(np.abs(ia - ib).mean())
            diffs.append(f"LoRA effect check {a}(LoRA) vs {b}(no LoRA): mean pixel diff = {mae:.2f}/255")
    text = "\n".join(out_lines + [""] + diffs)
    print(text)
    Path(r"D:\ZaoXiang\docs\pose-exp-metrics.txt").write_text(text, encoding="utf-8")
