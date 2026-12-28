# -*- coding: utf-8 -*-
"""随机性档位实测：同提示词同种子，在 MOSS 系列与 H3-Image 上切档出图，量化亮度/对比/色彩。
只读任务结构字段与图像统计量，不读取图库已有 prompt。运行完恢复原门户设置。"""
import json, sys, time, hashlib, io
from pathlib import Path
import requests
from PIL import Image
import numpy as np

PORTAL = "http://127.0.0.1:8000"
GALLERY = Path(r"D:\ZaoXiang\gallery")
OUT_JSON = Path(r"D:\ZaoXiang\docs\randomness-probe-20261226.json")
PROMPT = "a red apple on a wooden table, soft studio light, photorealistic"
SEED = 424242
W, H = 1024, 1024
UNETS = {
    "base": "moss_image_base_int8_convrot.safetensors",
    "sft": "moss_image_sft_int8_convrot.safetensors",
    "dmv1": "Dirty-Moss-CONVROT8.safetensors",
    "dmv2": "Dirty-MossV2-CONVROT8.safetensors",
    "h3": "minimax_h3_image_pruned_int8_convrot.safetensors",
}

def mode_get():
    return requests.get(PORTAL + "/api/mode", timeout=15).json()

def mode_set(**kw):
    r = requests.post(PORTAL + "/api/mode", json=kw, timeout=180)
    if r.status_code != 200:
        raise RuntimeError("mode_set %s -> %s %s" % (kw, r.status_code, r.text[:200]))
    return r.json()

def gen_and_wait(timeout=240):
    t0 = time.time()
    r = requests.post(PORTAL + "/api/generate", json={
        "prompt": PROMPT, "count": 1, "width": W, "height": H, "seed": SEED, "mode": "direct"
    }, timeout=30)
    r.raise_for_status()
    d = r.json()
    if "task_id" not in d:
        raise RuntimeError("generate failed: %s" % json.dumps(d, ensure_ascii=False)[:300])
    tid = d["task_id"]
    st = None
    while time.time() - t0 < timeout:
        t = requests.get(PORTAL + "/api/task/" + tid, timeout=15).json()
        st = t.get("status")
        if st != "running":
            break
        time.sleep(2)
    elapsed = round(time.time() - t0, 1)
    if st != "done":
        return {"elapsed": elapsed, "status": st, "warnings": t.get("warnings")}
    imgs = requests.get(PORTAL + "/api/images?limit=5&offset=0", timeout=15).json()
    newest = None
    for it in imgs:
        if it.get("id", 0) > 0 and (GALLERY / it["filename"]).exists():
            newest = it
            break
    if not newest:
        raise RuntimeError("no image in gallery after task done")
    fn = newest["filename"]
    p = GALLERY / fn
    raw = p.read_bytes()
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    a = np.asarray(im, dtype=np.float32)
    Y = 0.2126 * a[:, :, 0] + 0.7152 * a[:, :, 1] + 0.0722 * a[:, :, 2]
    mx = a.max(axis=2); mn = a.min(axis=2)
    chroma = mx - mn
    # 高频细节：亮度梯度均值
    gy, gx = np.gradient(Y)
    detail = float(np.mean(np.hypot(gx, gy)))
    # 近灰占比：低饱和像素比例（chroma < 12）
    gray_frac = float(np.mean(chroma < 12))
    return {
        "elapsed": elapsed, "status": st, "id": newest["id"], "filename": fn,
        "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()[:16],
        "Y_mean": round(float(Y.mean()), 2), "Y_std": round(float(Y.std()), 2),
        "chroma_mean": round(float(chroma.mean()), 2), "chroma_std": round(float(chroma.std()), 2),
        "detail": round(detail, 3), "gray_frac": round(gray_frac, 3),
        "warnings": t.get("warnings"),
    }

def main():
    orig = mode_get()
    orig_keep = {k: orig.get(k) for k in ("unet", "steps", "randomness", "loras", "slg")}
    print("ORIG:", json.dumps({k: (len(v) if k == "loras" else v) for k, v in orig_keep.items()}, ensure_ascii=False), flush=True)
    results = []
    pre_ids = set()
    try:
        pre = requests.get(PORTAL + "/api/images", timeout=10).json()
        pre_ids = {x["id"] for x in pre if "id" in x}
    except Exception:
        pass
    try:
        mode_set(loras=[])
        cur_unet = None
        plan = [
            ("base", ["normal", "calm", "steady", "wild", "extreme"], 25),
            ("sft", ["normal", "calm", "extreme"], 25),
            ("dmv1", ["normal", "calm"], 25),
            ("dmv2", ["normal", "calm"], 25),
            ("h3", ["normal", "calm"], None),
        ]
        for key, rlist, steps in plan:
            uname = UNETS[key]
            if cur_unet != uname:
                mode_set(unet=uname)
                cur_unet = uname
            if steps is not None:
                mode_set(steps=steps)
            for rk in rlist:
                mode_set(randomness=rk)
                m = mode_get()
                rec = gen_and_wait()
                rec.update({"model": key, "unet": uname, "randomness": rk,
                            "plan": "flow-denoise-truncate/sde-cfg",
                            "steps": m.get("steps"), "arch": m.get("arch")})
                results.append(rec)
                print("RUN", json.dumps(rec, ensure_ascii=False), flush=True)
                OUT_JSON.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        try:
            cur = requests.get(PORTAL + "/api/images", timeout=10).json()
            for it in cur:
                if it.get("id") not in pre_ids:
                    fn = it.get("filename")
                    requests.delete(PORTAL + "/api/images/" + str(it["id"]), timeout=10)
                    if fn:
                        fp = GALLERY / fn
                        if fp.exists():
                            try:
                                fp.unlink()
                            except Exception:
                                pass
                        tp = GALLERY / "_thumbs" / (Path(fn).stem + ".jpg")
                        if tp.exists():
                            try:
                                tp.unlink()
                            except Exception:
                                pass
        except Exception as e:
            print("probe cleanup warn:", e, flush=True)
        try:
            mode_set(unet=orig_keep["unet"])
            if orig_keep.get("loras") is not None:
                mode_set(loras=orig_keep["loras"])
            if orig_keep.get("steps") is not None:
                mode_set(steps=orig_keep["steps"])
            if orig_keep.get("randomness") is not None:
                mode_set(randomness=orig_keep["randomness"])
            if orig_keep.get("slg") is not None:
                mode_set(slg=orig_keep["slg"])
            fin = mode_get()
            print("RESTORED:", fin.get("unet"), fin.get("steps"), fin.get("randomness"), len(fin.get("loras") or []), fin.get("slg"), flush=True)
        except Exception as e:
            print("RESTORE FAILED:", e, flush=True)

if __name__ == "__main__":
    main()