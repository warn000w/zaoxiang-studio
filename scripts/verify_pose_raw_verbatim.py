# -*- coding: utf-8 -*-
"""验证删除「意图词增强」后，三条姿势分支的提示词 100% 原句直出：
直接查 ComfyUI 真实执行历史里文本编码节点收到的字符串，与传入原句做逐字符 == 比对。
只打印测试哨兵文本与布尔结果，不读取也不打印用户私有提示词。
"""
import json
import time
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8000"
COMFY = "http://127.0.0.1:8188"
OUT_JSON = Path(r"D:\ZaoXiang\docs\pose-raw-verbatim-verify.json")


def http_json(method, url, payload=None, timeout=30):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def collect_text_inputs(node_graph):
    """收集工作流里所有文本编码节点的字符串输入（CLIPTextEncode.text / TextEncodeMOSSImageEdit.prompt）"""
    found = []
    for nid, node in node_graph.items():
        ct = str(node.get("class_type") or "")
        if "TextEncode" not in ct and "CLIPText" not in ct:
            continue
        for k, v in (node.get("inputs") or {}).items():
            if isinstance(v, str) and k in ("text", "prompt"):
                found.append({"nid": str(nid), "class_type": ct, "key": k, "text": v})
    return found


def main():
    t0 = time.time()
    # 取老大主页当前选中的 LoRA 名（只取名字，不打印其它私有字段）
    mode = http_json("GET", BASE + "/api/mode")
    lora_names = []
    for l in (mode.get("loras") or []):
        if isinstance(l, dict) and l.get("name"):
            lora_names.append(l["name"])
        elif isinstance(l, str):
            lora_names.append(l)
    print("loras count from mode:", len(lora_names))

    # 两个白模 stage 到 ComfyUI input
    st_low = http_json("POST", BASE + "/api/pose_gallery/stage", {"id": "full_single_P018_low"})
    st_front = http_json("POST", BASE + "/api/pose_gallery/stage", {"id": "full_single_P018_front"})
    print("staged ok:", bool(st_low.get("name")), bool(st_front.get("name")))

    # 手摆单人站立 18 关节点（COCO/OpenPose-18 归一化坐标，y 向下）
    pts = [
        [0.50, 0.12], [0.50, 0.22],
        [0.40, 0.23], [0.36, 0.36], [0.33, 0.49],
        [0.60, 0.23], [0.64, 0.36], [0.67, 0.49],
        [0.44, 0.46], [0.43, 0.65], [0.42, 0.85],
        [0.56, 0.46], [0.57, 0.65], [0.58, 0.85],
        [0.48, 0.10], [0.52, 0.10], [0.45, 0.11], [0.55, 0.11],
    ]

    cases = [
        {
            "key": "V1_gallery_depth_denial_words",
            "desc": "图库深度链（故意写“不要壮/不要细腰”等旧版误判句）",
            "req": {
                "source_image": st_low["name"],
                "pose_method": "depth",
                "prompt": "年轻女性，不要像健美运动员那样壮，不要细腰，全裸，裸体，MARKRAW_D1",
                "negative": "MARKNEG_D1, lowres, bad anatomy",
                "width": 1024, "height": 1360, "count": 1, "seed": 20261277,
                "loras": lora_names,
            },
        },
        {
            "key": "V2_upload_skel_legacy_extra_field",
            "desc": "骨架锁形分支 + 模拟旧缓存页面多传 enhance_intent=true",
            "req": {
                "source_image": st_front["name"],
                "pose_method": "skel",
                "enhance_intent": True,
                "prompt": "年轻女性，肌肉线条明显，穿着运动背心，MARKRAW_D2",
                "negative": "MARKNEG_D2, lowres",
                "width": 1024, "height": 1360, "count": 1, "seed": 20261278,
                "loras": lora_names,
            },
        },
        {
            "key": "V3_hand_skeleton",
            "desc": "手摆骨架分支（故意带体型词）",
            "req": {
                "points": pts,
                "pose_method": "skel",
                "prompt": "年轻女性，丰满体型，窄腰，裸体，MARKRAW_D3",
                "negative": "MARKNEG_D3, lowres",
                "width": 1024, "height": 1360, "count": 1, "seed": 20261279,
                "loras": lora_names,
            },
        },
    ]

    results = []
    for c in cases:
        cs = time.time()
        r = http_json("POST", BASE + "/api/pose_gen", c["req"], timeout=60)
        tid = r["task_id"]
        notes = r.get("notes") or []
        actual_method = r.get("pose_method")
        p_exact = c["req"]["prompt"].strip()
        n_exact = c["req"]["negative"]
        status = "running"
        tinfo = {}
        for _ in range(400):
            time.sleep(1.5)
            tinfo = http_json("GET", f"{BASE}/api/task/{tid}", timeout=15)
            status = tinfo.get("status")
            if status in ("done", "error", "timeout", "cancelled"):
                break

        pids = [ch["pid"] for ch in (tinfo.get("children") or []) if ch.get("pid")]
        pos_matches, neg_matches = [], []
        text_counts = []
        for pid in pids:
            h = http_json("GET", f"{COMFY}/history/{pid}", timeout=20)
            entry = h.get(pid) or {}
            pr = entry.get("prompt")
            graph = pr[2] if isinstance(pr, list) and len(pr) >= 3 else {}
            tlist = collect_text_inputs(graph)
            texts = [x["text"] for x in tlist]
            text_counts.append(len(texts))
            pos_matches.append(p_exact in texts)
            neg_matches.append(n_exact in texts)

        img_rows = tinfo.get("images") or []
        db_matches = []
        db_ids = []
        for im in img_rows:
            iid = im.get("id")
            db_ids.append(iid)
            # 用只读 URI 查 sqlite，避免锁库
            import sqlite3
            con = sqlite3.connect("file:D:/ZaoXiang/gallery/portal.db?mode=ro", uri=True)
            row = con.execute("SELECT prompt FROM images WHERE id=?", (iid,)).fetchone()
            con.close()
            db_matches.append(bool(row and row[0] == p_exact))

        rec = {
            "key": c["key"], "desc": c["desc"], "task_id": tid,
            "requested_method": c["req"]["pose_method"], "actual_method": actual_method,
            "status": status, "prompt_ids": pids, "gallery_ids": db_ids,
            "text_nodes_per_wf": text_counts,
            "pos_exact_in_comfy": pos_matches, "neg_exact_in_comfy": neg_matches,
            "db_prompt_exact": db_matches, "notes": notes,
            "elapsed_s": round(time.time() - cs, 1),
        }
        rec["all_pass"] = (
            status == "done" and len(pids) >= 1 and len(pos_matches) == len(pids)
            and all(pos_matches) and all(neg_matches) and bool(db_matches)
            and all(db_matches)
        )
        results.append(rec)
        print(json.dumps({k: v for k, v in rec.items() if k != "notes"}, ensure_ascii=False))
        print("  notes count:", len(notes))

    out = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total_elapsed_s": round(time.time() - t0, 1),
        "all_pass": all(r["all_pass"] for r in results),
        "results": results,
    }
    OUT_JSON.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("ALL_PASS =", out["all_pass"], "total_s =", out["total_elapsed_s"])


if __name__ == "__main__":
    main()
