@echo off
rem 造相门户一键起栈：ComfyUI(8188) + 门户(8000)
rem 两个 flag 缺一不可：外部模型路径（否则模型不可见/提交400）+ 图库输出目录（否则门户收不到图）
start "" /D "D:\ComfyUI_windows_portable" "D:\ComfyUI_windows_portable\python_embeded\python.exe" -s ComfyUI\main.py --windows-standalone-build --extra-model-paths-config D:\ZaoXiang\extra_model_paths.yaml --output-directory D:\ZaoXiang\gallery --port 8188 --disable-assets
timeout /t 1 /nobreak >nul
start "" /D "D:\ZaoXiang\app" "D:\ComfyUI_windows_portable\python_embeded\python.exe" -s run_portal.py
echo 栈已启动：ComfyUI http://127.0.0.1:8188  门户 http://127.0.0.1:8000