# -*- coding: utf-8 -*-
"""门户启动包装：把 pydeps 目录加入 sys.path 后以 __main__ 运行 server.py。
用途：ComfyUI 便携版 Python 是 embedded 发行版，带 python313._pth，会忽略 PYTHONPATH；
      这里用 sys.path 注入，避免改动 ComfyUI 的 Python 配置。"""
import os
import sys
import runpy

APP_DIR = os.path.dirname(os.path.abspath(__file__))
PYDEPS = os.path.join(APP_DIR, "pydeps")

if os.path.isdir(PYDEPS) and PYDEPS not in sys.path:
    sys.path.insert(0, PYDEPS)

sys.argv = [os.path.join(APP_DIR, "server.py")]
runpy.run_path(os.path.join(APP_DIR, "server.py"), run_name="__main__")
