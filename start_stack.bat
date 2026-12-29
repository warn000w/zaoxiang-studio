@echo off
rem 造相工坊一键起栈：ComfyUI(8188) + 门户(8000)
set "ZX_EXTRA_ARG="
if exist "%~dp0extra_model_paths.yaml" set "ZX_EXTRA_ARG=--extra-model-paths-config "%~dp0extra_model_paths.yaml""
if not defined ZX_EXTRA_ARG (
  start "" /D "D:\ComfyUI_windows_portable" "D:\ComfyUI_windows_portable\python_embeded\python.exe" -s ComfyUI\main.py --windows-standalone-build --output-directory "%~dp0gallery" --port 8188 --disable-assets
) else (
  start "" /D "D:\ComfyUI_windows_portable" "D:\ComfyUI_windows_portable\python_embeded\python.exe" -s ComfyUI\main.py --windows-standalone-build %ZX_EXTRA_ARG% --output-directory "%~dp0gallery" --port 8188 --disable-assets
)
timeout /t 1 /nobreak >nul
start "" /D "%~dp0app" "D:\ComfyUI_windows_portable\python_embeded\python.exe" -s run_portal.py
echo 栈已启动：ComfyUI http://127.0.0.1:8188  门户 http://127.0.0.1:8000
