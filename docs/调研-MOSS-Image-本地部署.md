# 调研：MOSS-Image 在本机（RTX 5090 Laptop 24GB）的本地部署方案

调查时间：2026-11-14
调查范围：MOSS-Image（OpenMOSS 5B 开放权重文生图模型）在本机 ComfyUI 上的部署可行性、文件清单、显存账、参数口径、门户接入代价。
不在范围：MOSS-TTSD / MOSS-SoundEffect / 复旦 MOSS 对话模型（另一条产品线，本机未涉及）。

---

## 一、结论

**能跑，而且不用装任何自定义节点，不用换 ComfyUI。**

- 本机 ComfyUI 已是 **0.44.0**，官方要求文生图模板 ≥0.42.0、图像编辑与颜色/深度 ≥0.43.0 —— 门槛已过。
- 核心代码里已内置支持，实测确认存在：
  - `comfy/supported_models.py`：`class MOSSImage`，`"image_model": "moss_image"`，`out = model_base.MOSSImage(...)`
  - `comfy/sd.py`：`CLIPType.MOSS_IMAGE = 38`，`if clip_type == CLIPType.MOSS_IMAGE and te_model == TEModel.QWEN35_9B`
  - 文本编码器走 `comfy/text_encoders/moss_image.py`
- 显存账：**瘦身组合（INT8 扩散模型 + W4A8 文本编码器 + small VAE）= 12.11 GB 权重**，24.5 GB 显存放得下，剩余约 12 GB 余量，比现在 Qwen-Image-2.1 那套（约 16.8 GB 权重）还轻。
- 网上流传的「MOSS-Image 要 28 GB 显存」指的是 **bf16 组合**（bf16 扩散模型 9.47 GB + bf16 编码器 17.98 GB = 27.45 GB），本机不采用 bf16，该结论与本机无关。

**代价**：磁盘约 12.11 GB（不含可选的编辑/控制 LoRA 与 MoGe）。

---

## 二、模型下载清单（走 hf-mirror，本机可用通道）

仓库：`Comfy-Org/MOSS-Image`（Hugging Face），直链前缀 `https://hf-mirror.com/Comfy-Org/MOSS-Image/resolve/main/`

| 文件 | 大小 | 存放目录 | 必需性 |
|---|---|---|---|
| `diffusion_models/moss_image_sft_int8_convrot.safetensors` | **5.04 GB** | `D:\ZaoXiang\models\diffusion_models` | 必需（指令微调版，排版更整洁） |
| `text_encoders/qwen3.5_9b_w4a8_gptq.safetensors` | **6.84 GB** | `D:\ZaoXiang\models\text_encoders` | 必需（文生图与编辑模板都用它） |
| `vae/flux2-vae_small.safetensors` | **0.23 GB** | `D:\ZaoXiang\models\vae` | 必需 |
| 小计 | **12.11 GB** | | |

可选（要用对应功能才下）：

| 文件 | 大小 | 用途 |
|---|---|---|
| `diffusion_models/moss_image_base_int8_convrot.safetensors` | 5.04 GB | Base 底模（社区 LoRA 训练的起点，无 CFG 蒸馏） |
| `loras/moss_image_edit_lora_rank_64_bf16.safetensors` | 0.28 GB | 图像编辑（改颜色/服装/背景，保人物与构图） |
| `loras/moss_image_color_depth_control.safetensors` | 0.29 GB | 颜色/深度控制适配器 |
| `text_encoders/qwen3.5_9b_int8_convrot.safetensors` | 9.08 GB | 颜色/深度控制模板专用编码器（T2I 不需要） |
| `Comfy-Org/MoGe` 仓库 `moge_3_vitg_fp16.safetensors` | 2.50 GB | 几何估计器（颜色/深度控制必需） |

磁盘现状：D 盘可用 **166.7 GB**，空间充裕。

---

## 三、显存与速度

### 显存（权重口径，实测文件大小）

| 组合 | 扩散模型 | 文本编码器 | VAE | 权重合计 |
|---|---|---|---|---|
| **本机推荐：INT8 + W4A8** | 5.04 | 6.84 | 0.23 | **12.11 GB** |
| 次选：INT8 + INT8 编码器 | 5.04 | 9.08 | 0.23 | 14.35 GB |
| 不建议：bf16 组合 | 9.47 | 17.98 | 0.23 | 27.68 GB（本机 24.5 GB 放不下） |

加上采样时的激活与缓存，INT8+W4A8 组合预计峰值 14~16 GB，与现在 Qwen-Image-2.1 那套相当或更宽松。**切换前先 `POST http://127.0.0.1:8188/free` 卸掉现有模型**，避免两套同时驻留。

### 速度

未实测（要下完模型才知道）。可参照的量：本体是 **5B 单流 DiT**，比 Qwen-Image-2.1（约 20B 级）小得多，同为 INT8 convrot 量化。25 步 1MP 大概率在 5~9 秒区间，但**必须实测后以实测为准**，不写死。

---

## 四、参数口径（官方文档）

- 采样（SFT 模板默认）：`er_sde` 采样器 / **CFG 2.5** / **25 步**
- 采样（Base 官方设置）：`euler` / **CFG 3** / **50 步**
- 负向词（模板默认）：`nsfw, worst quality, bad anatomy, watermark, jpeg artifact`
- SLG（跳过层引导）：官方层号 **22**，模板里是开关
- 画布：宽高必须是 **16 的倍数**；推荐 **1 MP ~ 2 MP**；可外推到约 0.25~4 MP
  - 注意：`1000×1000` 不是 16 的倍数会失败，`1008×1008` 可以
- 提示词：描述「最终画面长什么样」，不要写「帮我做张海报」这类指令；支持约 4K token 长提示词
- 提示词增强器：跑在同一个 Qwen3.5 编码器上，`enable_prompt_enhancer` 开关，`prompt_enhancer_seed` 可复现，结果在 `Preview Any` 里可见
- 高分出图：不要一次画大画布，按「1~2 MP 渲染 → 像素空间放大 → VAE 编码 → denoise 0.6 重绘」迭代，8K 画布需要 `VAE Decode (Tiled)`

---

## 五、能力与定位（为什么值得单独装一套）

- **中英文字体渲染**是它的主打项，适合做带字的海报、封面、排版图 —— 这是 Qwen-Image-2.1 相对弱的地方
- **原生布局引导**：画框定位置，文字框会渲染出自身文字（JSON 布局提示词）
- **图像编辑 LoRA**：一句话改颜色/材质/服装/背景，保持人物、头发、姿势、构图
- **颜色/深度控制**：用 MoGe 3 估几何，控制适配器把姿态与轮廓交给模型，提示词决定角色与场景（相当于一条轻量 ControlNet 路线）
- 许可 **Apache 2.0**，开放权重，无 API key、无按张计费

---

## 六、接入「造相」门户的代价（阶段 2，非本次必做）

门户现在的架构是 caps 驱动（`UNET_META` / `ARCH_CAPS` / `step_options()` / `build_*_workflow`），MOSS 要接进去需要动这些点：

1. `UNET_META` 增两条：SFT int8 / Base int8，各自标注架构 `moss`
2. `ARCH_CAPS` 增 `moss` 一档：步数选项（25 / 50）、采样器（`er_sde` / `euler`）、CFG（2.5 / 3）、负向词、画布约束（16 的倍数、1~2 MP）、VAE（`flux2-vae_small`）、文本编码器（`CLIPLoader` type=`moss_image`）
3. 新增 `build_moss_workflow()`：MOSS 的节点组与 Qwen 线不同（用 `Empty Flux 2 Latent` + Flux2 VAE，文本编码走 MOSS 专用节点），不能复用 `build_qwen_workflow`
4. 前端下拉与步数段由 caps 自动生成，不需要零散 `if(架构)` —— 符合既有规范
5. **不建议**把「布局框」与「提示词增强器」塞进门户：前者依赖 bbox 子图节点，后者是 `Generate Text` 节点跑 4096 token，都会把门户复杂度拉高。门户只做纯文生图入口，高级玩法回 ComfyUI 模板里玩

---

## 七、坑与风险

1. **bf16 组合会爆显存**：网上 28 GB 的说法就是这么来的，别照着抄
2. **画布必须是 16 的倍数**，`1000×1000` 直接报错
3. **切换底模前先 `/free`**，否则 Qwen 的 16.8 GB 还占着，MOSS 加载会挤
4. **第一次加载要读 12 GB 权重**，首图会明显慢，之后走缓存
5. 提示词增强器会改写提示词，做复现性对比时要关掉，否则同种子不同文案
6. 与现有模型**不冲突**：文件放同一批模型目录，下拉多两个入口，随时切回 Qwen-Image-2.1

---

## 八、建议执行顺序

1. **先下瘦身三件套（12.11 GB）**：SFT int8 扩散模型 + W4A8 编码器 + small VAE
2. 用 ComfyUI 自带模板（模板库搜 `MOSS-Image`）跑一张 1024×1024、25 步，实测**耗时与峰值显存**，把数据记进本文件
3. 观感确认后，再决定要不要下 Base 与编辑/控制 LoRA（合计 8.11 GB）
4. 最后才考虑接入门户（阶段 2），按 caps 规范一次改到位

---

## 九、实际接入记录（2026-11-14）

### 落地文件（D:\ZaoXiang\models）
| 文件 | 目录 | 大小 |
| --- | --- | --- |
| moss_image_sft_int8_convrot.safetensors | diffusion_models | 5.04 GB |
| qwen3.5_9b_w4a8_gptq.safetensors | text_encoders | 6.84 GB |
| flux2-vae_small.safetensors | vae | 0.23 GB |

下载走 hf-mirror，两个文件各中断一次（curl 退出码 56，接收中断），`-C -` 续传自动接上，全程约 50 分钟、平均 5.1–5.7 MB/s。坑：**断点续传时 curl 进度条里的 total 是"剩余量"不是全量**（首次续传显示 1.74G 曾被误判为文件坏了）。

### 工作流结构（build_moss_workflow，已进 server.py）
1 UNETLoader → 2 CLIPLoader(type=moss_image) → 3 VAELoader；4/6 CLIPTextEncode 正负向 → 5 EmptyFlux2LatentImage；14 RandomNoise → 15 ZaoXiang NoiseScale → 16 CFGGuider(cfg 2.5) → 17 KSamplerSelect(er_sde) → 18 BasicScheduler(simple) → 19 SamplerCustomAdvanced → 7 VAEDecode → 8 SaveImage。无 LoRA 链。

关键结论：本机 ComfyUI 0.44.0 **没有 MOSS 专用文生图编码节点**，但 `comfy/text_encoders/moss_image.py` 里 MOSS 的 tokenizer/model 继承自 Qwen3.5 + SD1ClipModel，所以通用 `CLIPTextEncode` 配 `moss_image` 类型的 CLIP 完全可用——已实测出图正常。

### 参数与 caps
- 采样：er_sde / simple / cfg 2.5 / 25 步；负向词 `nsfw, worst quality, bad anatomy, watermark, jpeg artifact`
- 步数档位 15 / 25 / 50；宽高按 16 对齐、建议 1–2 MP（1008×1008 可用，1000×1000 会报错）
- ARCH_CAPS["moss"]：randomness True；lora / structure_fusion / pose_ref / mask_edit / img_edit 全 False（模型无图像输入，编辑需专线；本机也无 MOSS LoRA）
- `POST /api/mode` 的步数校验已统一改成按目标底模的 `step_options()` 判定，修掉了"50 步被 4/6/8 拒"的老分支

### 实测数据（RTX 5090 Laptop 24 GB）
| 场景 | 分辨率 | 步数 | 耗时 |
| --- | --- | --- | --- |
| API 首图（含首次加载权重） | 1008×1008 | 25 | 22.1 s |
| 页面第 1 张 | 1008×1008 | 25 | 16 s |
| 页面第 2 张 | 1008×1008 | 25 | 15 s |
| API 高步数 | 1008×1008 | 50 | 36.2 s |

显存占用 11654 / 24463 MiB（MOSS 常驻时），远未触顶；中文字渲染质量明显优于 Qwen-Image-2.1（"造相""营业中"一次成型，无错字）。

### 仍未做
Base 版底模（base_int8_convrot）、编辑 LoRA / 颜色深度控制（需 MoGe 2.50 GB）、moss-edit 专线（TextEncodeMOSSImageEdit + MOSSImageControl）——都还没下、没接。