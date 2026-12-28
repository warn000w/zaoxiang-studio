# 调研：MiniMax-H3-Image 社区 LoRA 生态（SFW / NSFW）

> 调研日期：2026-11-25　对象：H3-Image（图像模型，2026-11-11 开源），不是 H3 视频模型。
> 本机：RTX 5090 Laptop 24GB / 31.4GB 内存 / ComfyUI 0.45.6（2026-11-29 已从 0.44.0 升级）
> 说明：本文只做"有什么、多大、怎么挂"的事实梳理，不含效果背书。

> **更新 2026-11-29（落地后复核，优先级高于下文旧口径）**
> - 本机已把 H3-Image 原生链路跑通（6 步 / CFG 1 / euler / simple），先不挂任何 LoRA。
> - LoRA 数量口径修正：H3-Image **专属**可确认的约 **7 个**（早期写的 15 是把重复登记与"标注兼容 H3 家族"的视频侧条目也算进来了）；
>   其中 **NSFW 专属 0 个**；H3 视频侧那 203 个只能算跨挂备选，效果与兼容性未验证。
> - 主人决定：**本轮不接 LoRA**（含 pDMD 2 步加速），等原生链路用顺了再说。下文清单保留作后续选型依据。

## 零、三句话结论

1. **生态刚起步**：H3-Image 专属 LoRA 只有 15 个（11-19 快照），因为发布才两周。但 H3 视频侧的 203 个 LoRA 有相当一部分能跨挂过来（同一套骨干权重），实际可用池子远大于 15。
2. **NSFW 不是"解锁"**：H3-Image 是开放权重、无内置审核，原生就能出。这里的 NSFW LoRA 作用是**审美倾向、体型偏好、解剖修正**，不是开关。这点和 MOSS 生态里 BetterNudes / MysticXXX 那种"补能力"的角色完全不同。
3. **最实用的两个不是风格 LoRA**：一个是 pDMD 2 步加速（2GB，把 6 步压到 2 步），一个是"接空白白图"这个不要 LoRA 的技巧（修原模型的粗糙与锯齿）。

## 一、生态规模（数字）

2026-11-19 从 HF API 与各仓库历史实测的快照：

| 对象 | LoRA | 微调 | 量化 |
| --- | --- | --- | --- |
| **H3-Image**（发布 2 周） | **15** | 23 | 35 |
| H3 视频（发布 4 个月） | 203 | 230 | 94 |

Civitai 侧：过去一个月下载量前 300 的 LoRA 里，**75 个**标注支持 MiniMax H3 家族 —— 是当前增长最快的底座之一。文件普遍很小，多数 60–300MB。

H3-Image 专属 LoRA 的体量特征：**120–150MB 是主流**（142.3MB 出现两次，600 tensors 左右，约等于 rank 32 的量级），远小于 MOSS 编辑 LoRA 那种几百 MB 的规模。这意味着挂载成本低、切换快，但也意味着可训练的信息量有限，别指望一个 140MB 的 LoRA 改变底模的整体能力。

## 二、分类框架

社区实际在做六类，性质完全不同，不要混着看：

| 类别 | 作用 | 代表 | 是否值得装 |
| --- | --- | --- | --- |
| A 加速 | 减少采样步数 | pDMD 2-step | ★ 强烈建议 |
| B 风格 | 改画风/胶片感/颗粒 | Midjourney、Radiance Chrome、Seedreamstyle、Studio 1939 | ★ 按需 |
| C 写实人像 | 皮肤、毛孔、光线 | 神都猫 h3_realism、fal Realism People、perfe8ct | ★ 按需 |
| D 画质修复 | 压颗粒/锯齿 | EasyFix（是节点，不是 LoRA） | ★ 建议先做这个 |
| E 角色/换脸 | 锁人物、换身份 | Character-Swap、FaceSwap（视频侧） | 视需求 |
| F NSFW | 体型倾向、解剖修正 | Mystic、HMNSFW、NSFW Unlocked | 按需 |

## 三、SFW 清单（H3-Image 专属，可确认存在）

| LoRA | 类别 | 大小 | 训练参数 | 触发词 | 推荐强度 | 采样器 | 来源 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **pDMD 2-step**（akhaliq） | A 加速 | 2 GB | rank 128，50 个 block，208 组 delta | 无 | **必须 1.0** | euler / simple | HF，Apache-2.0 |
| **Midjourney Style v1.0 H3I** | B 风格 | 142.3 MB | 3000 步 / 10 epoch，600 tensors | `midjourney` | 未标 | — | Civitai 11-20 |
| **Radiance Chrome Voluptuous** | B 风格（含 F 倾向） | 142.3 MB | 5120 步 / 32 epoch，600 tensors | 无 | 1.0–1.25 | `euler_simple`（训练口径） | Civitai 11-16 |
| **Seedreamstyle-H3-6K** | B 风格 | — | rank 16 | — | — | — | HF 11-19 |
| **h3_realism_v1**（神都猫） | C 写实人像 | — | 800 张素材，step 1000 / epoch 11 | 无 | 1.0 | — | B站 + 夸克 11-16 |

补充说明：

- **pDMD 是唯一"必装"级别的**。它把 6 步压到 2 步（16MP 不变），但代价明确：2 步会布局漂移、图形里出现假文字；3 步是安全中间档；4 步才接近 6 步基线，适合带文字/海报/logo 的图。
- **Radiance Chrome 的价值不在风格，在它顺手修了两个原模型毛病**：粗糙颗粒和锯齿边缘。它的卡片还给了两条通用技巧（见第六节），即使不装这个 LoRA 也该照做。
- **神都猫那份是最贴近你需求的中文案例**：RTX 3080 20GB + 48GB 内存，INT8 ConvRot 底模，8 步 CFG 1，4096×2304 直出，LoRA 用 ai-toolkit 自训。说明 20GB 卡能训也能跑。

## 四、NSFW 清单

H3 家族增长最快的部分，头部三个都是"全能包"（all-in-one，一个文件覆盖多方向），不是单一概念：

| LoRA | 作者 | 大小 | 下载量 | 推荐强度 | 备注 |
| --- | --- | --- | --- | --- | --- |
| **Mystic (MMH3)** | alcaitiff | 148 MB | 99.2K | 0.2–1 | Civitai 免登录链接 |
| **HMNSFW AIO v2.5** | HearmemanAI | 82 MB | 66.3K | 0.5–0.9 | 有免登录 HF 镜像；7/7 端点全通过 |
| **MiniMax H3 NSFW Unlocked** | The_Midnight_Lab | 284 MB | 32.7K | 0.3–1 | Civitai only |

另有 **InstaPic**（Civitai，有 Minimax_H3_V1/V2/V3 三个 H3 版本）走"社交媒体写实"路线：硬闪光、手机相机质感、不完美构图，触发词包含 `instapic` / `nud*` 系列，属 F 类但偏写实风格。

三条使用口径（来自作者卡片与第三方实测）：

1. **强度控制在 0.5–0.9**。HMNSFW 的作者在 v2 到 v2.5 之间把推荐区间从"≤0.5"上调到"0.5–0.9"，说明低强度反而效果不足；但 Mystic 给到 0.2–1 的宽区间，个体差异大，要自己扫。
2. **叠小不叠强**。多个全能包叠加会出形变，社区明确报告"realism LoRA 和其他 LoRA 同挂会崩结构"。建议最多 2 个，且总强度压低。
3. **图像编辑端点比视频端点更吃得住风格 LoRA**。从照片当首帧走视频，风格 LoRA 几乎看不出；用 H3-Image 的编辑或 T2I 才有效果。

**重要认知**：这些 LoRA 不解锁任何东西。H3-Image 没有内置过滤，你不装任何 LoRA 也能出成人内容。装它们是为了"体型倾向/皮肤质感/解剖修正"，不是"打开开关"。反过来，如果你不想要那种体型倾向，就别装 —— 它们的偏好很强，作者自己都写"不保证体型多样性"。

## 五、跨架构：视频 LoRA 能不能挂 H3-Image

**结论：原理成立，云端已实测，本地未验证。**

原理：H3-Image 复用 H3 的 33B 骨干，LoRA 改的是 `diffusion_model.blocks.N.attn.qkv_proj`（融合 QKV）这类共享投影。fal 的 LoRA 卡片明确写"权重键是标准 H3 布局，与其他 H3 LoRA 相同，ComfyUI 可直接加载"。H3-Image 是"从同一套权重渲单帧"，所以键名对得上。

实测：SpicyAPI 在 H3-Image 端点上跑过 NSFW、VHS、realism、1939 卡通四类视频 LoRA，全部可用。

风险（本地要自己验）：
- ComfyUI 本地加载要匹配 UNETLoader 的类型识别，跨架构可能报 key mismatch
- 视频 LoRA 训练时见的是时序 latent，单帧推理下强度可能要下调
- 构图稳定性未知，2 步加速 + 视频风格 LoRA 叠加容易崩

顺带能挂过来的视频侧 SFW LoRA（供参考，均未在 H3-Image 本地验证）：

| LoRA | 触发词 | 强度 | 风格 |
| --- | --- | --- | --- |
| Studio 1939 | `gulliv3r` | 1.0（0.4–0.8 混合） | 1930s 手绘动画，rank16 轻 / rank64 重 |
| Grimdark 3D | `grimdark3dstyle` | 1.3–2.0 | 暗黑粗粝 3D |
| KreaSammelin | `kreasammelinstyle` | 1.1 | 干净 ligne-claire 漫画 |
| KreaIllustrator | `kreaillustratorstyle` | 1.0–1.2 | 编辑插画 |
| VHS | `vh5tape` | 0.7–1.2 | 录像带质感 |
| AstroWitch | `ASTROWITCHV01H3` | — | 美式独立漫画 |
| Skynet Dark | `skynetstyle` | — | 雨夜钨丝灯电影感 |
| retr0Fantasy | `retr0Fantasy`（可省） | — | 1970s 奇幻片 |
| fal Realism People | `r34l1sm` | 1.0（0.6–0.8 轻） | 真人皮肤/毛孔/胶片颗粒，rank32 / 1500 步 |
| perfe8ct | `perfe8ct` / `perfect skin` | — | 反向操作：加瑕疵、毛孔、痘，修手修眼 |
| FaceSwap | `faceswap` | — | Ref2VA 换脸 |
| Character-Swap | 无 | 1.0 | 换角色，保留其余元素 |

## 六、六条实操铁律（比选 LoRA 更重要）

1. **接一张空白白图到 `MiniMax H3 Image Conditioning` 节点**，显著压掉原模型的颗粒与锯齿。512×910 就够（9:16 比例）。这条不依赖任何 LoRA。
2. **采样器必须跟训练口径一致**。多数 H3-Image LoRA 用 `euler_simple` 训的，换 sampler 效果会掉。pDMD 走 euler + simple + shift 12。
3. **pDMD 强度锁死 1.0**。它是蒸馏 delta，0.8 不是"轻一点"，是"打折的蒸馏"，会既慢又糊。UI 里不要给滑杆。
4. **旋转量化权重不能吃预合并 LoRA**。int8_convrot / w4a8 只能用独立 LoRA 文件（2GB 那个），不能用 40GB 的预合并 checkpoint。你选 w4a8，所以只能走 LoRA 路径。
5. **16MP 生成再缩小**。细节密度靠像素堆出来，直接出 1024 会得到一张"糊的 4K 排版图"。
6. **别叠超过 2 个**。风格 + 倾向可以，风格 + 倾向 + 加速（如果加速是 pDMD 则例外，它只改步数不改风格）。

## 七、训练侧（想自训的话）

工具链已经齐了，四条路：

| 工具 | 支持 | 备注 |
| --- | --- | --- |
| **ai-toolkit** | H3 / Ref2V / H3-Image | 神都猫用的就是它，最稳 |
| musubi-tuner | 实验性，支持单帧训练 | 适合图像任务 |
| diffusion-pipe | T2I / T2VA | 注意 CFG 并用的坑 |
| Fizgig | 16GB 起，int8 底座 + block swap | 低显存友好，6.x 起能出 RefMod |

关键经验（fal 训练 16 种配置后的结论）：**训练分辨率比 rank 和步数都重要**。皮肤纹理、毛孔、细发、颗粒都在高空间频率里，低分辨率训练桶根本承载不了这些信息。所以真要训人像写实，往高分辨率桶走，别一味堆 rank。

你的 24GB 卡在 20GB 成功案例（神都猫）之上还有余量，训练侧不是瓶颈，**素材标注和分辨率才是**。

## 八、对 ZaoXiang 门户的适配清单

现有 LoRA 体系是 MOSS 形状的（`list_loras()` 扫一个目录、`LORA_ACTIVE` 多选、编辑专线最多 2 个内容 LoRA），接 H3-Image 要动四处：

1. **目录隔离**。H3 视频 LoRA 和 H3-Image LoRA 混在同一目录会让下拉出现一堆挂上去就崩的文件。按前缀分目录（`loras/h3image/`、`loras/h3video/`），`list_loras()` 按 caps 过滤。
2. **强度规则表**（不是统一 0.8）：
   - pDMD：固定 1.0，UI 不给滑杆
   - 风格类：0.8–1.2
   - NSFW 全能包：0.5–0.9
   - 跨架视频 LoRA：先 0.6 起试
3. **caps 加字段**：`lora_arch`（可挂的架构）、`lora_strength_range`（每条的合法区间）、`lora_max`（同时挂几个，H3-Image 建议 2）。
4. **别复用 `EDIT_CONTENT_LORA_MAX`**。那是 MOSS 编辑专线的语义（叠了会削弱保姿势），H3-Image 的 LoRA 是采样前挂载，两套逻辑不能共用同一个上限常量。

## 九、许可与地域

- **H3-Image 本体**：MiniMax Community License，排除 美/欧/英/韩，中国大陆不受限；商用年收入 < 2000 万美元免费，但须在界面标注 "MiniMax H3"。
- **Civitai 上的 LoRA**：平台内生成/训练/分享由 Civitai 与 MiniMax 的协议覆盖；**但下载到本地，权重仍受 MiniMax 社区许可约束**（同样排除那四个地区）。
- **pDMD 是 Apache-2.0**，独立于 MiniMax 许可，最干净。
- **自训 LoRA**：许可明确允许，衍生物归自己。

## 十、下载清单（优先级排序）

| 优先级 | 文件 | 大小 | 地址 |
| --- | --- | --- | --- |
| 1 | `minimax_h3_pdmd_2nfe_comfyui.safetensors` | 2 GB | hf.co/akhaliq/p-h3-image-pdmd-2step |
| 2 | `midjourney_v1.safetensors`（v1.0 H3I） | 142 MB | civitai.com/models/601666 |
| 3 | `RadianceChromeVoluptuous_MiniMax-H3-Image_v1.0.safetensors` | 142 MB | civitai.com/models/2323765 |
| 4 | Seedreamstyle-H3-6K | — | HF（见 grainzilla 报道） |
| 5 | h3_realism_v1（神都猫） | — | 夸克网盘 pan.quark.cn/s/2603d472b954 |
| 6 | NSFW：Mystic / HMNSFW / Unlocked | 82–284 MB | Civitai / HF 镜像 |
| 7 | （非 LoRA）ComfyUI-H3-Image-EasyFix 节点 | — | GitHub |

**顺序建议**：先装 pDMD（省一半以上时间）→ 再装一个风格 LoRA 试水 → 空白白图技巧务必先做 → NSFW 最后按需。

## 十一、还没确认的

- Mystic / HMNSFW / Unlocked 的**触发词**没有公开写清（全能包多数靠提示词自然描述，不靠触发词）
- **视频 LoRA 挂 H3-Image 的本地 ComfyUI 实测**没有公开记录，只有云端 API 的结论
- H3-Image 专属 LoRA 里**没有一个专门做解剖修正**的（MOSS 时代有 Fill NSFW 那类内补模型，H3-Image 侧还没看到对标件）
- Radiance Chrome 的"接白图"技巧在原模型上到底能压多少粗糙，**没有量化对比**，只有作者的主观描述

## 十二、2026-12-06 落地更新

- **Female Anatomy v2 已落地**：Civitai 3062815，文件 `MiniMaxH3-TI2I-Female-Anatomy-v2-e25.safetensors`，310,168,376 字节，rank32，H3-Image 专用，无触发词；已放进 `D:\ZaoXiang\models\loras\`。建议 0.6–1.0，16MP 最好、8MP 可接受，LCM/Simple，第一张不准就换 seed。此前“H3-Image 没有解剖 LoRA”的结论作废。
- **KOOK-Minimax-H3-image-尘星 拿不到原始权重**：RunningHub 公开页（model id 2121109698303844353）只有在线使用、点赞/收藏，没有下载按钮；页面给了文件名 `models/loras/KOOK-Minimax-H3-image-尘星.safetensors` 与 MD5 `14e7810a12647c36d5ff3179debdbdce`，但 HF `RunningHubAI/rh-kook-minimax-h3-image-lora` 是空壳仓库，Liblib 作者主页也没有独立模型页。它目前只能当 RunningHub 平台内模型用，不能本地挂。
- **门户已开 H3-Image 模型侧 LoRA**：`LORA_META` 增 h3image 条目，`arch_caps` 按文件存在动态开 `lora`，`build_h3_image_workflow()` 串 `LoraLoaderModelOnly` 链；UI 的 LoRA 面板、勾选、滑块、保存都走原有通用链路。
- 实测：4MP + Female 0.8 = **27.61s / 208 patches**；同 seed 无 LoRA = **15.23s / 0 patches**；16MP + Female 0.8 = **50.78s / 208 patches**，GPU 约 21.8GB，无 OOM。默认 dynamic VRAM 下 LoRA 强度约掉 15%，可乘 1.15 补偿。

## 十三、2026-12-07 Female 卸载与 Real Pussy 替换

- Female Anatomy v2 经实测被判定不符宣传，已移出 active LoRA 目录，放到 `_backup/loras-removed/`；门户 `LORA_META` 删除对应条目。
- Real Pussy v2 已落地：`V.H.S - MMH3I - Real Pussy.safetensors`，298,256,552 字节，SHA256 `5E95CF...6E920CF`，rank32，无触发词；建议 1.0，过冲从 0.8 起；配套 `fm_detail_halves`，本地 16MP 内跑。
- 4MP + Real Pussy 0.8 实测 **27.19s / 200 patches**，`H3I_4a1ceada`，DB id=569；H3 LoRA 链路正常。
