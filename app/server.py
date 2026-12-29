"""造相门户后端 - FastAPI 中间层，连接门户前端与 ComfyUI"""
import re
import asyncio
import os, json, math, time, sqlite3, threading, shutil, secrets, uuid, requests, base64, concurrent.futures
from requests.adapters import HTTPAdapter
import websockets
from pathlib import Path
from fastapi import FastAPI, BackgroundTasks, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.middleware.gzip import GZipMiddleware
from pydantic import BaseModel
from typing import Optional, List

# ===== 配置 =====
COMFYUI = "http://127.0.0.1:8188"
COMFY_WS = "ws://127.0.0.1:8188/ws"
PORTAL_CLIENT_ID = "zx-portal"
COMFY_WS_EVENTS = "ws://127.0.0.1:8188/ws?clientId=" + PORTAL_CLIENT_ID
# 复用本机 ComfyUI HTTP 长连接池：避免每次提交/轮询都新建并销毁 TCP 连接。
# 仅用于访问 127.0.0.1，关闭系统代理环境探测减少每次请求开销。
HTTP = requests.Session()
HTTP.trust_env = False
_HTTP_ADAPTER = HTTPAdapter(pool_connections=8, pool_maxsize=32, max_retries=0)
HTTP.mount("http://", _HTTP_ADAPTER)
HTTP.mount("https://", _HTTP_ADAPTER)
APP_DIR = Path(__file__).parent
BASE_DIR = APP_DIR.parent
# 图库（图片 + portal.db）统一放在外部文件夹 gallery
OUTPUT_DIR = BASE_DIR / "gallery"
DB_PATH = OUTPUT_DIR / "portal.db"
FRONTEND_DIR = APP_DIR
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
# 缩略图目录（P6）：手机网格用小图，省流量；和原图一样放在 gallery 下
THUMB_DIR = OUTPUT_DIR / "_thumbs"
# 图片编辑：img2img 的源图必须先落在 ComfyUI 的 input 目录（LoadImage 只认这里），
# 提交时复制一份唯一命名的临时副本，出图后立刻删除，不在 ComfyUI 目录留垃圾。
# ComfyUI 根目录：优先用启动器传入的环境变量 ZX_COMFY_ROOT（自动探测本机路径），回退默认 D 盘便携目录
COMFY_ROOT = Path(os.environ.get("ZX_COMFY_ROOT") or r"D:\ComfyUI_windows_portable")
COMFY_INPUT = COMFY_ROOT / "ComfyUI" / "input"
try:
    COMFY_INPUT.mkdir(parents=True, exist_ok=True)
except Exception:
    pass
# 默认主模型目录（保留本项目 models 目录兼容原有用法）与 ComfyUI 原生模型目录合并扫描
MODEL_DIR = BASE_DIR / "models" / "diffusion_models"
LORA_DIR = BASE_DIR / "models" / "loras"
LOCAL_PATHS_FILE = APP_DIR / "local_paths.json"
CUSTOM_MODELS_FILE = APP_DIR / "custom_models.json"


def _load_local_path_lists() -> tuple:
    """读取可选的 app/local_paths.json（本地私有文件不入库）：extra_model_dirs / extra_lora_dirs 支持用户放其他盘的模型目录。"""
    try:
        import json
        if LOCAL_PATHS_FILE.is_file():
            data = json.loads(LOCAL_PATHS_FILE.read_text(encoding="utf-8"))
            em = [Path(str(x)) for x in (data.get("extra_model_dirs") or []) if str(x).strip()]
            el = [Path(str(x)) for x in (data.get("extra_lora_dirs") or []) if str(x).strip()]
            return em, el
    except Exception:
        pass
    return [], []


def _uniq_dirs(dirs) -> list:
    out, seen = [], set()
    for d in dirs:
        key = str(d).rstrip("\\/").lower()
        if key not in seen:
            seen.add(key)
            out.append(Path(d))
    return out


_extra_md, _extra_ld = _load_local_path_lists()
MODEL_DIRS = _uniq_dirs([MODEL_DIR, COMFY_ROOT / "ComfyUI" / "models" / "diffusion_models"] + list(_extra_md))
LORA_DIRS = _uniq_dirs([LORA_DIR, COMFY_ROOT / "ComfyUI" / "models" / "loras"] + list(_extra_ld))


def _safe_rel_path(filename) -> str:
    """规范化相对路径（支持子目录），过滤 .. 与盘符防目录穿越。"""
    raw = str(filename or "").replace("/", os.sep).replace("\\", os.sep).strip("/\\")
    parts = [x for x in raw.split(os.sep) if x and x not in (".", "..")]
    if not parts:
        return ""
    return os.sep.join(parts)


def _find_in_dirs(dirs, filename) -> Path | None:
    """在多个候选目录里找文件（支持子目录相对路径如 'group/a.safetensors'）。"""
    rel = _safe_rel_path(filename)
    if not rel:
        return None
    for d in dirs:
        try:
            p = d / rel
            if p.is_file():
                return p
        except Exception:
            pass
    return None


def lora_exists(name) -> bool:
    return _find_in_dirs(LORA_DIRS, name) is not None


def find_model_file(name) -> Path | None:
    return _find_in_dirs(MODEL_DIRS, name)
# 默认底模：Z-Image 架构已按主人要求整体移除，默认落到 MOSS-Image
DEFAULT_UNET = "moss_image_sft_int8_convrot.safetensors"
# 门户设置落盘，避免重启后模式/步数/底模被重置
SETTINGS_PATH = APP_DIR / "settings.json"
# 局域网访问码：本机（127.0.0.1）免码，其它设备调 /api/ 需带 X-Portal-Token（或 ?token=）。
# 首次启动自动生成并落盘 .portal_token（该文件被 guard_static 挡住，不会经 HTTP 暴露）。
PORTAL_TOKEN_PATH = APP_DIR / ".portal_token"

def _load_portal_token():
    import secrets
    try:
        t = PORTAL_TOKEN_PATH.read_text(encoding="utf-8").strip()
        if t:
            return t
    except Exception:
        pass
    t = secrets.token_hex(16)
    try:
        PORTAL_TOKEN_PATH.write_text(t, encoding="utf-8")
    except Exception:
        pass
    return t

PORTAL_TOKEN = _load_portal_token()
# 局域网访问码总开关：False = 完全关闭鉴权（手机/其他设备直连不再弹码）。
# 打开鉴权改回 True 即可，端口不变、前端无需改动。
AUTH_ENABLED = False

app = FastAPI(title="造相门户")


from fastapi.exceptions import RequestValidationError as _ReqValErr
from fastapi.responses import JSONResponse as _JSONResp


@app.exception_handler(_ReqValErr)
async def _handle_req_val_err(request, exc):
    errs = []
    for e in exc.errors():
        d = {k: v for k, v in e.items() if k != "ctx"}
        if isinstance(d.get("input"), (bytes, bytearray)):
            d["input"] = f"<binary {len(d['input'])} bytes>"
        errs.append(d)
    return _JSONResp(status_code=422, content={"detail": errs})

# HTML/JSON 超过 1KB 自动 gzip：实测首页传输从 143KB 降到 41KB，不引入任何新依赖。
app.add_middleware(GZipMiddleware, minimum_size=1024)

@app.middleware("http")
async def no_cache_images(request, call_next):
    """图片一律不缓存：ComfyUI 输出文件名会重复，缓存会导致新图显示成旧图。
    首页也不缓存：前端改动后手机/电脑刷新即取新版，避免看到旧界面。"""
    response = await call_next(request)
    if request.url.path.startswith("/images/") or request.url.path in ("/", "/index.html"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    elif request.url.path.startswith("/thumbs/") or request.url.path == "/assets/rose-muse.webp":
        # 缩略图带源文件 mtime；装饰素材带显式 ?v= 版本号，同名更新会换 URL。
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return response

@app.middleware("http")
async def guard_static(request, call_next):
    """静态目录白名单：app 整目录挂载会暴露 server.py / settings.json / pydeps / 日志，
    /images 挂载会暴露 gallery/portal.db（含全部提示词与 seed）。只放行前端页与图片扩展名。"""
    p = request.url.path
    if p.startswith("/images/") or p.startswith("/thumbs/"):
        if not p.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif")):
            return JSONResponse({"detail": "not found"}, status_code=404)
    elif not (p.startswith("/api/") or p.startswith("/ws/")):
        if p not in ("/", "/index.html", "/pose.html", "/assets/rose-muse.webp"):
            return JSONResponse({"detail": "not found"}, status_code=404)
    return await call_next(request)

@app.middleware("http")
async def auth_guard(request, call_next):
    """局域网鉴权：非本机设备调 /api/ 必须带访问码；GET /api/mode 公开（前端引导需要）。
    本机回环免码，保证桌面与本地脚本不受影响。AUTH_ENABLED=False 时整段直通。"""
    if not AUTH_ENABLED:
        return await call_next(request)
    p = request.url.path
    if p.startswith("/api/"):
        public = (request.method == "GET" and p == "/api/mode")
        host = request.client.host if request.client else ""
        local = host in ("127.0.0.1", "::1", "localhost")
        if not public and not local:
            tok = request.headers.get("X-Portal-Token") or request.query_params.get("token")
            if tok != PORTAL_TOKEN:
                return JSONResponse({"detail": "需要门户访问码"}, status_code=401)
    elif p.startswith("/images/") or p.startswith("/thumbs/"):
        # 直链图片/缩略图：img 标签带不了 header，用 ?token=；本机免码
        host = request.client.host if request.client else ""
        local = host in ("127.0.0.1", "::1", "localhost")
        if not local and request.query_params.get("token") != PORTAL_TOKEN:
            return JSONResponse({"detail": "需要门户访问码"}, status_code=401)
    return await call_next(request)

# ===== 数据库 =====
def init_db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    c = conn.cursor()
    # WAL：读与写并发不互锁（轮询线程写 + 请求读/写同时发生）；timeout 兜底忙等
    c.execute("PRAGMA journal_mode=WAL")
    c.execute('''CREATE TABLE IF NOT EXISTS images (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        filename TEXT UNIQUE,
        prompt TEXT,
        seed INTEGER,
        liked INTEGER DEFAULT 0,
        created_at REAL
    )''')
    # seed_offset：这张图作为「续跑基准」时已经往后推进过多少张种子。
    # 没有它，同一张喜欢图连点两次续跑会拿到同一起点，出两批一模一样的图（已实测）。
    cols = [r[1] for r in c.execute("PRAGMA table_info(images)")]
    if "seed_offset" not in cols:
        c.execute("ALTER TABLE images ADD COLUMN seed_offset INTEGER DEFAULT 0")
    # round：这张图属于项目第几轮，方便在图库卡片上识别（0 = 早期无轮次记录的图）
    if "round" not in cols:
        c.execute("ALTER TABLE images ADD COLUMN round INTEGER DEFAULT 0")
    # steps：这张图实际用的采样步数，卡片要显示真实值（不能拿当前设置冒充）
    if "steps" not in cols:
        c.execute("ALTER TABLE images ADD COLUMN steps INTEGER DEFAULT 0")
    # arch：这张图由哪个架构生成（qwen/moss；早期 Z-Image 图记为 zimage），灯箱按「图片自己的架构」决定是否显示编辑按钮，
    # 而不是按当前选中的架构——否则切到 Qwen 后 MOSS 图片也会冒出编辑按钮
    if "arch" not in cols:
        c.execute("ALTER TABLE images ADD COLUMN arch TEXT DEFAULT ''")
    # P1 透明底校验：真透明像素占比，前端据此显示棋盘格/透明徽标
    if "alpha_ratio" not in cols:
        c.execute("ALTER TABLE images ADD COLUMN alpha_ratio REAL DEFAULT 0")
    conn.commit()
    conn.close()

def db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn

init_db()

# ===== 工作流模板（已验证正确参数） =====
# 底模中文名 + 一句话定位。这是白名单：只有登记在此的底模才会被门户认可，
# 因为每种底模必须对应自己的架构工作流，选到未登记的会直接报错。
MOSS_UNET_SFT = "moss_image_sft_int8_convrot.safetensors"
MOSS_UNET_BASE = "moss_image_base_int8_convrot.safetensors"
# 社区微调整模（同 MOSS Image int8_convrot 格式、同 TE/VAE）：
# Dirty V3（Civitai 3015644）与 SNOFS 1.1a SFT（Civitai 3057904）
DM_UNET_V3 = "Dirty-MossV3-CONVROT8.safetensors"
SNOFS_UNET = "snofsMossV1_1a_SFT_int8_convrot.safetensors"

# ===== 第二条架构：MiniMax H3-Image =====
# 33B dense DiT，官方版蒸馏到 6 步、CFG 固定 1（没有负向引导），文生图与"带参考图的改图"同一个权重。
# 官方 int8 权重 19.54G；另有 FineView 欢视 v2 社区微调（Civitai 3045885），同架构同 TE/VAE，默认 8 步 / shift_video=5。
H3_UNET = "minimax_h3_image_pruned_int8_convrot.safetensors"
FINEVIEW_UNET = "FineView-MMh3image-v2-int8-pruned-Comfy.safetensors"
H3_UNETS = {H3_UNET, FINEVIEW_UNET}
H3_TEXT_ENCODER = "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"
H3_VAE = "minimax_h3_image_vae_fp16.safetensors"
H3_STEPS = 6
H3_CFG = 1.0
H3_SAMPLER = "euler"
H3_SCHEDULER = "simple"
H3_SAMPLING = {"sampler": H3_SAMPLER, "cfg": H3_CFG, "steps": (H3_STEPS,), "default": H3_STEPS,
               "range": (H3_STEPS, H3_STEPS)}
# 参考图上限：官方 16 张，提示词里用 <Picture 1>…<Picture 16> 点名
H3_MAX_REFS = 16
H3_CANVAS_MULT = 32          # H3 的宽高必须 32 的倍数

# ===== 整合工作流资产与参数（caps 按文件/节点就位动态开关） =====
H3_CHAR_SWAP_LORA = "h3_image_character_swap_v1.safetensors"
H3_PDMD_LORA = "minimax_h3_pdmd_2nfe_comfyui.safetensors"
DA2_CKPT_NAME = "depth_anything_v2_vitb.pth"
AUX_CKPTS_DIR = Path(r"D:\ComfyUI_windows_portable\ComfyUI\custom_nodes\comfyui_controlnet_aux\ckpts")
DA2_CKPT_PATH = AUX_CKPTS_DIR / "depth-anything" / "Depth-Anything-V2-Base" / DA2_CKPT_NAME
DWPOSE_BBOX_CKPT = "yolox_l.onnx"
DWPOSE_POSE_CKPT = "dw-ll_ucoco_384.onnx"
DWPOSE_BBOX_PATH = AUX_CKPTS_DIR / "yzd-v" / "DWPose" / DWPOSE_BBOX_CKPT
DWPOSE_POSE_PATH = AUX_CKPTS_DIR / "yzd-v" / "DWPose" / DWPOSE_POSE_CKPT
POSE_GALLERY_DIR = BASE_DIR / "assets" / "pose_gallery"
MOSS_FUSION_PRESETS = ("Base-preserve", "Balanced", "SFT-detail")
# 内部专用 LoRA：由对应模式自动挂载，绝不混入用户手动勾选列表或内容 LoRA 候选
INTERNAL_LORAS = {H3_CHAR_SWAP_LORA, H3_PDMD_LORA}
H3_CHAR_SWAP_DEFAULT = ("Swap the person in <Picture 1> with the character in <Picture 2>, "
                        "keep the scene, framing, lighting and the target's pose.")
H3_REFINE_BASE = ("Re-render and sharpen as if the photo were taken with a 50 mm lens. "
                  "Remove noise and compression artifacts. Improve skin, hair, eye and fabric detail "
                  "while keeping pose, identity, and colors.")
H3_INPAINT_DEFAULT = ("Fill the masked area naturally to blend with the surrounding scene, lighting, "
                      "perspective and texture, keeping everything outside the mask unchanged.")

UNET_META = {
    MOSS_UNET_SFT: ("MOSS-Image 5B SFT",
                    "5B 单流 DiT，中英文字体渲染与排版最强，25 步 / er_sde / cfg2.5；"
                    "偏设计稿与带字画面；裸 SFT 不吃参考图，改图走「编辑」专线"),
    MOSS_UNET_BASE: ("MOSS-Image 5B Base",
                     "未做 CFG 蒸馏的基座，官方口径 euler / cfg3 / 50 步；"
                     "社区 LoRA 多以它为训练起点，写实类 LoRA 通常更贴，速度比 SFT 慢"),
    DM_UNET_V3: ("Dirty-Moss V3（融合·自然写实）",
                 "Dirty 融合线 V3：融合 V1 的多样性/提示词响应与 V2 的自然写实摄影感，"
                 "强化体型多样性、细节与外部 LoRA 兼容性。作者推荐 1152×1440、25 步、CFG 2.5、"
                 "er_sde/simple、shift 5（MOSS 原生默认就是 5，无需额外节点）。"
                 "作者建议先裸模试效果，再少量叠 LoRA；控制与深度锁形附件可用，骨架/手摆专线固定用 SFT。"),
    SNOFS_UNET: ("SNOFS 1.1a SFT（自然语言·写实人体）",
                 "SNOFS 1.1a 正式 SFT 版：在 Base 上全量微调后再叠低秩 SFT，"
                 "用自然语言完整句子训练（写完整句子，别写标签碎片），对人体与写实动作理解强。"
                 "作者推荐 2MP 及以上分辨率、er_sde/simple；门户起步口径 CFG 2.5、25 步，负向词有效。"
                 "骨架/手摆骨架专线固定用 SFT，深度锁形与改图/控制跟随当前底模。"),
    H3_UNET: ("MiniMax H3-Image 33B（int8）",
              "33B 单流 DiT 的 int8 版本，权重 19.54GB，画质优先；原生约 16MP 直出；"
              "6 步 / CFG 1 / euler，没有负向词；同一个权重吃参考图（最多 16 张，提示词用 &lt;Picture 1&gt; 点名）就能改图与多图融合"),
    FINEVIEW_UNET: ("FineView 欢视 v2（H3 高清微调）",
                    "红潮 FineView 欢视 2.0：H3-Image 社区微调，优化 4MP 高速出图画质同时保留 16MP 能力；"
                    "反蒸馏去掉过度锐化，材质更自然。作者口径 CFG 1 / 8 步 / shift video=5（门户已自动挂 shift=5 节点）。"
                    "同样支持 H3 参考图改图、角色替换、局部重绘与 H3 LoRA；因已反蒸馏，不叠 pDMD 极速2步（自动收起该开关）。"),
}

# ===== 架构识别 =====
# 同架构（MOSS 系 / H3 系）内所有底模共用各自的 TE/VAE 与工作流骨架，采样口径按 UNET_SAMPLING 逐底模配置。
MOSS_ARCH_UNETS = {MOSS_UNET_SFT, MOSS_UNET_BASE, DM_UNET_V3, SNOFS_UNET}
# 下拉与模型卡片展示顺序（同架构内按此排；未落盘完成的白名单文件不会上架，落盘后自动出现在对应位置）
UNET_ORDER = (MOSS_UNET_SFT, MOSS_UNET_BASE, DM_UNET_V3, SNOFS_UNET, H3_UNET, FINEVIEW_UNET)
MOSS_TEXT_ENCODER = "qwen3.5_9b_w4a8_gptq.safetensors"
MOSS_VAE = "flux2-vae_small.safetensors"
# 每个底模的采样口径（sampler / cfg / 参考档位 steps / 官方或作者推荐默认步数 default / 滑块可调范围 range；
# range 内允许任意整数步，range[0]==range[1] 表示固定步数不显示滑块；H3 可带 shift_video 与 supports_speed）
UNET_SAMPLING = {
    # OpenMOSS 官方模型卡 Sampling settings：MOSS-Image-SFT 与 Base 均推荐 Steps=50
    MOSS_UNET_SFT: {"sampler": "er_sde", "cfg": 2.5, "steps": (15, 25, 50), "default": 50, "range": (10, 80)},
    MOSS_UNET_BASE: {"sampler": "euler", "cfg": 3.0, "steps": (25, 35, 50), "default": 50, "range": (10, 80)},
    # Dirty-Moss V3 作者 Civitai 说明：My current preferred settings Steps: 25, CFG 2.5
    DM_UNET_V3: {"sampler": "er_sde", "cfg": 2.5, "steps": (15, 25, 50), "default": 25, "range": (10, 80)},
    # SNOFS 1.1a SFT：版本页推荐 er_sde/simple + ≥2MP；作者官方示例图内嵌 ComfyUI 工作流 steps=50
    SNOFS_UNET: {"sampler": "er_sde", "cfg": 2.5, "steps": (25, 50), "default": 50, "range": (10, 80)},
    # H3 系：CFG 固定 1；原生默认 shift=12，FineView 作者指定 shift_video=5，仅给它挂 SigmaShift 节点
    H3_UNET: H3_SAMPLING,
    FINEVIEW_UNET: {"sampler": "euler", "cfg": 1.0, "steps": (6, 8), "default": 8, "range": (4, 12),
                    "shift_video": 5.0, "supports_speed": False},
}
# 架构 → 底模集合：判断当前底模属于哪条架构，前端拿到的 arch/caps 全从这里推导
ARCH_UNETS = {"moss": set(MOSS_ARCH_UNETS), "h3image": set(H3_UNETS)}
MOSS_SCHEDULER = "simple"
# SLG（跳层引导）：官方 MOSS 模板层号 22，作用于单流 DiT 的 single_layers
MOSS_SLG_LAYER = "22"
MOSS_SLG_SCALE = 3.0
MOSS_SLG_START = 0.01
MOSS_SLG_END = 0.15

# ===== 官方附件（编辑 / 控制）=====
# 编辑 LoRA：一句话改颜色/服装/背景，保持人物与构图
EDIT_LORA = "moss_image_edit_lora_rank_64_bf16.safetensors"
# 控制适配器：颜色分区 + 深度图，走 LoRA loader 挂载
CONTROL_LORA = "moss_image_color_depth_control.safetensors"
# MoGe 几何估计器：从一张普通图估深度图（ComfyUI 原生集成，权重在 geometry_estimation 分类）
MOGE_DIR = Path(r"D:\ComfyUI_windows_portable\ComfyUI\models\geometry_estimation")
MOGE_FILE = "moge_3_vitg_fp16.safetensors"
# 编辑 LoRA 的训练格式：ai-toolkit / ai-toolkit (kv_cache off) / Moss-Image-Edit
EDIT_FORMATS = ("Moss-Image-Edit", "ai-toolkit", "ai-toolkit (kv_cache off)")
EDIT_FORMAT_DEFAULT = "Moss-Image-Edit"
# 编辑专线的 CFG：官方口径 4.0（低于 4.0 会凭空加物件，实测 2.5 会给人物加眼镜）。
# 文生图仍走各底模自己的 sampling cfg（SFT 2.5），两条工作流互不影响。
EDIT_CFG = 4.0
# 编辑专线参考图槽数：TextEncodeMOSSImageEdit 的 images 是 autogrow 前缀槽，
# 官方支持 1–4 张，多图要在指令里点名 image 0 / image 1（对应用户眼里的第 1、2 张）。
EDIT_REF_MAX = 4
# 编辑专线可叠的内容 LoRA 数量上限（叠了会削弱「保原姿势」，默认不挂）
EDIT_CONTENT_LORA_MAX = 2

# ===== 姿势（骨架）控制 =====
# thedeoxen/MOSS-Image-pose-control-lora：rank64 的「编辑式」控制 LoRA，
# 骨架图当参考图喂进 TextEncodeMOSSImageEdit，edit_format 用 ai-toolkit。
POSE_LORA = "moss_image_sft_pose_control_lora.safetensors"
POSE_CFG = 4.0          # 官方明确要求 4.0，低于 4.0 会凭空加配件
POSE_STEPS = 30
POSE_SAMPLER = "euler"
POSE_SCHEDULER = "simple"
POSE_DEFAULT_NEGATIVE = "worst quality, bad anatomy, watermark, jpeg artifact"
# COCO-18 关键点顺序（DWPose body 输出）
POSE_JOINTS = ["nose", "neck",
               "r_shoulder", "r_elbow", "r_wrist",
               "l_shoulder", "l_elbow", "l_wrist",
               "r_hip", "r_knee", "r_ankle",
               "l_hip", "l_knee", "l_ankle",
               "r_eye", "l_eye", "r_ear", "l_ear"]
# 肢体连线与配色：照抄 comfyui_controlnet_aux 的 draw_bodypose
POSE_LIMBS = [[2, 3], [2, 6], [3, 4], [4, 5],
              [6, 7], [7, 8], [2, 9], [9, 10],
              [10, 11], [2, 12], [12, 13], [13, 14],
              [2, 1], [1, 15], [15, 17], [1, 16],
              [16, 18]]
POSE_COLORS = [[255, 0, 0], [255, 85, 0], [255, 170, 0], [255, 255, 0],
               [170, 255, 0], [85, 255, 0], [0, 255, 0],
               [0, 255, 85], [0, 255, 170], [0, 255, 255], [0, 170, 255],
               [0, 85, 255], [0, 0, 255], [85, 0, 255],
               [170, 0, 255], [255, 0, 255], [255, 0, 170], [255, 0, 85]]
# 推荐预设库：单人/双人 × SFW/NSFW 推荐清单（数据外置，加姿势只改 JSON）
POSE_PRESETS_FILE = APP_DIR / "pose_presets.json"
POSE_MAX_BODIES = 2           # 单人/双人；三人以上的交互还没设计
POSE_CONTENT_LORA_MAX = 4     # 允许跟随用户勾选的最多 4 颗内容 LoRA（强度尊重用户面板设定）
POSE_SKEL_IMG_STRENGTH = 1.0  # 骨架参考图注意力占比：对齐姿势 LoRA 作者官方默认 1.0（实测锁形准且不遮挡裸词）

# 默认负向只留质量词。nsfw 已移除：MOSS cfg2.5 负向真实参与引导，nsfw 会把画面往
# 远离成人内容推，与 BetterNudes / MysticXXX 等内容 LoRA 方向对冲（自我抑制）。
# 官方 Python API 负向本为空，质量词只是可选参考；用户自填负向优先（见 build_moss_workflow）。
MOSS_DEFAULT_NEGATIVE = "worst quality, bad anatomy, watermark, jpeg artifact"
NEGATIVE_MAX_LEN = 500  # 负面提示词长度上限，防止误粘贴长文本
# 步数说明文案：唯一事实来源在后端，前端不再写死采样口径
STEP_NOTES = {
    MOSS_UNET_SFT:
        "MOSS-Image 5B（SFT）官方模型卡推荐 <b>50 步</b>（已设为默认），门户用 er_sde/simple、<b>cfg 2.5</b>，负向词参与引导。<br>"
        "滑块可在 <b>10~80 步</b>自由调：15~25 步快速试构图，50 步官方标准；点右侧「推荐 50 步」一键回官方默认。<br>"
        "默认开 SLG 跳层引导（layer 22），细节更实；画布宽高须为 16 的倍数、0.25~4 MP。",
    MOSS_UNET_BASE:
        "MOSS-Image 5B（Base）无 CFG 蒸馏，官方推荐 <b>≥50 步</b>（默认 <b>50 步</b>），euler/simple、<b>cfg 3</b>。<br>"
        "滑块范围 <b>10~80 步</b>：步数太低容易细节不足，建议 50 步以上出图；切底模自动回到 50 步。<br>"
        "社区 LoRA 多以 Base 为训练起点，写实类更贴；同样默认开 SLG。",
    DM_UNET_V3:
        "Dirty-Moss V3 作者口径 <b>er_sde/simple、CFG 2.5、25 步、shift 5</b>（MOSS 原生 shift 就是 5），负向词有效，默认已设为 <b>25 步</b>。<br>"
        "滑块范围 <b>10~80 步</b>：往左拖更快出草稿，往右拖到 50 步精修细节，点「推荐 25 步」一键回作者推荐。<br>"
        "尺寸首选 <b>1152×1440（4:5 档）</b>，其它 1~4MP 也可；作者建议先裸模试提示词与光线，LoRA 少量叠加。",
    SNOFS_UNET:
        "SNOFS 1.1a SFT 作者示例工作流实测 <b>50 步 + er_sde</b>，门户默认 <b>50 步</b>（滑块可调 <b>10~80 步</b>），配 <b>CFG 2.5</b>、simple 调度，负向词有效。<br>"
        "作者推荐 <b>er_sde/simple + 2MP 或更高分辨率</b>（尺寸下拉已备好 2MP+ 高清档）。<br>"
        "提示词请写<b>完整自然语言句子</b>（作者按完整句子训练，不要拆成 tag 碎片）；「深度锁形」跟随当前底模，「骨架锁形/手摆骨架」固定用 SFT。",
    H3_UNET:
        "MiniMax H3-Image int8 固定 <b>6 步 / CFG 1 / euler / simple</b>（步数固定故不显示滑块），没有负向词。"
        "权重 19.54GB，画质优先；24GB 卡上 4MP 更稳，16MP 显存余量很小。<br>"
        "宽高必须 32 的倍数；带参考图时在提示词里用 <b>&lt;Picture 1&gt;</b> 按序号点名，最多 16 张。<br>"
        "可挂 H3-Image 模型侧 LoRA；默认 dynamic VRAM 下 LoRA 强度约掉 15%，"
        "要补偿可把权重乘 1.15；勾「极速 2 步」可开 pDMD 快速预览（仅纯文生图）。",
    FINEVIEW_UNET:
        "FineView 欢视 v2 作者口径 <b>8 步 / CFG 1 / euler / simple / shift video=5</b>（已自动挂 shift=5 节点，无需手调），无负向词。<br>"
        "滑块范围 <b>4~12 步</b>，默认停在作者推荐 <b>8 步</b>（向左可到 6 步更快试构图，点「推荐 8 步」一键返回）；作者专门优化 <b>4MP</b> 高速出图，同时保留 16MP 高像素档。<br>"
        "支持参考图改图、角色替换、精修放大、局部重绘和全部 H3 LoRA（如 Real Pussy 3.0、Amateur Nudes H3）。"
        "已反蒸馏掉过度锐化，故不开放 pDMD「极速2步」，避免画质打架。",
}

def step_note(name: str = None) -> str:
    """当前底模的步数/采样说明（前端直接展示，唯一事实来源在后端）"""
    return STEP_NOTES.get(name or unet_name(), "")
# 随机性强度五档（flow 模型正确实现）：
# 旧版 ZaoXiang NoiseScale 把初始噪声乘 0.5 却从 sigma=1 起步，分布外输入导致 Base(euler) 出灰图，已弃用。
# 现在：calm/steady 用 BasicScheduler denoise 截断起始 sigma（模型时间步 t 与噪声强度严格匹配，不灰、锁构图）；
# wild/extreme 保持满噪声 denoise=1，改用随机 SDE(er_sde) 并在安全范围放松 CFG（每步注入随机性，变化更大）。
RANDOMNESS_OPTIONS = {"calm": 0.55, "steady": 0.75, "normal": 1.0, "wild": 1.0, "extreme": 1.0}
RANDOMNESS_DEFAULT = "normal"

# ===== 架构能力表（前后端唯一事实来源）=====
# 门户两条架构：MOSS-Image（底模 + 外挂编辑 LoRA）与 MiniMax H3-Image（单权重自带改图）。
# 前端所有控件都按 caps 渲染，禁止按架构零散写 if，否则会出现「看得见但点了没反应」的假控件。
REF_MAX = 0           # MOSS 无图像输入，参考图接口整体下线（改图走编辑专线）
REF_LONG_EDGE = 1536
# 静态能力：与文件是否就位无关的部分
ARCH_CAPS_BASE = {
    "moss": {"randomness": True, "lora": True,
             # P2 SLG：官方 layer 22 跳层引导，默认开、可关
             "slg": True,
             # P3 布局：服务端拼 JSON layout prompt，无需 ComfyUI bbox 子图
             "layout": True,
             # 下面三条要等官方附件落地，arch_caps() 里按文件存在与否动态打开
             "img_edit": False, "color_depth_control": False,
             # 姿势控制：社区 pose 控制 LoRA，坐标自绘骨架（手动摆 + 预设库）
             "pose_skeleton": False,
             # 双人骨架 + 推荐分组（SFW/NSFW 推荐清单）也要等附件与预设库就位
             "pose_multi": False, "pose_recommend": False,
             "structure_fusion": False, "pose_ref": False, "mask_edit": False,
             "transparent": False, "refs": False, "ref_max": 0, "edit_instruct": False,
             "sampling_ab": False, "seed_mode": False,
             # 编辑专线的多参考图槽与内容 LoRA：跟 img_edit 一起开（等编辑 LoRA 就位）
             "edit_refs": False, "edit_ref_max": 0, "edit_lora": False,
             # 负向词是否真的参与引导（H3 是 CFG 1，负向无效，前端必须收起输入框）
             "neg_prompt": True,
             # 统一姿势抽屉与融合预设
             "pose": False, "pose_gallery": False, "pose_depth": False,
             "pose_extract_depth": False, "pose_extract_skel": False,
             "fusion": False, "speed": False, "char_swap": False, "refine": False},
    # H3-Image：没有 CFG/负向/SLG/布局/透明底；LoRA 走模型侧 LoraLoaderModelOnly，能力集中在「参考图」上
    "h3image": {"randomness": False, "lora": False, "slg": False, "layout": False,
                "img_edit": False, "color_depth_control": False,
                "pose_skeleton": False, "pose_multi": False, "pose_recommend": False,
                "structure_fusion": False, "pose_ref": False, "mask_edit": False,
                "transparent": False,
                # 参考图：同一个权重吃 1–16 张，改图/多图融合都走这条
                "refs": False, "ref_max": 0, "edit_instruct": False,
                "sampling_ab": False, "seed_mode": False,
                "edit_refs": False, "edit_ref_max": 0, "edit_lora": False,
                "neg_prompt": False,
                "pose": False, "pose_gallery": False, "pose_depth": False,
                "pose_extract_depth": False, "pose_extract_skel": False,
                "fusion": False, "speed": False, "char_swap": False, "refine": False},
}

_MERGE_NODE_CACHE = {"ts": 0.0, "ok": False}

def _merge_node_available() -> bool:
    """MOSSMergePreset 后端节点是否已在 ComfyUI 注册（30 秒缓存，插件未装/未重启时不报错）"""
    now = time.time()
    if now - _MERGE_NODE_CACHE["ts"] < 30:
        return _MERGE_NODE_CACHE["ok"]
    ok = False
    try:
        r = HTTP.get(f"{COMFYUI}/object_info/MOSSMergePreset", timeout=4)
        j = r.json() if r.status_code == 200 else {}
        ok = bool(isinstance(j, dict) and j.get("MOSSMergePreset"))
    except Exception:
        ok = False
    _MERGE_NODE_CACHE.update({"ts": now, "ok": ok})
    return ok


def _load_custom_unet_arch() -> dict:
    try:
        import json
        if CUSTOM_MODELS_FILE.is_file():
            d = json.loads(CUSTOM_MODELS_FILE.read_text(encoding="utf-8"))
            m = d.get("unet_arch") if isinstance(d, dict) else {}
            return m if isinstance(m, dict) else {}
    except Exception:
        pass
    return {}


def save_custom_unet_arch(name: str, arch: str) -> None:
    try:
        import json
        d = _load_custom_unet_arch() if False else None
    except Exception:
        pass
    data = {"unet_arch": {}}
    try:
        import json
        if CUSTOM_MODELS_FILE.is_file():
            old = json.loads(CUSTOM_MODELS_FILE.read_text(encoding="utf-8"))
            if isinstance(old, dict) and isinstance(old.get("unet_arch"), dict):
                data["unet_arch"] = old["unet_arch"]
        data["unet_arch"][name] = arch
        CUSTOM_MODELS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def arch_of_unet(name: str = None) -> str:
    """底模 → 架构。内置白名单按登记；未登记自定义底模优先读用户手动指定，其次按文件名关键词猜，默认 MOSS。"""
    key = (name if name is not None else unet_name()) or ""
    for arch, unets in ARCH_UNETS.items():
        if key in unets:
            return arch
    custom_map = _load_custom_unet_arch()
    v = str(custom_map.get(key) or "").strip().lower()
    if v in ("moss", "h3image"):
        return v
    low = key.lower()
    if any(t in low for t in ("h3", "minimax", "fineview", "hailuo")):
        return "h3image"
    return "moss"


def arch_caps() -> dict:
    """能力表：静态项 + 按附件是否就位动态开关。"""
    arch = current_arch()
    c = dict(ARCH_CAPS_BASE.get(arch) or ARCH_CAPS_BASE["moss"])
    if arch == "h3image":
        # DiT 侧只认 int8 权重：三件套齐了才真正开放参考图与出图能力
        c["refs"] = (unet_readable(unet_name())
                     and (BASE_DIR / "models" / "text_encoders" / H3_TEXT_ENCODER).is_file()
                     and (BASE_DIR / "models" / "vae" / H3_VAE).is_file())
        c["ref_max"] = int(H3_MAX_REFS) if c["refs"] else 0
        # H3 LoRA 是模型侧外挂（LoraLoaderModelOnly）；只登记了 h3image 且文件真实存在才开放，
        # 避免空列表还显示 LoRA 面板。Kook 等平台内模型没下载到本地时不会出现在这里。
        c["lora"] = any(
            (m.get("arch") == "h3image") and lora_exists(n)
            for n, m in LORA_META.items()
        )
        c["char_swap"] = bool(c["refs"] and lora_exists(H3_CHAR_SWAP_LORA))
        c["refine"] = bool(c["refs"])
        c["mask_edit"] = bool(c["refs"])
        c["speed"] = bool(c["refs"] and lora_exists(H3_PDMD_LORA)
                             and sampling_of(unet_name()).get("supports_speed", True))
        return c
    c["img_edit"] = lora_exists(EDIT_LORA)
    # 编辑专线的多图槽与内容 LoRA 都只依赖编辑 LoRA 本体，跟着 img_edit 一起开关
    c["edit_refs"] = c["img_edit"] and EDIT_REF_MAX > 1
    c["edit_ref_max"] = int(EDIT_REF_MAX) if c["edit_refs"] else 0
    c["edit_lora"] = c["img_edit"]
    c["color_depth_control"] = (lora_exists(CONTROL_LORA)
                                and (MOGE_DIR / MOGE_FILE).is_file())
    c["pose_skeleton"] = lora_exists(POSE_LORA)
    if c["pose_skeleton"]:
        c["pose_multi"] = POSE_MAX_BODIES >= 2
        c["pose_recommend"] = POSE_PRESETS_FILE.is_file()
    c["randomness"] = True
    c["pose_gallery"] = (POSE_GALLERY_DIR / "data" / "pose-zh.json").is_file()
    c["pose_depth"] = lora_exists(CONTROL_LORA) and DA2_CKPT_PATH.is_file()
    c["pose_depth_defaults"] = ({"strength": POSE_DEPTH_DEFAULT_STRENGTH, "start": POSE_DEPTH_DEFAULT_START,
                                 "end": POSE_DEPTH_DEFAULT_END} if c["pose_depth"] else None)
    c["pose_extract_depth"] = DA2_CKPT_PATH.is_file()
    c["pose_extract_skel"] = (DWPOSE_BBOX_PATH.is_file() and DWPOSE_POSE_PATH.is_file()
                              and lora_exists(POSE_LORA))
    c["pose"] = bool(c["pose_skeleton"] or c["pose_gallery"] or c["pose_depth"] or c["pose_extract_skel"])
    c["fusion"] = bool(_merge_node_available() and (_find_in_dirs(MODEL_DIRS, MOSS_UNET_BASE) is not None)
                       and (_find_in_dirs(MODEL_DIRS, MOSS_UNET_SFT) is not None))
    return c

# 尺寸表（前端只读这里，不硬编码）；MOSS 推荐 1~2MP、16 倍数；H3 必须 32 倍数，4MP 起步、16MP 为原生
SIZE_OPTIONS = {
    "moss": [[1024, 1024, "1:1"], [1024, 1360, "3:4"], [1024, 1536, "2:3"],
             [1152, 1440, "4:5 1.66MP"],
             [960, 1696, "9:16"], [1696, 960, "16:9"],
             [1408, 1408, "1:1 大"], [1152, 1728, "2:3 大"], [1728, 1152, "16:9 大"],
             [1536, 1536, "1:1 2.36MP"], [1216, 1728, "3:4 2.10MP"], [1920, 1088, "16:9 2.09MP"]],
    "h3image": [[2048, 2048, "1:1 4MP"], [1664, 2080, "4:5 3.5MP"],
                [1536, 2048, "3:4 3MP"],
                [4096, 4096, "1:1 16MP"], [3072, 4096, "3:4 12MP"],
                [4736, 3552, "4:3 16MP"],
                [3072, 5472, "9:16 16MP"], [5472, 3072, "16:9 16MP"],
                # 0×0 交给节点自己取 image_1 的尺寸（无参考图时按 2048×2048）
                [0, 0, "跟随参考图"]],
}
SIZE_MAX_MP = {"moss": 4.0, "h3image": 20.0}
SIZE_MIN_MP = {"moss": 0.25, "h3image": 0.6}


def current_arch(name: str = None) -> str:
    """当前底模属于哪条架构（MOSS / H3-Image）；arch/caps/尺寸/步数全由它推导"""
    return arch_of_unet(name)


def prefix_of(arch: str = None) -> str:
    """出图文件名前缀：图库里一眼能看出是哪个架构出的"""
    return "H3I" if (arch or current_arch()) == "h3image" else "MOSS"


def size_options_of(arch: str = None) -> list:
    """当前架构的尺寸档（前端下拉直接用它）"""
    a = arch or current_arch()
    return SIZE_OPTIONS.get(a) or SIZE_OPTIONS["moss"]


def size_max_mp(arch: str = None) -> float:
    a = arch or current_arch()
    return SIZE_MAX_MP.get(a, SIZE_MAX_MP["moss"])


def size_min_mp(arch: str = None) -> float:
    a = arch or current_arch()
    return SIZE_MIN_MP.get(a, SIZE_MIN_MP["moss"])


def unet_name() -> str:
    """当前使用的底模文件名"""
    return STATE.get("unet") or DEFAULT_UNET


def sampling_of(name: str = None) -> dict:
    """按底模返回采样口径（sampler / cfg / 步数 / 默认步数）；未登记的自定义底模按所属架构回落默认口径"""
    key = name if name is not None else unet_name()
    if key in UNET_SAMPLING:
        return UNET_SAMPLING[key]
    if arch_of_unet(key) == "h3image" and H3_UNET in UNET_SAMPLING:
        return UNET_SAMPLING[H3_UNET]
    return UNET_SAMPLING[MOSS_UNET_SFT]


def step_options(name: str = None) -> tuple:
    """兼容旧接口的参考档位；实际滑块允许 step_range 内任意整数步"""
    return sampling_of(name)["steps"]


def default_steps(name: str = None) -> int:
    """切换底模后回落的官方/作者推荐默认步数"""
    return sampling_of(name)["default"]


def step_range(name: str = None) -> tuple:
    """滑块可调步数范围 (min, max)；min==max 表示固定步数（不显示滑块）"""
    sp = sampling_of(name)
    rg = sp.get("range")
    if rg and len(rg) >= 2:
        return (int(rg[0]), int(rg[1]))
    opts = sp.get("steps") or (int(sp.get("default", 25)),)
    return (int(min(opts)), int(max(opts)))


def clamp_steps(name: str = None, steps=None) -> int:
    """把步数夹取到当前底模滑块范围内；仅非整数/None 回落推荐默认步数（不弹回固定档位）"""
    lo, hi = step_range(name)
    if steps is None:
        return int(default_steps(name))
    try:
        v = int(steps)
    except Exception:
        return int(default_steps(name))
    return max(lo, min(hi, v))


# 需要「下载完整标记」才上架的底模：分段下载中途文件大小已等于目标大小，
# 只靠 is_file 会把未下完的底模放进下拉，选中后加载残缺权重直接崩。
UNET_NEEDS_OK = {MOSS_UNET_BASE}


# 明显不属于 MOSS / H3-Image 家族的底模文件名关键词：小白若把多个模型混放在同一 ComfyUI models 目录，
# 自动忽略这些异构模型，避免出现在自定义底模列表里被误选报错。
UNSUPPORTED_UNET_KEYWORDS = (
    "flux", "sdxl", "sd_xl", "sd15", "sd_15", "sd-1", "sd_1", "sd1.5", "xl_base", "sd3", "sd3.5", "sd3_5", "z_image", "z-image", "zimage",
    "qwen_image", "qwen-image", "qwenimage", "wan2", "wanx", "lumina", "hunyuan", "kolors", "kolors",
    "stable_diffusion", "illustrious", "noobai", "pony", "chroma", "hidream", "omnigen",
)


def is_unsupported_unet_name(name: str) -> bool:
    """仅用于未登记底模的自动识别排除；若在 UNET_META 内置白名单或用户已手动指定过架构则一律尊重不拦。"""
    fn = Path(str(name or "")).name
    if fn in UNET_META:
        return False
    custom_map = _load_custom_unet_arch()
    if custom_map.get(fn) in ("moss", "h3image"):
        return False
    low = fn.lower()
    return any(k in low for k in UNSUPPORTED_UNET_KEYWORDS)


def unet_readable(name: str) -> bool:
    """底模是否可用：白名单内照旧（含 .ok 完整标记）；未登记的自定义 .safetensors 只要文件真实存在且体积完整即放行"""
    fn = Path(str(name or "")).name
    if not fn.endswith(".safetensors"):
        return False
    if is_unsupported_unet_name(fn):
        return False
    if fn in UNET_META:
        if name in UNET_NEEDS_OK:
            # 白名单分段下载标记保留在原 MODEL_DIR 判断（同时兼容 ComfyUI 目录）
            if not (_find_in_dirs(MODEL_DIRS, name) and _find_in_dirs(MODEL_DIRS, name + ".ok")):
                return False
        p = _find_in_dirs(MODEL_DIRS, name)
        return p is not None and p.is_file()
    p = find_model_file(fn)
    try:
        return p is not None and p.is_file() and p.stat().st_size > 50 * 1024 * 1024
    except Exception:
        return False


def list_unets() -> List[dict]:
    """扫描全部底模目录：已登记底模带中文说明优先排列；用户自己放进来的未登记底模也自动上架（标记 custom）。"""
    items = []
    seen = set()
    try:
        for d in MODEL_DIRS:
            if not d.is_dir():
                continue
            for p in sorted(d.glob("*.safetensors")):
                if p.name.startswith("_") or p.name in seen or not p.is_file():
                    continue
                if is_unsupported_unet_name(p.name):
                    continue  # 明确属于 Flux/SDXL/Z-Image 等其他家族的底模自动过滤，避免混在目录里误选报错
                seen.add(p.name)
                if not unet_readable(p.name):
                    continue  # 分段下载未完成（缺 .ok）或文件太小视为不完整
                meta = UNET_META.get(p.name)
                arch = arch_of_unet(p.name)
                size_gb = round(p.stat().st_size / 1073741824, 2)
                if meta:
                    label, note = meta
                    items.append({"name": p.name, "label": label, "note": note, "arch": arch, "custom": False, "size_gb": size_gb})
                else:
                    arch_label = "H3-Image" if arch == "h3image" else "MOSS"
                    note = (f"自定义底模（未内置说明），当前按【{arch_label}】管线与推荐步数运行；"
                            f"如果它属于另一种架构，点下方切换管线按钮即可。")
                    items.append({"name": p.name, "label": p.stem + "（自定义）", "note": note,
                                  "arch": arch, "custom": True, "size_gb": size_gb})
        items.sort(key=lambda it: UNET_ORDER.index(it["name"]) if it["name"] in UNET_ORDER else (900 if it.get("custom") else 999))
    except Exception:
        pass
    if not items:
        items = [{"name": DEFAULT_UNET, "label": "MOSS-Image 5B SFT", "note": "未在模型目录扫描到 .safetensors 底模，请把底模放进 ComfyUI 的 models/diffusion_models 或门户 models/diffusion_models 后点击刷新。",
                  "arch": "moss", "custom": False, "size_gb": 0}]
    return items

# ===== LoRA =====
# 每个 LoRA 登记：label 中文名 / arch 所属架构 / max 强度上限 / note 作用与参数影响。
# 元数据是前端说明与后端过滤的唯一事实来源；认不出的文件只在对应架构下显示文件名。
LORA_META = {
    # ---- MOSS-Image 架构 ----
    "BetterNudes-v3.0.safetensors": {
        "label": "BetterNudes v3.0 写实人体", "arch": "moss", "max": 1.0,
        "note": "MOSS 写实人体 LoRA（rank128，ai-toolkit 训练 8250 步），无触发词，靠提示词与强度控制。"
                "参数越大写实倾向越强，建议 0.7–0.9；过高易变形。"},
    "MysticXXX-Moss-V1.safetensors": {
        "label": "MysticXXX 成人风格", "arch": "moss", "max": 1.0,
        "note": "MOSS 综合成人风格 LoRA（rank32），无实际触发词，靠强度控制。"
                "参数越大风格倾向越强，建议 0.7–0.9；过高易过冲。"},
    "Amateur_Nudes_MOSS-Image.safetensors": {
        "label": "Amateur Nudes 业余自拍人体", "arch": "moss", "max": 1.0,
        "note": "Civitai konflikti 的业余自拍/镜面自拍人体 LoRA，v1.0 为 MOSS Image Base 训练版，"
                "无触发词，靠提示词描述与强度。作者示例强度 0.8。建议 0.7–0.9；过高皮肤易塑料感、画面过曝。"},
    "MOSSRealisticSnapshotV1.safetensors": {
        "label": "Realistic Snapshot 真实手机快照", "arch": "moss", "max": 1.2,
        "note": "Civitai MonkeyForever 的真实快照 LoRA，MOSS-Image v1.0，主要压掉 MOSS 的糊感、"
                "偏 iPhone 随手拍质感；无触发词，作者推荐强度 1.0，提示词用自然语言写清主体/穿着/场景/构图/光线。"
                "建议 0.9–1.1；过高会压掉提示词细节。"},
    # ---- zxanat 正式版（v5 配方定稿，2000 步）----
    "zxanat.safetensors": {
        "label": "zxanat 解剖（正式版）", "arch": "moss", "max": 1.2,
        "note": "解剖 LoRA 正式版：触发词 zxanat，168 张（3D 解剖 + 真实断层 + 分层解剖 + 躯干），2000 步。"},
    # ---- zxanat v12（608 张混合数据集，累计 2400 步）----
    "zxanat_v12.safetensors": {
        "label": "zxanat12 解剖 2400步", "arch": "moss", "max": 1.2,
        "note": "第十二版：608 张（3D 全身 166 + 真实人体 112 + Bassett 局部解剖 180 + VHP 断层 120 + 器官入腔 30），"
                "累计 2400 步（800 续 1600）；触发词 zxanat 只写在解剖相关 346 张上，覆盖 57%。"},
    # ---- zxanat v11（触发词收窄到解剖子集，1500 步）----
    "zxanat11_c1500.safetensors": {
        "label": "zxanat11 解剖 1500步", "arch": "moss", "max": 1.2,
        "note": "第十一版：zxanat 只写在解剖相关 166 张上；真实人体与 CT 断层用纯描述不用触发词。1500 步。"},
    # ---- zxanat v10（真实人体权重降至 16%，2000 步）----
    "zxanat10_c2000.safetensors": {
        "label": "zxanat10 解剖 2000步", "arch": "moss", "max": 1.2,
        "note": "第十版：真实人体单独子集 repeats=1（占比 16%%），主集 repeats=3，2000 步。"},
    # ---- zxanat v9（326 张六类混合，4000 步）----
    "zxanat9_c4000.safetensors": {
        "label": "zxanat9 解剖 4000步", "arch": "moss", "max": 1.2,
        "note": "第九版：326 张（3D 人体120 + 真实人体120 + 解剖态18 + 断层40 + 分层12 + 躯干16），4000 步，含中英双语标注。"},
    # ---- zxanat v5（50% 裸词标注，2000 步）----
    "zxanat5_c1500.safetensors": {
        "label": "zxanat5 解剖 1500步", "arch": "moss", "max": 1.2,
        "note": "第五版：50% 裸词 zxanat + 50% 纯描述，无 nude/anatomy 字样，168 张，第 1500 步。"},
    "zxanat5_c2000.safetensors": {
        "label": "zxanat5 解剖 2000步", "arch": "moss", "max": 1.2,
        "note": "第五版：50% 裸词 + 50% 纯描述，168 张，第 2000 步（最终）。"},
    # ---- MiniMax H3-Image 架构 ----
    "V.H.S - MMH3I - Real Pussy 3.0.safetensors": {
        "label": "Real Pussy 3.0 成人解剖", "arch": "h3image", "max": 1.2, "default": 1.0,
        "note": "Civitai 3054468，3.0 加强训练版，H3-Image 专用；无触发词，需要露哪里直接在提示词里写清。"
                "作者推荐强度 1.0（默认已设好），觉得过冲降到 0.8；作者自研 FM LAB 采样器未装，"
                "说明里注明用自己喜欢的普通采样器也可以，按当前底模正常步数（6 或 8 步）跑即可。"},
    "H3_Image_Amateur_Nudes.safetensors": {
        "label": "Amateur Nudes H3 素人自拍", "arch": "h3image", "max": 1.0, "default": 0.8,
        "note": "Civitai 764517 的 H3-Image 专版（非 MOSS 版）：偏素人自拍/自然日常质感，压一压默认大片感。"
                "无触发词，默认强度 0.8 起步（想更浓可拉到 1.0），适合与解剖类 H3 LoRA 搭配。"},
    "KOOK-Minimax-H3-image-尘星.safetensors": {
        "label": "KOOK 尘星 H3 人像", "arch": "h3image", "max": 1.0,
        "note": "RunningHub/Liblib 的 KOOK-Minimax-H3-image-尘星 LORA V1.0；偏写实人像/氛围向，"
                "不是解剖包。平台页只给了文件名和 MD5，rank/触发词未公开；"
                "本地没有原始 safetensors 时不会出现在 LoRA 列表。"},
}

# 普通手动 LoRA 列表隐藏保护：内部专线（编辑/色深控制/骨架姿势）会自动挂载的控制 LoRA 绝不让用户手动叠加，
# 也不改原 INTERNAL_LORAS 集合以免影响其它代码逻辑。
USER_HIDDEN_LORAS = set(INTERNAL_LORAS) | {
    "moss_image_edit_lora_rank_64_bf16.safetensors",
    "moss_image_color_depth_control.safetensors",
    "moss_image_sft_pose_control_lora.safetensors",
}

def list_loras() -> List[dict]:
    """扫描全部 LoRA 目录：已登记 LoRA 按当前架构过滤；未登记的自定义 LoRA 也上架到「自定义」分组，让小白丢进文件就能用。"""
    arch = current_arch()
    items = []
    seen = set()
    try:
        for d in LORA_DIRS:
            if not d.is_dir():
                continue
            for p in sorted(d.rglob("*.safetensors")):
                rel = str(p.relative_to(d))
                if p.name.startswith("_") or p.name in USER_HIDDEN_LORAS or rel in seen or not p.is_file():
                    continue
                seen.add(rel)
                meta = LORA_META.get(rel) or LORA_META.get(p.name)
                if meta is None:
                    label = p.stem if p.parent == d else str(p.parent.relative_to(d)) + "/" + p.stem
                    items.append({"name": rel, "label": label, "note": "自定义 LoRA：未内置说明，请确认它与当前底模架构匹配（MOSS 配 MOSS，H3 配 H3），强度建议从 0.6~0.8 试起。",
                                  "arch": "custom", "max": 1.5, "default": 0.8,
                                  "size_mb": round(p.stat().st_size / 1048576, 2)})
                    continue
                if meta["arch"] != arch:
                    continue
                items.append({"name": rel, "label": meta["label"], "note": meta["note"],
                              "arch": meta["arch"], "max": meta["max"],
                              "default": float(meta.get("default", 0.8)),
                              "size_mb": round(p.stat().st_size / 1048576, 2)})
    except Exception:
        pass
    # 已登记排前面，自定义排后面，保持列表干净
    items.sort(key=lambda it: (1 if it.get("arch") == "custom" else 0))
    return items

def normalize_loras(raw) -> List[dict]:
    """收敛 LoRA 列表：已登记的严格按当前架构过滤；未登记的自定义 LoRA 只要文件真实存在且未被内置占用即放行。"""
    arch = current_arch()
    out, seen = [], set()
    for item in (raw or []):
        try:
            name = _safe_rel_path(item.get("name"))
        except Exception:
            continue
        if not name or name in seen or name.startswith("_") or name in USER_HIDDEN_LORAS:
            continue
        if not lora_exists(name):
            continue
        meta = LORA_META.get(name) or LORA_META.get(Path(name).name)
        if meta is not None and meta["arch"] != arch:
            continue  # 已登记的跨架构 LoRA 严格不挂，防止误混
        try:
            s_val = float(item.get("strength", 0.8))
        except Exception:
            s_val = 0.8
        upper = float(meta["max"]) if meta is not None else 1.5
        s_val = max(0.0, min(upper, round(s_val, 2)))
        if s_val <= 0:
            continue
        seen.add(name)
        out.append({"name": name, "strength": s_val})
    return out

def _add_custom_sampler(wf, model_src, positive, negative, latent_src, seed, steps,
                        denoise=1.0, sampler_name="res_multistep", cfg=1.0,
                        randomness=None, base_id=40):
    """把「随机性强度」统一成一套自定义采样链，两套架构共用。

    RandomNoise → ZaoXiang NoiseScale（按档位缩放初始噪声）→ CFGGuider(cfg)
    → KSamplerSelect → BasicScheduler(steps/denoise) → SamplerCustomAdvanced。

    等价于原来的 KSampler（同 sampler、同 scheduler、同 cfg、同 denoise），
    只多了一步噪声缩放：scale=1.0 时与旧行为一致。返回 (采样节点 id, 引导节点 id)。
    """
    denoise, samp, use_cfg = _moss_randomness_plan({"sampler": sampler_name, "cfg": cfg},
                                                  randomness=randomness, base_cfg=cfg, denoise=denoise)
    b = int(base_id)
    wf[str(b)] = {"class_type": "RandomNoise", "inputs": {"noise_seed": int(seed)}}
    wf[str(b + 2)] = {"class_type": "CFGGuider",
                      "inputs": {"model": model_src, "positive": positive,
                                 "negative": negative, "cfg": float(use_cfg)}}
    wf[str(b + 3)] = {"class_type": "KSamplerSelect",
                      "inputs": {"sampler_name": samp}}
    wf[str(b + 4)] = {"class_type": "BasicScheduler",
                      "inputs": {"model": model_src, "scheduler": "simple",
                                 "steps": int(steps), "denoise": float(denoise)}}
    wf[str(b + 5)] = {"class_type": "SamplerCustomAdvanced",
                      "inputs": {"noise": [str(b), 0], "guider": [str(b + 2), 0],
                                 "sampler": [str(b + 3), 0], "sigmas": [str(b + 4), 0],
                                 "latent_image": latent_src}}
    return str(b + 5), str(b + 2)


def _moss_randomness_plan(sp: dict, randomness: str = None, base_cfg: float = None,
                         denoise: float = 1.0) -> tuple:
    """flow 模型随机性正确口径：返回 (denoise, sampler_name, cfg)。
    绝不缩放初始噪声幅值——那会让 sigma=1 的模型吃到半幅噪声直接灰图。"""
    rkey = randomness or STATE.get("randomness") or RANDOMNESS_DEFAULT
    cfg = float(base_cfg if base_cfg is not None else sp["cfg"])
    samp = sp["sampler"]
    d = float(denoise if denoise is not None else 1.0)
    if rkey == "calm":
        d = 0.55
    elif rkey == "steady":
        d = 0.75
    elif rkey == "wild":
        d = 1.0
        samp = "er_sde"
        cfg = max(1.5, round(cfg * 0.85, 2))
    elif rkey == "extreme":
        d = 1.0
        samp = "er_sde"
        cfg = max(1.2, round(cfg * 0.70, 2))
    return d, samp, cfg


_MERGE_SCHEMA_CACHE = {"ts": 0.0, "defaults": {}}


def _moss_merge_required_defaults() -> dict:
    """MOSSMergePreset 把 50+ 个 m_* 自定义权重放在 required 里（带 default），
    ComfyUI API 校验要求 required 字段全部显式出现，所以从 object_info 自动补齐默认值。"""
    now = time.time()
    if now - _MERGE_SCHEMA_CACHE["ts"] < 60 and _MERGE_SCHEMA_CACHE["defaults"]:
        return dict(_MERGE_SCHEMA_CACHE["defaults"])
    out = {}
    try:
        r = HTTP.get(f"{COMFYUI}/object_info/MOSSMergePreset", timeout=5)
        info = (r.json() or {}).get("MOSSMergePreset", {}) if r.status_code == 200 else {}
        req = ((info.get("input") or {}).get("required")) or {}
        for k, spec in req.items():
            if k in ("base_model", "sft_model", "preset", "strength", "merge_info"):
                continue
            val = None
            if isinstance(spec, list):
                if spec and isinstance(spec[0], list) and spec[0]:
                    val = spec[0][0]
                elif len(spec) > 1 and isinstance(spec[1], dict) and "default" in spec[1]:
                    val = spec[1]["default"]
            if val is not None:
                out[k] = val
    except Exception:
        pass
    if out:
        _MERGE_SCHEMA_CACHE.update({"ts": now, "defaults": out})
    return dict(_MERGE_SCHEMA_CACHE["defaults"])


def _moss_apply_fusion(wf: dict, fusion: str = None):
    """在 UNETLoader(1) 之后按需插入 Base+SFT 分层融合节点(54)，返回链头模型引用。
    融合关闭或节点未注册时返回 ["1", 0]，与原链路完全一致。"""
    fk = fusion if fusion is not None else STATE.get("fusion", "none")
    if fk in MOSS_FUSION_PRESETS and _merge_node_available():
        wf["1"]["inputs"]["unet_name"] = MOSS_UNET_BASE
        wf["53"] = {"class_type": "UNETLoader", "inputs": {
            "unet_name": MOSS_UNET_SFT, "weight_dtype": "default"}}
        ins = _moss_merge_required_defaults()
        ins.update({
            "base_model": ["1", 0], "sft_model": ["53", 0],
            "preset": fk, "strength": 1.0, "merge_info": ""})
        wf["54"] = {"class_type": "MOSSMergePreset", "inputs": ins}
        return ["54", 0]
    return ["1", 0]


def build_moss_workflow(prompt: str, seed: int, width: int, height: int, batch: int,
                        prefix: str = "MOSS", steps: int = None,
                        negative: str = "", randomness: str = None,
                        loras: List[dict] = None, slg: bool = None,
                        fusion: str = None):
    """MOSS-Image 文生图：采样口径按当前底模取（SFT/Base/Dirty V3/SNOFS），可选 Base+SFT 融合与随机性。"""
    sp = sampling_of()
    steps = int(steps if steps is not None else STATE["steps"])
    use_slg = bool(STATE.get("slg", True)) if slg is None else bool(slg)
    denoise, samp, use_cfg = _moss_randomness_plan(sp, randomness=randomness)
    neg_text = negative or MOSS_DEFAULT_NEGATIVE
    wf = {
        "1": {"class_type": "UNETLoader", "inputs": {
            "unet_name": unet_name(), "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {
            "clip_name": MOSS_TEXT_ENCODER, "type": "moss_image"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": MOSS_VAE}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": neg_text, "clip": ["2", 0]}},
        "5": {"class_type": "EmptyFlux2LatentImage", "inputs": {
            "width": int(width), "height": int(height), "batch_size": int(batch)}},
        "14": {"class_type": "RandomNoise", "inputs": {"noise_seed": int(seed)}},
        "16": {"class_type": "CFGGuider", "inputs": {
            "model": ["1", 0], "positive": ["4", 0], "negative": ["6", 0], "cfg": float(use_cfg)}},
        "17": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": samp}},
        "18": {"class_type": "BasicScheduler", "inputs": {
            "model": ["1", 0], "scheduler": MOSS_SCHEDULER,
            "steps": int(steps), "denoise": float(denoise)}},
        "19": {"class_type": "SamplerCustomAdvanced", "inputs": {
            "noise": ["14", 0], "guider": ["16", 0], "sampler": ["17", 0],
            "sigmas": ["18", 0], "latent_image": ["5", 0]}},
        "7": {"class_type": "VAEDecode", "inputs": {"samples": ["19", 0], "vae": ["3", 0]}},
        "8": {"class_type": "SaveImage", "inputs": {"filename_prefix": prefix, "images": ["7", 0]}},
    }
    # 链头：默认 UNETLoader(1)；选融合预设时换成 Base+SFT 分层融合节点(54)
    model_src = _moss_apply_fusion(wf, fusion)
    chain_loras = list(loras or [])
    for i, item in enumerate(chain_loras):
        nid = str(40 + i)
        wf[nid] = {"class_type": "LoraLoaderModelOnly", "inputs": {
            "model": model_src, "lora_name": item["name"],
            "strength_model": float(item.get("strength", 0.8))}}
        model_src = [nid, 0]
    if use_slg:
        wf["50"] = {"class_type": "SkipLayerGuidanceDiT", "inputs": {
            "model": model_src, "double_layers": "", "single_layers": MOSS_SLG_LAYER,
            "scale": MOSS_SLG_SCALE, "start_percent": MOSS_SLG_START,
            "end_percent": MOSS_SLG_END, "rescaling_scale": 0.0}}
        model_src = ["50", 0]
    wf["16"]["inputs"]["model"] = model_src
    wf["18"]["inputs"]["model"] = model_src
    return wf


def build_h3_image_workflow(prompt: str, seed: int, width: int, height: int,
                            prefix: str = "H3I", images: List[str] = None,
                            unet: str = None, loras: List[dict] = None,
                            speed: bool = False, inpaint_mask: str = None,
                            follow_source_size: bool = False, steps: int = None):
    """MiniMax H3-Image 统一工作流：文生图 / 参考图融合 / 角色替换 / 精修 / 局部重绘 / 2步极速。
    LoRA 串在 UNETLoader(1) → 40.. 上；采样参数读 UNET_SAMPLING（官方 H3 默认 6 步，FineView 8 步 + shift=5）；
    MiniMaxH3SigmaShift(60)：极速档强制 shift_video=12，常规模型按底模登记 shift_video 注入（没登记用原生默认）。"""
    imgs = [str(x) for x in (images or []) if x]
    u_name = unet or unet_name()
    if u_name not in H3_UNETS:
        u_name = H3_UNET
    sp = UNET_SAMPLING.get(u_name) or H3_SAMPLING
    def_run_steps = 2 if speed else int(sp.get("default", H3_STEPS))
    run_steps = int(steps if steps is not None else def_run_steps)
    run_cfg = float(H3_CFG if speed else sp.get("cfg", H3_CFG))
    run_sampler = H3_SAMPLER if speed else sp.get("sampler", H3_SAMPLER)
    run_sched = H3_SCHEDULER if speed else sp.get("scheduler", H3_SCHEDULER)
    shift_video = (12.0 if speed else sp.get("shift_video"))
    wf = {
        "1": {"class_type": "UNETLoader", "inputs": {
            "unet_name": u_name, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {
            "clip_name": H3_TEXT_ENCODER, "type": "minimax"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": H3_VAE}},
        "4": {"class_type": "MiniMaxH3ImageConditioning", "inputs": {
            "clip": ["2", 0], "vae": ["3", 0], "prompt": prompt,
            "width": int(width), "height": int(height)}},
        "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
        "6": {"class_type": "KSampler", "inputs": {
            "model": ["1", 0], "positive": ["4", 0], "negative": ["5", 0],
            "latent_image": ["4", 1], "seed": int(seed),
            "steps": run_steps, "cfg": run_cfg,
            "sampler_name": run_sampler, "scheduler": run_sched, "denoise": 1.0}},
        "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["3", 0]}},
        "8": {"class_type": "SaveImage", "inputs": {
            "filename_prefix": prefix, "images": ["7", 0]}},
    }
    chain_loras = []
    if speed and lora_exists(H3_PDMD_LORA):
        chain_loras.append({"name": H3_PDMD_LORA, "strength": 1.0})
    chain_loras.extend(loras or [])
    model_src = ["1", 0]
    for i, item in enumerate(chain_loras):
        nid = str(40 + i)
        wf[nid] = {"class_type": "LoraLoaderModelOnly", "inputs": {
            "model": model_src, "lora_name": item["name"],
            "strength_model": float(item.get("strength", 0.8))}}
        model_src = [nid, 0]
    if shift_video is not None:
        # 官方 pDMD 2 步口径 shift 12；FineView 等底模按作者指定 shift_video（如 5.0）。
        # shift_video 对 2D 图像同样作用于 sigma 表，shift_audio 固定 3.0。
        wf["60"] = {"class_type": "MiniMaxH3SigmaShift", "inputs": {
            "model": model_src, "shift_video": float(shift_video), "shift_audio": 3.0}}
        model_src = ["60", 0]
    wf["6"]["inputs"]["model"] = model_src
    for i, name in enumerate(imgs):
        nid = str(10 + i)
        wf[nid] = {"class_type": "LoadImage", "inputs": {"image": name}}
        wf["4"]["inputs"].setdefault("images", {})["image_%d" % i] = [nid, 0]
    if follow_source_size and imgs:
        # 角色替换：输出尺寸 = 源图缩到约 1MP（32 倍数）后的尺寸，与官方模板一致
        wf["50"] = {"class_type": "GetImageSize", "inputs": {"image": ["10", 0]}}
        wf["4"]["inputs"]["width"] = ["50", 0]
        wf["4"]["inputs"]["height"] = ["50", 1]
    if inpaint_mask and imgs:
        # 局部重绘：官方口径——positive 保持连接，遮罩后的 VAEEncode 源 latent 接采样器 latent_image
        wf["70"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["10", 0], "vae": ["3", 0]}}
        wf["72"] = {"class_type": "LoadImage", "inputs": {"image": inpaint_mask}}
        wf["73"] = {"class_type": "ImageToMask", "inputs": {"image": ["72", 0], "channel": "red"}}
        wf["74"] = {"class_type": "GrowMask", "inputs": {
            "mask": ["73", 0], "expand": 16, "tapered_corners": True}}
        wf["75"] = {"class_type": "FeatherMask", "inputs": {
            "mask": ["74", 0], "left": 8, "top": 8, "right": 8, "bottom": 8}}
        wf["76"] = {"class_type": "SetLatentNoiseMask", "inputs": {
            "samples": ["70", 0], "mask": ["75", 0]}}
        wf["6"]["inputs"]["latent_image"] = ["76", 0]
    return wf


def build_moss_layout_prompt(prompt: str, boxes: list, width: int, height: int) -> str:
    """把前端布局框拼成 MOSS 原生 JSON layout prompt（与 MOSSImageLayoutPrompt 节点同构）。

    boxes: [{label: text|object|character, desc, text?, palette?, bbox:[y0,x0,y1,x1]}]，
    bbox 是 0–1000 的相对画布坐标；输出 bbox 换成「画布中心为原点」的像素 yxyx，
    换算公式与节点 execute() 完全一致（floor 左上、ceil 右下）。
    """
    items = []
    for el in (boxes or []):
        el = el or {}
        label = str(el.get("label") or "").strip().lower()
        if label not in ("text", "object", "character"):
            label = "text" if el.get("text") else "object"
        item = {"label": label, "caption": str(el.get("desc") or "")}
        if label == "text":
            item["text"] = str(el.get("text") or "")
        if el.get("palette"):
            item["palette"] = el["palette"]
        try:
            y0, x0, y1, x1 = [float(v) for v in el["bbox"]]
        except Exception:
            continue
        item["bbox"] = [
            math.floor(round(y0 * height / 1000, 9)) - height // 2,
            math.floor(round(x0 * width / 1000, 9)) - width // 2,
            math.ceil(round(y1 * height / 1000, 9)) - height // 2,
            math.ceil(round(x1 * width / 1000, 9)) - width // 2,
        ]
        items.append(item)
    if not items:
        return prompt
    layout = {"summary": {"caption": (prompt or "").strip()}, "items": items,
              "bbox_coord_space": "abs_centralized", "bbox_format": "yxyx"}
    return json.dumps(layout, ensure_ascii=False, separators=(",", ":"))


def build_moss_edit_workflow(instruction: str, image_names, seed: int,
                             width: int, height: int, strength: float = 1.0,
                             steps: int = None, negative: str = "",
                             edit_format: str = None, prefix: str = "MOSSEDIT",
                             content_loras=None, fusion: str = None,
                             randomness: str = None):
    """MOSS 图像编辑专线：编辑 LoRA + TextEncodeMOSSImageEdit。

    参考图先按输出尺寸缩放（节点要求「按参考图进来的尺寸使用，先缩放」），
    再由 vae 编码成 reference_latents 挂到 conditioning，latent 仍是空画布。

    image_names：1–4 张参考图（字符串或列表）。第一张进 images.image_0，
    后面依次进 image_1..3；多图时指令要自己点名 image 0 / image 1。
    content_loras：可选内容 LoRA（写实/人体等），串在编辑 LoRA 之后；
    实测会让模型更少保留原图姿势，所以默认不传。
    """
    sp = sampling_of()
    steps = int(steps if steps is not None else STATE["steps"])
    fmt = edit_format if edit_format in EDIT_FORMATS else EDIT_FORMAT_DEFAULT
    neg_text = negative or MOSS_DEFAULT_NEGATIVE
    s = max(0.0, min(100.0, float(strength)))
    names = [image_names] if isinstance(image_names, str) else list(image_names or [])
    names = [Path(str(n)).name for n in names if str(n or "").strip()][:EDIT_REF_MAX]
    if not names:
        raise ValueError("编辑专线至少要一张参考图")
    wf = {
        "1": {"class_type": "UNETLoader", "inputs": {
            "unet_name": unet_name(), "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {
            "clip_name": MOSS_TEXT_ENCODER, "type": "moss_image"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": MOSS_VAE}},
        "20": {"class_type": "LoraLoaderModelOnly", "inputs": {
            "model": ["1", 0], "lora_name": EDIT_LORA, "strength_model": 1.0}},
    }
    # 参考图槽：第一张 10/11，之后每张占一对（30/31、32/33、34/35），先按输出尺寸缩放
    slots = []
    for i, nm in enumerate(names):
        lid = "10" if i == 0 else str(30 + (i - 1) * 2)
        sid = "11" if i == 0 else str(31 + (i - 1) * 2)
        wf[lid] = {"class_type": "LoadImage", "inputs": {"image": nm}}
        wf[sid] = {"class_type": "ImageScale", "inputs": {
            "image": [lid, 0], "upscale_method": "lanczos",
            "width": int(width), "height": int(height), "crop": "center"}}
        slots.append(sid)
    for nid, text in (("12", instruction), ("13", neg_text)):
        ins = {"clip": ["2", 0], "prompt": text, "vae": ["3", 0],
               "edit_format": fmt, "image_strength": s}
        for i, sid in enumerate(slots):
            ins[f"images.image_{i}"] = [sid, 0]
        wf[nid] = {"class_type": "TextEncodeMOSSImageEdit", "inputs": ins}
    denoise, samp, use_cfg = _moss_randomness_plan(sp, randomness=(randomness or "normal"), base_cfg=EDIT_CFG)
    wf.update({
        "5": {"class_type": "EmptyFlux2LatentImage", "inputs": {
            "width": int(width), "height": int(height), "batch_size": 1}},
        "14": {"class_type": "RandomNoise", "inputs": {"noise_seed": int(seed)}},
        "16": {"class_type": "CFGGuider", "inputs": {
            "model": ["20", 0], "positive": ["12", 0], "negative": ["13", 0],
            "cfg": float(use_cfg)}},
        "17": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": samp}},
        "18": {"class_type": "BasicScheduler", "inputs": {
            "model": ["20", 0], "scheduler": MOSS_SCHEDULER,
            "steps": steps, "denoise": float(denoise)}},
        "19": {"class_type": "SamplerCustomAdvanced", "inputs": {
            "noise": ["14", 0], "guider": ["16", 0], "sampler": ["17", 0],
            "sigmas": ["18", 0], "latent_image": ["5", 0]}},
        "7": {"class_type": "VAEDecode", "inputs": {"samples": ["19", 0], "vae": ["3", 0]}},
        "8": {"class_type": "SaveImage", "inputs": {"filename_prefix": prefix, "images": ["7", 0]}},
    })
    wf["20"]["inputs"]["model"] = _moss_apply_fusion(wf, fusion)
    # 内容 LoRA（可选）串在编辑 LoRA 之后：链式 LoraLoaderModelOnly，不动采样口径
    chain = ["20", 0]
    nid = 21
    for c in (content_loras or [])[:EDIT_CONTENT_LORA_MAX]:
        wf[str(nid)] = {"class_type": "LoraLoaderModelOnly", "inputs": {
            "model": chain, "lora_name": c["name"],
            "strength_model": float(c.get("strength") or 1.0)}}
        chain = [str(nid), 0]
        nid += 1
    if content_loras:
        wf["16"]["inputs"]["model"] = chain
        wf["18"]["inputs"]["model"] = chain
    return wf



# ===== 白模/姿势链路参数：骨架有效性检测阈值与深度锁形默认参数（提示词与负向词一律 100% 原句直出，不做任何自动增删） =====
POSE_SKEL_VALID_MIN_RATIO = 0.002   # 骨架非黑像素占比低于 0.2% 视为未检出骨架（白模线稿常见）

# 白模/参考图深度锁形默认参数（单一真源，通过 arch_caps().pose_depth_defaults 下发给前端抽屉）：
# 跨 3 随机种子 + 面部尺度（躯干/瞳距、腿长/瞳距）实测：0.7 / 0–30% 与 0.85 / 55% 透视比例均值相当（腿长比略更贴近参考），
# 且给体型提示词留出更大发挥余地，故沿用 0.7 / 0.0 / 0.3 作为标准默认；强度拉大主要收紧动作轮廓，并不能强行锁死精确头宽。
POSE_DEPTH_DEFAULT_STRENGTH = 0.7
POSE_DEPTH_DEFAULT_START = 0.0
POSE_DEPTH_DEFAULT_END = 0.3


def pose_selected_loras(names) -> List[dict]:
    """按用户传来的 LoRA 名字过滤，强度优先取用户在主页 LoRA 面板设置的真实强度（不再写死 0.8/1.0）。"""
    raw_list = list(names or [])[:POSE_CONTENT_LORA_MAX]
    want_names = []
    explicit_strength = {}
    for it in raw_list:
        if isinstance(it, dict):
            nm = Path(str(it.get("name") or "")).name
            if it.get("strength") is not None:
                try:
                    explicit_strength[nm] = max(0.05, min(2.0, float(it.get("strength"))))
                except Exception:
                    pass
        else:
            nm = Path(str(it or "")).name
        if nm:
            want_names.append(nm)
    legal = [x["name"] for x in content_loras(want_names, POSE_CONTENT_LORA_MAX, 1.0)]
    state_strength = {}
    for it in (STATE.get("loras") or []):
        if isinstance(it, dict) and it.get("name"):
            try:
                state_strength[it["name"]] = max(0.05, min(2.0, float(it.get("strength", 0.8))))
            except Exception:
                pass
    out = []
    for nm in legal:
        st = explicit_strength.get(nm, state_strength.get(nm, 0.8))
        out.append({"name": nm, "strength": round(st, 3)})
    return out


def _make_pose_depth_input(src_fn: str, w: int, h: int):
    """纯本地 PIL 把参考图等比缩放到目标 (w,h) 并放在「参考图四角背景色」底上补边（不拉伸、不裁切）。

    为什么用背景色补边而不是纯黑 (0,0,0) 边：
    MOSSImageControl 用 VAE 编码深度图（近处白、远处黑）。纯黑边在深度潜空间里代表「无限远的黑洞条带」，
    两侧黑色竖边会把构图挤成窄竖条、把镜头往后拉（实测方画布人物被压到只占 73% 高度）。
    用参考图自身的白色/房间背景色补边后，工作流内的 DA2 会把它估成平滑的远景背景深度，不制造伪边界。

    本函数只做 20ms 的 PIL 对齐；DA2 直接在主出图工作流里跑（depth_preproc='depth_anything'），
    不再先单独跑一次 ComfyUI 预处理和产生 _zx_tmp 孤儿文件。
    返回 (input_name, src_w, src_h)。调用方通过 temp_inputs 在任务完成后自动删除临时文件。"""
    from PIL import Image
    import numpy as np
    src_p = COMFY_INPUT / Path(src_fn).name
    with Image.open(src_p) as im:
        im = im.convert("RGB")
        sw, sh = im.size
        arr = np.asarray(im)
        c = max(4, min(40, int(min(sw, sh) * 0.04)))
        corners = np.concatenate([
            arr[:c, :c].reshape(-1, 3), arr[:c, -c:].reshape(-1, 3),
            arr[-c:, :c].reshape(-1, 3), arr[-c:, -c:].reshape(-1, 3)], axis=0)
        bg = tuple(int(x) for x in np.median(corners, axis=0).tolist())
        sc = min(float(w) / float(sw), float(h) / float(sh))
        nw, nh = max(1, int(round(sw * sc))), max(1, int(round(sh * sc)))
        im2 = im.resize((nw, nh), Image.LANCZOS)
        canvas = Image.new("RGB", (int(w), int(h)), bg)
        canvas.paste(im2, ((int(w) - nw) // 2, (int(h) - nh) // 2))
        lb_name = f"zx_lb_{uuid.uuid4().hex[:12]}.png"
        canvas.save(COMFY_INPUT / lb_name)
    return lb_name, sw, sh


def _render_pose_skel_letterbox(src_fn: str, w: int, h: int):
    """骨架锁形（真人照片等可提取骨骼的图）预处理：DWPose 开手脸到 _zx_tmp，再 letterbox 黑底到 (w,h)。
    返回 (input_letterbox_name, skel_valid_bool)。深度锁形不要走这里（走 _make_pose_depth_input）。"""
    from PIL import Image
    import numpy as np
    tag = uuid.uuid4().hex[:10]
    pre_rel = f"_zx_tmp/pre_{tag}"
    wf = {
        "1": {"class_type": "LoadImage", "inputs": {"image": Path(src_fn).name}},
        "2": {"class_type": "DWPreprocessor", "inputs": {
            "image": ["1", 0], "detect_hand": "enable", "detect_body": "enable", "detect_face": "enable",
            "resolution": 1024, "bbox_detector": DWPOSE_BBOX_CKPT, "pose_estimator": DWPOSE_POSE_CKPT,
            "scale_stick_for_xinsr_cn": "disable"}},
        "3": {"class_type": "SaveImage", "inputs": {"images": ["2", 0], "filename_prefix": pre_rel}},
    }
    (OUTPUT_DIR / "_zx_tmp").mkdir(parents=True, exist_ok=True)
    r = HTTP.post(f"{COMFYUI}/prompt", json={"prompt": wf, "client_id": PORTAL_CLIENT_ID}, timeout=30)
    if r.status_code != 200:
        raise HTTPException(500, f"姿势预处理提交失败（HTTP {r.status_code}）")
    pid = r.json().get("prompt_id")
    deadline = time.time() + 120
    found_path = None
    while time.time() < deadline:
        time.sleep(0.8)
        try:
            hist = HTTP.get(f"{COMFYUI}/history/{pid}", timeout=10).json()
        except Exception:
            continue
        if pid not in hist:
            continue
        ent = hist[pid]
        st = ent.get("status") or {}
        if st.get("status_str") == "error":
            raise HTTPException(500, "姿势预处理执行失败（预处理节点报错）")
        if st.get("completed") or st.get("status_str") == "success":
            for _, out in (ent.get("outputs") or {}).items():
                for im in (out.get("images") or []):
                    sub = im.get("subfolder") or ""
                    found_path = OUTPUT_DIR / sub / im["filename"] if sub else (OUTPUT_DIR / im["filename"])
            break
    if not found_path or not found_path.is_file():
        raise HTTPException(500, "姿势预处理超时未完成，请稍后重试")

    try:
        with Image.open(found_path) as im:
            im = im.convert("RGB")
            arr = np.asarray(im)
            nonblack_ratio = float((arr.max(axis=2) > 40).mean())
            skel_valid = nonblack_ratio >= POSE_SKEL_VALID_MIN_RATIO
            sc = min(w / im.width, h / im.height)
            nw, nh = max(1, int(round(im.width * sc))), max(1, int(round(im.height * sc)))
            im2 = im.resize((nw, nh), Image.BICUBIC)
            canvas = Image.new("RGB", (w, h), (0, 0, 0))
            canvas.paste(im2, ((w - nw) // 2, (h - nh) // 2))
            lb_name = f"zx_lb_{uuid.uuid4().hex[:12]}.png"
            canvas.save(COMFY_INPUT / lb_name)
    finally:
        try:
            found_path.unlink(missing_ok=True)
        except Exception:
            pass
    return lb_name, skel_valid


def build_moss_control_workflow(prompt: str, seed: int, width: int, height: int,
                                color_name: str = None, depth_name: str = None,
                                depth_from_image: bool = False, strength: float = 1.0,
                                start: float = 0.0, end: float = 1.0,
                                steps: int = None, negative: str = "",
                                loras: List[dict] = None, slg: bool = None,
                                prefix: str = "MOSSCtl", depth_preproc: str = None,
                                fusion: str = None, randomness: str = None,
                                depth_pre_aligned: bool = False):
    """MOSS 颜色/深度控制：控制适配器（LoRA loader 挂载）+ MOSSImageControl。

    color_map 是「一个分区一个纯色」的色块图（颜色只当区域 ID）；
    depth_map 可直接上传，也可传一张普通图由 MoGe 现估（近处白）。
    两图都必须按输出尺寸缩放后再进节点。
    """
    sp = sampling_of()
    steps = int(steps if steps is not None else STATE["steps"])
    use_slg = bool(STATE.get("slg", True)) if slg is None else bool(slg)
    s = max(0.0, min(10.0, float(strength)))
    st = max(0.0, min(1.0, float(start)))
    en = max(0.0, min(1.0, float(end)))
    neg_text = negative or MOSS_DEFAULT_NEGATIVE
    denoise, samp, use_cfg = _moss_randomness_plan(sp, randomness=randomness, base_cfg=sp["cfg"])
    wf = {
        "1": {"class_type": "UNETLoader", "inputs": {
            "unet_name": unet_name(), "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {
            "clip_name": MOSS_TEXT_ENCODER, "type": "moss_image"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": MOSS_VAE}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": neg_text, "clip": ["2", 0]}},
        "20": {"class_type": "LoraLoaderModelOnly", "inputs": {
            "model": ["1", 0], "lora_name": CONTROL_LORA, "strength_model": 1.0}},
        "5": {"class_type": "EmptyFlux2LatentImage", "inputs": {
            "width": int(width), "height": int(height), "batch_size": 1}},
        "14": {"class_type": "RandomNoise", "inputs": {"noise_seed": int(seed)}},
        "17": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": samp}},
        "18": {"class_type": "BasicScheduler", "inputs": {
            "model": ["20", 0], "scheduler": MOSS_SCHEDULER,
            "steps": steps, "denoise": float(denoise)}},
        "19": {"class_type": "SamplerCustomAdvanced", "inputs": {
            "noise": ["14", 0], "guider": ["16", 0], "sampler": ["17", 0],
            "sigmas": ["18", 0], "latent_image": ["5", 0]}},
        "7": {"class_type": "VAEDecode", "inputs": {"samples": ["19", 0], "vae": ["3", 0]}},
        "8": {"class_type": "SaveImage", "inputs": {"filename_prefix": prefix, "images": ["7", 0]}},
    }
    ctrl = {"positive": ["4", 0], "negative": ["6", 0], "vae": ["3", 0],
            "strength": s, "start_percent": st, "end_percent": en}
    if color_name:
        wf["21"] = {"class_type": "LoadImage", "inputs": {"image": color_name}}
        wf["22"] = {"class_type": "ImageScale", "inputs": {
            "image": ["21", 0], "upscale_method": "nearest-exact",
            "width": int(width), "height": int(height), "crop": "center"}}
        ctrl["color_map"] = ["22", 0]
    if depth_name:
        wf["61"] = {"class_type": "LoadImage", "inputs": {"image": depth_name}}
        if depth_preproc == "depth_anything":
            # Depth Anything V2 现估深度（近处白）：姿势图库/照片锁形专用，不依赖 MoGe
            wf["62"] = {"class_type": "DepthAnythingV2Preprocessor", "inputs": {
                "image": ["61", 0], "ckpt_name": DA2_CKPT_NAME, "resolution": 1024}}
            src = ["62", 0]
        elif depth_from_image:
            # 普通图 → MoGe 估几何 → 渲染深度（近处白）
            wf["62"] = {"class_type": "LoadMoGeModel", "inputs": {"model_name": MOGE_FILE}}
            wf["63"] = {"class_type": "MoGeInference", "inputs": {
                "moge_model": ["62", 0], "image": ["61", 0],
                "resolution_level": 9, "fov_x_degrees": 0.0, "batch_size": 4,
                "force_projection": True, "apply_mask": True, "refine_steps": 3}}
            wf["64"] = {"class_type": "MoGeRender", "inputs": {
                "moge_geometry": ["63", 0], "output": "depth"}}
            src = ["64", 0]
        else:
            src = ["61", 0]
        if depth_pre_aligned:
            # 已在 Python 侧按目标 w×h 等比 letterbox 好，直接进控制节点，禁止 center 裁切丢腿
            ctrl["depth_map"] = ["61", 0]
        else:
            wf["65"] = {"class_type": "ImageScale", "inputs": {
                "image": src, "upscale_method": "bilinear",
                "width": int(width), "height": int(height), "crop": "disabled"}}
            ctrl["depth_map"] = ["65", 0]
    wf["31"] = {"class_type": "MOSSImageControl", "inputs": ctrl}
    model_src = ["20", 0]
    for i, item in enumerate(loras or []):
        nid = str(40 + i)
        wf[nid] = {"class_type": "LoraLoaderModelOnly", "inputs": {
            "model": model_src, "lora_name": item["name"],
            "strength_model": float(item.get("strength", 0.8))}}
        model_src = [nid, 0]
    if use_slg:
        wf["50"] = {"class_type": "SkipLayerGuidanceDiT", "inputs": {
            "model": model_src, "double_layers": "", "single_layers": MOSS_SLG_LAYER,
            "scale": MOSS_SLG_SCALE, "start_percent": MOSS_SLG_START,
            "end_percent": MOSS_SLG_END, "rescaling_scale": 0.0}}
        model_src = ["50", 0]
    wf["18"]["inputs"]["model"] = model_src
    wf["20"]["inputs"]["model"] = _moss_apply_fusion(wf, fusion)
    wf["16"] = {"class_type": "CFGGuider", "inputs": {
        "model": model_src, "positive": ["31", 0], "negative": ["31", 1], "cfg": float(use_cfg)}}
    return wf


class GenRequest(BaseModel):
    prompt: str = ""
    count: int = 4
    # 默认尺寸跟随 MOSS 官方推荐（1024×1360 竖版 3:4）
    width: int = 1024
    height: int = 1360
    seed: Optional[int] = None
    mode: Optional[str] = None
    # 补充要求：只追加到提示词尾部，不改写原描述（多轮推进时用）
    extra: Optional[str] = None
    # 布局框：给了就拼成 JSON layout prompt（0–1000 相对坐标，yxyx）
    boxes: Optional[List[dict]] = None
    # 参考图（H3-Image 专用）：已在 ComfyUI input 目录的文件名，按顺序即 <Picture 1>…
    images: Optional[List[str]] = None
    # H3 扩展玩法：fusion（默认多图融合/文生图）| char_swap | refine | inpaint
    h3_mode: Optional[str] = None
    # 精修放大 / 局部重绘目标总像素（百万像素 MP，默认精修 8、局部 4）
    refine_mp: Optional[float] = None
    # 局部重绘遮罩：已在 ComfyUI input 里的黑白 PNG（白色区域重画）
    mask: Optional[str] = None
    # H3 pDMD 2 步极速预览（仅纯文生图）
    speed: Optional[bool] = None

class ModeRequest(BaseModel):
    mode: Optional[str] = None
    steps: Optional[int] = None
    # 底模：diffusion_models 目录里的 .safetensors 文件名
    unet: Optional[str] = None
    # 自定义未登记底模可显式指定架构管线：moss / h3image
    unet_arch: Optional[str] = None
    # 随机性强度五档：calm / steady / normal / wild / extreme
    randomness: Optional[str] = None
    # LoRA：传 [{name, strength}]，传空数组 = 全部关闭
    loras: Optional[List[dict]] = None
    # 负面提示词：留空串＝恢复 MOSS 默认负向词
    negative: Optional[str] = None
    # SLG 跳层引导开关
    slg: Optional[bool] = None
    # MOSS Base+SFT 融合预设：none / Base-preserve / Balanced / SFT-detail
    fusion: Optional[str] = None

class UploadRequest(BaseModel):
    # 上传：文件名（只用来定扩展名）+ base64 数据（可带 data URL 前缀）
    filename: Optional[str] = None
    data: str = ""

class EditRequest(BaseModel):
    # 参考图：门户图库 img_id（优先）或 ComfyUI input 目录里的文件名
    img_id: Optional[int] = None
    image: Optional[str] = None
    instruction: str = ""
    # 输出尺寸与出图尺寸一致更好保构图
    width: int = 1024
    height: int = 1360
    steps: Optional[int] = None
    seed: Optional[int] = None
    negative: Optional[str] = None
    # 参考图参与强度：1 = 训练值，0 = 忽略参考图
    image_strength: float = 1.0
    edit_format: Optional[str] = None
    # 附加参考图（ComfyUI input 里的文件名），跟在 image / img_id 后面当 image_1..3；
    # 多图时指令要自己点名 image 0 / image 1。上限 EDIT_REF_MAX。
    images: List[str] = []
    # 可选内容 LoRA（页面勾选的写实/人体等）：只认真实存在且不是 edit/pose/control 的文件
    loras: List[str] = []
    # 内容 LoRA 权重，默认 0.8（实测 1.0 会明显压掉原图姿势）
    lora_strength: float = 0.8

class ControlRequest(BaseModel):
    prompt: str = ""
    count: int = 1
    width: int = 1024
    height: int = 1360
    seed: Optional[int] = None
    steps: Optional[int] = None
    negative: Optional[str] = None
    # 色块图（分区纯色）与深度图，都是 ComfyUI input 目录里的文件名
    color_image: Optional[str] = None
    depth_image: Optional[str] = None
    # True：depth_image 是普通照片，走 MoGe 现估深度；False：它本身就是深度图
    depth_from_image: bool = False
    # 深度提取方式：None/"moge"（默认 MoGe）或 "depth_anything"（Depth Anything V2）
    depth_preproc: Optional[str] = None
    # 控制强度与生效区间（采样百分比）
    strength: float = 1.0
    start_percent: float = 0.0
    end_percent: float = 1.0
    # True：色深专线叠加主页当前勾选的 LoRA（保留各自权重）；默认 False 纯控制不带主页 LoRA
    use_main_loras: bool = False

class PoseRequest(BaseModel):
    # 每人 18 个关节：[[[x, y, 可见], ...], ...]；points 保留给老前端（单人 18 点）
    points: List[List[float]] = []
    bodies: List[List[List[float]]] = []
    width: int = 1024
    height: int = 1360

class PoseGenRequest(BaseModel):
    prompt: str = ""
    points: List[List[float]] = []
    bodies: List[List[List[float]]] = []
    # 推荐分组只影响前端预填的提示词模板，后端只用来记录（不参与采样口径）
    tier: Optional[str] = None
    # 可选内容 LoRA（NSFW 分组默认带一个）：只认真实存在且不是 pose/edit/control 的文件
    loras: List[str] = []
    width: int = 1024
    height: int = 1360
    count: int = 1
    steps: Optional[int] = None
    seed: Optional[int] = None
    negative: Optional[str] = None
    # 统一姿势抽屉：传了 source_image 就走「图库姿势/传图提取」，不传则走手摆骨架 bodies
    source_image: Optional[str] = None
    pose_method: str = "skel"        # skel = DWPose骨架 + pose LoRA；depth = DepthAnythingV2 深度 + 控制LoRA
    pose_strength: Optional[float] = None  # None 用 POSE_DEPTH_DEFAULT_STRENGTH
    pose_start: Optional[float] = None     # None 用 POSE_DEPTH_DEFAULT_START
    pose_end: Optional[float] = None       # None 用 POSE_DEPTH_DEFAULT_END
    # 骨架参考图在视觉编码器的注意力占比（None 用默认常量）
    pose_image_strength: Optional[float] = None

# ===== 生成模式 =====
# 门户只保留直出；种子项目（点喜欢推进）随 Qwen 一起下线。
MODES = ("direct",)
# 服务端记住当前模式与步数，前端切换后回读校验
STATE = {"mode": "direct", "steps": 50,
         "unet": DEFAULT_UNET, "randomness": RANDOMNESS_DEFAULT, "loras": [],
         # 用户自定义负面提示词：空串＝走 MOSS 默认负向
         "negative": "",
         # SLG 跳层引导：官方模板默认开，可关掉做 A/B
         "slg": True,
         # Base+SFT 分层融合预设（none=不融合）
         "fusion": "none"}

SETTING_KEYS = ("mode", "steps", "unet", "randomness", "loras", "negative", "slg", "fusion")

# 优化改进（点喜欢推进的种子项目）随 Qwen 一起下线：门户只剩单轮直出。

def compose_prompt(prompt: str, mode: str) -> str:
    """两档都不改写提示词，原样提交。保留此函数便于以后接入改写。"""
    return (prompt or "").strip()

# ===== API =====
TASKS = {}  # task_id -> {status: running/done/timeout, count, prompt, seed}
# 已完成任务只保留最近 N 条，其余淘汰，避免提示词/子任务列表常驻内存无限增长
TASKS_KEEP_FINISHED = 20

# 出图完成事件唤醒（由 progress_ws 收到 ComfyUI 完成消息时 set，无 WS 时 0.35s 超时兜底）
_TASK_WAKE = {}
# 缩略图与 alpha 检测放到后台小线程池，不阻塞图片入库与「出一张露一张」的上报
_THUMB_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="zx-thumb")


def _prune_tasks():
    """淘汰最旧的已完成任务；running 永不淘汰（前端还在轮询）"""
    finished = [tid for tid, t in TASKS.items()
                if t.get("status") in ("done", "error", "timeout")]
    excess = len(finished) - TASKS_KEEP_FINISHED
    if excess > 0:
        for tid in finished[:excess]:
            TASKS.pop(tid, None)

def _post_prompt(wf) -> str:
    r = HTTP.post(f"{COMFYUI}/prompt", json={"prompt": wf, "client_id": PORTAL_CLIENT_ID}, timeout=10)
    r.raise_for_status()
    return r.json()["prompt_id"]

def _submit_one(prompt: str, count: int, width: int, height: int, seed: int, prefix: str,
                steps: int = None, boxes: list = None, images: List[str] = None) -> str:
    """向 ComfyUI 提交一个子任务，返回 prompt_id（按当前架构选工作流与对齐规则）"""
    arch = current_arch()
    # 只认当前架构下真实存在的 LoRA；H3 下会自动剔掉 STATE 里残留的 MOSS LoRA，避免跨架构误挂
    active_loras = normalize_loras(STATE.get("loras") or [])
    if arch == "h3image":
        # 0×0 = 跟随参考图：把宽高交给节点自己取 image_1 的尺寸（无参考图时按 2048×2048 面积）
        if int(width) == 0 and int(height) == 0:
            wf = build_h3_image_workflow(prompt, seed, 0, 0, prefix=prefix,
                                         images=images, unet=unet_name(),
                                         loras=active_loras,
                                         steps=clamp_steps(unet_name(), STATE.get("steps")))
            return _post_prompt(wf)
        # H3 宽高必须 32 的倍数，像素预算 0.6~20MP；没有布局框、没有负向，步数跟随当前底模档位
        h3_st = clamp_steps(unet_name(), STATE.get("steps"))
        w = max(512, int(width) // H3_CANVAS_MULT * H3_CANVAS_MULT)
        h = max(512, int(height) // H3_CANVAS_MULT * H3_CANVAS_MULT)
        mp = w * h / 1e6
        if mp > size_max_mp(arch) or mp < size_min_mp(arch):
            raise HTTPException(400, f"分辨率 {w}×{h}（{mp:.2f}MP）超出 H3-Image 允许范围 "
                                     f"{size_min_mp(arch)}~{size_max_mp(arch)}MP")
        wf = build_h3_image_workflow(prompt, seed, w, h, prefix=prefix,
                                     images=images, unet=unet_name(),
                                     loras=active_loras, steps=h3_st)
        return _post_prompt(wf)
    steps = int(steps or STATE["steps"])
    # 分辨率校验：MOSS 要求 16 倍数 + 0.25~4MP，超限直接 400
    w = max(256, int(width) // 16 * 16)
    h = max(256, int(height) // 16 * 16)
    mp = w * h / 1e6
    if mp > size_max_mp(arch) or mp < size_min_mp(arch):
        raise HTTPException(400, f"分辨率 {w}×{h}（{mp:.2f}MP）超出 MOSS 允许范围 "
                                 f"{size_min_mp(arch)}~{size_max_mp(arch)}MP")
    # 布局框只改提交给 ComfyUI 的文本形态（JSON layout prompt），不写回任务的原始描述
    final_prompt = build_moss_layout_prompt(prompt, boxes, w, h) if boxes else prompt
    wf = build_moss_workflow(final_prompt, seed, w, h, count,
                             prefix=prefix, steps=steps,
                             negative=STATE.get("negative") or "",
                             loras=active_loras)
    return _post_prompt(wf)

def submit_gen(prompt: str, count: int, width: int, height: int, seed=None, mode="direct", round_no=0,
               boxes: list = None, images: List[str] = None):
    """提交生成任务，返回 (task_id, seed)。后台轮询 ComfyUI 完成后写 DB。

    每张单独提交、各用一颗独立种子：同一批出的图构图差异比单次 batch 更明显，
    时间与 batch 基本一致（batch 的耗时本来就是线性叠加）。
    images：H3-Image 的参考图文件名（已在 ComfyUI input 目录，任务结束后按临时文件清掉）
    """
    import random, uuid
    task_id = uuid.uuid4().hex[:12]
    arch = current_arch()
    imgs = [str(x) for x in (images or []) if x] if arch == "h3image" else []
    if len(imgs) > H3_MAX_REFS:
        raise HTTPException(400, f"H3-Image 参考图最多 {H3_MAX_REFS} 张，收到 {len(imgs)} 张")
    final_prompt = compose_prompt(prompt, mode if mode in MODES else "direct")
    total = max(1, int(count))
    children = []
    first_seed = None
    for n in range(total):
        s = random.randint(1, 2**31) if seed is None else int(seed) + n
        if first_seed is None:
            first_seed = s
        children.append({"pid": None, "prompt": final_prompt, "seed": s, "count": 1, "done": False})
    _prune_tasks()
    TASKS[task_id] = {"status": "running", "count": total, "prompt": final_prompt,
                      "seed": first_seed, "mode": mode, "likes": 0, "children": children,
                      "round": int(round_no or 0),
                      "steps": (clamp_steps(unet_name(), STATE.get("steps"))),
                      "arch": arch,
                      "engine": ("ref2img" if imgs else ("layout" if boxes else "txt2img")),
                      "boxes": boxes or None,
                      "refs": imgs or None,
                      "temp_inputs": imgs or None,
                      "seeds": [c["seed"] for c in children]}
    submit_err = None
    for n, ch in enumerate(children):
        try:
            ch["pid"] = _submit_one(final_prompt, 1, width, height, ch["seed"],
                                    f"{prefix_of(arch)}_{task_id[:8]}_{n}", boxes=boxes,
                                    images=imgs)
        except Exception as e:
            # 部分提交失败：已排队的子任务仍必须收图，不能整任务标 error 后无人收（孤儿图）。
            # 没提交成功的（含本张）标记 done 跳过收图并记 warning，其余不再继续提交。
            submit_err = e
            for rest in children[n:]:
                rest["done"] = True
                rest["pid"] = None
            TASKS[task_id].setdefault("warnings", []).append(f"第{n+1}张起提交失败: {e}")
            break
    if not any(c.get("pid") for c in children):
        TASKS[task_id]["status"] = "error"
        # 尺寸/参数校验本来就是 HTTPException(400)，别被包装成 500 掩盖真实原因
        if isinstance(submit_err, HTTPException):
            raise submit_err
        raise HTTPException(500, f"ComfyUI 提交失败: {submit_err}")
    threading.Thread(target=poll_task, args=(task_id,), daemon=True).start()
    return task_id, first_seed

def load_settings():
    """启动时读回上次保存的设置；值不合法（例如底模文件已删除）就保持默认"""
    try:
        d = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return
    name = str(d.get("unet") or "")
    if unet_readable(name):
        STATE["unet"] = name
    # 步数先落当前底模推荐默认步数，再接受滑块范围内的任意整数步覆盖
    STATE["steps"] = default_steps(STATE.get("unet"))
    try:
        lo_s, hi_s = step_range(STATE.get("unet"))
        if d.get("steps") is not None and lo_s <= int(d["steps"]) <= hi_s:
            STATE["steps"] = int(d["steps"])
    except Exception:
        pass
    # SLG 开关：只接受布尔
    if isinstance(d.get("slg"), bool):
        STATE["slg"] = d["slg"]
    # 随机性档位：非法值保持默认
    rkey = str(d.get("randomness") or "")
    if rkey in RANDOMNESS_OPTIONS:
        STATE["randomness"] = rkey
    # LoRA 也从设置里读回；文件已删掉的就自动剔除，不留悬空项
    STATE["loras"] = normalize_loras(d.get("loras") or [])
    # 负面提示词：只接受字符串，超长截断到上限
    try:
        STATE["negative"] = str(d.get("negative") or "")[:NEGATIVE_MAX_LEN]
    except Exception:
        pass
    if str(d.get("fusion") or "none") in ("none",) + MOSS_FUSION_PRESETS:
        STATE["fusion"] = str(d.get("fusion") or "none")
    # 底模确定后按当前底模滑块范围校正步数：范围内保留，否则回落推荐默认步数
    lo_s, hi_s = step_range(STATE.get("unet"))
    if not (lo_s <= STATE["steps"] <= hi_s):
        STATE["steps"] = default_steps()

_SETTINGS_LOCK = threading.Lock()


def save_settings():
    # 原子写入：先写同目录临时文件再替换，避免步数滑块与 LoRA 请求并发写坏 settings.json
    with _SETTINGS_LOCK:
        try:
            tmp = SETTINGS_PATH.with_name(SETTINGS_PATH.name + ".tmp")
            tmp.write_text(
                json.dumps({k: STATE[k] for k in SETTING_KEYS}, ensure_ascii=False, indent=2),
                encoding="utf-8")
            os.replace(tmp, SETTINGS_PATH)
        except Exception:
            pass

load_settings()

def _join_extra(base: str, extra: str) -> str:
    """把「补充要求」追加到原描述尾部，不改写原文。"""
    b = (base or "").strip()
    e = (extra or "").strip()
    if not e:
        return b
    if not b:
        return e
    return b + "，" + e

@app.post("/api/generate")
async def generate(req: GenRequest):
    if current_arch() == "h3image":
        hm = (req.h3_mode or "fusion").strip()
        if hm in ("char_swap", "refine", "inpaint") or req.speed:
            return await _submit_h3_special(req, hm)
    mode = "direct"
    # 架构分派只在这里和 _submit_one 里发生，其它地方一律读 caps/arch，不写死架构名
    arch = current_arch()
    images = [str(x) for x in (req.images or []) if x]
    if images and not arch_caps().get("refs"):
        raise HTTPException(400, "当前底模不支持参考图")
    for name in images:
        if not (COMFY_INPUT / Path(name).name).is_file():
            raise HTTPException(400, f"参考图不存在: {name}")
    boxes = req.boxes if arch == "moss" else None
    task_id, seed = submit_gen(req.prompt, req.count, req.width, req.height, req.seed, mode,
                               boxes=boxes, images=images)
    return {"task_id": task_id, "seed": seed, "mode": mode,
            "arch": arch, "refs": len(images),
            "prompt_len": len(compose_prompt(req.prompt, mode)),
            "layout": bool(boxes)}

def _stage_h3_source(filename: str, target_mp: float = 1.0, mult: int = 32):
    """把源图按目标像素预算缩放、对齐到 mult 倍数，写入 ComfyUI input 临时文件（返回文件名与宽高）"""
    from PIL import Image
    src = COMFY_INPUT / Path(filename or "").name
    if not src.is_file():
        raise HTTPException(400, "源图不存在，请重新上传参考图")
    with Image.open(src) as im:
        im = im.convert("RGB")
        w0, h0 = im.size
        scale = math.sqrt((target_mp * 1_000_000) / max(1, w0 * h0))
        w = max(mult, int(round(w0 * scale / mult)) * mult)
        h = max(mult, int(round(h0 * scale / mult)) * mult)
        im2 = im.resize((w, h), Image.LANCZOS) if (w, h) != (w0, h0) else im
        name = f"zx_h3src_{secrets.token_hex(8)}.png"
        im2.save(COMFY_INPUT / name, "PNG")
    return name, w, h


def _stage_h3_mask(mask_name: str, w: int, h: int):
    """把前端涂抹画板生成的蒙版 PNG 规范成纯黑白 RGB 并缩放到输出尺寸，存临时文件"""
    from PIL import Image
    src = COMFY_INPUT / Path(mask_name or "").name
    if not src.is_file():
        raise HTTPException(400, "遮罩图不存在，请重新涂抹")
    with Image.open(src) as im:
        if im.mode == "RGBA":
            bg = Image.new("RGB", im.size, (0, 0, 0))
            bg.paste(im, mask=im.getchannel("A"))
            im = bg
        im = im.convert("L").resize((int(w), int(h)), Image.BILINEAR)
        im = im.point(lambda v: 255 if v >= 128 else 0, mode="L")
        ext = im.getextrema()
        if ext[1] == 0:
            raise HTTPException(400, "还没有涂抹区域：在要改的位置涂白后再生成")
        name = f"zx_stg_mask_{secrets.token_hex(8)}.png"
        im.save(COMFY_INPUT / name, "PNG")
    return name


async def _submit_h3_special(req: GenRequest, hm: str):
    """H3 角色替换 / 精修放大 / 局部重绘 / pDMD 2步极速：统一走 _submit_custom 任务与轮询管线"""
    caps = arch_caps()
    images = [Path(str(x)).name for x in (req.images or []) if str(x or "").strip()]
    for nm in images:
        if not (COMFY_INPUT / nm).is_file():
            raise HTTPException(400, f"参考图不存在：{nm}，请重新上传")
    active_loras = normalize_loras(STATE.get("loras") or [])
    count = max(1, min(8, int(req.count or 1)))
    temp_inputs = []
    prompt_txt = (req.prompt or "").strip()
    h3_steps = clamp_steps(unet_name(), STATE.get("steps"))

    if hm == "char_swap":
        if not caps.get("char_swap"):
            raise HTTPException(400, "角色替换适配器未就位（需下载 h3_image_character_swap_v1.safetensors）")
        if len(images) < 2:
            raise HTTPException(400, "角色替换需要 2 张图：第 1 张放要改的原照片，第 2 张放目标角色图")
        src_name, w, h = _stage_h3_source(images[0], target_mp=1.0, mult=H3_CANVAS_MULT)
        temp_inputs.append(src_name)
        refs = [src_name] + images[1:]
        full_prompt = (prompt_txt if "<Picture" in prompt_txt
                       else H3_CHAR_SWAP_DEFAULT + ((" " + prompt_txt) if prompt_txt else ""))
        loras = [{"name": H3_CHAR_SWAP_LORA, "strength": 1.0}] + active_loras

        def build(seed, idx):
            return build_h3_image_workflow(full_prompt, seed, 0, 0,
                                           prefix=f"H3SW_{uuid.uuid4().hex[:6]}_{idx}",
                                           images=refs, unet=unet_name(), loras=loras,
                                           follow_source_size=True, steps=h3_steps)
        task_id, seed = _submit_custom(build, count, req.seed, full_prompt, h3_steps,
                                       "h3_char_swap", extra={"temp_inputs": temp_inputs})
        return {"task_id": task_id, "seed": seed, "mode": "direct", "arch": "h3image",
                "engine": "h3_char_swap", "h3_mode": "char_swap", "refs": len(refs), "steps": h3_steps}

    if hm == "refine":
        if not caps.get("refine"):
            raise HTTPException(400, "当前底模未开放参考图精修")
        if len(images) < 1:
            raise HTTPException(400, "精修放大需要先放 1 张要精修的参考图")
        mp = max(1.0, min(16.0, float(req.refine_mp or 4.0)))
        from PIL import Image
        with Image.open(COMFY_INPUT / images[0]) as im:
            w0, h0 = im.size
        sc = math.sqrt(mp * 1_000_000 / max(1, w0 * h0))
        w = max(32, int(round(w0 * sc / H3_CANVAS_MULT)) * H3_CANVAS_MULT)
        h = max(32, int(round(h0 * sc / H3_CANVAS_MULT)) * H3_CANVAS_MULT)
        extra = prompt_txt if prompt_txt and prompt_txt not in H3_REFINE_BASE else ""
        full_prompt = H3_REFINE_BASE + ((" | " + extra) if extra else "")

        def build(seed, idx):
            return build_h3_image_workflow(full_prompt, seed, w, h,
                                           prefix=f"H3RF_{uuid.uuid4().hex[:6]}_{idx}",
                                           images=[images[0]], unet=unet_name(),
                                           loras=active_loras, steps=h3_steps)
        task_id, seed = _submit_custom(build, count, req.seed, full_prompt, h3_steps,
                                       "h3_refine", extra={"ref_image": images[0]})
        return {"task_id": task_id, "seed": seed, "mode": "direct", "arch": "h3image",
                "engine": "h3_refine", "h3_mode": "refine", "width": w, "height": h, "steps": h3_steps}

    if hm == "inpaint":
        if not caps.get("mask_edit"):
            raise HTTPException(400, "当前底模未开放遮罩局部重绘")
        if len(images) < 1:
            raise HTTPException(400, "局部重绘需要先放 1 张底图")
        if not req.mask:
            raise HTTPException(400, "请先点「涂抹修改区域」画出要改的位置")
        mp = max(1.0, min(16.0, float(req.refine_mp or 4.0)))
        from PIL import Image
        with Image.open(COMFY_INPUT / images[0]) as im:
            w0, h0 = im.size
        sc = math.sqrt(mp * 1_000_000 / max(1, w0 * h0))
        w = max(32, int(round(w0 * sc / H3_CANVAS_MULT)) * H3_CANVAS_MULT)
        h = max(32, int(round(h0 * sc / H3_CANVAS_MULT)) * H3_CANVAS_MULT)
        src_name, _, _ = _stage_h3_source(images[0], target_mp=mp, mult=H3_CANVAS_MULT)
        # 确保源图尺寸与画布 w/h 完全一致（_stage_h3_source 同公式计算）
        msk_name = _stage_h3_mask(req.mask, w, h)
        temp_inputs.extend([src_name, msk_name])
        full_prompt = prompt_txt or H3_INPAINT_DEFAULT

        def build(seed, idx):
            return build_h3_image_workflow(full_prompt, seed, w, h,
                                           prefix=f"H3IN_{uuid.uuid4().hex[:6]}_{idx}",
                                           images=[src_name], unet=unet_name(),
                                           loras=active_loras, inpaint_mask=msk_name,
                                           steps=h3_steps)
        task_id, seed = _submit_custom(build, count, req.seed, full_prompt, h3_steps,
                                       "h3_inpaint", extra={"temp_inputs": temp_inputs})
        return {"task_id": task_id, "seed": seed, "mode": "direct", "arch": "h3image",
                "engine": "h3_inpaint", "h3_mode": "inpaint", "width": w, "height": h, "steps": h3_steps}

    # hm == fusion 且勾了极速 2 步（仅纯文生图）
    if not caps.get("speed"):
        raise HTTPException(400, "H3 极速 2 步加速 LoRA 未就位")
    if images:
        raise HTTPException(400, "极速 2 步只支持无参考图的纯文生图；带参考图时请关掉极速")
    if not prompt_txt:
        raise HTTPException(400, "先写一句提示词再生成")
    w = max(512, int(req.width or 2048) // H3_CANVAS_MULT * H3_CANVAS_MULT)
    h = max(512, int(req.height or 2048) // H3_CANVAS_MULT * H3_CANVAS_MULT)
    mp = w * h / 1e6
    if mp > size_max_mp("h3image") or mp < size_min_mp("h3image"):
        raise HTTPException(400, f"分辨率 {w}×{h}（{mp:.2f}MP）超出 H3 允许范围")

    def build_speed(seed, idx):
        return build_h3_image_workflow(prompt_txt, seed, w, h,
                                       prefix=f"H3PD_{uuid.uuid4().hex[:6]}_{idx}",
                                       images=None, unet=unet_name(),
                                       loras=active_loras, speed=True, steps=2)
    task_id, seed = _submit_custom(build_speed, count, req.seed, prompt_txt, 2,
                                   "h3_speed", extra={})
    return {"task_id": task_id, "seed": seed, "mode": "direct", "arch": "h3image",
            "engine": "h3_speed", "h3_mode": "speed", "width": w, "height": h, "steps": 2}


@app.get("/api/mode")
def get_mode():
    return mode_state()


def mode_state() -> dict:
    """门户运行态全量下发：GET 与 POST /api/mode 共用，保证切底模后前端拿到同一份口径"""
    caps = arch_caps()
    arch = current_arch()
    # 只回当前架构真正能挂的 LoRA；H3 下不会把 STATE 里残留的 MOSS LoRA 当成已启用下发
    active_loras = normalize_loras(STATE.get("loras") or []) if caps.get("lora") else []
    return {
        "mode": STATE["mode"],
        "steps": (clamp_steps(unet_name(), STATE.get("steps"))),
        "unet": unet_name(),
        "unet_options": list_unets(),
        "arch": arch,
        # 能力表：前端只按这里渲染控件，避免出现「看得见但没作用」的假功能
        "caps": caps,
        # 步数滑块范围与推荐默认步数按「当前底模」下发，前端直接用这个渲染，不再自己写死
        "step_range": list(step_range()),
        "default_steps": int(default_steps()),
        "step_options": list(step_options()),
        "step_note": step_note(),
        "sampling": sampling_of(),
        "randomness": STATE.get("randomness", RANDOMNESS_DEFAULT),
        "randomness_options": list(RANDOMNESS_OPTIONS.keys()),
        "slg": bool(STATE.get("slg", True)) and bool(caps.get("slg")),
        "loras": active_loras,
        "lora_options": list_loras(),
        "negative": STATE.get("negative") or "",
        # 负向是否真的参与引导：H3 是 CFG 1 的单分支，负向永不被读，前端据此收起输入框
        "negative_effective": bool(caps.get("neg_prompt")),
        "size_options": size_options_of(arch),
        "size_max_mp": size_max_mp(arch),
        "size_min_mp": size_min_mp(arch),
        "ref_max": int(caps.get("ref_max") or 0),
        # 参考图在提示词里的点名写法（H3 才有；没有参考图能力就是空串）
        "ref_syntax": "<Picture n>" if caps.get("refs") else "",
        # 编辑专线：格式选项按 ComfyUI 节点支持的三种下发，默认官方 edit LoRA 格式
        "edit_formats": list(EDIT_FORMATS),
        "edit_format": EDIT_FORMAT_DEFAULT,
        "edit_lora": lora_exists(EDIT_LORA) and arch == "moss",
        # 控制专线：适配器 + MoGe 是否就位
        "control_lora": lora_exists(CONTROL_LORA) and arch == "moss",
        "moge": (MOGE_DIR / MOGE_FILE).is_file() and arch == "moss",
        "available": {"direct": True,
                      "edit": bool(caps.get("img_edit")),
                      "control": bool(caps.get("color_depth_control"))},
        "fusion": STATE.get("fusion", "none") if caps.get("fusion") else "none",
        "fusion_options": [
            {"value": "none", "label": "不融合（用当前底模原权重）"},
            {"value": "Base-preserve", "label": "Base 为主 · 保构图自然感"},
            {"value": "Balanced", "label": "均衡融合 · 自然感+细节"},
            {"value": "SFT-detail", "label": "SFT 细节增强 · 排版材质"},
        ],
        "h3_char_swap_default": H3_CHAR_SWAP_DEFAULT,
        "h3_refine_base": H3_REFINE_BASE,
        "h3_inpaint_default": H3_INPAINT_DEFAULT,
        "ok": True,
    }

@app.post("/api/mode")
def set_mode(req: ModeRequest):
    """切换模式 / 步数 / 底模 / LoRA / 负向；字段都可单独提交，至少给一个。"""
    if all(v is None for v in (req.mode, req.steps, req.unet, req.unet_arch, req.randomness,
                               req.loras, req.negative, req.slg, req.fusion)):
        raise HTTPException(400, "没有要修改的设置")
    if req.mode is not None:
        if req.mode not in MODES:
            raise HTTPException(400, "未知模式")
        STATE["mode"] = req.mode
    # 先处理底模切换（会把步数重置为该底模推荐默认步数），后处理显式 steps，
    # 避免同一请求同时传 unet + steps 时显式 steps 被底模默认值覆盖
    if req.unet_arch is not None and req.unet is None:
        # 允许对当前选中的自定义底模单独改架构
        cur_name = STATE.get("unet") or ""
        ua = str(req.unet_arch or "").strip().lower()
        if ua not in ("moss", "h3image"):
            raise HTTPException(400, "底模架构只能是 moss 或 h3image")
        if cur_name not in UNET_META:
            save_custom_unet_arch(cur_name, ua)
    if req.unet is not None:
        name = Path((req.unet or "").strip()).name
        # 白名单内照旧；白名单外的真实 .safetensors 文件同样允许选用
        if name not in UNET_META and not unet_readable(name):
            raise HTTPException(400, "未在模型目录找到该底模文件（需大于 50MB 且扩展名为 .safetensors）：" + name)
        if not unet_readable(name):
            raise HTTPException(400, "底模文件不存在或未下载完整：" + name)
        if req.unet_arch is not None:
            ua = str(req.unet_arch or "").strip().lower()
            if ua not in ("moss", "h3image"):
                raise HTTPException(400, "底模架构只能是 moss 或 h3image")
            if name not in UNET_META:
                save_custom_unet_arch(name, ua)
        changed = (name != STATE.get("unet"))
        arch_changed = (name in UNET_META or _load_custom_unet_arch().get(name)) and (current_arch() != arch_of_unet(name))
        STATE["unet"] = name
        # 切底模或架构变化后按新底模推荐步数重置
        STATE["steps"] = default_steps(name)
        # 切换底模架构后清掉不属于新架构的已登记 LoRA，避免跨架构误挂
        STATE["loras"] = normalize_loras(STATE.get("loras") or [])
        # 切底模不再手动全卸模型：交给 ComfyUI DynamicVRAM 与 pinned RAM 缓存自动按需换出，
        # 保留共享编码器与已驻留权重，同架构多个 5GB 级底模在 24GB 显存可并存、切回更快。
    # 步数：按当前底模滑块范围校验，接受范围内任意整数步；超界或非整数明确 400 拒绝
    if req.steps is not None:
        lo_s, hi_s = step_range()
        try:
            s_val = int(req.steps)
        except Exception:
            raise HTTPException(400, "步数必须是整数")
        if not (lo_s <= s_val <= hi_s):
            raise HTTPException(400, f"当前底模步数范围 {lo_s}~{hi_s} 步（推荐 {default_steps()} 步）")
        STATE["steps"] = s_val
    if req.randomness is not None:
        rkey = (req.randomness or "").strip()
        if rkey not in RANDOMNESS_OPTIONS:
            raise HTTPException(400, "随机性只能是 " + " / ".join(RANDOMNESS_OPTIONS.keys()))
        STATE["randomness"] = rkey
    if req.slg is not None:
        STATE["slg"] = bool(req.slg)
    if req.fusion is not None:
        fk = (req.fusion or "none").strip()
        if fk not in ("none",) + MOSS_FUSION_PRESETS:
            raise HTTPException(400, "未知融合预设")
        STATE["fusion"] = fk
    if req.negative is not None:
        # 只做长度收敛，不做内容过滤：负面词写什么由主人决定；空串＝回到 MOSS 默认负向
        STATE["negative"] = str(req.negative or "")[:NEGATIVE_MAX_LEN]

    if req.loras is not None:
        # 只认目录里真实存在的文件；给空数组就是全部关掉。
        # 文件不存在的单独回给前端，让它显示出来而不是悄悄丢掉。
        kept = normalize_loras(req.loras)
        bad = []
        for it in (req.loras or []):
            n = str((it or {}).get("name") or "").strip()
            if n and not lora_exists(n):
                bad.append(n)
        STATE["loras"] = kept
        save_settings()
        resp = mode_state()
        if bad:
            resp["skipped"] = bad
        return resp
    save_settings()
    return mode_state()


# ===== 图像编辑 / 颜色深度控制（P4 / P5 专线）=====
def _align_size(width: int, height: int) -> tuple:
    """宽高 16 对齐 + MOSS 0.25~4MP 校验；超限直接 400"""
    w = max(256, int(width) // 16 * 16)
    h = max(256, int(height) // 16 * 16)
    mp = w * h / 1e6
    if mp > SIZE_MAX_MP["moss"] or mp < SIZE_MIN_MP["moss"]:
        raise HTTPException(400, f"分辨率 {w}×{h}（{mp:.2f}MP）超出 MOSS 允许范围 "
                                 f"{SIZE_MIN_MP['moss']}~{SIZE_MAX_MP['moss']}MP")
    return w, h


# ===== 姿势（骨架）渲染 =====
def _pose_bodies(points, bodies=None) -> list:
    """把入参收敛成「每人 18 点」的二维列表（最多 POSE_MAX_BODIES 人）。

    新接口传 bodies（[[18点], [18点]]）；老接口只传 points（18 点单人，或 18 的倍数平铺）。
    """
    src = []
    if bodies:
        src = bodies
    elif points:
        first = points[0] if points else None
        if first and isinstance(first, (list, tuple)) and first and isinstance(first[0], (list, tuple)):
            src = points          # points 里已经是按人分组的数据
        else:
            src = [points]        # 单人 18 点
    out = []
    for b in src:
        if not b:
            continue
        out.append(list(b)[:len(POSE_JOINTS)])
        if len(out) >= POSE_MAX_BODIES:
            break
    return out


def render_pose_png(points, width: int, height: int, bodies=None) -> bytes:
    """每人 18 个归一化关节 → DWPose 风格骨架 PNG（多人在同一张画布上叠加）。

    绘制规则照 comfyui_controlnet_aux 的 draw_bodypose：肢体用椭圆填充（颜色 ×0.6），
    关节实心圆用原色，纯黑背景；若点带第 4 参数透视系数 s，则按 s 近大远小缩放圆半径与肢体粗细（限幅保持 DWPose 风格）。坐标 0~1，超出会被夹紧。
    多人沿用同一套配色（与 DWPose 多人输出一致），靠位置区分，不做分色。
    """
    try:
        import cv2
        import numpy as np
    except Exception:
        raise HTTPException(500, "服务端缺少图像渲染依赖（cv2）")
    W, H = int(width), int(height)
    canvas = np.zeros((H, W, 3), np.uint8)
    # 基准按 DWPose 在约 1024px 画布上的视觉占比：关节圆半径约 7px、肢体半粗约 4.5px，随画布等比放大
    scale = max(W, H) / 1024.0
    stick = max(3.5, 4.5 * scale)
    jr = max(4.0, 7.0 * scale)

    groups = _pose_bodies(points, bodies)
    if not groups:
        raise HTTPException(400, "骨架是空的，先摆好身体再试")

    for body in groups:
        pts = []
        for i in range(len(POSE_JOINTS)):
            p = body[i] if i < len(body) else None
            if not p or len(p) < 2:
                pts.append(None)
                continue
            vis = 1 if (len(p) < 3 or p[2]) else 0
            x = max(0.0, min(1.0, float(p[0])))
            y = max(0.0, min(1.0, float(p[1])))
            # 可选第 4 参数：3D 透视大小系数（近处 >1 关节球/线粗，远处 <1 球小/线细），保持 DWPose 风格合理范围
            sc = float(p[3]) if len(p) >= 4 and p[3] else 1.0
            if sc != sc or sc <= 0:  # NaN/非正值兜底
                sc = 1.0
            sc = max(0.55, min(1.85, sc))
            pts.append((x * (W - 1), y * (H - 1), sc) if vis else None)

        for (k1, k2), color in zip(POSE_LIMBS, POSE_COLORS):
            p1, p2 = pts[k1 - 1], pts[k2 - 1]
            if p1 is None or p2 is None:
                continue
            x1, y1 = p1[0], p1[1]
            x2, y2 = p2[0], p2[1]
            length = math.hypot(x1 - x2, y1 - y2)
            if length < 1.0:
                continue
            mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
            angle = math.degrees(math.atan2(y2 - y1, x2 - x1))
            s_avg = (p1[2] + p2[2]) * 0.5
            s_vis = max(0.5, min(2.1, 1.0 + (s_avg - 1.0) * 2.2))
            stick_eff = max(2.2, min(11.0, stick * s_vis))
            poly = cv2.ellipse2Poly((int(mx), int(my)),
                                    (int(max(2.0, length / 2.0)), int(round(stick_eff))),
                                    int(angle), 0, 360, 1)
            cv2.fillConvexPoly(canvas, poly, [int(float(c) * 0.6) for c in color])

        # 远的关节先画、近的后画，近处大关节自然盖住远处连接处
        order = sorted([p for p in zip(pts, POSE_COLORS) if p[0] is not None], key=lambda item: item[0][2])
        for p, color in order:
            s_vr = max(0.48, min(2.2, 1.0 + (p[2] - 1.0) * 2.2))
            r_eff = int(round(max(2.5, min(16.0, jr * s_vr))))
            cv2.circle(canvas, (int(p[0]), int(p[1])), r_eff, color, thickness=-1)

    ok, buf = cv2.imencode(".png", canvas)
    if not ok:
        raise HTTPException(500, "骨架 PNG 编码失败")
    return buf.tobytes()


def _save_pose_png(points, width: int, height: int, bodies=None) -> str:
    """渲染并落到 ComfyUI input（LoadImage 只认这里），返回文件名"""
    data = render_pose_png(points, width, height, bodies=bodies)
    name = f"zx_pose_{secrets.token_hex(8)}.png"
    (COMFY_INPUT / name).write_bytes(data)
    return name


def _gc_uploaded_inputs(keep_hours: float = 24.0):
    """顺手清掉过期的本机上传图（只认 /api/upload 生成的 zx_<16位hex> 名字，不碰手工放的测试素材）"""
    now = time.time()
    for p in COMFY_INPUT.glob("zx_*"):
        try:
            stem = p.stem
            is_short = (len(stem) == 19 and stem.startswith("zx_"))
            is_staged = stem.startswith(("zx_pg_", "zx_stg_", "zx_h3src_"))
            if not (is_short or is_staged):
                continue
            if p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
                continue
            if now - p.stat().st_mtime > keep_hours * 3600:
                p.unlink(missing_ok=True)
        except Exception:
            pass


def _save_upload_b64(filename: str, data_b64: str) -> str:
    """base64 上传图落到 ComfyUI input 目录（LoadImage 只认这里），返回文件名。
    走 JSON+base64 而不是 multipart：本地 pydeps 没有 python-multipart，且门户上传一直是这条路子。"""
    raw = (data_b64 or "").strip()
    if raw.startswith("data:") and "," in raw:
        raw = raw.split(",", 1)[1]
    try:
        data = base64.b64decode(raw)
    except Exception:
        raise HTTPException(400, "图片数据不是合法 base64")
    if not data:
        raise HTTPException(400, "空文件")
    suffix = Path(filename or "").suffix.lower()
    if suffix not in (".png", ".jpg", ".jpeg", ".webp"):
        suffix = ".png"
    name = f"zx_{secrets.token_hex(8)}{suffix}"
    (COMFY_INPUT / name).write_bytes(data)
    _gc_uploaded_inputs()
    return name


def _copy_img_to_input(img_id: int) -> str:
    """把图库里的一张图复制进 ComfyUI input，返回文件名（编辑后由任务清理）"""
    conn = db()
    row = conn.execute("SELECT filename FROM images WHERE id=?", (img_id,)).fetchone()
    conn.close()
    if not row:
        raise HTTPException(404, "图片不存在")
    src = OUTPUT_DIR / row["filename"]
    if not src.is_file():
        raise HTTPException(404, "图片文件不存在")
    name = f"zx_{secrets.token_hex(8)}{src.suffix or '.png'}"
    shutil.copyfile(src, COMFY_INPUT / name)
    return name


def _submit_custom(build_fn, count: int = 1, seed=None, prompt_label: str = "",
                   steps: int = None, engine: str = "edit", extra: dict = None):
    """用自定义工作流构建器提交 N 张并挂轮询入库（编辑 / 控制共用）。
    build_fn(seed, index) -> ComfyUI 工作流 dict。"""
    import random
    task_id = uuid.uuid4().hex[:12]
    total = max(1, int(count))
    children, first = [], None
    for n in range(total):
        s = random.randint(1, 2**31) if seed is None else int(seed) + n
        if first is None:
            first = s
        children.append({"pid": None, "prompt": prompt_label, "seed": s, "count": 1, "done": False})
    _prune_tasks()
    TASKS[task_id] = {"status": "running", "count": total, "prompt": prompt_label,
                      "seed": first, "mode": "direct", "likes": 0, "children": children,
                      "round": 0, "steps": int(steps or STATE["steps"]),
                      "arch": current_arch(), "engine": engine,
                      "seeds": [c["seed"] for c in children], "task_tag": task_id[:8]}
    TASKS[task_id].update(extra or {})
    err = None
    for n, ch in enumerate(children):
        try:
            ch["pid"] = _post_prompt(build_fn(ch["seed"], n))
        except Exception as e:
            err = e
            for rest in children[n:]:
                rest["done"] = True
                rest["pid"] = None
            TASKS[task_id].setdefault("warnings", []).append(f"第{n+1}张起提交失败: {e}")
            break
    if not any(c.get("pid") for c in children):
        TASKS[task_id]["status"] = "error"
        if isinstance(err, HTTPException):
            raise err
        raise HTTPException(500, f"ComfyUI 提交失败: {err}")
    threading.Thread(target=poll_task, args=(task_id,), daemon=True).start()
    return task_id, first


@app.post("/api/upload")
async def upload_image(req: UploadRequest):
    """临时上传：base64 JSON，落到 ComfyUI input，返回文件名。
    用途按 caps 判定：MOSS 的编辑/控制附件，或 H3 的参考图（refs）。"""
    caps = arch_caps()
    if not (caps["img_edit"] or caps["color_depth_control"] or caps.get("refs")):
        raise HTTPException(400, "当前架构没有上传附件的入口")
    return {"ok": True, "name": _save_upload_b64(req.filename, req.data)}


@app.post("/api/edit")
async def edit_image(req: EditRequest):
    """MOSS 图像编辑：一句话改颜色/服装/背景，保人物与构图。
    支持 1–4 张参考图（第一张是主图），可选叠内容 LoRA。"""
    caps = arch_caps()
    if not caps["img_edit"]:
        raise HTTPException(400, "编辑 LoRA 未就位，编辑专线未开放")
    inst = (req.instruction or "").strip()
    if not inst:
        raise HTTPException(400, "请写编辑指令，例如「把外套换成红色皮夹克」")
    refs: List[str] = []
    temp_list: List[str] = []
    if req.img_id is not None:
        ref_name = _copy_img_to_input(int(req.img_id))
        refs.append(ref_name)
        temp_list = [ref_name]        # 从图库复制的副本，任务结束就删
    elif req.image:
        cand = COMFY_INPUT / Path(req.image).name
        if not cand.is_file():
            raise HTTPException(400, "参考图不存在")
        refs.append(cand.name)
        temp_list = []                # 用户本机上传的原图留着，方便换指令连续重跑
    else:
        raise HTTPException(400, "缺少参考图：传图库 img_id 或已上传的文件名")
    # 附加参考图槽：前端上传的直接给文件名；从图库挑的给 img:<id>，这里复制进 input
    for nm in (req.images or []):
        raw = str(nm or "").strip()
        if not raw:
            continue
        if raw.startswith("img:"):
            try:
                iid = int(raw[4:])
            except Exception:
                raise HTTPException(400, f"附加参考图 img_id 不合法：{raw}")
            copied = _copy_img_to_input(iid)
            if copied not in refs:
                refs.append(copied)
                temp_list.append(copied)
            continue
        nm = Path(raw).name
        if not (COMFY_INPUT / nm).is_file():
            raise HTTPException(400, f"附加参考图不存在：{nm}")
        if nm not in refs:
            refs.append(nm)
    if len(refs) > EDIT_REF_MAX:
        raise HTTPException(400, f"参考图最多 {EDIT_REF_MAX} 张")
    content = edit_content_loras(req.loras, req.lora_strength)
    w, h = _align_size(req.width, req.height)
    tag = uuid.uuid4().hex[:8]
    neg = req.negative if req.negative is not None else (STATE.get("negative") or "")

    def build(seed, idx):
        return build_moss_edit_workflow(inst, refs, seed, w, h,
                                        strength=req.image_strength, steps=req.steps,
                                        negative=neg, edit_format=req.edit_format,
                                        prefix=f"MOSSEDIT_{tag}_{idx}",
                                        content_loras=content)

    task_id, seed = _submit_custom(build, 1, req.seed, inst, req.steps, "edit",
                                   extra={"ref_image": refs[0],
                                          "ref_images": refs,
                                          "temp_inputs": temp_list,
                                          "edit_loras": [c["name"] for c in content]})
    return {"task_id": task_id, "seed": seed, "engine": "edit",
            "width": w, "height": h, "edit_format": req.edit_format or EDIT_FORMAT_DEFAULT,
            "refs": len(refs), "loras": [c["name"] for c in content]}


@app.post("/api/control")
async def control_gen(req: ControlRequest):
    """MOSS 颜色/深度控制：色块定分区、深度定轮廓与姿态"""
    caps = arch_caps()
    if not caps["color_depth_control"]:
        raise HTTPException(400, "控制适配器或 MoGe 未就位，控制专线未开放")
    if not req.color_image and not req.depth_image:
        raise HTTPException(400, "至少要给一张色块图或深度图")
    for nm in (req.color_image, req.depth_image):
        if nm and not (COMFY_INPUT / Path(nm).name).is_file():
            raise HTTPException(400, f"控制图不存在：{nm}")
    w, h = _align_size(req.width, req.height)
    tag = uuid.uuid4().hex[:8]
    neg = req.negative if req.negative is not None else (STATE.get("negative") or "")
    # 默认不携带主页 LoRA（防干扰色块还原）；用户显式开启「叠加主页 LoRA」时按主页勾选携带
    loras = []
    if req.use_main_loras:
        reserved = {POSE_LORA, EDIT_LORA, CONTROL_LORA}
        for item in (STATE.get("loras") or [])[:4]:
            if not isinstance(item, dict):
                continue
            nm = Path(str(item.get("name") or "")).name
            if not nm or nm in reserved or nm in INTERNAL_LORAS or nm.startswith("_"):
                continue
            if lora_exists(nm):
                try:
                    st_w = max(0.0, min(2.0, float(item.get("strength", 0.8) or 0.8)))
                except (TypeError, ValueError):
                    st_w = 0.8
                loras.append({"name": nm, "strength": st_w})

    def build(seed, idx):
        return build_moss_control_workflow(
            req.prompt, seed, w, h,
            color_name=Path(req.color_image).name if req.color_image else None,
            depth_name=Path(req.depth_image).name if req.depth_image else None,
            depth_from_image=bool(req.depth_from_image),
            depth_preproc=req.depth_preproc,
            strength=req.strength, start=req.start_percent, end=req.end_percent,
            steps=req.steps, negative=neg, loras=loras,
            prefix=f"MOSSCtl_{tag}_{idx}")

    task_id, seed = _submit_custom(build, req.count, req.seed, (req.prompt or "").strip(),
                                   req.steps, "control",
                                   extra={"control": {"color": req.color_image,
                                                      "depth": req.depth_image,
                                                      "from_image": bool(req.depth_from_image),
                                                      "strength": req.strength}})
    return {"task_id": task_id, "seed": seed, "engine": "control", "width": w, "height": h}


def load_pose_presets() -> dict:
    """读取推荐预设库；文件缺失或坏了就返回空表，不让整个姿势页挂掉。"""
    try:
        return json.loads(POSE_PRESETS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"version": 0, "tiers": {}, "presets": []}


def content_loras(names, limit: int, strength: float = 1.0) -> List[dict]:
    """专线可叠的内容 LoRA：必须真实存在，且不能是 pose/edit/control 这三件套。"""
    reserved = {POSE_LORA, EDIT_LORA, CONTROL_LORA}
    out = []
    for n in (names or [])[:limit]:
        name = Path(str(n or "")).name
        if not name or name in reserved or name in INTERNAL_LORAS or name.startswith("_"):
            continue
        if not lora_exists(name):
            continue
        out.append({"name": name, "strength": max(0.0, min(2.0, float(strength)))})
    return out


def pose_content_loras(names) -> List[dict]:
    """姿势专线内容 LoRA：姿势线的权重固定 1.0（与预设库一致）。"""
    return content_loras(names, POSE_CONTENT_LORA_MAX, 1.0)


def edit_content_loras(names, strength: float = 0.8) -> List[dict]:
    """编辑专线内容 LoRA：默认 0.8，叠太满会压掉「保原姿势」。"""
    return content_loras(names, EDIT_CONTENT_LORA_MAX, strength)


@app.get("/api/pose_presets")
async def pose_presets():
    """推荐预设库下发：单人/双人 × SFW/NSFW 推荐清单 + 提示词模板 + 可用内容 LoRA。

    前端只按这里的 caps 渲染分段控件，不写死哪些分组该出现。
    """
    caps = arch_caps()
    data = load_pose_presets()
    reserved = {POSE_LORA, EDIT_LORA, CONTROL_LORA}
    content = [x for x in list_loras() if x["name"] not in reserved]
    return {
        "ok": True,
        "caps": {"pose_skeleton": caps["pose_skeleton"],
                 "pose_multi": caps["pose_multi"],
                 "pose_recommend": caps["pose_recommend"]},
        "max_bodies": POSE_MAX_BODIES,
        "canvas": data.get("canvas") or {"width": 1024, "height": 1360},
        "tiers": data.get("tiers") or {},
        "presets": data.get("presets") or [],
        "content_loras": content,
    }


@app.post("/api/pose")
async def pose_preview(req: PoseRequest):
    """关节坐标 → 骨架图，返回 base64 给前端实时预览（正式出图时后端另存一份）"""
    w, h = _align_size(req.width, req.height)
    bodies = _pose_bodies(req.points, req.bodies)
    png = render_pose_png([], w, h, bodies=bodies)
    return {"ok": True, "width": w, "height": h, "bodies": len(bodies),
            "png": "data:image/png;base64," + base64.b64encode(png).decode()}


_PG_CACHE = {"mtime": 0.0, "items": [], "by_id": {}}

def _pose_gallery_records() -> list:
    p = POSE_GALLERY_DIR / "data" / "pose-zh.json"
    if not p.is_file():
        return []
    try:
        mt = p.stat().st_mtime
        if _PG_CACHE["items"] and abs(mt - _PG_CACHE["mtime"]) < 1e-6:
            return _PG_CACHE["items"]
        items = json.loads(p.read_text(encoding="utf-8"))
        by_id = {str(it.get("id")): it for it in items if it.get("id")}
        _PG_CACHE.update({"mtime": mt, "items": items, "by_id": by_id})
        return items
    except Exception:
        return []


def _pose_facets(items: list) -> dict:
    def top_vals(key):
        cnt = {}
        for it in items:
            v = str(it.get(key) or "").strip()
            if v:
                cnt[v] = cnt.get(v, 0) + 1
        return [{"name": k, "count": v} for k, v in sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0]))]
    return {"systems": top_vals("体系"), "cats": top_vals("分类"), "angles": top_vals("角度")}


@app.get("/api/pose_gallery")
def pose_gallery_list(q: str = "", system: str = "", cat: str = "", angle: str = "",
                      offset: int = 0, limit: int = 48):
    """姿势图库分页检索（中文关键词 / 体系 / 动作分类 / 视角），缩略图走缓存接口，手机刷起来快"""
    items = _pose_gallery_records()
    q_s = (q or "").strip().lower()
    out = []
    for it in items:
        if system and str(it.get("体系") or "") != system:
            continue
        if cat and str(it.get("分类") or "") != cat:
            continue
        if angle and str(it.get("角度") or "") != angle:
            continue
        if q_s:
            hay = str(it.get("检索") or "") + " " + str(it.get("id") or "") + " " + str(it.get("姿势编号") or "")
            if q_s not in hay.lower():
                continue
        out.append(it)
    total = len(out)
    off = max(0, int(offset or 0))
    lim = max(1, min(96, int(limit or 48)))
    page = []
    for it in out[off:off + lim]:
        pid = str(it.get("id") or "")
        th_rel = str(it.get("缩略图") or "")
        im_rel = str(it.get("原图") or "")
        page.append({
            "id": pid,
            "name": str(it.get("姿势名称") or it.get("姿势编号") or pid),
            "no": str(it.get("姿势编号") or ""),
            "system": str(it.get("体系") or ""),
            "cat": str(it.get("分类") or ""),
            "angle": str(it.get("角度") or ""),
            "thumb": f"/api/pose_gallery/file/thumb/{Path(th_rel).name}" if th_rel else "",
            "full": f"/api/pose_gallery/file/full/{Path(im_rel).name}" if im_rel else "",
        })
    return {"ok": True, "total": total, "offset": off, "limit": lim, "items": page,
            "facets": _pose_facets(items)}


@app.get("/api/pose_gallery/file/{kind}/{fname}")
def pose_gallery_file(kind: str, fname: str):
    """只读服务姿势库 thumbs/ 或 img/ 下的单个图片文件（防目录穿越）"""
    sub = "thumbs" if kind == "thumb" else ("img" if kind == "full" else "")
    fn = Path(fname or "").name
    if not sub or fn != (fname or "") or not fn.lower().endswith((".jpg", ".jpeg", ".png")):
        raise HTTPException(404, "not found")
    p = (POSE_GALLERY_DIR / sub / fn).resolve()
    base = (POSE_GALLERY_DIR / sub).resolve()
    if not str(p).startswith(str(base)) or not p.is_file():
        raise HTTPException(404, "图片不存在")
    mt = "image/jpeg" if fn.lower().endswith((".jpg", ".jpeg")) else "image/png"
    return FileResponse(str(p), media_type=mt,
                        headers={"Cache-Control": "public, max-age=604800"})


@app.post("/api/pose_gallery/stage")
def pose_gallery_stage(req: dict):
    """把选中的姿势原图复制进 ComfyUI input（临时副本，出完图自动清），供深度/骨架提取使用"""
    pid = str((req or {}).get("id") or "").strip()
    rec = _pose_gallery_records() and _PG_CACHE["by_id"].get(pid)
    if not rec:
        items = _pose_gallery_records()
        rec = next((it for it in items if str(it.get("id")) == pid), None)
    if not rec:
        raise HTTPException(404, "没找到这个姿势，请重新选一张")
    rel = str(rec.get("原图") or "")
    src = (POSE_GALLERY_DIR / rel).resolve()
    base = POSE_GALLERY_DIR.resolve()
    if not str(src).startswith(str(base)) or not src.is_file():
        raise HTTPException(404, "姿势原图文件缺失")
    name = f"zx_pg_{secrets.token_hex(8)}.png"
    shutil.copyfile(src, COMFY_INPUT / name)
    from PIL import Image
    with Image.open(src) as im:
        w, h = im.size
    return {"ok": True, "name": name, "width": w, "height": h, "id": pid}


@app.post("/api/pose_gen")
async def pose_generate(req: PoseGenRequest):
    """统一姿势出图：深度锁形（DA2 letterbox）/ 骨架锁形（DWPose 开手脸+有效检测+自动回退）/ 手摆骨架。"""
    caps = arch_caps()
    p = (req.prompt or "").strip()
    if not p:
        raise HTTPException(400, "先写一句提示词，描述要生成的人物、服装与场景")

    neg0 = req.negative if req.negative is not None else (STATE.get("negative") or "")
    content = pose_selected_loras(req.loras)

    # A. 图库姿势 / 本机上传参考图（统一姿势抽屉主路径）
    if req.source_image:
        src_fn = Path(req.source_image).name
        src_path = COMFY_INPUT / src_fn
        if not src_path.is_file():
            raise HTTPException(400, "姿势参考图不存在，请重新选择或上传")
        req_method = (req.pose_method or "depth").strip()
        w, h = _align_size(req.width, req.height)
        notes = []

        # 深度锁形内部函数（供直接选择与骨架自动回退共用）
        async def run_depth(fallback_from_skel: bool):
            if not caps.get("pose_depth"):
                raise HTTPException(400, "深度锁形组件未就位（需控制 LoRA + Depth Anything V2）")
            lb_name, sw, sh = await asyncio.to_thread(_make_pose_depth_input, src_fn, w, h)
            # 提示词与负向词 100% 原句直出：不注入任何镜头词、裸肤词、体型 tag，也不追加负向词
            p_use, neg_use = p, neg0
            notes = []
            ref_ratio = (sw / max(1.0, float(sh)))
            cur_ratio = (w / max(1.0, float(h)))
            if abs(cur_ratio / max(1e-4, ref_ratio) - 1.0) > 0.14:
                notes.append(f"当前画布比例与参考白模不同（已按原比例等比补背景边，不裁切不拉伸；点「对齐白模比例」可 1:1 贴合取景）")
            if fallback_from_skel:
                notes.insert(0, "这张图没提取到骨骼关节（线稿白模常见），已自动改用深度锁形保住动作")
            extra_loras = list(content)  # 内容 LoRA 跟随主页勾选与强度
            steps_use = int(req.steps) if req.steps is not None else (
                clamp_steps(unet_name(), STATE.get("steps")))
            strength = max(0.05, min(5.0, float(req.pose_strength if req.pose_strength is not None else POSE_DEPTH_DEFAULT_STRENGTH)))
            st = max(0.0, min(1.0, float(req.pose_start if req.pose_start is not None else POSE_DEPTH_DEFAULT_START)))
            en = max(0.05, min(1.0, float(req.pose_end if req.pose_end is not None else POSE_DEPTH_DEFAULT_END)))
            tag = uuid.uuid4().hex[:8]

            def build(seed, idx):
                return build_moss_control_workflow(
                    p_use, seed, w, h, depth_name=lb_name, depth_from_image=False,
                    depth_preproc="depth_anything", depth_pre_aligned=False,
                    strength=strength, start=st, end=en,
                    steps=steps_use, negative=neg_use, loras=extra_loras,
                    prefix=f"MOSSPD_{tag}_{idx}", randomness="normal", slg=True)
            task_id, seed = _submit_custom(build, req.count, req.seed, p, steps_use,
                                           "pose_depth", extra={
                                               "temp_inputs": [lb_name], "pose": True,
                                               "pose_method": "depth"})
            return {"task_id": task_id, "seed": seed, "engine": "pose_depth",
                    "width": w, "height": h, "pose_method": "depth", "requested_method": req_method,
                    "notes": notes, "loras": [c["name"] for c in extra_loras]}

        if req_method == "depth":
            return await run_depth(False)

        # skel：先提骨架并检验是否真空，真空（白模线稿）自动回退深度锁形
        if not caps.get("pose_skeleton") or not (DWPOSE_BBOX_PATH.is_file() and DWPOSE_POSE_PATH.is_file()):
            raise HTTPException(400, "骨架提取组件未就位（需 DWPose 权重与姿势 LoRA）")
        lb_skel, skel_ok = await asyncio.to_thread(_render_pose_skel_letterbox, src_fn, w, h)
        if not skel_ok:
            (COMFY_INPUT / lb_skel).unlink(missing_ok=True)
            if caps.get("pose_depth"):
                return await run_depth(True)
            raise HTTPException(400, "这张图未识别到人体骨骼（线稿白模建议用「深度锁形」，或换一张真人动作参考照片）")

        p_use, neg_use = p, neg0
        notes = []
        img_st = float(req.pose_image_strength) if req.pose_image_strength is not None else None
        # 底模由工作流 UNETLoader 指定（SFT），ComfyUI 自动按名换模型，保留共享编码器缓存
        steps_use = int(req.steps or POSE_STEPS)
        tag = uuid.uuid4().hex[:8]

        def build_skel(seed, idx):
            return build_moss_pose_workflow(p_use, None, seed, w, h,
                                            steps=steps_use, negative=neg_use,
                                            content_loras=content,
                                            prefix=f"MOSSPDS_{tag}_{idx}",
                                            pose_from_image=lb_skel,
                                            pre_aligned=True,
                                            image_strength=img_st)
        task_id, seed = _submit_custom(build_skel, req.count, req.seed, p, steps_use,
                                       "pose", extra={
                                           "temp_inputs": [lb_skel], "pose": True,
                                           "pose_method": "skel",
                                           "pose_loras": [c["name"] for c in content]})
        return {"task_id": task_id, "seed": seed, "engine": "pose",
                "width": w, "height": h, "pose_method": "skel", "requested_method": req_method,
                "notes": notes, "loras": [c["name"] for c in content]}

    # B. 手摆骨架（黑底彩骨 PNG 已按目标 w×h 直接渲染，天然 1:1 不裁切）
    if not caps["pose_skeleton"]:
        raise HTTPException(400, "姿势控制 LoRA 未开放，手摆骨架不可用")
    bodies = _pose_bodies(req.points, req.bodies)
    if not bodies:
        raise HTTPException(400, "骨架是空的，先摆好身体再出图")
    if len(bodies) > 1 and not caps["pose_multi"]:
        raise HTTPException(400, "双人骨架未开放")
    live = sum(1 for b in bodies for x in b
               if x and len(x) >= 2 and (len(x) < 3 or x[2]))
    if live < 6:
        raise HTTPException(400, "骨架上的关节太少，先把身体摆出来再出图")
    w, h = _align_size(req.width, req.height)
    pose_name = _save_pose_png([], w, h, bodies=bodies)
    # 底模由工作流 UNETLoader 指定（SFT），ComfyUI 自动按名换模型，保留共享编码器缓存
    p_use, neg_use = p, neg0
    notes = []
    steps_use = int(req.steps or POSE_STEPS)

    def build(seed, idx):
        return build_moss_pose_workflow(p_use, pose_name, seed, w, h,
                                        steps=steps_use, negative=neg_use,
                                        content_loras=content)

    task_id, seed = _submit_custom(build, req.count, req.seed, p,
                                   steps_use, "pose",
                                   extra={"pose": True, "temp_inputs": [pose_name],
                                          "pose_bodies": len(bodies),
                                          "pose_tier": req.tier,
                                          "pose_loras": [c["name"] for c in content]})
    return {"task_id": task_id, "seed": seed, "engine": "pose",
            "width": w, "height": h, "pose_image": pose_name, "pose_method": "draw",
            "bodies": len(bodies), "notes": notes, "loras": [c["name"] for c in content]}


def build_moss_pose_workflow(prompt: str, pose_name: str, seed: int,
                             width: int, height: int, steps: int = None,
                             negative: str = "", prefix: str = "MOSSPOSE",
                             content_loras=None, pose_from_image: str = None,
                             fusion: str = None, pre_aligned: bool = False,
                             image_strength: float = None):
    """MOSS 姿势专线：pose LoRA + 骨架图（手摆渲染或 DWPose 从参考图现抽）当参考图。
    edit_format 固定 ai-toolkit，CFG 固定 4.0（低于 4 会乱加配件），底模固定 SFT。"""
    steps = int(steps if steps is not None else POSE_STEPS)
    neg_text = negative or POSE_DEFAULT_NEGATIVE
    # 姿势专线严格锁官方口径：满噪声起步（denoise=1.0）+ euler/simple + CFG 4.0，不受主页随机性滑条干扰
    denoise, samp, use_cfg = 1.0, POSE_SAMPLER, POSE_CFG
    img_st = float(POSE_SKEL_IMG_STRENGTH if image_strength is None else image_strength)
    # 姿势专线优先用官方 SFT 保证最佳锁形效果；若用户只装了自己的 MOSS 底模没下 SFT，自动回退当前底模避免报错
    pose_unet = MOSS_UNET_SFT if unet_readable(MOSS_UNET_SFT) else unet_name()
    wf = {
        "1": {"class_type": "UNETLoader", "inputs": {
            "unet_name": pose_unet, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {
            "clip_name": MOSS_TEXT_ENCODER, "type": "moss_image"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": MOSS_VAE}},
        "20": {"class_type": "LoraLoaderModelOnly", "inputs": {
            "model": ["1", 0], "lora_name": POSE_LORA, "strength_model": 1.0}},
        "5": {"class_type": "EmptyFlux2LatentImage", "inputs": {
            "width": int(width), "height": int(height), "batch_size": 1}},
        "14": {"class_type": "RandomNoise", "inputs": {"noise_seed": int(seed)}},
        "16": {"class_type": "CFGGuider", "inputs": {
            "model": ["20", 0], "positive": ["12", 0], "negative": ["13", 0],
            "cfg": float(use_cfg)}},
        "17": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": samp}},
        "18": {"class_type": "BasicScheduler", "inputs": {
            "model": ["20", 0], "scheduler": POSE_SCHEDULER,
            "steps": steps, "denoise": float(denoise)}},
        "19": {"class_type": "SamplerCustomAdvanced", "inputs": {
            "noise": ["14", 0], "guider": ["16", 0], "sampler": ["17", 0],
            "sigmas": ["18", 0], "latent_image": ["5", 0]}},
        "7": {"class_type": "VAEDecode", "inputs": {"samples": ["19", 0], "vae": ["3", 0]}},
        "8": {"class_type": "SaveImage", "inputs": {"filename_prefix": prefix, "images": ["7", 0]}},
    }
    if pose_from_image:
        wf["10"] = {"class_type": "LoadImage", "inputs": {"image": Path(pose_from_image).name}}
        if pre_aligned:
            skel_ref = ["10", 0]
        else:
            wf["11"] = {"class_type": "DWPreprocessor", "inputs": {
                "image": ["10", 0], "detect_hand": "enable", "detect_body": "enable",
                "detect_face": "enable", "resolution": 1024,
                "bbox_detector": DWPOSE_BBOX_CKPT, "pose_estimator": DWPOSE_POSE_CKPT}}
            skel_ref = ["11", 0]
    else:
        wf["10"] = {"class_type": "LoadImage", "inputs": {"image": pose_name}}
        skel_ref = ["10", 0]
    wf["12"] = {"class_type": "TextEncodeMOSSImageEdit", "inputs": {
        "clip": ["2", 0], "prompt": prompt, "vae": ["3", 0],
        "edit_format": "ai-toolkit", "images.image_0": skel_ref, "image_strength": img_st}}
    wf["13"] = {"class_type": "TextEncodeMOSSImageEdit", "inputs": {
        "clip": ["2", 0], "prompt": neg_text, "vae": ["3", 0],
        "edit_format": "ai-toolkit", "images.image_0": skel_ref, "image_strength": img_st}}
    wf["20"]["inputs"]["model"] = _moss_apply_fusion(wf, fusion)
    chain = ["20", 0]
    nid = 21
    for c in (content_loras or [])[:POSE_CONTENT_LORA_MAX]:
        wf[str(nid)] = {"class_type": "LoraLoaderModelOnly", "inputs": {
            "model": chain, "lora_name": c["name"],
            "strength_model": float(c.get("strength") or 1.0)}}
        chain = [str(nid), 0]
        nid += 1
    if content_loras:
        wf["16"]["inputs"]["model"] = chain
        wf["18"]["inputs"]["model"] = chain
    return wf


def _node_phase(node: str):
    """把工作流节点 id 映射到阶段：loading 加载模型 / preparing 准备编译 / sampler 采样器"""
    try:
        nid = int(node)
    except Exception:
        return None
    if current_arch() == "moss":
        # MOSS：1 UNET / 2 CLIP(moss_image) / 3 Flux2 VAE 加载；其余编码、latent、LoRA、SLG、
        # 控制（21/22 色块、61–65 深度/MoGe）都是采样前准备；19 才是真正采样
        if nid in (1, 2, 3):
            return "loading"
        if nid == 19:
            return "sampler"
        if nid >= 10:
            return "preparing"
    return None


def _child_slot(prompt_id: str):
    """根据 ComfyUI prompt_id 找到它是当前任务的第几张。
    多图是每张单独提交、各有独立 prompt_id，返回 (0-based 序号, 总数)；找不到返回 (None, None)。"""
    if not prompt_id:
        return None, None
    for task in TASKS.values():
        children = task.get("children") or []
        for i, ch in enumerate(children):
            if ch.get("pid") == prompt_id:
                return i, len(children)
    return None, None


# ===== 全局单连接事件监听：专收 ComfyUI 发给 zx-portal 的单张完成事件，立即唤醒 poll_task =====
_EVENT_LISTENER_STARTED = False


async def _comfy_event_listen_loop():
    while True:
        try:
            async with websockets.connect(COMFY_WS_EVENTS, max_size=None, ping_interval=20, ping_timeout=20) as ws:
                async for raw in ws:
                    try:
                        d = json.loads(raw)
                    except Exception:
                        continue
                    t = d.get("type")
                    data = d.get("data") or {}
                    if t == "executed" or t == "execution_success" or (t == "executing" and data.get("node") is None):
                        _wake_task_for_prompt(data.get("prompt_id"))
        except Exception:
            pass
        # ComfyUI 未启动或断线时静默退避重连
        await asyncio.sleep(2.0)


def _start_event_listener_once():
    global _EVENT_LISTENER_STARTED
    if _EVENT_LISTENER_STARTED:
        return
    _EVENT_LISTENER_STARTED = True

    def _runner():
        asyncio.run(_comfy_event_listen_loop())

    threading.Thread(target=_runner, daemon=True, name="zx-comfy-events").start()


_start_event_listener_once()


@app.websocket("/ws/progress")
async def progress_ws(ws: WebSocket):
    """代理 ComfyUI 的 WebSocket，精简成前端友好的阶段文字。
    该版本 ComfyUI 用 progress_state（节点状态）、progress（采样）、status（队列）。
    前端只连门户这一个 ws，消息量小、不暴露原始错误，手机端流畅。"""
    await ws.accept()
    current_slot = 0
    current_total = 1
    sampling_started = False
    last_key = ""

    async def _emit(out):
        nonlocal last_key
        # 同一张内采样每次都发；其余阶段在同一张内相同文字去重，避免刷屏
        key = str(out.get("slot")) + "|" + out["text"]
        if out["phase"] == "sampling" or key != last_key:
            last_key = key
            await ws.send_json(out)

    try:
        async with websockets.connect(COMFY_WS, max_size=None) as upstream:
            async for raw in upstream:
                try:
                    d = json.loads(raw)
                except Exception:
                    continue
                t = d.get("type")
                data = d.get("data") or {}
                out = None
                if t == "execution_start":
                    # 新一张开始执行：立刻按 prompt_id 定位槽位，避免沿用上一张的 current_slot
                    s, tot = _child_slot(data.get("prompt_id"))
                    if s is not None:
                        current_slot, current_total = s, tot
                    sampling_started = False
                    continue
                if t == "progress_state":
                    # 采样开始后以 progress 为准，避免文字回跳
                    if sampling_started:
                        continue
                    nodes = data.get("nodes") or {}
                    running = [nid for nid, info in nodes.items()
                               if isinstance(info, dict) and info.get("state") == "running"]
                    ph = None
                    for nid in running:
                        ph = _node_phase(str(nid))
                        if ph:
                            break
                    if ph == "loading":
                        out = {"phase": "loading", "slot": current_slot, "total": current_total,
                               "text": "正在加载模型"}
                    elif ph == "preparing":
                        out = {"phase": "preparing", "slot": current_slot, "total": current_total,
                               "text": "正在准备"}
                    elif ph == "sampler":
                        out = {"phase": "preparing", "slot": current_slot, "total": current_total,
                               "text": "正在编译"}
                elif t == "progress":
                    # progress 带 prompt_id，据此定位当前是第几张
                    s, tot = _child_slot(data.get("prompt_id"))
                    if s is None:
                        # 认不出是哪一张时宁可不发，也不要把别的骨架文字改错
                        continue
                    current_slot, current_total = s, tot
                    sampling_started = True
                    val, mx = data.get("value"), data.get("max")
                    out = {"phase": "sampling", "slot": current_slot, "total": current_total,
                           "value": val, "max": mx, "text": f"生成进度 {val}/{mx}"}
                elif t == "executing" and data.get("node") is None:
                    # ComfyUI 完成一个 prompt（对应单张图）时 node 为 None：立即唤醒收图并通知前端秒收这一张
                    tid = _wake_task_for_prompt(data.get("prompt_id"))
                    if tid:
                        out = {"phase": "item_done", "slot": current_slot, "total": current_total,
                               "text": "单张已出完"}
                elif t == "executed":
                    # SaveImage 节点出图回调更早触发，先唤醒后台收图（幂等查 history，未完成会自动跳过）
                    _wake_task_for_prompt(data.get("prompt_id"))
                elif t == "status":
                    rem = (data.get("status") or {}).get("exec_info", {}).get("queue_remaining")
                    if rem == 0 and sampling_started:
                        out = {"phase": "done", "slot": current_slot, "total": current_total,
                               "text": "完成"}
                if out:
                    await _emit(out)
    except WebSocketDisconnect:
        pass
    except Exception:
        # 静默：任何上游异常都不向前端暴露错误
        pass


@app.get("/api/task/{task_id}")
def get_task(task_id: str):
    t = TASKS.get(task_id)
    if not t:
        raise HTTPException(404, "任务不存在")
    return t

@app.get("/api/tasks/running")
def list_running_tasks():
    """还在生成中的任务清单：页面刷新后前端据此接管轮询（重建骨架 + pollTask），
    否则刷新会丢掉任务句柄，之后完成的图不再上墙（「刷新吞图」）。"""
    out = [{"task_id": tid, "count": int(t.get("count") or 1),
            "done_count": int(t.get("done_count") or 0)}
           for tid, t in TASKS.items() if t.get("status") == "running"]
    return {"tasks": out}

def _cleanup_temp(t):
    """删除编辑用的临时源图副本，不在 ComfyUI input 目录留垃圾"""
    for name in (t.get("temp_inputs") or []):
        try:
            (COMFY_INPUT / name).unlink(missing_ok=True)
        except Exception:
            pass

def _postprocess_thumbs(filenames, task, items):
    """后台补缩略图与真透明像素占比（不阻塞出图入库与逐张上屏）。"""
    ratios = {}
    for fn in filenames:
        p = OUTPUT_DIR / fn
        ratios[fn] = _alpha_ratio(p)
        _make_thumb(p)
    try:
        conn = db()
        for fn, ar in ratios.items():
            conn.execute("UPDATE images SET alpha_ratio=? WHERE filename=?", (float(ar), fn))
        conn.commit()
        conn.close()
    except Exception:
        pass
    for it in items:
        if it.get("filename") in ratios:
            it["alpha_ratio"] = ratios[it["filename"]]


def _task_id_for_prompt(prompt_id: str):
    """按 ComfyUI prompt_id 找门户 task_id（TASKS 规模小，遍历极快）。"""
    if not prompt_id:
        return None
    for tid, task in list(TASKS.items()):
        for ch in (task.get("children") or []):
            if ch.get("pid") == prompt_id:
                return tid
    return None


def _wake_task_for_prompt(prompt_id: str):
    tid = _task_id_for_prompt(prompt_id)
    ev = _TASK_WAKE.get(tid) if tid else None
    if ev is not None:
        ev.set()
    return tid


def poll_task(task_id: str):
    """后台收图：每个子任务独立提交、独立收图，每张一出完立刻单独入库并更新 done_count。

    严格保持「生成一张出一张」：绝不整批等待，单个子任务完成即更新该 child 的 done 与 t['done_count']。
    """
    t = TASKS.get(task_id)
    if not t:
        return
    children = t.get("children") or []
    budget_ticks = max(6000, 2400 * len(children))
    wake_ev = threading.Event()
    _TASK_WAKE[task_id] = wake_ev
    try:
        for _ in range(budget_ticks):
            # WS 出图事件毫秒级唤醒；无 WS 时最多 0.35s 兜底一轮（原先固定 sleep 1.0s）
            wake_ev.wait(0.35)
            wake_ev.clear()
            if t.get("status") == "cancelled":
                _cleanup_temp(t)
                return
            all_done = True
            for ch in children:
                if ch.get("done"):
                    continue
                try:
                    h = HTTP.get(f"{COMFYUI}/history/{ch['pid']}", timeout=5).json()
                except Exception:
                    all_done = False
                    continue
                if ch["pid"] not in h:
                    all_done = False
                    continue
                entry = h[ch["pid"]]
                outputs = entry.get("outputs", {})
                st = entry.get("status") or {}
                finished = bool(st.get("completed")) or st.get("status_str") in ("success", "error")
                got = 0
                new_items = []
                conn = db()
                for node_id, out in outputs.items():
                    imgs = out.get("images", [])
                    got += len(imgs)
                    for img in imgs:
                        fn = img["filename"]
                        # 先快速入库提交（alpha 先落 0 后台回填），保证出一张立刻可取到一张
                        cur = conn.execute(
                            "INSERT OR IGNORE INTO images (filename, prompt, seed, round, steps, arch, alpha_ratio, created_at) "
                            "VALUES (?,?,?,?,?,?,?,?)",
                            (fn, ch["prompt"], ch["seed"],
                             int(t.get("round") or 0), int(t.get("steps") or 0),
                             t.get("arch") or current_arch(), 0.0, time.time()))
                        if cur.rowcount and cur.lastrowid:
                            item = {"id": int(cur.lastrowid), "filename": fn,
                                    "seed": ch["seed"], "steps": int(t.get("steps") or 0),
                                    "arch": t.get("arch") or current_arch()}
                            t.setdefault("images", []).append(item)
                            new_items.append(item)
                conn.commit()
                conn.close()
                if new_items:
                    _THUMB_POOL.submit(_postprocess_thumbs, [x["filename"] for x in new_items], t, new_items)
                if got >= ch["count"] or finished:
                    ch["done"] = True
                    # 每完成一张立即刷新 done_count，前端下一次拉取马上逐张露图
                    t["done_count"] = sum(1 for c in children if c.get("done"))
                    if got < ch["count"]:
                        reason = ""
                        for msg in (st.get("messages") or []):
                            if isinstance(msg, (list, tuple)) and len(msg) >= 2 and msg[0] == "execution_error":
                                info = msg[1] if isinstance(msg[1], dict) else {}
                                em = str(info.get("exception_message") or info.get("exception_type") or "")
                                em = " ".join(em.split())[:240]
                                if em:
                                    reason = em
                                    break
                        t.setdefault("warnings", []).append(
                            (f"第{ch['seed']}号种子生成失败：" + reason) if reason else f"期望{ch['count']}张、实得{got}张")
                else:
                    all_done = False
            t["done_count"] = sum(1 for ch in children if ch.get("done"))
            if children and all_done:
                t["status"] = "done"
                _cleanup_temp(t)
                return
        t["status"] = "timeout"
        _cleanup_temp(t)
    finally:
        _TASK_WAKE.pop(task_id, None)


def _remove_thumb_for(filename) -> bool:
    """删除某张原图对应的 _thumbs/<stem>.jpg 缩略图，返回是否删到了文件。"""
    try:
        tp = THUMB_DIR / (Path(str(filename)).stem + ".jpg")
        if tp.exists():
            tp.unlink()
            return True
    except Exception:
        pass
    return False


def _gc_orphan_thumbs() -> int:
    """清理 _thumbs 中已没有任何对应原图（png/jpg/jpeg/webp）的孤儿缩略图，返回清理数量。"""
    removed = 0
    try:
        if not THUMB_DIR.is_dir():
            return 0
        exts = (".png", ".jpg", ".jpeg", ".webp")
        for tp in list(THUMB_DIR.glob("*.jpg")):
            has_src = any((OUTPUT_DIR / (tp.stem + ext)).is_file() for ext in exts)
            if not has_src:
                try:
                    tp.unlink()
                    removed += 1
                except Exception:
                    pass
    except Exception:
        pass
    return removed


def _make_thumb(path) -> None:
    """P6 缩略图：长边 320 的 JPG，手机网格用它，省流量省解码。失败静默（回退原图）。"""
    try:
        from PIL import Image
        THUMB_DIR.mkdir(parents=True, exist_ok=True)
        tp = THUMB_DIR / (Path(path).stem + ".jpg")
        if tp.exists():
            return
        with Image.open(path) as im:
            im = im.convert("RGB")
            w, h = im.size
            scale = min(1.0, 320 / max(w, h))
            if scale < 1.0:
                im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
            im.save(tp, "JPEG", quality=82)
    except Exception:
        pass

def _alpha_ratio(path) -> float:
    """真透明像素占比（alpha<250）。用于透明底校验与前端棋盘格/徽标。"""
    try:
        from PIL import Image
        with Image.open(path) as im:
            if im.mode != "RGBA":
                return 0.0
            hist = im.getchannel("A").histogram()
            return sum(hist[:250]) / max(1, im.width * im.height)
    except Exception:
        return 0.0

@app.get("/api/health")
def health():
    """P6 健康检查：门户自身 + ComfyUI 是否可达，前端状态点用。"""
    comfy = False
    try:
        comfy = HTTP.get(f"{COMFYUI}/system_stats", timeout=3).status_code == 200
    except Exception:
        pass
    return {"portal": True, "comfy": comfy}

@app.post("/api/task/{task_id}/cancel")
def cancel_task(task_id: str):
    """P6 取消：标记任务取消 + 打断 ComfyUI 当前采样并清空排队，轮询线程见 cancelled 即退出。"""
    t = TASKS.get(task_id)
    if not t:
        raise HTTPException(404, "任务不存在")
    t["status"] = "cancelled"
    try:
        HTTP.post(f"{COMFYUI}/interrupt", timeout=5)
        HTTP.post(f"{COMFYUI}/queue", json={"clear": True}, timeout=5)
    except Exception:
        pass
    _cleanup_temp(t)
    return {"ok": True, "status": "cancelled"}

@app.get("/api/images")
def list_images(limit: int = 60, offset: int = 0):
    conn = db()
    rows = conn.execute("SELECT * FROM images ORDER BY created_at DESC LIMIT ? OFFSET ?",
                        (max(1, min(200, int(limit))), max(0, int(offset)))).fetchall()
    conn.close()
    result = []
    for r in rows:
        fn = r["filename"]
        path = OUTPUT_DIR / fn
        if path.exists():
            st = path.stat()
            # ComfyUI 删图后文件名会从 00001 重新计数，同名文件换内容时手机端会命中旧缓存；
            # URL 带上文件时间戳，保证内容一变 URL 就变。
            _make_thumb(path)
            stem = Path(fn).stem
            result.append({
                "id": r["id"], "filename": fn, "prompt": r["prompt"],
                "seed": r["seed"], "liked": bool(r["liked"]),
                "round": int(r["round"] or 0),
                "steps": int(r["steps"] or 0),
                "arch": r["arch"] or "",
                "alpha_ratio": float(r["alpha_ratio"] or 0),
                "transparent": float(r["alpha_ratio"] or 0) > 0.3,
                "url": f"/images/{fn}?v={int(st.st_mtime_ns)}",
                "thumb_url": (f"/thumbs/{stem}.jpg?v={int(st.st_mtime_ns)}" if (THUMB_DIR / (stem + ".jpg")).is_file() else f"/images/{fn}?v={int(st.st_mtime_ns)}"),
                "size": st.st_size
            })
    return result

@app.delete("/api/images/{img_id}")
def delete_image(img_id: int):
    conn = db()
    row = conn.execute("SELECT filename FROM images WHERE id=?", (img_id,)).fetchone()
    if not row:
        raise HTTPException(404, "图片不存在")
    path = OUTPUT_DIR / row["filename"]
    if path.exists():
        path.unlink()
    _remove_thumb_for(row["filename"])
    conn.execute("DELETE FROM images WHERE id=?", (img_id,))
    conn.commit()
    conn.close()
    return {"ok": True}

@app.post("/api/gallery/clear")
def clear_gallery():
    """一键清空图库：删掉所有图片文件与记录，并把项目归零。
    只读 id / filename 两列，不碰提示词内容。"""
    conn = db()
    rows = conn.execute("SELECT id, filename FROM images").fetchall()
    names = [r["filename"] for r in rows if r["filename"]]
    files = 0
    for fn in names:
        p = OUTPUT_DIR / fn
        try:
            if p.exists():
                p.unlink()
                files += 1
        except Exception:
            pass
        _remove_thumb_for(fn)
    conn.execute("DELETE FROM images")
    conn.commit()
    conn.close()
    removed_thumbs = _gc_orphan_thumbs()
    return {"ok": True, "deleted": len(names), "files": files, "deleted_thumbs": removed_thumbs}

@app.get("/api/download/{img_id}")
def download_image(img_id: int):
    conn = db()
    row = conn.execute("SELECT filename FROM images WHERE id=?", (img_id,)).fetchone()
    conn.close()
    if not row:
        raise HTTPException(404)
    path = OUTPUT_DIR / row["filename"]
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path, filename=row["filename"], media_type="image/png")

@app.get("/api/scan")
def scan_output_dir():
    """扫描 output 目录，把已有图导入 DB"""
    conn = db()
    added = 0
    for f in sorted(OUTPUT_DIR.glob("*.png"), key=lambda x: x.stat().st_mtime, reverse=True):
        cur = conn.execute("SELECT id FROM images WHERE filename=?", (f.name,)).fetchone()
        if not cur:
            # 按 SaveImage 前缀推断来源架构；非 MOSS 的是历史遗留图（Qwen/ZImage 时代）
            nm = f.name
            a = "moss" if nm.startswith("MOSS") else "legacy"
            conn.execute("INSERT INTO images (filename, prompt, seed, arch, created_at) VALUES (?,?,?,?,?)",
                         (f.name, "(历史图片)", 0, a, f.stat().st_mtime))
            added += 1
    conn.commit()
    conn.close()
    return {"added": added}

# 静态文件
app.mount("/images", StaticFiles(directory=str(OUTPUT_DIR)), name="images")
THUMB_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/thumbs", StaticFiles(directory=str(THUMB_DIR)), name="thumbs")
app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")

if __name__ == "__main__":
    import uvicorn
    print("=" * 50)
    print("造相工坊 · ZaoXiang Studio 启动中...")
    print(f"ComfyUI: {COMFYUI}")
    print(f"图片目录: {OUTPUT_DIR}")
    print("门户: http://127.0.0.1:8000")
    print(f"局域网访问码(手机等设备首次输入): {PORTAL_TOKEN}")
    print("手机同局域网访问: http://<电脑IP>:8000")
    print("=" * 50)
    uvicorn.run(app, host="0.0.0.0", port=8000)