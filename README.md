# 造相 · ZaoXiang

本地 AI 图像生成门户，后端基于 FastAPI + ComfyUI，前端为原生 HTML/JS 单页应用。支持 MOSS 与 MiniMax H3-Image 多底模架构（由能力表 `caps` 集中驱动前后端显隐），内置普通文生图、参考图改图、颜色/深度控制、手摆 3D 透视骨架姿势参考等玩法。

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
- `extra_model_paths.yaml`：ComfyUI 外部模型目录映射（请按自己实际模型存放路径修改 `base_path`）。

## 部署与启动（Windows）
1. 安装并准备好 **ComfyUI Windows 便携版**（Python 3.11/3.12 独立环境）。
2. 将 `custom_nodes/zaoxiang_noise` 复制到 ComfyUI 的 `custom_nodes/` 目录中（或按 ComfyUI 管理器安装缺失的控制/深度节点依赖）。
3. 安装门户 Python 依赖：用 Python 环境执行 `pip install -r app/requirements.txt`。
4. 修改 `extra_model_paths.yaml` 中的模型路径指向你自己的模型文件夹；将支持的底模权重放入 `diffusion_models`、LoRA 放入 `loras`（权重文件不随本仓库分发，请自行准备）。
5. 双击 `app/一键启动.bat` 或运行 `start_stack.bat` 启动门户与 ComfyUI，浏览器访问 `http://127.0.0.1:8000`。

## 启动器、手机与局域网访问说明（他人下载使用必看）
- **一键启动器**：双击 `app/一键启动.bat` 打开图形面板（启动/停止双服务、清理图库、清理生成记录、复制手机地址）。
- **手机网页地址自动生成**：点击「一键启动」后，启动器会自动读取**当前电脑**的有线/无线局域网 IP 拼出手机访问地址（如 `http://192.168.x.x:8000`），不是写死的固定 IP——任何人下载下来点启动，都会生成他们自己电脑对应的局域网地址。
- **免输码手机直连链接**：局域网默认开启了访问码保护（每台电脑首次启动自动生成独立的 `app/.portal_token`）。启动器「复制手机地址」按钮复制的是**带本机访问码的免输码完整链接**，手机在同一局域网/同一 Wi-Fi 下点开即可自动记住访问码，无需手动输入。
- **ComfyUI 安装路径不在默认 D 盘怎么办**：启动器会按「本地私有配置 `app/launcher_local.txt` 第一行 → 正在运行的 ComfyUI 进程路径 → D/E/F/C/G 盘根目录常见 ComfyUI 便携目录」顺序自动查找。若装在特殊目录，新建 `app/launcher_local.txt` 第一行写入你的 ComfyUI 便携根目录完整路径（例如 `E:/AI/ComfyUI_windows_portable`）即可（该文件已被 `.gitignore` 忽略，不会推送到仓库）。
- **模型目录映射**：`extra_model_paths.yaml` 为本地私有配置，请复制模板 `extra_model_paths.example.yaml` 后按你的模型目录修改。

## 资产边界说明
- 本仓库仅包含源代码、脚本、骨骼预设与内置小尺寸预设图纸。
- **不包含**模型权重（`.safetensors`）、个人图库（`gallery/`）、本地配置与凭证（`app/settings.json`）以及姿势白模大图库（1439 张白模，总计约 640MB）作为独立素材压缩包发布在本仓库的 **Release（版本发布）附件** 中，按约 160MB 拆分为 `pose_gallery_part1.zip` ~ `pose_gallery_part4.zip` 四个分包。将 4 个压缩包全部下载后**解压合并到项目根目录的 `assets/` 文件夹**即可自动拼成完整的 `assets/pose_gallery/` 目录（解压时提示覆盖选择「全部覆盖」即可，各分包内文件不重复）。
