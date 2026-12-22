"""Stage only the gameplay modules and the validated deck. No credentials in the bundle."""

import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))


def build():
    from goose.model import CARDS

    pkg = HERE / "build" / "goose"
    pkg.mkdir(parents=True, exist_ok=True)
    for name in ("__init__", "views", "game", "model"):
        shutil.copyfile(ROOT / "goose" / f"{name}.py", pkg / f"{name}.py")
    (pkg / "embedded.py").write_text(f"CARDS = {CARDS!r}\n", encoding="utf-8")
    shutil.copyfile(HERE / "entry.py", pkg.parent / "entry.py")


if __name__ == "__main__":
    build()
