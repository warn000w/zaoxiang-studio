# 调研：MiniMax-H3-Image 本地部署方案

> 对象纠正：**MiniMax-H3-Image**（图像生成 + 图像编辑模型，2026-11-11 开源），
> 不是 MiniMax H3（视频模型，2026-07-31 发布 / 08-03 开源）。两者共用 H3 骨干与 Qwen3-VL-32B 编码器，
> 但 Image 版拿掉了音频分支，是独立的图像 checkpoint。
> 调研日期：2026-11-25　本机：RTX 5090 Laptop 24GB / 系统内存 31.4GB / ComfyUI 0.44.0

## 一、它是什么

一句话：**一个权重文件同时干两件事——按文字画图，按文字改图**，不需要再单独装"编辑模型"或"编辑 LoRA"。

这和现在的 MOSS-Image 架构正好相反。MOSS 是"底模 + 外挂编辑 LoRA"（LoRA 给底模补上"看参考图"的能力，所以你必须挂它，摘了就退回纯文生图）；H3-Image 是把编辑能力直接训进了主干权重，官方原话是 "no separate edit model or adapter to load"。

关键规格：

| 项目 | 数值 |
| --- | --- |
| 主干 | 33.1B dense DiT（50 层，BF16 原版） |
| 采样 | **蒸馏到 6 步**，guidance 固定 1.0，**没有 CFG、没有负面提示词** |
| 原生分辨率 | 约 **16MP**（4096×4096 单次直出，不是超分拼的），上限 6272×2688 |
| 宽高比 | 1:3 ~ 3:1，边长按 32 倍数对齐 |
| 参考图 | **最多 16 张**，提示词里用 `<Picture 1>` … `<Picture 16>` 按序号点名 |
| 提示词上限 | 32,000 字符（真的很长，够写一整页剧本） |
| 批量 | 1–10 张 |
| 可选件 | prompt expander（Qwen3.5-9B），把一句话扩写成详细 caption |
| 榜单 | Artificial Analysis 开放权重 文生图 / 图像编辑 双榜第一 |

"无 CFG"这条要单独说清楚：普通模型靠负面提示词压制不要的东西，H3-Image 的 CFG 固定为 1，**负面框完全不起作用**。想排除什么，必须写进正向提示词里（"画面里没有文字、没有水印、背景纯白"这种写法）。

## 二、许可（和 H3 视频同属一套）

MiniMax Community License（2026-08-02，Nanonoble Pte. Ltd.）：

- 地域：排除 美 / 欧 / 英 / 韩，**中国大陆不受限**
- 商用：使用方年收入 < 2000 万美元免费；超线需单独授权
- 商用必须在界面显著标注 "MiniMax H3"（§IV.2 硬条款）
- 全球禁止用其权重或输出再训练其他 AI 模型（自训 LoRA 允许，衍生物归自己）

自用、本地玩、非商用不触发标注义务；一旦对外提供生成服务就要挂标。

## 三、文件清单与显存账

官方教程（docs.comfy.org）给的是 int8 三件套，但对 24GB 卡偏重，社区另有两档更小的量化。

扩散模型（三选一，放 `models/diffusion_models/`）：

| 文件 | 大小 | 适用 |
| --- | --- | --- |
| `minimax_h3_image_pruned_bf16.safetensors` | 40.2 GB | 48GB+ 卡，满质量 |
| `minimax_h3_image_pruned_int8_convrot.safetensors` | 21 GB | 官方教程默认 |
| `minimax_h3_image_pruned_w4a8.safetensors` | **12.5 GB** | 发布次日补的低显存档，12–16GB 卡可用 |

文本编码器（三选一，放 `models/text_encoders/`）：

| 文件 | 大小 | 备注 |
| --- | --- | --- |
| `qwen3vl_32b_minimax_h3_bf16.safetensors` | 51.5 GB | 全精度 |
| `qwen3vl_32b_minimax_h3_int8_convrot.safetensors` | 27.1 GB | 官方教程默认 |
| `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` | **15.7 GB** | NVFP4（Blackwell 原生格），官方 repack README 也列了 |

VAE（必装）：`minimax_h3_image_vae_fp16.safetensors` 1.17 GB → `models/vae/`

可选：`qwen3.5_9b_w4a8_gptq.safetensors` 7.34 GB（prompt expander，放 text_encoders）
可选：`minimax_h3_pdmd_2nfe_comfyui.safetensors` 2 GB（社区 2 步 LoRA，6 步压到 2 步）

组合总量（不含可选件）：

| 组合 | 合计 | 24GB 显存 / 31.4GB 内存 |
| --- | --- | --- |
| w4a8 12.5 + nvfp4 15.7 + VAE 1.17 | **29.4 GB** | ✅ 推荐 |
| int8 21 + nvfp4 15.7 + VAE 1.17 | 37.9 GB | 显存溢出靠 offload，能跑但慢 |
| int8 21 + int8 27.1 + VAE 1.17 | 49.3 GB | ❌ 内存装不下，会大量落盘 |

**本机结论：走 29.4GB 这组。** 社区口径是"24GB 卡可跑，系统内存至少 32GB"，本机 31.4GB 正好压在下限上——够，但没有余量。

由此推出一条硬约束：**prompt expander（+7.34GB）不要装**，装了必然爆内存，要靠 `--fast-disk` 落盘换页，速度会掉到不可用。代价是提示词得自己写细（H3-Image 在高分辨率下对 caption 的详细程度敏感）。

## 四、部署路径

### 前置：ComfyUI 必须升级到 0.45.0+

本机现在是 **0.44.0**，而 H3-Image 的两个模板都要求 **ComfyUI 0.45.0+ 且模板包 0.11.104+**。0.45.0 的更新日志里明确列了 "新增 MiniMax-H3-Image 支持"。

升级方式（portable 版）：`ComfyUI/` 目录下 `git pull`，或 ComfyUI Manager 的 Update。升级前要备份两样东西：

1. `ComfyUI/custom_nodes/`（现有的 MOSS 相关自定义节点）
2. `D:\ZaoXiang\extra_model_paths.yaml`（门户的模型路径配置，别被覆盖）

**风险点（必须提前认）**：0.45.0 是跨版本升级，可能改动节点 API 或有破坏性变更，直接影响现在跑通的 MOSS 文生图 / 编辑 / 姿势专线。可接受的作业顺序是：先备份 → 升级 → 用现有 `_verify_edit_e2e.py` 回归一遍 → 确认无损后再谈接 H3-Image。如果回归不过，回退（`git checkout <旧 commit>`）比在 0.45 上打补丁划算。

### 模型落位

按上表把 w4a8 / nvfp4 / VAE 三个文件放进对应目录。注意本机 `D:\ComfyUI_windows_portable\ComfyUI\models\text_encoders` 目前是空的，`extra_model_paths.yaml` 里如果指定了别的路径，要落到被扫描到的那个目录。

### 模板

模板库里搜 "MiniMax-H3-Image"，两个：

- **Text to Image** — 默认 4MP 方形起步（2048×2048），故意压在原生 16MP 之下，防止低显存机器直接 OOM；分辨率选择器可抬到 16MP
- **Image Edit** — 源图装进 `<Picture 1>`，出来带 before/after 对比节点

节点（原生，无需第三方）：
- `MiniMaxH3ImageConditioning` — 吃 clip + prompt + vae + images.image_N
- `MiniMaxH3SigmaShift` — shift_video / shift_audio 保持 **1.0**，别动
- 采样：`euler` + `simple` + 6 步 + CFG 1
- 分辨率：`ResolutionSelector`（宽高比 + 像素预算分开设，边长自动取 32 倍数）

## 五、速度预期

第三方实测（L20 48GB / 85GB RAM，INT8）：2K 图带 3 张参考 **约 60 秒**，4K **约 148 秒**。

本机换算：w4a8 的单步比 int8 略快（约 1.09x，但 w4a8 更要靠 offload），真正的瓶颈在 24GB 显存 / 31.4GB 内存之间的换页。合理预期：

| 输出 | 预期耗时 |
| --- | --- |
| 4MP（2048×2048）无参考 | 40–90 秒 |
| 2K 带 2–3 张参考 | 1.5–3 分钟 |
| 16MP（4096×4096） | 4–8 分钟 |

对比现在的 MOSS 编辑（25 步 / CFG 4.0 / 28–36 秒）：H3-Image 只有 6 步，但主干是 33B 对 MOSS 的规模大一个量级，单步成本高得多。**短平快的小图，MOSS 仍然更快；要 4K 直出、要多图融合、要"一句话改图保原图"，H3-Image 才有不可替代的价值。**

想再快可以用社区的 **2 步 pDMD LoRA（2GB）**，6 步 → 2 步，16MP 不变，配 w4a8 也兼容（是唯一兼容小档量化的路线）。

## 六、接进 ZaoXiang 门户的可行性

**结论：比接 H3 视频容易得多，而且贴合度高。**

能直接复用的：
- 图库 / 缩略图 / 灯箱 / 历史记录（都是图像产物，一行不用改）
- 编辑弹层的多参考图槽（刚做完的 1–4 槽，正好对上它的 16 参考图能力，槽位扩到 16 只需改 `EDIT_REF_MAX` 与 UI 行数）
- `img:<id>` 图库取图、`temp_inputs` 登记、caps 驱动显隐这一整套

需要新写的：
1. `build_h3_image_workflow()` — 结构比 MOSS 编辑简单：`UNETLoader` + `CLIPLoader` + `VAELoader` + `MiniMaxH3ImageConditioning` + `MiniMaxH3SigmaShift` + 6 步 KSampler + `VAEDecode` + `SaveImage`
2. caps 新增一条架构（如 `h3image`），字段：`max_refs=16`、`steps=[6]`、`cfg=1`、`neg_prompt=False`、`native_mp=16`
3. 参考图编号：H3-Image 用文本标签 `<Picture 1>` 点名，门户要把"槽位 i"自动映射成提示词里的 `<Picture i>`（比 MOSS 的 `image_0/image_1` 更省心——不用教用户写英文槽名）
4. 分辨率选择器：从固定尺寸档改成"宽高比 + 像素预算"，边长自动 32 对齐

**必须改掉的旧假设**（不改就是假控件）：
- 负面提示词框 → H3-Image 下要**隐藏**（CFG 1 下无效，留着是误导）
- 步数三档 15/25/50 → H3-Image 固定 6 步（或 2 步 LoRA），选择器要按 caps 隐藏
- CFG 滑杆 → 隐藏
- 编辑强度 / denoise → H3-Image 编辑不是 denoise 控制，靠提示词描述改什么、保什么

这几条正是之前定的规矩：多架构适配集中 caps 驱动，禁止零散 `if(架构)` 造假控件。

## 七、判断

**能部署，但不是"下载即用"。** 三步门槛：

1. ComfyUI 0.44 → 0.45 跨版本升级，动了现有 MOSS 的根基（必须先备份 + 回归）
2. 下载 29.4GB，D 盘 254.9GB 富余，磁盘不是问题
3. 内存 31.4GB 压在下限，prompt expander 不能上，提示词得自己写细

**收益也是三步：**

1. 16MP 单次直出（4096×4096），MOSS 做不到
2. 16 张参考图融合 + 一句话改图，正好补上现在"最多 4 槽、换装会粘连"的短板
3. 没有外挂编辑 LoRA 这层，结构简单、不受 LoRA 与底模匹配的牵制

**最省事的落地顺序**：先不碰门户，只在 ComfyUI 里用官方 Edit 模板跑通一张真图（拿用户立绘转真人的同一组素材做对照），确认画质与"保原图"能力确实优于 MOSS，再决定要不要升级门户、加专线与 caps。

## 八、参考

- 官方教程：https://docs.comfy.org/tutorials/image/minimax/minimax-h3-image
- T2I 工作流：https://comfy.org/hub/workflows/minimax-h3-image-text-to-image-73f7d9c137e4/
- 文件与显存账：https://freakyjolly.com/minimax-h3-image-comfyui/
- 低显存实测 / 工作流包：https://www.patreon.com/TheLocalLab/posts/youtubevideo-h3-175246000
- 官方模型卡：https://huggingface.co/MiniMaxAI/MiniMax-H3-Image
- Comfy-Org repack：https://huggingface.co/Comfy-Org/MiniMax-H3-Image
- 2 步 pDMD LoRA：https://huggingface.co/akhaliq/minimax-h3-image-pdmd-2step
- P-H3-Image（Pruna 少步数变体，走视频权重 + LoRA，0.44.0 可跑，质量另说）：https://comfy.org/hub/workflows/p-h3-image-text-to-image-558206384bb7/
