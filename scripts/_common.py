"""Shared helpers for the project scripts (settings loading, RAM detection). Not a skill, not part of core/."""
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = ROOT / "settings"
SKILLS = ROOT / "skills"
RAM_TOLERANCE_GB = 1.5  # a "16 GB" laptop reports a bit less than 16


def load_yaml(path):
    try:
        import yaml
    except ImportError:
        sys.exit("PyYAML is not installed. Run: pip install -r requirements.txt")
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def deep_merge(base, override):
    """Dicts merge key by key; everything else (lists, scalars) is replaced."""
    if isinstance(base, dict) and isinstance(override, dict):
        out = dict(base)
        for k, v in override.items():
            out[k] = deep_merge(base[k], v) if k in base else v
        return out
    return override


def load_layered(name):
    """settings/<name>.yaml merged with settings/<name>.local.yaml when it exists."""
    cfg = load_yaml(SETTINGS / f"{name}.yaml")
    local = SETTINGS / f"{name}.local.yaml"
    if local.exists():
        cfg = deep_merge(cfg, load_yaml(local))
    return cfg


def total_ram_gb():
    try:
        import psutil
        return psutil.virtual_memory().total / 1e9
    except ImportError:
        pass
    try:  # Linux fallback
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024 / 1e9
    except OSError:
        pass
    return None


def fits(model, ram_gb):
    need = model.get("min_ram_gb")
    return need is None or ram_gb is None or need <= ram_gb + RAM_TOLERANCE_GB


def load_env():
    """os.environ plus values from <repo>/.env (real environment variables win)."""
    env = dict(os.environ)
    dotenv = ROOT / ".env"
    if dotenv.exists():
        for line in dotenv.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    return env


_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def expand_env(text, env=None):
    """Expand ${NAME} and ${NAME:-default}."""
    env = env if env is not None else load_env()
    return _ENV_RE.sub(lambda m: env.get(m.group(1)) or (m.group(2) or ""), text)


def endpoint_url(endpoint, env=None):
    url = expand_env(endpoint.get("url", ""), env).strip().rstrip("/")
    if url and not url.startswith("http"):
        url = "http://" + url  # OLLAMA_HOST is often given without a scheme
    return url
