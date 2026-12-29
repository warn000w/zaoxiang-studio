"""生成运行时合并模型路径配置 app/_runtime_model_paths.yaml（本地私有文件，不入 Git）。

作用：把门户自带 models 目录、用户自己的 extra_model_paths.yaml（若存在）、
以及 app/local_paths.json 中声明的 extra_model_dirs / extra_lora_dirs 合并成一份
ComfyUI 可识别的 extra_model_paths 配置，保证「门户列表能扫到的文件，ComfyUI 引擎一定能加载」。
绝不修改用户原有的 extra_model_paths.yaml。
"""
import json
import sys
from pathlib import Path

import yaml


def main() -> None:
    base_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
    app_dir = base_dir / "app"
    user_yaml = base_dir / "extra_model_paths.yaml"
    local_json = app_dir / "local_paths.json"
    out_yaml = app_dir / "_runtime_model_paths.yaml"

    merged: dict = {}
    if user_yaml.is_file():
        try:
            data = yaml.safe_load(user_yaml.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                merged.update(data)
        except Exception as exc:
            print(f"warn: failed to read {user_yaml}: {exc}", file=sys.stderr)

    # 门户自带 models 目录始终加入映射（同名键不冲突，ComfyUI 会合并搜索路径）
    portal_models = (base_dir / "models").as_posix()
    merged["zaoxiang_portal_models"] = {
        "base_path": portal_models,
        "diffusion_models": "diffusion_models",
        "loras": "loras",
    }

    if local_json.is_file():
        try:
            lj = json.loads(local_json.read_text(encoding="utf-8"))
            md = [str(x).replace("\\", "/") for x in (lj.get("extra_model_dirs") or [])]
            ld = [str(x).replace("\\", "/") for x in (lj.get("extra_lora_dirs") or [])]
            if md:
                merged["zx_extra_diffusion"] = {"diffusion_models": "\n".join(md)}
            if ld:
                merged["zx_extra_lora"] = {"loras": "\n".join(ld)}
        except Exception as exc:
            print(f"warn: failed to read {local_json}: {exc}", file=sys.stderr)

    out_yaml.write_text(
        yaml.safe_dump(merged, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    print(str(out_yaml))


if __name__ == "__main__":
    main()
