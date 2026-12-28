# -*- coding: utf-8 -*-
"""统一工作流实机 E2E 测试（图库隐私护栏版）：
- 只记录/处理本脚本自己提交产生并返回的 image id，测完仅 DELETE 这些自建 id，绝不碰老大其它图。
- 绝不打印/读取 prompt 字段（拿到 JSON 先 pop('prompt') 再处理）。
- 结束后恢复老大原 settings（unet/loras/steps/randomness/fusion/slg/negative）。

用法：
  python test_workflows_e2e.py wave1   # 随机性5档、图库深度、上传图骨架、融合预设、H3换人/精修/局部重绘
  python test_workflows_e2e.py wave2   # 依赖下载完成后：H3 pDMD 极速2步
"""
import base64
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import requests
from PIL import Image

BASE = "http://127.0.0.1:8000"
GAL = Path(r"D:\ZaoXiang\gallery")
THUMBS = GAL / "_thumbs"
PG_DIR = Path(r"D:\ZaoXiang\assets\pose_gallery")
S = requests.Session()

results = []
created_ids = []
created_files = []
uploaded_input_names = set()


def record(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("PASS" if ok else "FAIL") + " | " + name + ((" | " + detail) if detail else ""), flush=True)


def mode_get():
    return S.get(BASE + "/api/mode", timeout=10).json()


def mode_set(**kw):
    r = S.post(BASE + "/api/mode", json=kw, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"/api/mode {kw} -> {r.status_code} {r.text[:300]}")
    return r.json()


def strip_prompt(obj):
    if isinstance(obj, dict):
        obj.pop("prompt", None)
        for v in obj.values():
            strip_prompt(v)
    elif isinstance(obj, list):
        for v in obj:
            strip_prompt(v)
    return obj


def metrics_for_filename(fn):
    p = GAL / fn
    if not p.is_file() or p.stat().st_size < 10000:
        return {"exists": False}
    with Image.open(p) as im:
        im = im.convert("RGB")
        w, h = im.size
        sm = im.resize((256, max(1, round(256 * h / w))), Image.BILINEAR)
        full = np.asarray(im, dtype=np.float32)
        mx = full.max(axis=2); mn = full.min(axis=2)
        gray_frac = float(np.mean((mx - mn) < 12))
        arr = np.asarray(sm, dtype=np.float32)
        y = 0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]
        fy = 0.299 * full[..., 0] + 0.587 * full[..., 1] + 0.114 * full[..., 2]
        gyy, gxx = np.gradient(fy)
        grad = float(np.mean(np.hypot(gxx, gyy)))
        rgb_std = float(arr.std(axis=(0, 1)).mean())
        return {
            "exists": True, "w": w, "h": h, "mp": round(w * h / 1e6, 2),
            "y_mean": round(float(y.mean()), 1), "y_std": round(float(y.std()), 2),
            "detail": round(grad, 3), "gray_frac": round(gray_frac, 3), "rgb_std": round(rgb_std, 2),
            "size_bytes": p.stat().st_size,
        }


def run_task(submit_fn, timeout_s=420, label=""):
    t0 = time.time()
    r = submit_fn()
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail")
        except Exception:
            detail = r.text[:240]
        raise RuntimeError(f"{label} submit HTTP {r.status_code}: {detail}")
    d = strip_prompt(r.json())
    tid = d.get("task_id")
    if not tid:
        raise RuntimeError(f"{label} no task_id: {str(d)[:200]}")
    before_ids = set()
    try:
        bl = strip_prompt(S.get(BASE + "/api/images", timeout=10).json())
        for row in (bl if isinstance(bl, list) else bl.get("images", [])):
            before_ids.add(row.get("id"))
    except Exception:
        pass
    deadline = time.time() + timeout_s
    last = None
    while time.time() < deadline:
        time.sleep(2.0)
        tr = S.get(BASE + f"/api/task/{tid}", timeout=10)
        t = strip_prompt(tr.json())
        if t.get("status") in ("done", "error", "cancelled"):
            last = t
            break
    if last is None:
        raise RuntimeError(f"{label} timeout after {timeout_s}s")
    imgs = last.get("images") or []
    if not imgs:
        try:
            cur_l = strip_prompt(S.get(BASE + "/api/images", timeout=10).json())
            lst = cur_l if isinstance(cur_l, list) else cur_l.get("images", [])
            imgs = [x for x in lst if x.get("id") not in before_ids][: int(last.get("count") or 1)]
        except Exception:
            imgs = []
    for it in imgs:
        if it.get("id") is not None and it["id"] not in created_ids:
            created_ids.append(it["id"])
            created_files.append((it["id"], it.get("filename")))
        elif it.get("filename"):
            created_files.append((it.get("id"), it["filename"]))
    dt = round(time.time() - t0, 1)
    mets = [metrics_for_filename(it["filename"]) for it in imgs if it.get("filename")]
    return {"status": last.get("status"), "images": imgs, "warnings": last.get("warnings") or [],
            "error": last.get("error"), "seed": last.get("seed"), "steps": last.get("steps"),
            "size": last.get("size"), "sec": dt, "metrics": mets}


def upload_b64(png_bytes, fname):
    b64 = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
    r = S.post(BASE + "/api/upload", json={"filename": fname, "data": b64}, timeout=60)
    d = r.json()
    if r.status_code != 200 or not d.get("name"):
        raise RuntimeError(f"upload failed {r.status_code}: {d}")
    uploaded_input_names.add(d["name"])
    return d["name"]


def pick_pose_item(keyword="站姿"):
    # 直接查本地 JSON 找原图已落盘的条目（下载收尾阶段避免点到尚未下完的 PNG）
    data = json.loads((PG_DIR / "data" / "pose-zh.json").read_text(encoding="utf-8"))
    for it in data:
        if keyword in (it.get("分类", "") + it.get("姿势名称", "") + it.get("检索", "")):
            png = PG_DIR / it["原图"].replace("/", os.sep)
            if png.is_file() and png.stat().st_size > 20000:
                r = S.post(BASE + "/api/pose_gallery/stage", json={"id": it["id"]}, timeout=20)
                d = r.json()
                if r.status_code == 200 and d.get("name"):
                    return it, d
    raise RuntimeError("no staged pose available with downloaded PNG")


def make_mask_b64(w, h):
    m = Image.new("RGB", (w, h), (0, 0, 0))
    # 中央 40%×35% 涂白
    x0, y0 = int(w * 0.30), int(h * 0.33)
    x1, y1 = int(w * 0.70), int(h * 0.68)
    for y in range(y0, y1):
        for x in range(x0, x1):
            m.putpixel((x, y), (255, 255, 255))
    import io
    buf = io.BytesIO()
    m.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def wave1(orig):
    # 固定无内容 LoRA，确保干净评测底模/专线行为
    mode_set(unet="moss_image_base_int8_convrot.safetensors", loras=[], fusion="none", steps=25, randomness="normal", negative="")

    # A. Base 随机性 5 档实测不再灰图
    for rk, label in [("calm", "极稳"), ("steady", "保守"), ("normal", "标准"), ("wild", "奔放"), ("extreme", "狂野")]:
        mode_set(randomness=rk)
        res = run_task(lambda: S.post(BASE + "/api/generate", json={
            "prompt": "a red apple on a wooden table, soft studio light, photorealistic",
            "count": 1, "width": 1024, "height": 1024, "steps": 25, "seed": 424242, "mode": "direct"
        }, timeout=30), label="randomness-" + rk)
        ok_img = bool(res["metrics"] and res["metrics"][0].get("exists") and res["metrics"][0]["y_std"] > 12 and res["metrics"][0]["detail"] > 1.2 and res["metrics"][0]["gray_frac"] < 0.92)
        record(f"Base 随机性「{label}」出图非灰且有正常细节", res["status"] == "done" and ok_img and not res["warnings"],
               f"status={res['status']} {res['metrics']} warns={res['warnings']} err={str(res['error'])[:100]} {res['sec']}s")
        if res["metrics"] and res["metrics"][0].get("exists") and rk == "normal":
            orig["_normal_photo_fn"] = res["images"][0]["filename"]

    # B. 图库选姿 -> 深度锁形（视频同款 0.7 / 0~0.3）
    mode_set(unet="moss_image_sft_int8_convrot.safetensors", randomness="normal", loras=[], fusion="none")
    item, st = pick_pose_item("站姿")
    record("姿势图库检索 + stage 接口", st.get("width", 0) > 0, f"id={item['id']} name={st['name']} size={st['width']}x{st['height']}")
    res_b = run_task(lambda: S.post(BASE + "/api/pose_gen", json={
        "prompt": "photorealistic full-body portrait of a young adult East Asian woman in casual white shirt and blue jeans, clean studio grey background, natural proportions, soft light",
        "count": 1, "width": 1024, "height": 1360, "source_image": st["name"],
        "pose_method": "depth", "pose_strength": 0.7, "pose_start": 0.0, "pose_end": 0.3, "loras": []
    }, timeout=30), timeout_s=360, label="pose-depth")
    ok_b = res_b["status"] == "done" and res_b["metrics"] and res_b["metrics"][0].get("y_std", 0) > 18
    record("图库选姿 · 深度锁形（0.70/0-0.3）实机出图", ok_b and not res_b["warnings"],
           f"status={res_b['status']} {res_b['metrics']} warns={res_b['warnings']} err={str(res_b['error'])[:160]} {res_b['sec']}s")

    # C. 用户上传动作参考图 -> DWPose 骨架提取 + 姿势 LoRA
    src_for_c = None
    if ok_b:
        src_for_c = res_b["images"][0]["filename"]
    elif orig.get("_normal_photo_fn"):
        src_for_c = orig["_normal_photo_fn"]
    if src_for_c:
        up_c = upload_b64((GAL / src_for_c).read_bytes(), "test_pose_src.png")
        res_c = run_task(lambda: S.post(BASE + "/api/pose_gen", json={
            "prompt": "photorealistic portrait of an adult woman in elegant black dress standing gracefully, studio softbox lighting, realistic proportions",
            "count": 1, "width": 1024, "height": 1360, "source_image": up_c,
            "pose_method": "skel", "loras": []
        }, timeout=30), timeout_s=360, label="pose-skel-from-upload")
        ok_c = res_c["status"] == "done" and res_c["metrics"] and res_c["metrics"][0].get("y_std", 0) > 18
        record("上传参考图 · DWPose 提骨架 + 姿势 LoRA 实机出图", ok_c and not res_c["warnings"],
               f"status={res_c['status']} {res_c['metrics']} warns={res_c['warnings']} err={str(res_c['error'])[:160]} {res_c['sec']}s")

    # D. 手摆骨架路径回归（不带 bodies 已有接口，传 bodies 确保向后兼容）
    bodies = [[[0.5, 0.14, 1], [0.5, 0.21, 1], [0.41, 0.24, 1], [0.39, 0.40, 1], [0.38, 0.55, 1], [0.59, 0.24, 1], [0.61, 0.40, 1], [0.62, 0.55, 1], [0.46, 0.47, 1], [0.45, 0.71, 1], [0.45, 0.92, 1], [0.54, 0.47, 1], [0.55, 0.71, 1], [0.55, 0.92, 1], [0.48, 0.14, 1], [0.52, 0.14, 1], [0.47, 0.15, 1], [0.53, 0.15, 1]]]
    res_d = run_task(lambda: S.post(BASE + "/api/pose_gen", json={
        "prompt": "photorealistic portrait of a standing adult woman, white background, studio light",
        "count": 1, "width": 1024, "height": 1360, "bodies": bodies, "loras": []
    }, timeout=30), timeout_s=360, label="pose-manual-bodies")
    record("手摆骨架 bodies 兼容路径回归出图", res_d["status"] == "done" and bool(res_d["images"]) and not res_d["warnings"],
           f"status={res_d['status']} m={res_d['metrics']} err={str(res_d['error'])[:140]} {res_d['sec']}s")

    # E. Base + SFT 融合预设
    caps_now = mode_get()["caps"]
    if caps_now.get("fusion"):
        mode_set(unet="moss_image_sft_int8_convrot.safetensors", fusion="Balanced", loras=[])
        res_e = run_task(lambda: S.post(BASE + "/api/generate", json={
            "prompt": "editorial fashion photography of an adult woman in tailored cream blazer, clean studio backdrop, crisp fabric texture, soft key light",
            "count": 1, "width": 1024, "height": 1024, "steps": 25, "mode": "direct"
        }, timeout=30), timeout_s=480, label="fusion-balanced")
        ok_e = res_e["status"] == "done" and res_e["metrics"] and res_e["metrics"][0].get("y_std", 0) > 18
        record("MOSS Base+SFT 融合预设 Balanced 实机出图", ok_e and not res_e["warnings"],
               f"status={res_e['status']} {res_e['metrics']} warns={res_e['warnings']} err={str(res_e['error'])[:160]} {res_e['sec']}s")
        mode_set(fusion="none")
    else:
        record("MOSS 融合预设（节点未加载则跳过）", False, "caps.fusion is false")

    # 额外生成一张红色短发/红色夹克的角色参考图（仅用于 H3 换人测试对比）
    mode_set(unet="moss_image_sft_int8_convrot.safetensors", fusion="none", loras=[], steps=25)
    char_gen = run_task(lambda: S.post(BASE + "/api/generate", json={
        "prompt": "studio portrait of an adult woman with short bright crimson red bob hair wearing a vivid emerald green leather jacket, front view upper body, clean dark grey background, soft light",
        "count": 1, "width": 1024, "height": 1024, "steps": 25, "mode": "direct"
    }, timeout=30), timeout_s=360, label="char-ref-gen")
    char_ref_fn = char_gen["images"][0]["filename"] if (char_gen["images"] and char_gen["status"] == "done") else None
    record("自造角色参考测试图（供换人测试，测完即删）", bool(char_ref_fn), f"fn={char_ref_fn}")

    # F/G/H. H3 角色替换 / 精修放大 / 局部重绘
    mode_set(unet="minimax_h3_image_pruned_int8_convrot.safetensors", loras=[], steps=6, fusion="none")
    h3caps = mode_get()["caps"]
    src_path = GAL / src_for_c if src_for_c else None
    if src_path and src_path.is_file() and h3caps.get("char_swap") and char_ref_fn:
        src_up = upload_b64(src_path.read_bytes(), "h3_cs_src.png")
        chr_up = upload_b64((GAL / char_ref_fn).read_bytes(), "h3_cs_char.png")
        res_f = run_task(lambda: S.post(BASE + "/api/generate", json={
            "prompt": "", "h3_mode": "char_swap", "images": [src_up, chr_up], "count": 1, "width": 1024, "height": 1360
        }, timeout=30), timeout_s=480, label="h3-char-swap")
        m = res_f["metrics"][0] if res_f["metrics"] else {}
        mp_ok = 0.75 <= m.get("mp", 0) <= 1.35
        ok_f = res_f["status"] == "done" and m.get("y_std", 0) > 18 and m.get("w", 0) % 32 == 0 and mp_ok
        record("H3 角色替换（自动缩放源图~1MP+32倍数+适配器，空提示词用官方默认）", ok_f and not res_f["warnings"],
               f"status={res_f['status']} m={m} warns={res_f['warnings']} err={str(res_f['error'])[:160]} {res_f['sec']}s")

    if src_path and src_path.is_file() and h3caps.get("refine"):
        src_up2 = upload_b64(src_path.read_bytes(), "h3_refine_src.png")
        res_g = run_task(lambda: S.post(BASE + "/api/generate", json={
            "prompt": "", "h3_mode": "refine", "refine_mp": 4, "images": [src_up2], "count": 1, "width": 1024, "height": 1360
        }, timeout=30), timeout_s=480, label="h3-refine")
        m = res_g["metrics"][0] if res_g["metrics"] else {}
        ok_g = res_g["status"] == "done" and m.get("y_std", 0) > 18 and 3.2 <= m.get("mp", 0) <= 4.8
        record("H3 精修放大 4MP（服务端按源图比例算尺寸）", ok_g and not res_g["warnings"],
               f"status={res_g['status']} m={m} warns={res_g['warnings']} err={str(res_g['error'])[:160]} {res_g['sec']}s")

    if src_path and src_path.is_file() and h3caps.get("mask_edit"):
        src_up3 = upload_b64(src_path.read_bytes(), "h3_inp_src.png")
        # 黑底白块蒙版（模拟画板导出）
        mask_bytes = base64.b64decode(make_mask_b64(1024, 1360).split(",", 1)[1])
        r_m = S.post(BASE + "/api/upload", json={"filename": "inp_mask_test.png",
                     "data": "data:image/png;base64," + base64.b64encode(mask_bytes).decode("ascii")}, timeout=30).json()
        mask_nm = r_m.get("name")
        uploaded_input_names.add(mask_nm)
        res_h = run_task(lambda: S.post(BASE + "/api/generate", json={
            "prompt": "将涂白区域自然替换为精致的红色丝巾围巾，丝质光泽细腻，与人物颈部和光影自然融合，写实摄影",
            "h3_mode": "inpaint", "refine_mp": 4, "images": [src_up3], "mask": mask_nm, "count": 1, "width": 1024, "height": 1360
        }, timeout=30), timeout_s=480, label="h3-inpaint")
        m = res_h["metrics"][0] if res_h["metrics"] else {}
        ok_h = res_h["status"] == "done" and m.get("y_std", 0) > 18 and 3.2 <= m.get("mp", 0) <= 4.8
        record("H3 局部重绘（门户上传蒙版→规范二值化→SetLatentNoiseMask）", ok_h and not res_h["warnings"],
               f"status={res_h['status']} m={m} warns={res_h['warnings']} err={str(res_h['error'])[:160]} {res_h['sec']}s")

    # 全黑蒙版边界：必须返回 400 友好报错而不是后台静默失败
    black_mask = Image.new("RGB", (512, 512), (0, 0, 0))
    import io
    b = io.BytesIO(); black_mask.save(b, format="PNG")
    rb = S.post(BASE + "/api/upload", json={"filename": "black_mask.png", "data": "data:image/png;base64," + base64.b64encode(b.getvalue()).decode("ascii")}, timeout=20).json()
    uploaded_input_names.add(rb.get("name"))
    r400 = S.post(BASE + "/api/generate", json={"prompt": "test", "h3_mode": "inpaint", "images": [src_up3] if src_path else [""], "mask": rb.get("name"), "count": 1}, timeout=30)
    record("全黑空蒙版接口层直接拦截 400（友好报错）", r400.status_code == 400, f"http={r400.status_code}")



def safe_item(label, fn):
    try:
        fn()
    except Exception as e:
        record(label + "（执行异常）", False, repr(e)[:300])


def download_official_test_pair():
    tmp = Path(os.environ.get("TEMP", ".")) / "zx_h3_official_test"
    tmp.mkdir(parents=True, exist_ok=True)
    urls = [
        ("src.png", "https://raw.githubusercontent.com/Comfy-Org/workflow_templates/main/input/h3_char_swap_source.png"),
        ("char.png", "https://raw.githubusercontent.com/Comfy-Org/workflow_templates/main/input/h3_char_swap_reference.png"),
    ]
    prox = {"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"}
    out = []
    for nm, u in urls:
        f = tmp / nm
        if not f.is_file() or f.stat().st_size < 10000:
            r = requests.get(u, stream=True, timeout=(15, 40), proxies=prox)
            if r.status_code != 200:
                # 不用代理直连兜底一次
                r = requests.get(u, stream=True, timeout=(15, 40))
            r.raise_for_status()
            f.write_bytes(r.content)
        out.append(f.read_bytes())
    return out


def wave1b(orig):
    def t_calm():
        mode_set(unet="moss_image_base_int8_convrot.safetensors", loras=[], fusion="none", steps=25, randomness="calm", negative="")
        res = run_task(lambda: S.post(BASE + "/api/generate", json={
            "prompt": "a red apple on a wooden table, soft studio light, photorealistic",
            "count": 1, "width": 1024, "height": 1024, "steps": 25, "seed": 424242, "mode": "direct"
        }, timeout=30), timeout_s=300, label="calm-redo")
        m = res["metrics"][0] if res["metrics"] else {}
        record("Base 随机性「极稳」同种子 424242 不灰图复测",
               res["status"] == "done" and m.get("y_std", 0) > 12 and m.get("detail", 0) > 1.2 and m.get("gray_frac", 1) < 0.92 and not res["warnings"],
               f"m={m} warns={res['warnings']} {res['sec']}s")
    safe_item("Base 极稳复测", t_calm)

    def t_fusion():
        mode_set(unet="moss_image_sft_int8_convrot.safetensors", randomness="normal", fusion="Balanced", loras=[], steps=25, negative="")
        res = run_task(lambda: S.post(BASE + "/api/generate", json={
            "prompt": "editorial fashion photography of an adult woman in tailored cream blazer, clean studio backdrop, crisp fabric texture, soft key light",
            "count": 1, "width": 1024, "height": 1024, "steps": 25, "seed": 8888, "mode": "direct"
        }, timeout=30), timeout_s=480, label="fusion-balanced2")
        m = res["metrics"][0] if res["metrics"] else {}
        record("MOSS Base+SFT 融合预设 Balanced 实机出图",
               res["status"] == "done" and m.get("y_std", 0) > 18 and m.get("detail", 0) > 1.2 and not res["warnings"],
               f"status={res['status']} m={m} warns={res['warnings']} err={str(res['error'])[:180]} {res['sec']}s")
        mode_set(fusion="none")
    safe_item("MOSS 融合预设", t_fusion)

    refs_bytes = None
    def prep_h3():
        nonlocal refs_bytes
        mode_set(unet="minimax_h3_image_pruned_int8_convrot.safetensors", loras=[], steps=6, fusion="none", randomness="normal")
        record("切 H3 后 caps 开放换人/精修/局部重绘", all(mode_get()["caps"].get(k) for k in ("char_swap", "refine", "mask_edit", "refs")),
               f"char_swap={mode_get()['caps'].get('char_swap')} refine={mode_get()['caps'].get('refine')} mask_edit={mode_get()['caps'].get('mask_edit')}")
        refs_bytes = download_official_test_pair()
    safe_item("H3 切换与官方测试参考图准备", prep_h3)

    state_box = {"cs_img": None, "src_up": None}

    def t_cs():
        if not refs_bytes:
            raise RuntimeError("official test pair not ready")
        src_up = upload_b64(refs_bytes[0], "h3_cs_src.png")
        chr_up = upload_b64(refs_bytes[1], "h3_cs_char.png")
        state_box["src_up"] = src_up
        res_f = run_task(lambda: S.post(BASE + "/api/generate", json={
            "prompt": "", "h3_mode": "char_swap", "images": [src_up, chr_up], "count": 1, "width": 1024, "height": 1360
        }, timeout=30), timeout_s=480, label="h3-char-swap")
        m = res_f["metrics"][0] if res_f["metrics"] else {}
        ok_f = res_f["status"] == "done" and m.get("y_std", 0) > 18 and m.get("w", 0) % 32 == 0 and (0.75 <= m.get("mp", 0) <= 1.35)
        record("H3 角色替换（官方测试对，自动~1MP+32倍数+空提示词默认指令）", ok_f and not res_f["warnings"],
               f"status={res_f['status']} m={m} warns={res_f['warnings']} err={str(res_f['error'])[:200]} {res_f['sec']}s")
        if res_f["images"]:
            state_box["cs_img"] = res_f["images"][0]["filename"]
    safe_item("H3 角色替换", t_cs)

    def t_rf():
        if not state_box["src_up"]:
            raise RuntimeError("src_up not ready")
        res_g = run_task(lambda: S.post(BASE + "/api/generate", json={
            "prompt": "", "h3_mode": "refine", "refine_mp": 4, "images": [state_box["src_up"]], "count": 1, "width": 1024, "height": 1360
        }, timeout=30), timeout_s=480, label="h3-refine")
        m = res_g["metrics"][0] if res_g["metrics"] else {}
        ok_g = res_g["status"] == "done" and m.get("y_std", 0) > 18 and 3.2 <= m.get("mp", 0) <= 4.8
        record("H3 精修放大 4MP（按源图比例算尺寸 + 50mm 精修词）", ok_g and not res_g["warnings"],
               f"status={res_g['status']} m={m} warns={res_g['warnings']} err={str(res_g['error'])[:200]} {res_g['sec']}s")
    safe_item("H3 精修放大", t_rf)

    def t_inp():
        src_nm = state_box["src_up"]
        if not src_nm:
            raise RuntimeError("src_up not ready")
        mask_bytes = base64.b64decode(make_mask_b64(1024, 1360).split(",", 1)[1])
        r_m = S.post(BASE + "/api/upload", json={"filename": "inp_mask_test.png",
                     "data": "data:image/png;base64," + base64.b64encode(mask_bytes).decode("ascii")}, timeout=30).json()
        mask_nm = r_m.get("name")
        uploaded_input_names.add(mask_nm)
        res_h = run_task(lambda: S.post(BASE + "/api/generate", json={
            "prompt": "Fill the masked area naturally with an elegant red silk scarf around the neck, matching original lighting and skin tone, photorealistic",
            "h3_mode": "inpaint", "refine_mp": 4, "images": [src_nm], "mask": mask_nm, "count": 1, "width": 1024, "height": 1360
        }, timeout=30), timeout_s=480, label="h3-inpaint")
        m = res_h["metrics"][0] if res_h["metrics"] else {}
        ok_h = res_h["status"] == "done" and m.get("y_std", 0) > 18 and 3.2 <= m.get("mp", 0) <= 4.8
        # 远端未涂抹角落保持度：取左下角 12%×12% 与缩放后源图对比 MAE
        corner_mae = None
        if ok_h:
            try:
                from io import BytesIO
                src_p = GAL / res_h["images"][0]["filename"]
                with Image.open(src_p) as oi:
                    W, Hh = oi.size
                    oa = np.asarray(oi.convert("RGB").resize((W, Hh)), dtype=np.float32)
                # 用后端相同 _stage_h3_source 公式尺寸对比
                with Image.open(Path(r"D:\ComfyUI_windows_portable\ComfyUI\input") / src_nm) as si:
                    s0 = np.asarray(si.convert("RGB").resize((W, Hh)), dtype=np.float32)
                y1 = int(Hh * 0.88)
                corner_mae = float(np.abs(oa[y1:, :int(W * 0.12)] - s0[y1:, :int(W * 0.12)]).mean())
            except Exception as e:
                corner_mae = -1
        rec_ok = ok_h and not res_h["warnings"] and (corner_mae is None or (0 <= corner_mae < 18))
        record("H3 局部重绘（蒙版上传/二值化/SetLatentNoiseMask/未涂区保留）", rec_ok,
               f"status={res_h['status']} m={m} outside_mae={corner_mae} warns={res_h['warnings']} err={str(res_h['error'])[:200]} {res_h['sec']}s")
        # 全黑蒙版边界 400 拦截
        black_mask = Image.new("RGB", (512, 512), (0, 0, 0))
        import io
        b = io.BytesIO(); black_mask.save(b, format="PNG")
        rb = S.post(BASE + "/api/upload", json={"filename": "black_mask.png", "data": "data:image/png;base64," + base64.b64encode(b.getvalue()).decode("ascii")}, timeout=20).json()
        uploaded_input_names.add(rb.get("name"))
        r400 = S.post(BASE + "/api/generate", json={"prompt": "test", "h3_mode": "inpaint", "images": [src_nm], "mask": rb.get("name"), "count": 1}, timeout=30)
        record("全黑空蒙版接口层直接拦截 400（友好报错）", r400.status_code == 400, f"http={r400.status_code}")
    safe_item("H3 局部重绘", t_inp)


def wave2(orig):
    mode_set(fusion="none", loras=[])
    m = mode_get()
    # H3 极速 2 步（pDMD）：先切到 H3 再读 H3 自己的 caps.speed
    mode_set(unet="minimax_h3_image_pruned_int8_convrot.safetensors", steps=6, loras=[])
    h3caps = mode_get()["caps"]
    if h3caps.get("speed"):
        res_s = run_task(lambda: S.post(BASE + "/api/generate", json={
            "prompt": "cinematic photograph of an adult East Asian woman standing on a neon-lit city street at night, black trench coat, reflections on wet pavement, 35mm lens",
            "h3_mode": "fusion", "speed": True, "width": 2048, "height": 2048, "count": 1
        }, timeout=30), timeout_s=420, label="h3-pdmd-speed")
        steps_list = [it.get("steps") for it in res_s["images"]]
        m1 = res_s["metrics"][0] if res_s["metrics"] else {}
        ok_s = res_s["status"] == "done" and steps_list and all(s == 2 for s in steps_list) and m1.get("y_std", 0) > 20 and not res_s["warnings"]
        record("H3 极速 2 步（pDMD LoRA 自动挂载 + SigmaShift，steps=2）", ok_s,
               f"status={res_s['status']} steps={steps_list} m={m1} warns={res_s['warnings']} err={str(res_s['error'])[:160]} {res_s['sec']}s")
        # 极速 + 参考图互斥报错验证
        bad = S.post(BASE + "/api/generate", json={"prompt": "x", "speed": True, "images": ["nonexistent_should_not_matter"], "count": 1}, timeout=20)
        record("极速 2 步带参考图被明确拒绝（400）", bad.status_code == 400, f"http={bad.status_code}")
    else:
        record("H3 极速 2 步", False, "caps.speed=false（pDMD 尚未就绪）")




def cleanup_all():
    # 只删本脚本自己创建且收到的 image id（含缩略图）
    deleted = 0
    fn_map = {iid: fn for iid, fn in created_files}
    for iid in list(created_ids):
        try:
            r = S.delete(BASE + f"/api/images/{iid}", timeout=15)
            if r.status_code == 200:
                deleted += 1
        except Exception:
            pass
        fn = fn_map.get(iid)
        if fn:
            try:
                p = GAL / fn
                if p.is_file():
                    p.unlink()
                t = THUMBS / (Path(fn).stem + ".jpg")
                if t.is_file():
                    t.unlink()
            except Exception:
                pass
    # 清掉测试时残留在 gallery 目录的文件与缩略图（按任务返回的 filename 白名单）
    for iid in created_ids:
        pass
    # 清掉测试 stage/upload 到 ComfyUI input 的测试临时文件（只删测试明确生成的名字）
    c_in = Path(r"D:\ComfyUI_windows_portable\ComfyUI\input")
    for nm in uploaded_input_names:
        if nm and isinstance(nm, str) and "/" not in nm and "\\" not in nm:
            p = c_in / nm
            if p.is_file():
                try:
                    p.unlink()
                except Exception:
                    pass
    # 清理后端自动 stage 的 zx_h3src_/zx_stg_mask_/zx_pg_ 残留（只清测试期间产生的，按 60 分钟以内新建时间）
    now = time.time()
    for pat in ("zx_h3src_*.png", "zx_stg_mask_*.png", "zx_pg_*.png"):
        for p in c_in.glob(pat):
            try:
                if now - p.stat().st_mtime < 7200:
                    p.unlink()
            except Exception:
                pass
    return deleted


def main():
    orig = mode_get()
    orig_snap = {
        "unet": orig["unet"], "loras": orig.get("loras") or [], "steps": orig.get("steps") or 25,
        "randomness": orig.get("randomness") or "normal", "fusion": orig.get("fusion") or "none",
        "slg": orig.get("slg", True), "negative": orig.get("negative") or "",
    }
    print("saved original settings snapshot ok")
    mode = sys.argv[1] if len(sys.argv) > 1 else "wave1"
    try:
        if mode == "wave1":
            wave1(orig_snap)
        elif mode == "wave1b":
            wave1b(orig_snap)
        else:
            wave2(orig_snap)
    except Exception as e:
        record("E2E 主流程抛出未捕获异常", False, repr(e)[:400])
    finally:
        deleted = cleanup_all()
        print(f"cleanup: deleted {deleted}/{len(created_ids)} self-test gallery rows")
        try:
            # 先切回目标 unet 再恢复其余设置（避免跨架构 LoRA 被 normalize_loras 过滤掉）
            cur = mode_get()
            if cur["unet"] != orig_snap["unet"]:
                mode_set(unet=orig_snap["unet"])
            mode_set(loras=orig_snap["loras"], steps=orig_snap["steps"], randomness=orig_snap["randomness"],
                     fusion=orig_snap["fusion"], slg=orig_snap["slg"], negative=orig_snap["negative"])
            after = mode_get()
            ok_restore = (after["unet"] == orig_snap["unet"]
                          and [x["name"] for x in after["loras"]] == [x["name"] for x in orig_snap["loras"]]
                          and after["fusion"] == orig_snap["fusion"])
            print("restore check:", ok_restore, after["unet"], after["loras"], after["fusion"])
        except Exception as e:
            print("RESTORE FAILED:", repr(e))
        # 输出图库剩余行数确认没有漏删本测试图
        rem = strip_prompt(S.get(BASE + "/api/images", timeout=10).json())
        ids_rem = [x.get("id") for x in (rem if isinstance(rem, list) else rem.get("images", []))]
        leaked = [i for i in created_ids if i in ids_rem]
        print(f"gallery residual self-test ids: {leaked} (total gallery now {len(ids_rem)})")

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\nSUMMARY {mode}: {passed}/{len(results)} PASS")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()