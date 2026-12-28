# -*- coding: utf-8 -*-
"""原子块校验续传收尾器：
1) 现有分段抽头/中/尾 512B 与服务器比对，防早期 200 整流污染导致错位；不符的段清零重下。
2) 缺字节按 4MB 原子块下载（严格 206 + Content-Range 起始对齐），写盘 r+b 精准 seek，绝不写半截流。
3) 分段齐后原子拼装到目标路径，删该文件分段缓存释放磁盘。
"""
import os, sys, time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests

LORA = Path(r"D:\ZaoXiang\models\loras")
UNET = Path(r"D:\ZaoXiang\models\diffusion_models")
TMP = Path(os.environ.get("TEMP", r"C:\Windows\Temp")) / "zx_assets_dl"
TMP.mkdir(parents=True, exist_ok=True)
PROXIES = {"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"}

def new_sess():
    s = requests.Session()
    s.trust_env = False
    s.proxies.update(PROXIES)
    s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
    return s

def remote_range(url, a, b, timeout=(12, 30)):
    s = new_sess()
    try:
        r = s.get(url, headers={"Range": f"bytes={a}-{b}"}, stream=True, timeout=timeout)
        if r.status_code != 206:
            r.close()
            return None
        cr = r.headers.get("Content-Range", "")
        if not cr.startswith(f"bytes {a}-"):
            r.close()
            return None
        need = b - a + 1
        buf = bytearray()
        t0 = time.time()
        for ch in r.iter_content(65536):
            buf.extend(ch)
            if len(buf) >= need:
                break
            if time.time() - t0 > 22:
                r.close()
                return None
        r.close()
        if len(buf) != need:
            return None
        return bytes(buf)
    except Exception:
        return None
    finally:
        s.close()

def get_total(url):
    for i in range(8):
        s = new_sess()
        try:
            r = s.head(url, allow_redirects=True, timeout=20)
            if r.status_code < 400 and r.headers.get("Content-Length", "").isdigit():
                n = int(r.headers["Content-Length"])
                if n > 1000000:
                    return n
        except Exception:
            pass
        finally:
            s.close()
        time.sleep(2)
    raise RuntimeError("cannot get total size for " + url)

def ranges_for(total, n=8):
    c = total // n
    out = []
    for i in range(n):
        a = i * c
        b = total - 1 if i == n - 1 else (a + c - 1)
        out.append((a, b))
    return out

def verify_seg(url, start, seg_path, target_len):
    if not seg_path.exists():
        return 0
    have = min(seg_path.stat().st_size, target_len)
    if have < 1024:
        return have
    probes = [0]
    if have >= 4096:
        probes += [have // 2, have - 1024]
    for off in probes:
        a = start + off
        b = min(start + target_len - 1, a + 511)
        expect = remote_range(url, a, b, timeout=(10, 20))
        if expect is None:
            continue  # 网络抖动不算本地数据错
        with open(seg_path, "rb") as f:
            f.seek(off)
            got = f.read(len(expect))
        if got != expect:
            print(f"[MISMATCH] {seg_path.name} at local {off} != remote {a}; reset segment", flush=True)
            return 0
    return have

def download_segment(url, idx, start, end, seg_dir, lock, prog):
    target_len = end - start + 1
    seg_path = seg_dir / f"seg_{idx:02d}"
    have = verify_seg(url, start, seg_path, target_len)
    if have > target_len:
        have = target_len
    if have == target_len:
        return True
    # 先截断到已验证的 have（清掉任何残余超出字节）
    with open(seg_path, "r+b") as f:
        f.truncate(have)
    BLOCK = 4 * 1024 * 1024
    while have < target_len:
        a = start + have
        b = min(end, a + BLOCK - 1)
        buf = None
        for attempt in range(30):
            buf = remote_range(url, a, b)
            if buf is not None:
                break
            time.sleep(min(8, 0.8 + attempt * 0.5))
        if buf is None:
            print(f"[FAIL BLOCK] {seg_path.name} {a}-{b}", flush=True)
            return False
        with open(seg_path, "r+b") as f:
            f.seek(have)
            f.write(buf)
        with lock:
            prog["bytes"] += len(buf)
            prog["seg_bytes"][idx] = have + len(buf)
        have += len(buf)
    print(f"[SEG OK] {seg_path.name} ({target_len} bytes)", flush=True)
    return True

def finish_file(desc, url, dest):
    dest = Path(dest)
    # 缺失或字节数不符时按分段精确补齐
    total = get_total(url)
    print(f"[START] {desc} total={total} ({total/1048576:.0f}MB)", flush=True)
    seg_dir = TMP / (dest.name + ".segs")
    seg_dir.mkdir(parents=True, exist_ok=True)
    rs = ranges_for(total, 8)
    import threading
    lock = threading.Lock()
    init_cached = sum(min((seg_dir / f"seg_{i:02d}").stat().st_size if (seg_dir / f"seg_{i:02d}").exists() else 0, b - a + 1) for i, (a, b) in enumerate(rs))
    prog = {"bytes": 0, "t0": time.time(), "cached": init_cached, "seg_bytes": {}}
    def report_loop():
        while not stop_flag["stop"]:
            time.sleep(12)
            got = prog["cached"] + prog["bytes"]
            dt = max(1, time.time() - prog["t0"])
            print(f"[DL] {desc}: {got/1048576:.0f}/{total/1048576:.0f}MB ({got*100//total}%) 本轮均速 {prog['bytes']/1048576/dt:.2f}MB/s", flush=True)
    stop_flag = {"stop": False}
    t = threading.Thread(target=report_loop, daemon=True)
    t.start()
    ok = True
    try:
        # 每段内部串行 4MB 原子块（段间 8 并发，每块1~3秒新鲜连接，杜绝长连接滴流）
        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = {ex.submit(download_segment, url, i, a, b, seg_dir, lock, prog): i for i, (a, b) in enumerate(rs)}
            for fu in as_completed(futs):
                if not fu.result():
                    ok = False
    finally:
        stop_flag["stop"] = True
    if not ok:
        print(f"[INCOMPLETE] {desc} some blocks failed", flush=True)
        return False
    # 拼装前再核对每个段大小精确
    for i, (a, b) in enumerate(rs):
        sp = seg_dir / f"seg_{i:02d}"
        if not sp.is_file() or sp.stat().st_size != (b - a + 1):
            print(f"[SIZE ERR] {sp.name} != {b-a+1}", flush=True)
            return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = dest.parent / (dest.name + ".assembling")
    with open(tmp_out, "wb") as out:
        for i in range(len(rs)):
            sp = seg_dir / f"seg_{i:02d}"
            with open(sp, "rb") as inf:
                while True:
                    chunk = inf.read(8 * 1024 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
    if tmp_out.stat().st_size != total:
        print(f"[ASSEMBLE SIZE ERR] {tmp_out.stat().st_size} != {total}", flush=True)
        return False
    os.replace(tmp_out, dest)
    # 成功后清掉该文件的分段缓存释放磁盘
    import shutil
    shutil.rmtree(seg_dir, ignore_errors=True)
    print(f"[OK] {desc} -> {dest.name} ({dest.stat().st_size} bytes assembled & cache cleaned)", flush=True)
    return True

if __name__ == "__main__":
    AUX = Path(r"D:\ComfyUI_windows_portable\ComfyUI\custom_nodes\comfyui_controlnet_aux\ckpts")
    ALL_JOBS = [
        ("H3角色替换适配器", "https://huggingface.co/akatz-ai/MiniMax-H3-Image-Character-Swap-LoRA/resolve/main/h3_image_character_swap_v1.safetensors", LORA / "h3_image_character_swap_v1.safetensors", 155_110_448),
        ("H3图像pDMD-2步LoRA", "https://huggingface.co/akhaliq/minimax-h3-image-pdmd-2step/resolve/main/minimax_h3_pdmd_2nfe_comfyui.safetensors", LORA / "minimax_h3_pdmd_2nfe_comfyui.safetensors", 1_956_194_168),
        ("DepthAnythingV2-Base权重", "https://huggingface.co/depth-anything/Depth-Anything-V2-Base/resolve/main/depth_anything_v2_vitb.pth", AUX / "depth-anything" / "Depth-Anything-V2-Base" / "depth_anything_v2_vitb.pth", 389_961_218),
        ("DWPose检测权重", "https://huggingface.co/yzd-v/DWPose/resolve/main/yolox_l.onnx", AUX / "yzd-v" / "DWPose" / "yolox_l.onnx", 216_746_733),
        ("DWPose姿态权重", "https://huggingface.co/yzd-v/DWPose/resolve/main/dw-ll_ucoco_384.onnx", AUX / "yzd-v" / "DWPose" / "dw-ll_ucoco_384.onnx", 134_399_116),
    ]
    res = {}
    for desc, url, dest, exact_sz in ALL_JOBS:
        if dest.is_file() and dest.stat().st_size == exact_sz:
            print(f"[SKIP] {desc} already exact ({exact_sz})", flush=True)
            res[desc] = True
            continue
        ok = finish_file(desc, url, dest)
        res[desc] = ok
    print("=== ALL_ASSETS_OK", res, "===", flush=True)
