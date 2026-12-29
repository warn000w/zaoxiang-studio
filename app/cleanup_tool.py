"清理图库：删除 portal.db 里所有记录 + 对应图片文件及对应 _thumbs 缩略图（不读 prompt，只看 id/filename）"
import argparse, json, sqlite3
from pathlib import Path

APP_DIR = Path(__file__).parent
OUT_DIR = APP_DIR.parent / "gallery"
THUMB_DIR = OUT_DIR / "_thumbs"
DB_PATH = OUT_DIR / "portal.db"


def _gc_orphan_thumbs():
    """清掉 _thumbs 下原图已不存在的孤儿 .jpg 缩略图，返回删除数量。"""
    removed = 0
    if not THUMB_DIR.is_dir():
        return 0
    exts = (".png", ".jpg", ".jpeg", ".webp")
    for tp in list(THUMB_DIR.glob("*.jpg")):
        if not any((OUT_DIR / (tp.stem + ext)).is_file() for ext in exts):
            try:
                tp.unlink()
                removed += 1
            except Exception:
                pass
    return removed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--keep-files", action="store_true")
    a = ap.parse_args()

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT id, filename FROM images").fetchall()

    targets = []
    for r in rows:
        p = OUT_DIR / r["filename"]
        if p.exists():
            targets.append(p)
    if not a.keep_files:
        for p in OUT_DIR.glob("ZImage*.png"):
            if p not in targets:
                targets.append(p)

    deleted = 0
    deleted_thumbs = 0
    if not a.dry_run:
        for p in targets:
            try:
                p.unlink()
                deleted += 1
            except Exception:
                pass
            tp = THUMB_DIR / (p.stem + ".jpg")
            try:
                if tp.exists():
                    tp.unlink()
                    deleted_thumbs += 1
            except Exception:
                pass
        deleted_thumbs += _gc_orphan_thumbs()
        conn.execute("DELETE FROM images")
        # 图库清空后，种子项目也一并归零：否则会卡在「已锁定、但没有基准图」的状态
        try:
            conn.execute("DELETE FROM project")
        except Exception:
            pass
        conn.commit()
    else:
        # dry-run 预估会被删的缩略图数
        stems = {p.stem for p in targets}
        if THUMB_DIR.is_dir():
            deleted_thumbs = sum(1 for tp in THUMB_DIR.glob("*.jpg") if tp.stem in stems)
    conn.close()

    print(json.dumps({
        "rows": len(rows),
        "files": len(targets),
        "deleted_files": deleted,
        "deleted_thumbs": deleted_thumbs,
        "dry_run": a.dry_run,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
