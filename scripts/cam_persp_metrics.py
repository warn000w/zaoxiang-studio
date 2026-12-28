# -*- coding: utf-8 -*-
"""本机 CPU 机位透视评估（带磁盘缓存、缩略图 GrabCut 加速，不读 prompt、不上传图片）。"""
import json
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, r"D:\ZaoXiang\scripts")
import local_pose_eval as L  # noqa: E402

GAL = Path(r"D:\ZaoXiang\gallery")
PG = Path(r"D:\ZaoXiang\assets\pose_gallery\img")
CACHE_F = Path(r"D:\ZaoXiang\docs\cam-persp-metrics-cache.json")
_REF_CACHE = {}


def silhouette_from_rgb_white_bg(path):
    a = np.asarray(L.Image_open(str(path)), dtype=np.uint8).astype(np.float32)
    m = (np.sqrt(((a - 255.0) ** 2).sum(axis=2)) > 35).astype(np.uint8)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m, 8)
    k = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    m = (lab == k).astype(np.uint8)
    return m


def profile_of_mask(m):
    rows = np.where(m.any(axis=1))[0]
    y0, y1 = int(rows.min()), int(rows.max())
    Hf = max(1, y1 - y0)
    prof = []
    for t in np.linspace(0.02, 0.98, 25):
        yc = int(y0 + t * Hf)
        band = m[max(y0, yc - max(1, int(Hf * 0.004))):min(y1 + 1, yc + max(2, int(Hf * 0.004)))].any(axis=0)
        xs = np.where(band)[0]
        prof.append(float(xs.max() - xs.min()) / Hf if len(xs) else 0.0)
    # 头带宽 = 最上方 0~10% 高度内最大宽度（排除细发丝但含头轮廓，取中位数附近稳定值）
    top_band = m[y0:max(y0 + 1, int(y0 + 0.11 * Hf))]
    tws = []
    for r in top_band:
        xx = np.where(r)[0]
        if len(xx):
            tws.append(int(xx.max() - xx.min()))
    head_band_w = (float(np.percentile(tws, 80)) / Hf) if tws else 0.0
    return np.array(prof, dtype=np.float32), round(head_band_w, 3), round(Hf, 1)


def ref_info(ref_path):
    key = str(ref_path)
    if key not in _REF_CACHE:
        m = silhouette_from_rgb_white_bg(ref_path)
        _REF_CACHE[key] = profile_of_mask(m)
    return _REF_CACHE[key]


def measure(p: Path, ref_path=None):
    im_full = np.asarray(L.Image_open(p), dtype=np.uint8)
    Hf_full, Wf_full = im_full.shape[:2]
    # DWPose 在缩略图上跑（快且准）
    scale = 512.0 / max(Hf_full, Wf_full)
    small = cv2.resize(im_full, (int(round(Wf_full * scale)), int(round(Hf_full * scale))), interpolation=cv2.INTER_AREA)
    det = L.get_detector()
    poses = det.detect_poses(small)
    if not poses:
        return {"ok": False, "reason": "no_pose"}
    best = max(poses, key=lambda x: sum(pt[2] for pt in x.body.keypoints if pt is not None))
    kp = L.extract_pts(best.body)
    cf = lambda i: float(kp[i, 2])
    xy = lambda i: kp[i, :2]
    dist = lambda a, b: float(np.hypot(*(xy(a) - xy(b))))
    Hs, Ws = small.shape[:2]
    neck = xy(1)
    mhip = (xy(8) + xy(11)) / 2.0
    mank = (xy(10) + xy(13)) / 2.0
    sh_w = dist(2, 5)
    hip_w = dist(8, 11)
    eye_d = dist(14, 15) if cf(14) > 0.4 and cf(15) > 0.4 else 0.0
    torso_len = float(np.hypot(*(mhip - neck)))
    leg_len = float(np.hypot(*(mank - mhip)))
    ank_ok = min(cf(10), cf(13)) > 0.35
    sh_to_kne = float(np.hypot(*(((xy(9) + xy(12)) / 2.0) - mhip)))

    # 缩略图 GrabCut
    xs, ys = kp[:, 0], kp[:, 1]
    valid = kp[:, 2] > 0.3
    x0 = max(0, int(xs[valid].min() - Ws * 0.06))
    x1 = min(Ws, int(xs[valid].max() + Ws * 0.06))
    y0k = max(0, int(ys[valid].min() - Hs * 0.14))
    y1k = min(Hs, int(ys[valid].max() + Hs * 0.03))
    gc = np.zeros((Hs, Ws), np.uint8)
    bgd = np.zeros((1, 65), np.float64)
    fgd = np.zeros((1, 65), np.float64)
    l1_self = l1_other = None
    head_w_ratio = bot_w = H_frac = None
    try:
        cv2.grabCut(cv2.cvtColor(small, cv2.COLOR_RGB2BGR), gc,
                    (x0, y0k, max(10, x1 - x0), max(10, y1k - y0k)), bgd, fgd, 3, cv2.GC_INIT_WITH_RECT)
        m = ((gc == cv2.GC_FGD) | (gc == cv2.GC_PR_FGD)).astype(np.uint8)
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
        n, lab, stats, _ = cv2.connectedComponentsWithStats(m, 8)
        nx, ny = int(neck[0]), int(neck[1])
        lbl = int(lab[min(Hs - 1, max(0, ny)), min(Ws - 1, max(0, nx))])
        if lbl == 0:
            lbl = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        m = (lab == lbl).astype(np.uint8)
        gp, hwr, hf_px = profile_of_mask(m)
        H_frac = round(float(hf_px) / Hs, 3)
        head_w_ratio = hwr
        bot_w = round(float(gp[-2]), 3)
        if ref_path is not None and Path(ref_path).is_file():
            rp, _, _ = ref_info(ref_path)
            l1_self = round(float(np.abs(gp - rp).mean()), 4)
    except Exception:
        pass

    return {
        "ok": True,
        "sh_hip": round(sh_w / max(1.0, hip_w), 3),
        "leg_torso": round(leg_len / max(1.0, torso_len), 3) if ank_ok else None,
        "sh_kne_torso": round(sh_to_kne / max(1.0, torso_len), 3) if ank_ok else None,
        "eye_sh": round(eye_d / max(1.0, sh_w), 3) if eye_d > 0 else None,
        "head_w_ratio": head_w_ratio,   # 头宽/人物剪影总高（全身白模约0.10，半身白模约0.23；数值掉下来=镜头被拉远）
        "H_frac": H_frac,               # 人物剪影占画布高度比
        "bot_w": bot_w,
        "l1_ref": l1_self,
        "neck_y": round(float(neck[1]) / Hs, 3),
        "hip_y": round(float(mhip[1]) / Hs, 3),
        "ank": int(ank_ok),
        "knee_cf": round(min(cf(9), cf(12)), 2),
    }


def run_manifest(manifest_path, out_json):
    items = json.loads(Path(manifest_path).read_text(encoding="utf-8")) if Path(manifest_path).exists() else []
    cache = json.loads(CACHE_F.read_text(encoding="utf-8")) if CACHE_F.exists() else {}
    rows = []
    for it in items:
        f = GAL / it["filename"]
        if not f.is_file():
            continue
        ck = f"{it['filename']}:{f.stat().st_size}:{it.get('ref_path') or ''}"
        if ck not in cache:
            cache[ck] = measure(f, it.get("ref_path"))
            CACHE_F.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        rows.append({**it, **cache[ck]})
    Path(out_json).write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    return rows


if __name__ == "__main__":
    mpath = sys.argv[1] if len(sys.argv) > 1 else r"D:\ZaoXiang\docs\cam-persp-manifest.json"
    opath = sys.argv[2] if len(sys.argv) > 2 else r"D:\ZaoXiang\docs\cam-persp-metrics.json"
    for r in run_manifest(mpath, opath):
        print(f"{r.get('group', r.get('angle', '')):5s} {r['key']:14s} id={str(r['id']):4s} "
              f"headW/H={r.get('head_w_ratio')} Hfrac={r.get('H_frac')} L1ref={r.get('l1_ref')} "
              f"sh/hip={r.get('sh_hip')} leg/tor={r.get('leg_torso')} sh_kne/tor={r.get('sh_kne_torso')} "
              f"hipY={r.get('hip_y')} ank={r.get('ank')} file={r['filename']}")
