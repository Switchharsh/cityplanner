"""Copy the finished website from ../metro-web/web into web/. Exported data in web/public/data/ is kept."""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LANE = ROOT.parent / "metro-web"
state = json.loads((LANE / "status/gate.json").read_text())
open_tasks = [t for t in ("1", "2", "3", "4") if state["tasks"].get(t, {}).get("status") != "done"]
serious = [i["text"] for i in state["issues"] if i["open"] and not i["minor"]]
if open_tasks or serious or state["active"]:
    sys.exit(f"The website is not finished: open tasks {open_tasks}, serious issues {serious}")


def skip(folder, names):
    rel = Path(folder).relative_to(LANE / "web")
    return [n for n in names if n in ("node_modules", "dist") or rel / n == Path("public/data")]


shutil.copytree(LANE / "web", ROOT / "web", ignore=skip, dirs_exist_ok=True)
print("Website copied. Run `npm ci` in web/ next.")
