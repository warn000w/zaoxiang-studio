# -*- coding: utf-8 -*-
"""干净背景下的人像透视幅度测量（只在本机 CPU 运行，不读 prompt、不上传图片）。
适用前提：提示词指定了干净浅灰/纯色背景，GrabCut 才能准确分离人物轮廓。
"""
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, r"D:\ZaoXiang\scripts")
import local_pose_eval as L  # noqa: E402


def white_bg_profile(path):
    a = np.asarray(L.Image_open(str(path)), dtype=np.uint8).astype(np.float32)
    m = (np.sqrt(((a - 255.0) ** 2).sum(axis=2)) > 35).astype(np.uint8)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m, 8)
    k = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    m = (lab == k).astype(np.uint8)
    return _prof_stats(m)


def _prof_stats(m):
    rows = np.where(m.any(axis=1))[0]
    y0, y1 = int(rows.min()), int(rows.max())
    Hf = max(1, y1 - y0)
    prof = []
    for t in np.linspace(0.02, 0.98, 25):
        yc = int(y0 + t * Hf)
        band = m[max(y0, yc - max(1, int(Hf * 0.004))):min(y1 + 1, yc + max(2, int(Hf * 0.004)))].any(axis=0)
        xs = np.where(band)[0]
        prof.append(float(xs.max() - xs.min()) / Hf if len(xs) else 0.0)
    prof = np.array(prof, dtype=np.float32)
    # 头部基准宽（第 2~4 采样点，即头顶下 10%~14% 处稳定头部截面）；下肢近处宽（倒数第 4~6 采样点）
    head_w = float(np.median(prof[1:4]))
    bot_w = float(np.mean(prof[-6:-2]))
    neck_w = float(np.mean(prof[3:6]))
    return {"prof": prof, "H_frac_top": round(y0 / m.shape[0], 3), "H_frac_bot": round(y1 / m.shape[0], 3),
            "H_frac": round(Hf / m.shape[0], 3), "head_w": round(head_w, 3),
            "bot_w": round(bot_w, 3), "bot_head_ratio": round(bot_w / max(0.02, head_w), 3)}


def gen_profile(path):
    im_full = np.asarray(L.Image_open(str(path)), dtype=np.uint8)
    sc = 512.0 / max(im_full.shape[:2])
    small = cv2.resize(im_full, (int(round(im_full.shape[1] * sc)), int(round(im_full.shape[0] * sc))), interpolation=cv2.INTER_AREA)
    Hs, Ws = small.shape[:2]
    det = L.get_detector()
    poses = det.detect_poses(small)
    if not poses:
        return None
    best = max(poses, key=lambda x: sum(pt[2] for pt in x.body.keypoints if pt is not None))
    kp = L.extract_pts(best.body)
    valid = kp[:, 2] > 0.4
    xs, ys = kp[valid, 0], kp[valid, 1]
    x0, x1 = max(2, int(xs.min() - Ws * 0.10)), min(Ws - 2, int(xs.max() + Ws * 0.10))
    y0, y1 = max(2, int(ys.min() - Hs * 0.22)), min(Hs - 2, int(ys.max() + Hs * 0.04))
    gc = np.zeros((Hs, Ws), np.uint8)
    bgd = np.zeros((1, 65), np.float64)
    fgd = np.zeros((1, 65), np.float64)
    cv2.grabCut(cv2.cvtColor(small, cv2.COLOR_RGB2BGR), gc, (x0, y0, x1 - x0, y1 - y0), bgd, fgd, 4, cv2.GC_INIT_WITH_RECT)
    m = ((gc == cv2.GC_FGD) | (gc == cv2.GC_PR_FGD)).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    # 保留中心最大连通域或含 neck 的连通域
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m, 8)
    if n <= 1:
        return None
    lbl = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    m = (lab == lbl).astype(np.uint8)
    out = _prof_stats(m)
    return out


if __name__ == "__main__":
    for p in sys.argv[1:]:
        pass
