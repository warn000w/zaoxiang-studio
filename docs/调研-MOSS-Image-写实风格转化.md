# 调研：MOSS-Image 写实风格转化 · 三项功能可行性

- 日期：2026-11-25
- 环境：本机 RTX 5090 Laptop 24GB / ComfyUI 0.44.0 / 门户 `D:\ZaoXiang`
- 方法：先查官方与社区现成方案（4 组检索 + 官方页与 HF 仓库原文），再在本机真跑 12 次出图验证
- 结论先行：**三项里两项现在就能做，一项必须拆两步**

---

## 一、结论速览

| # | 功能 | 判定 | 路线 | 本机实测 |
|---|---|---|---|---|
| ① | 动漫图 + 一句话 → 写实图 | **可行，一步** | 编辑 LoRA + 显式风格指令（无需专用 LoRA） | 54–57s，写实照片感成立 |
| ①b | 同上，同时产出 OpenPose 骨架 | 可行但**不必走同一条链路** | 骨架用 DWPose 从图里提，或直接用手绘坐标；不要塞进编辑节点第二槽 | — |
| ② | 人物参考图 + 指定姿势 → 出图 | **一步不成立，要两步** | pose LoRA 定形体 → 编辑 LoRA 换脸保身份 | 单槽 36s、双槽 44s，双槽下骨架被忽略 |
| ③ | 衣着参考图 → 换装 | **技术成立，产物需挑图** | 编辑 LoRA 双参考图槽（人物 + 服装） | 44s，衣服能穿上；参考图里的衣架/模特会被一起复制 |

一句话：**写实转化不是"要不要自研 LoRA"的问题，是指令怎么写的问题**；限制不在显存也不在模型能力，而在"参考图的非目标内容会被一起复制"。

---

## 二、官方与社区侧证据

### 2.1 官方编辑 LoRA 本来就有"改风格"这一项

ComfyUI-Wiki 的 MOSS-Image Edit LoRA 专页原文把能力列为“color, outfits, lighting, seasons, and **visual style**”。也就是说换风格是官方口径内的能力，不需要额外权重。

- 结构：504 个 tensor，覆盖 42 层 DiT，每层 6 个投影（q/k/v/o/ffn_up_gate/ffn_down），rank 64 / alpha 64。
- 参考图：**支持 1–4 张**；多图时必须在指令里点名 `image 1` / `image 2`，节点本身不分配角色。
- 分工：**指令说“改什么”，参考图说“保留什么”**。
- 官方口径要求编辑专线 **CFG 4.0**（低于 4.0 会凭空加项链之类的物件）。

### 2.2 社区没有 MOSS 版的“动漫转写实”专用 LoRA

逐个查过，全是别的底座的：

| 名称 | 底座 | 是否可用于本机 |
|---|---|---|
| Krea2 Anime2Real（tensor.art / civitai，含 Natural / Cosplay 两套指令模板） | Krea 2 Edit | 否，权重不通用 |
| Anime to Realistic Transformation | MiniMax H3（视频） | 否 |
| `7err4/MOSS-Image-CharRef` v2 | **MOSS-Image Base** | 可用但**不解决写实**：卡片明写“photo/3D 脸不可靠保留，脸会漂”，用途是动漫角色一致性；且需装 `ComfyUI-MOSS-Image-Ostris-Edit` 节点（本地未装） |
| `bag3labo` un-GPT v1 | MOSS-Image | 是动漫内部去“塑料感”，方向相反 |
| thedeoxen 7 个控制 LoRA（Canny / Depth / **Pose** / Normal / Lineart / Scribble / Seg） | MOSS-Image | 姿势控制可用，与已有 pose LoRA 同类 |

结论：**没有现成权重可下**，要么靠指令，要么自研。本轮先验证指令够不够。

### 2.3 Krea2 的指令模板可以借用写法

它的官方推荐两条指令，重点都在“列清楚必须保留什么”：

> Convert the anime image into a natural photorealistic live-action photograph while preserving the exact subject count, age category, identity-defining features, pose, composition, clothing, objects, background, lighting, and colors.

> Convert the anime image into a premium high-end cosplay photograph ... while preserving the exact subject count, pose, composition, character features, costume design, objects, background, lighting, and colors.

MOSS 的编辑 LoRA 对“保留什么”的依赖同理，本轮实测证实了这一点。

---

## 三、本机实测记录（12 次真跑）

测试图：MOSS 现生成的一张动漫全身站姿（`MOSS_d0cb2f77_0_00001_.png`，白衬衫 + 黑百褶裙 + 白鞋 + 浅灰棚背景），1024×1360。

| # | 输入 | 参数 | 耗时 | 结果 |
|---|---|---|---|---|
| 1 | 文生图（动漫全身） | SFT / 2.5 cfg / 30 步 | 45.1s | 合格动漫插画，姿势标准 |
| 2 | + 指令 A（完整转写实描述） | 编辑 LoRA / 门户默认 2.5 | 57.2s | **成功**：真人照片感，皮肤纹理真实；发色黑→棕、裙黑→藏青 |
| 3 | + 指令 B（`Make it photorealistic.`） | 同上 | 54.2s | 只到“3D 手办/半写实”，五官仍是二次元比例 |
| 4 | + 指令 C（转写实 + 显式列出要保留的裙子/发色/鞋/背景） | 同上 | 54.2s | **最好**：黑长直、白衬衫、黑百褶裙、白鞋、浅灰棚全部保住，人物完全照片化 |
| 5 | 双参考图槽：人物 + 骨架图 | 编辑 LoRA / cfg 4.0 / 30 步 | 44.1s | 接口通过（`images.image_0` + `images.image_1` 可同时给）；**但骨架线被当内容画进画面**，姿势不跟 |
| 6 | pose LoRA + 人物照（单槽） | SFT + pose LoRA / 30 步 | 36.1s | 人物照被重绘，身份保留 |
| 7 | pose LoRA + 人物照 + 骨架（双槽） | 同上 | 44.1s | 与 #6 几乎一致：**第二槽被忽略，姿势没变** |
| 8–11 | 换装：衣架正视裙 / 平铺俯视裙 / 模特穿着裙 / 衣架正视裙 + 强指令 | 编辑 LoRA / cfg 4.0 | 各 28.1s + 44.1s | 见下 |

### 指令 A/B/C 对照（`docs\shots\anime2real_sheet.png`）

- **B 的教训**：一句话指令只会换“材质渲染方式”，得到 2.5D 手办感，脸还是动漫脸。
- **C 的经验**：把“白衬衫 / 黑百褶裙 / 黑长直 / 白鞋 / 浅灰背景”逐项点名后，颜色漂移被压住。
- 因此写实转化专线的核心不是模型，而是**自动生成 keep-list**：把原图的可见要素写进指令。

### 换装四次尝试的教训（重要）

| 服装参考图 | 结果 |
|---|---|
| 裙子挂衣架、正视 | 裙子穿上了、脸保住，但**衣架和悬挂构图一起画进来**（人被挂在衣架上） |
| 裙子平铺俯视 | 整块布料**贴在画面上**，盖住脸 |
| 别人穿着同款裙子 | 裙子对，但**那个模特被复制成三个人**（subject count 崩） |
| 衣架正视 + 强指令（只取面料版型、忽略衣架、保持单人） | 明显改善，衣架仍在 |

结论：换装对“服装参考图是否干净”极度敏感。可用形态是 **人台/模特正面、纯色背景、无悬挂结构**；指令必须显式写“只取面料与版型、忽略背景与支架、保持单人”。必要时再加第三步，用编辑指令把残留异物去掉。

### 已确认的接口事实

- `TextEncodeMOSSImageEdit` 的 `images` 是 autogrow 前缀槽：`images.image_0` 与 `images.image_1` **可以同时给**（本轮 #5 实测通过，44.1s，cfg 4.0 正常）。
  此前记录的“image_1 单独给会报 required_input_missing”依然成立——**报错原因是缺 image_0，不是不支持多图**。
- 编辑 LoRA 与 pose LoRA 同为 rank 64、改同一批 42 层，**不能同时挂**。
- 双槽 + cfg 4.0 时显存正常，未出现换出，44s 量级与单槽 36s 相差不大。

---

## 四、逐项判定

### ① 动漫图 + 一句话 → 写实图：可行，且不必自研 LoRA

必备三件：

1. **风格指令写全**：`Convert this anime illustration into a natural photorealistic photograph.` + `natural skin texture, real fabric, soft studio lighting`。
2. **keep-list 显式列出**：发色、瞳色、上衣、下装、鞋、背景、有无配饰。漏一项就会漂。
3. **构图不要极端**：全身/中景效果最好；大头特写时二次元眼型容易残留，需要额外点名“human eyes, realistic facial proportions”。

可选增强：指令里加 `no outlines, no flat cel shading, no anime proportions` 作为负向补充（正向提示里的否定句对 MOSS 有效）。

### ② 人物参考图 + 指定姿势：一步不通，要两步

实测事实：

- pose LoRA 只认**第一槽**的骨架；把人物放第一槽、骨架放第二槽时，骨架被忽略（#7）。
- 普通编辑 LoRA 把第二槽的骨架当**画面内容**画进去（#5）。
- 两个 LoRA 又不能同时挂。

因此只有两条路：

- **A. 两步流水线（推荐，无需新权重）**：pose LoRA 用骨架出“写实身体 + 目标姿势” → 编辑 LoRA 用这张图当 image 1、人物照当 image 2，指令 `Same face and identity as the person in image 2.`（身份漂移风险中等，需要 A/B）。
- **B. 装 Ostris 节点 + CharRef**：角色一致性更稳，但卡片明说不保写实脸，等于又回到“动漫脸”问题，**不推荐作为写实方向的主力**。

### ③ 换装：链路成立，产物需挑参考图

- 技术上：加一个服装槽 + 指令模板即可，44s。
- 质量上：取决于服装参考图。给出上传提示“请用纯色背景、正面、无支架的服装图”能挡掉大半翻车。
- 可选补丁：换装后再挂一次编辑，指令 `Remove the hanger and any object that is not part of the outfit.`

---

## 五、工程落地清单（按性价比排序）

| 优先级 | 改动 | 位置 | 成本 |
|---|---|---|---|
| P0 | 编辑专线 CFG 统一到官方口径 4.0（或做成可调并默认 4.0） | `build_moss_edit_workflow` 走 `sampling_of()` → 独立 cfg | 1 处常量 |
| P0 | `/api/edit` 扩到 2–4 参考图槽 | `EditRequest` 加 `images: List`，工作流拼 `images.image_1..3`，前端加槽位 | 半天 |
| P1 | “写实化”一键专线：选图 → 自动生成 keep-list 指令 → 出图 | 新 `/api/realize` + 前端按钮；keep-list 可用视觉模型或让用户勾选要素 | 1 天 |
| P1 | 换装专线：人物槽 + 服装槽 + 指令模板 + 上传提示 + 负面词（hanger/rack/mannequin） | 复用 P0 的多槽 | 1 天 |
| P2 | 两步流水线（姿势 → 换脸/保身份），一个任务内串两次提交 | 后端任务编排 | 1–2 天 |
| P3 | （可选）装 `ComfyUI-MOSS-Image-Ostris-Edit` + CharRef v2 | custom_nodes | 半天，收益仅限动漫角色一致 |
| P4 | （可选）自研 anime2real LoRA | ai-toolkit edit 模式，rank 32，约 1000+ 配对素材 | 素材是大头，1–2 天训练 |

不做的：下载 Krea2 / MiniMax 的 Anime2Real——底座不通用，权重加载不了。

---

## 六、风险与注意

- **颜色漂移**：不写 keep-list 时裙子黑→藏青、黑发→棕发，实测复现。
- **参考图内容泄漏**：这是本模型编辑节点最需要防的坑，凡是“参考图里出现了不该出现的东西”（支架、水印、第二个人、漫画气泡），都会被画进去。
- **身份不像**：编辑 LoRA 擅长保“同一个人”，不擅长“换成另一个人”。人物参考图路线的相似度只能算中等。
- **手与文字**：MOSS 固有弱项，写实化后人手仍是薄弱点。
- **LoRA 互斥**：pose 与 edit 不能同挂，任何“三合一”都必须拆步骤。
- **显存**：双槽 + 4.0 cfg 未出现压力，24GB 足够。

---

## 七、附：测试脚本与产物

| 文件 | 用途 |
|---|---|
| `scripts\_probe_anime2real.py` | 生成动漫图 → 门户编辑指令 A/B 转写实 |
| `scripts\_probe_anime2real2.py` | 指令 C（keep-list）对照 |
| `scripts\_probe_anime2real_sheet.py` | 四格对照表 `docs\shots\anime2real_sheet.png` |
| `scripts\_probe_multi_ref.py` | 双参考图槽（人物 + 骨架）接口验证 |
| `scripts\_probe_person_pose.py` | pose LoRA 单槽 / 双槽人物参考 |
| `scripts\_probe_outfit.py` | 造服装图 → 双槽换装（四种服装图形态） |

产物图：`gallery\MOSSEDIT_40c22a72_*`（A）、`MOSSEDIT_c2e06cf5_*`（B）、`MOSSEDIT_244bdad1_*`（C）、`ZXMULTIREF_00001_`（双槽骨架泄漏）、`ZXPERSON_00001_` / `ZXPERSONPOSE_00001_`（人物 + 骨架）、`ZXOUTFITTRY_0000{1,2,3,4}_`（换装四态）。
