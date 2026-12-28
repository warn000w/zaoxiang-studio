"清理图库：删除 portal.db 里所有记录 + 对应图片文件（不读 prompt，只看 id/filename）"
import argparse, json, sqlite3
from pathlib import Path

APP_DIR = Path(__file__).parent
OUT_DIR = APP_DIR.parent / "gallery"
DB_PATH = OUT_DIR / "portal.db"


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
    if not a.dry_run:
        for p in targets:
            try:
                p.unlink()
                deleted += 1
            except Exception:
                pass
        conn.execute("DELETE FROM images")
        # 图库清空后，种子项目也一并归零：否则会卡在「已锁定、但没有基准图」的状态
        try:
            conn.execute("DELETE FROM project")
        except Exception:
            pass
        conn.commit()
    conn.close()

    print(json.dumps({
        "rows": len(rows),
        "files": len(targets),
        "deleted_files": deleted,
        "dry_run": a.dry_run,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
