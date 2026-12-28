# -*- coding: utf-8 -*-
"""白模/素模骨骼提取：绕过拒检素模的 YoloX 人框检测，用干净背景剪影求精确人框，
直接驱动 DWPose 关键点网络（dw-ll_ucoco_384.onnx），并用官方 Wholebody.format_result + draw_poses
渲染与 DWPreprocessor 完全同分布的黑底彩色骨架图。
纯本地 CPU 推理（onnxruntime CPUExecutionProvider），不联网、不占 ComfyUI 队列。
"""
import sys
from pathlib import Path
import numpy as np

AUX_SRC = Path(r"D:\ComfyUI_windows_portable\ComfyUI\custom_nodes\comfyui_controlnet_aux\src")
if str(AUX_SRC) not in sys.path:
    sys.path.insert(0, str(AUX_SRC))

import onnxruntime as ort  # noqa: E402
from custom_controlnet_aux.dwpose import Wholebody, draw_poses  # noqa: E402
from custom_controlnet_aux.dwpose.wholebody import inference_onnx_pose, guess_onnx_input_shape_dtype  # noqa: E402

POSE_CKPT = Path(r"D:\ComfyUI_windows_portable\ComfyUI\custom_nodes\comfyui_controlnet_aux\ckpts\yzd-v\DWPose\dw-ll_ucoco_384.onnx")

_SESSION = None
_INPUT_SIZE = (288, 384)
_DTYPE = np.float32


def _get_session():
    global _SESSION, _INPUT_SIZE, _DTYPE
    if _SESSION is None:
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 4
        _SESSION = ort.InferenceSession(str(POSE_CKPT), sess_options=opts, providers=["CPUExecutionProvider"])
        _INPUT_SIZE, _DTYPE = guess_onnx_input_shape_dtype(str(POSE_CKPT))
    return _SESSION


def _connected_bboxes(sil, min_area_ratio=0.03):
    """从人物剪影提取独立人框（支持双人分离；若相互交叠则合并为整体框，交给模型自己解）。"""
    import cv2
    # 轻度闭运算弥合关节内部缝隙，避免一个人被拆成多条胳膊
    kernel = np.ones((9, 9), dtype=np.uint8)
    closed = cv2.morphologyEx(sil.astype(np.uint8), cv2.MORPH_CLOSE, kernel)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(closed, connectivity=8)
    H, W = sil.shape
    boxes = []
    for i in range(1, n):
        x, y, w, h = stats[i][:4]
        area = int((sil[labels == i]).sum())
        if area < H * W * min_area_ratio:
            continue
        # 只保留长宽比合理的人形连通块（避免一整块房间背景）
        if h < H * 0.12:
            continue
        boxes.append((x, y, x + w, y + h, area))
    if not boxes:
        return []
    boxes.sort(key=lambda b: -b[4])
    # 若两块外接框高度重叠（重叠面积超过小框 35%），说明是同一人或交叠双人，合并
    merged = [list(boxes[0][:4])]
    for bx in boxes[1:]:
        x1, y1, x2, y2 = bx[:4]
        joined = False
        for m in merged:
            ix1, iy1 = max(m[0], x1), max(m[1], y1)
            ix2, iy2 = min(m[2], x2), min(m[3], y2)
            inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
            a_small = min((m[2] - m[0]) * (m[3] - m[1]), (x2 - x1) * (y2 - y1))
            if inter > 0.35 * max(1, a_small):
                m[0], m[1] = min(m[0], x1), min(m[1], y1)
                m[2], m[3] = max(m[2], x2), max(m[3], y2)
                joined = True
                break
        if not joined:
            merged.append([x1, y1, x2, y2])
    return merged


def extract_white_skeleton_rgb(img_rgb: np.ndarray, min_body_kp: int = 10,
                               draw_hands: bool = True, draw_face: bool = True):
    """对干净背景白模/素模提取骨架。返回 (skeleton_rgb_uint8|None, info_dict)。
    成功条件：四角背景足够亮且低饱和（素模图特征）+ 提取到足够身体关节点（>=min_body_kp 个非 None）。
    若不满足返回 (None, info)，调用方应回退到普通 DWPose 或深度锁形。
    """
    H, W = img_rgb.shape[:2]
    arr = img_rgb[..., :3].astype(np.int16)
    mn, mx = arr.min(axis=2), arr.max(axis=2)
    # 素模背景：亮（最小通道 > 218）且近中性灰（通道极差 < 16）
    bg = (mn > 218) & ((mx - mn) < 16)
    bg_ratio = float(bg.mean())
    info = {"bg_ratio": round(bg_ratio, 3)}
    if bg_ratio < 0.15:
        info["reason"] = "no_clean_bright_bg"
        return None, info
    sil = ~bg
    boxes = _connected_bboxes(sil)
    info["n_boxes"] = len(boxes)
    if not boxes or len(boxes) > 3:
        info["reason"] = "bad_box_count"
        return None, info
    det = []
    for x1, y1, x2, y2 in boxes:
        px, py = (x2 - x1) * 0.05, (y2 - y1) * 0.04
        bx1, bx2 = max(0, int(x1 - px)), min(W, int(x2 + px))
        by1, by2 = max(0, int(y1 - py)), min(H, int(y2 + py))
        det.append([bx1, by1, bx2, by2, 1.0])
    det = np.asarray(det, dtype=np.float32)

    sess = _get_session()
    bgr = img_rgb[..., :3][:, :, ::-1].copy()  # 与 Wholebody.__call__ 一致转 BGR
    keypoints, scores = inference_onnx_pose(sess, det, bgr, _INPUT_SIZE, dtype=_DTYPE)
    keypoints_info = np.concatenate((keypoints, scores[..., None]), axis=-1)
    # 以下 14 行严格照抄 Wholebody.__call__ 第 122~138 行官方映射
    neck = np.mean(keypoints_info[:, [5, 6]], axis=1)
    neck[:, 2:4] = np.logical_and(
        keypoints_info[:, 5, 2:4] > 0.3, keypoints_info[:, 6, 2:4] > 0.3).astype(int)
    new_keypoints_info = np.insert(keypoints_info, 17, neck, axis=1)
    mmpose_idx = [17, 6, 8, 10, 7, 9, 12, 14, 16, 13, 15, 2, 1, 4, 3]
    openpose_idx = [1, 2, 3, 4, 6, 7, 8, 9, 10, 12, 13, 14, 15, 16, 17]
    new_keypoints_info[:, openpose_idx] = new_keypoints_info[:, mmpose_idx]
    keypoints_info = new_keypoints_info[:, :134]

    poses = Wholebody.format_result(keypoints_info)
    kp_counts = [sum(1 for k in p.body.keypoints if k is not None) for p in poses]
    info["body_kp_counts"] = kp_counts
    valid_poses = [p for p, c in zip(poses, kp_counts) if c >= min_body_kp]
    info["n_valid_persons"] = len(valid_poses)
    if not valid_poses:
        info["reason"] = "too_few_body_kps"
        return None, info
    canvas = draw_poses(valid_poses, H, W, draw_body=True, draw_hand=draw_hands, draw_face=draw_face)
    info["ok"] = True
    return canvas, info


if __name__ == "__main__":
    from PIL import Image
    PG = Path(r"D:\ZaoXiang\assets\pose_gallery\img")
    OUT = Path(r"D:\ZaoXiang\docs\cam-skel-debug")
    OUT.mkdir(parents=True, exist_ok=True)
    import time
    t0 = time.time()
    for fn in ["full_single_P018_front.png", "full_single_P018_low.png", "full_single_P018_high.png",
               "full_single_P006_front.png", "upper80v2_P001_front.png"]:
        t1 = time.time()
        im = np.asarray(Image.open(PG / fn).convert("RGB"))
        sk, info = extract_white_skeleton_rgb(im)
        if sk is not None:
            Image.fromarray(sk).save(OUT / f"{Path(fn).stem}_dwp.png")
        print(fn, f"{time.time()-t1:.2f}s", info)
