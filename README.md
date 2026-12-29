# 造相工坊 · ZaoXiang Studio

> [!WARNING]
> **18+ 成人向内容警告 / NSFW & Adult Content Warning**
>
> 本项目支持生成成人向（NSFW / R18）图像，内置了部分成人向提示词示例与人体姿势骨架预设。**仅限年满 18 周岁（或所在司法辖区法定成年年龄）的用户使用，未成年人请勿使用。** 请在遵守当地法律法规的前提下私下合法使用本工具。
>
> This tool can generate explicit adult content (NSFW / 18+) and ships with adult-oriented prompt examples and pose presets. **Strictly intended for adults aged 18+ (or the legal age of majority in your jurisdiction). Minors must not use it.**

向 AI 大人许愿搞出来的一个本地刷图工具，前前后后改了一百多轮，应该是改顺手了(￣▽￣;)。后端 FastAPI + ComfyUI，跑 MOSS 和 MiniMax H3-Image。你可以自由添加 MOSS-Image 系或 MiniMax H3-Image 系的官方底模、社区微调底模，以及适配它们的各类 Lora。不用每次开 ComfyUI 拖节点，拉起来直接写词出图就行。

能玩的有：普通文生图、参考图改图、颜色/深度控制、3D 手摆骨架。自己下的 LoRA 和底模丢进文件夹点下刷新就能选，不用改代码。提示词写啥发啥，不偷偷给你加词改词。

（「造相」这名字是早期留下的，那会儿这壳子是用来跑阿里 Z-Image 的；现在早就改跑 MOSS 和 H3 了，跟阿里官方没关系。）

### 分级与内置成人内容说明
- **手摆骨架预设**：分「**SFW 推荐**」（日常 / 服装 / 写真姿态）与「**NSFW 推荐**」（人体 / 低机位等成人向姿态）两个分组按钮，由你手动切换。
- **颜色 / 深度控制预设**：内置 3 张图纸卡片配的示例提示词为成人向大尺度示范文案；点「填入」只是把示例粘贴到主页提示词框，你可以随便改或清空，不点生成不会自动跑。
- **仓库分级标记（实话实说）**：本仓库已打 `nsfw` / `adult-content` 标签作为成人向分级标识，并在顶部放置 18+ 警告横幅。注：2026 年 12 月实测，GitHub 个人账号设置中已无旧版「显示 NSFW 内容」开关，且 `nsfw` / `adult-content` 主题标签页本身对所有人返回 404（搜索 `topic:nsfw` 仓库在匿名与登录态下结果一致、不会按账号开关隐藏）；因此标签主要用于明示项目分级，真正的分级提示以顶部 18+ 警告横幅为准。为遵守 GitHub 仓库展示规则、避免仓库本身被下架，README 内只放非露点示意预览，露骨实机展示图走外部平台（如 C 站）发布。

### 实机出图预览（MOSS-Image 5B SFT · 50 步实拍感）

<p align="center">
  <img src="docs/preview_showcase.jpg" width="560" alt="造相工坊 MOSS SFT 实机出图预览（卫衣黑丝居家自拍）">
</p>

- **底模与步数**：`moss_image_sft_int8_convrot.safetensors`（MOSS-Image 5B SFT），50 步，`er_sde` / `simple`，CFG 2.5，分辨率 896×1152。
- **叠加两个 LoRA**：`MOSSRealisticSnapshotV1`（真实手机快照质感，强度 1.0） + `BetterNudes-v3.0`（写实人体肉感，强度 0.8）。
- **提示词思路**：自然语言写清「原相机直出无磨皮 + 皮肤纹理细节 + 具体服装剪裁结构 + 日常室内真实杂物背景」，本工具不篡改原句直出。

### 目前支持的模型范围（走专一路线，不搞大杂烩）
- **支持两大家族**：**MOSS-Image 系**（5B SFT / Base 及社区微调）与 **MiniMax H3-Image 系**（33B int8 及社区微调）。
- **不支持其他架构**：Flux、SDXL、SD1.5、Z-Image、Qwen-Image 等模型塞进来也不会适配（文件名明显是这些的底模会自动过滤不显示，防止手滑误选）。

### 作者实测电脑配置（我的环境跑通了，你的可作参考）
- **笔记本型号**：华硕 ROG 枪神 16（ROG Strix SCAR 16，型号 `G635LX`）
- **处理器（CPU）**：Intel Core Ultra 9 275HX
- **显卡（GPU）**：NVIDIA GeForce RTX 5090 Laptop GPU（笔记本版 5090），**24GB 显存**
- **内存**：32 GB；**系统**：Windows 11（64 位）
- 这套配置跑 H3 的 int8 版本和 MOSS 都很宽裕。配置低些的机器也能试（优先选 int8 量化底模、把分辨率档位调低些），但低配极限表现我没法打包票。

### 已实机出图验证过的底模与微调底模（内置好，选了就能用）
下面这 6 个全部在我的机器上真机跑通出图（不是只改了代码列表）：
1. **MOSS-Image 5B SFT**（`moss_image_sft_int8_convrot.safetensors`）：MOSS 官方 SFT，姿势骨架专线、手摆骨架、色深控制默认绑定它，全专线实机验证。
2. **MOSS-Image 5B Base**（`moss_image_base_int8_convrot.safetensors`）：MOSS 官方 Base（默认 50 步 / euler / CFG 3），通用微调 LoRA 的主要训练底座，实机多轮验证。
3. **Dirty-Moss V3 融合版**（`Dirty-MossV3-CONVROT8.safetensors`）：社区写实微调底模，已按作者推荐口径 25 步 / CFG 2.5 / er_sde + simple / 1152×1440 实机出图验证通过（旧版 V1/V2 已淘汰删除）。
4. **SNOFS 1.1a SFT**（`snofsMossV1_1a_SFT_int8_convrot.safetensors`）：社区自然语言写实人体微调，按 25 步 / CFG 2.5 / er_sde / simple 实机出图验证通过。
5. **MiniMax H3-Image 33B int8**（`minimax_h3_image_pruned_int8_convrot.safetensors`）：H3 官方 int8 底模，默认 6 步 / CFG 1 / euler 直出，`<Picture n>` 多图参考与参考图改图均实机验证通过。
6. **FineView 欢视 v2（H3I 微调版）**（`FineView-MMh3image-v2-int8-pruned-Comfy.safetensors`）：H3 社区 2.0 高清微调，按 8 步 / CFG 1 / 自动挂载 `shift_video=5` 实机出图验证通过（支持参考图，自动关闭不兼容的极速开关）。

## 小白最省心：建议直接交给「AI 代理」帮你安装
如果你平时不写代码、没装过 Python，也不想研究环境变量和命令行，**最省事的方式不是自己照教程一步步敲，而是把这个项目直接交给你电脑上的 AI 代理**（比如豆包工作、Claude Code、Cursor、Codex 等支持操作本机命令行和文件的 AI 助手）。

1. 把整个仓库下载下来解压（或复制仓库链接 `https://github.com/warn000w/zaoxiang-studio` 发给你的 AI 代理）。
2. **把下面这段话原样复制发给你的 AI 代理**，它就能在你的电脑上代你完成下载、环境安装、模型接入和启动验证：

> 请帮我在当前 Windows 电脑上部署开源项目「造相工坊 · ZaoXiang Studio」（仓库地址：https://github.com/warn000w/zaoxiang-studio ，如果本地已有解压好的项目文件夹就直接使用它）。请你自己执行命令和修改文件，不要让我手敲命令：  
> 1. 检查我电脑上是否已安装 ComfyUI Windows 便携版（最新版，内含 `python_embeded`）；没有的话帮我从官方渠道下载解压到合适的位置。  
> 2. 确认项目代码完整（含 `app/run_portal.py`、`app/server.py`、`app/启动与清理.ps1`）。  
> 3. 问一问我已下载的模型和 LoRA 放在哪个文件夹，帮我放好或正确关联（优先放进 ComfyUI 的 `models/diffusion_models` 与 `models/loras` 目录，或按项目 README 配置外部目录），不要移动或删除我已有的模型权重和图库文件。  
> 4. 运行项目启动器 `app/启动与清理.ps1 -Action start`（或在启动器面板点「一键启动」）。项目会自动用 ComfyUI 自带 Python 安装后端依赖到 `app/pydeps` 并自动补装骨架插件，请帮我等待并查看日志排错。  
> 5. 确认 `http://127.0.0.1:8000/api/health` 返回 200、ComfyUI 8188 端口正常后，把电脑端访问地址和手机端局域网访问地址一起告诉我，并简单教我怎么切换模型和勾选 LoRA。  
> 6. 注意保护我的隐私：不要上传我的模型文件、图库、本地 `settings.json` 或 `.portal_token` 到任何外部地方。

3. AI 代理装好以后，以后日常使用你不用再找它：直接双击 `app/一键启动.bat` 就能一键启动或停止服务。

## 功能特性
- **多底模架构适配**：MOSS SFT / Base / Dirty-Moss V3 / SNOFS 与 MiniMax H3-Image / FineView，切换底模自动切换采样口径与推荐步数。
- **逐张上墙出图**：图片生成一张显示一张，无需整批等待。
- **颜色 / 深度控制**：支持色块分区图与深度图双通道控制，内置示例预设图纸与一键填入；支持可选「叠加主页 LoRA」开关（默认关闭防干扰）。
- **3D 手摆骨架姿势**：带透视缩短、关节远近大小与前后深度的 3D 骨骼编辑器，内置 47 套 IK 骨骼预设，导出透视骨架图驱动姿势控制。
- **提示词原句直出**：不做自动意图增强或偷偷补词，正向与负向提示词按用户输入原句发送（留空负向使用默认 4 个质量负向词）。

## 目录结构
- `app/`：门户后端 `server.py`、前端 `index.html`、预设图纸与预设库 `pose_presets.json`、一键启动脚本。
- `custom_nodes/zaoxiang_noise/`：自研 ComfyUI 随机性辅助节点源码（放到 ComfyUI `custom_nodes/` 下使用）。
- `scripts/`：模型/工作流资产安装脚本、3D 骨骼预设生成器与复用工具。
- `docs/`：开发日志与前期模型/LoRA 调研记录。
- `extra_model_paths.example.yaml`：可选的外部模型目录映射模板（不配则直接用 ComfyUI 自带 models 目录）。

## 小白快速部署（Windows，三步搞定）
> 全程不用你自己装 Python、不用敲 `pip` 命令：门户缺 Python 依赖时，启动器会自动用 ComfyUI 自带的 Python 下载安装到 `app/pydeps`。

1. **装最新版 ComfyUI Windows 便携版**（建议 ComfyUI 0.3.75 或更新版本，已原生内置 MOSS / H3-Image / MoGe 节点）。解压到任意盘任意目录即可（不要求放在 D 盘）。
2. **放进你的模型和 LoRA**（**仅支持 MOSS-Image 系与 MiniMax H3-Image 系模型/LoRA**，Flux、SDXL、Z-Image、Qwen-Image 等其他架构不能用；ComfyUI 目录里混放的其他模型底模会自动过滤不显示，避免误选）：
   - 底模 `.safetensors` 放进 ComfyUI 的 `models/diffusion_models/`（或本项目的 `models/diffusion_models/`）；
   - LoRA `.safetensors` 放进 ComfyUI 的 `models/loras/`（或本项目的 `models/loras/`）；
   - **支持你自己下载的任意自定义 LoRA 与微调底模**，不再需要改代码登记：放进去在界面点「刷新模型/LoRA 列表」就能看到！
     - 自定义 LoRA 会显示在列表末尾带「自定义」标记，注意只勾选与当前底模匹配的架构（MOSS 配 MOSS，H3 配 H3）；
     - 自定义未登记底模会自动按文件名猜测架构（名字含 `h3`/`minimax`/`fineview` 走 H3 管线，其余走 MOSS 管线），选错架构可在该底模说明下方一键切换「按 MOSS 管线 / 按 H3-Image 管线」。
3. **双击 `app/一键启动.bat`**（不想要图形窗口的话，也可以直接双击根目录的 `start_stack.bat`：纯后台启动，同样自动找路径和装依赖插件，启动后自动帮你打开浏览器）：
   - 首次启动会自动完成三件事：自动寻找你的 ComfyUI 安装目录（非默认盘也能找到）、自动安装缺失的后端 Python 依赖、自动下载安装骨架/深度预处理插件 `comfyui_controlnet_aux`（已装好的每次启动秒跳过，不拖慢速度）；
   - 启动完成后浏览器打开 `http://127.0.0.1:8000` 即可刷图。
   - 可选增强：模型路径较多想走 ComfyUI `extra_model_paths.yaml` 映射的，可复制 `extra_model_paths.example.yaml` 改名后修改路径（不配也能直接用 ComfyUI 默认 models 目录）；如果模型放在自定义特殊文件夹，可在 `app/local_paths.json` 里配置 `{"extra_model_dirs": ["你的目录"], "extra_lora_dirs": ["你的LoRA目录"]}`（该文件已被 gitignore 不会上传）。

## 启动器、手机与局域网访问说明（他人下载使用必看）
- **一键启动器**：双击 `app/一键启动.bat` 打开图形面板（启动/停止双服务、清理图库、清理生成记录、复制手机地址）。
- **手机网页地址自动生成**：点击「一键启动」后，启动器会自动读取**当前电脑**的有线/无线局域网 IP 拼出手机访问地址（如 `http://192.168.x.x:8000`），不是写死的固定 IP——任何人下载下来点启动，都会生成他们自己电脑对应的局域网地址。
- **免输码手机直连链接**：局域网默认开启了访问码保护（每台电脑首次启动自动生成独立的 `app/.portal_token`）。启动器「复制手机地址」按钮复制的是**带本机访问码的免输码完整链接**，手机在同一局域网/同一 Wi-Fi 下点开即可自动记住访问码，无需手动输入。
- **ComfyUI 安装路径不在默认 D 盘怎么办**：启动器会按「本地私有配置 `app/launcher_local.txt` 第一行 → 正在运行的 ComfyUI 进程路径 → D/E/F/C/G 盘根目录常见 ComfyUI 便携目录」顺序自动查找。若装在特殊目录，新建 `app/launcher_local.txt` 第一行写入你的 ComfyUI 便携根目录完整路径（例如 `E:/AI/ComfyUI_windows_portable`）即可（该文件已被 `.gitignore` 忽略，不会推送到仓库）。
- **模型目录映射**：`extra_model_paths.yaml` 为本地私有配置，请复制模板 `extra_model_paths.example.yaml` 后按你的模型目录修改。

## 模型与 LoRA 接口适配范围（实话实说）
- **支持换自己的模型**：在 **MOSS-Image 系** 和 **MiniMax H3-Image 系** 这两个模型家族内部，你可以换成自己下载的任意微调底模与 LoRA（底模放进 `diffusion_models`、LoRA 放进 `loras` 即可自动上架，支持子文件夹分类；放在其他盘目录可用 `app/local_paths.json` 配置，启动器会自动生成映射传给 ComfyUI 引擎，保证门户能选的引擎一定能加载）。
- **架构自动与手动适配**：自定义底模文件名含 `h3` / `minimax` / `fineview` 自动走 H3 管线，其余走 MOSS 管线；选中后可在说明下方一键切换「MOSS / H3-Image 管线」，推荐步数与滑块范围随之切换。
- **专线兼容**：色深控制、参考图改图跟随当前选中的 MOSS 底模；姿势骨架专线在你装了官方 SFT 底模时优先用 SFT 保效果，没装 SFT 时自动回退当前选中的 MOSS 底模运行。
- **边界**：不支持跨到 Flux、SDXL、SD1.5、Z-Image 等不同架构家族；未登记的自定义 LoRA 不做架构硬拦截，勾选时请保持「MOSS 配 MOSS，H3 配 H3」。

## 资产边界说明
- 本仓库仅包含源代码、脚本、骨骼预设与内置小尺寸预设图纸。
- **不包含**模型权重（`.safetensors`）、个人图库（`gallery/`）、本地配置与凭证（`app/settings.json`）以及姿势白模大图库（1439 张白模，总计约 640MB）作为独立素材压缩包发布在本仓库的 **Release（版本发布）附件** 中，按约 160MB 拆分为 `pose_gallery_part1.zip` ~ `pose_gallery_part4.zip` 四个分包。将 4 个压缩包全部下载后**解压合并到项目根目录的 `assets/` 文件夹**即可自动拼成完整的 `assets/pose_gallery/` 目录（解压时提示覆盖选择「全部覆盖」即可，各分包内文件不重复）。
