"""Settings loading: layering, ${ENV} expansion, per-skill config resolution."""
import os
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = ROOT / "settings"
SKILLS = ROOT / "skills"
_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def load_yaml(path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def deep_merge(base, override):
    """Dicts merge key by key; lists and scalars are replaced."""
    if isinstance(base, dict) and isinstance(override, dict):
        out = dict(base)
        for k, v in override.items():
            out[k] = deep_merge(base[k], v) if k in base else v
        return out
    return override


def load_env() -> dict:
    """os.environ plus <root>/.env. Real environment variables win. Also exported into os.environ for LiteLLM."""
    env = dict(os.environ)
    dotenv = ROOT / ".env"
    if dotenv.exists():
        for line in dotenv.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                v = v.strip().strip('"').strip("'")
                if v:
                    env.setdefault(k.strip(), v)
                    os.environ.setdefault(k.strip(), v)
    return env


def expand_env(obj, env):
    if isinstance(obj, str):
        return _ENV_RE.sub(lambda m: env.get(m.group(1)) or (m.group(2) or ""), obj)
    if isinstance(obj, dict):
        return {k: expand_env(v, env) for k, v in obj.items()}
    if isinstance(obj, list):
        return [expand_env(v, env) for v in obj]
    return obj


def apply_overrides(cfg: dict, sets: list[str]) -> dict:
    """--set a.b.c=value  (value parsed as YAML so true/3/[a,b] work)."""
    for item in sets or []:
        if "=" not in item:
            raise ValueError(f"--set expects key=value, got {item!r}")
        key, raw = item.split("=", 1)
        node = {}
        cur = node
        parts = key.split(".")
        for p in parts[:-1]:
            cur[p] = {}
            cur = cur[p]
        cur[parts[-1]] = yaml.safe_load(raw)
        cfg = deep_merge(cfg, node)
    return cfg


def load_layered(name: str, env: dict) -> dict:
    cfg = load_yaml(SETTINGS / f"{name}.yaml")
    local = SETTINGS / f"{name}.local.yaml"
    if local.exists():
        cfg = deep_merge(cfg, load_yaml(local))
    return expand_env(cfg, env)


def load_pipeline(sets=None) -> tuple[dict, dict]:
    env = load_env()
    pipe = apply_overrides(load_layered("pipeline", env), sets)
    return pipe, env


def load_models() -> dict:
    return load_layered("models", load_env())


def discover_skills() -> dict:
    """{name: {"path": Path, "yaml": dict}} for every skills/<name>/skill.yaml. Folders starting with _ are ignored."""
    found = {}
    if SKILLS.exists():
        for d in sorted(SKILLS.iterdir()):
            if d.is_dir() and not d.name.startswith("_") and (d / "skill.yaml").exists():
                found[d.name] = {"path": d, "yaml": load_yaml(d / "skill.yaml")}
    return found


def resolve_skill(name: str, skill_yaml: dict, pipe: dict) -> dict:
    """Merge skill.yaml defaults with pipeline.yaml overrides. Returns the effective skill config."""
    entry = (pipe.get("skills") or {}).get(name, {}) or {}
    cfg = dict(skill_yaml)
    cfg["settings"] = deep_merge(skill_yaml.get("settings", {}) or {}, entry.get("settings", {}) or {})
    cfg["enabled"] = entry.get("enabled", skill_yaml.get("enabled", False))
    if "model" in entry:
        cfg["model"] = entry["model"]
    for k in ("fan_out", "requires", "applies_when"):
        if k in entry:
            cfg[k] = deep_merge(skill_yaml.get(k, {}), entry[k]) if isinstance(entry[k], dict) else entry[k]
    axis_on = ((pipe.get("axes") or {}).get(cfg.get("axis"), {}) or {}).get("enabled", True)
    if cfg.get("axis") != "core" and not axis_on:
        cfg["enabled"] = False
    return cfg
