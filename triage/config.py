import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

# 自动尝试加载根目录下的 .env（如果存在），方便本地持久化配置
env_path = ROOT / ".env"
if env_path.exists():
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("'\""))

DATA_DIR = Path(os.environ.get("TRIAGE_DATA", ROOT / "data"))


def load_sources(path=None):
    d = yaml.safe_load(Path(path or ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"))
    return d["sources"]


def load_weights(path=None):
    return yaml.safe_load(Path(path or ROOT / "config" / "weights.yaml").read_text(encoding="utf-8"))
