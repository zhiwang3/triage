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


def load_goals(path=None):
    return yaml.safe_load(Path(path or ROOT / "config" / "goals.yaml").read_text(encoding="utf-8"))


def coarse_domains(goals=None):
    g = goals or load_goals()
    return {int(k): str(v) for k, v in g["coarse_domains"].items()}


def legacy_domain_map(goals=None):
    g = goals or load_goals()
    return {int(k): int(v) for k, v in g["legacy_domain_map"].items()}


def normalize_domain(domain, goals=None, legacy=False):
    g = goals or load_goals()
    doms = coarse_domains(g)
    lmap = legacy_domain_map(g)
    try:
        d = int(domain)
    except (TypeError, ValueError):
        return 3
    if legacy:
        return lmap.get(d, d if d in doms else 3)
    if d in doms:
        return d
    return lmap.get(d, 3)


def domain_name(domain, prompt_version="", goals=None):
    if domain is None:
        return "未分类"
    try:
        d = int(domain)
    except (TypeError, ValueError):
        return "未分类"
    if d == 0:
        return "休息区"
    g = goals or load_goals()
    doms = coarse_domains(g)
    is_v32 = str(prompt_version or "").startswith("v3.2")
    if is_v32:
        return doms.get(d, "未分类")
    mapped = legacy_domain_map(g).get(d, d)
    return doms.get(mapped, "未分类")
