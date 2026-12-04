#!/usr/bin/env python3
"""
check_env.py - preflight check for one machine. Run it on BOTH laptops before the hackathon.

Reports what is installed and what is missing for:
  runtime and CLI tools, security/Green IT/accessibility scanners, Python packages,
  Ollama and the models this machine should have (chosen from settings/models.yaml by RAM),
  the specialist classifier download, and API keys for the enabled cloud providers.

Nothing is installed or changed. API key values are never printed.
Exit code 1 if a REQUIRED item is missing.

Usage:
  python scripts/check_env.py
  python scripts/check_env.py --required-only      # hide optional items
  python scripts/check_env.py --json
  python scripts/check_env.py --ram-gb 24        # pretend this machine has 24 GB
"""
import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

from _common import ROOT, endpoint_url, fits, load_env, load_layered, total_ram_gb

REQ, OPT = "required", "optional"

# (display name, executable, kind, version args, install hint)
BINARIES = [
    ("git", "git", REQ, ["--version"], "https://git-scm.com/downloads"),
    ("node", "node", REQ, ["--version"], "Node.js LTS: https://nodejs.org"),
    ("npm", "npm", REQ, ["--version"], "comes with Node.js"),
    ("ollama", "ollama", REQ, ["--version"], "https://ollama.com/download"),
    ("ripgrep", "rg", REQ, ["--version"], "package manager (brew/apt/winget/choco: ripgrep)"),
    ("semgrep", "semgrep", REQ, ["--version"], "pip install semgrep (native Windows support has been limited: check, or use WSL)"),
    ("bandit", "bandit", REQ, ["--version"], "pip install bandit"),
    ("pip-audit", "pip-audit", REQ, ["--version"], "pip install pip-audit"),
    ("gitleaks", "gitleaks", REQ, ["version"], "release binary: https://github.com/gitleaks/gitleaks/releases"),
    ("osv-scanner", "osv-scanner", REQ, ["--version"], "release binary: https://github.com/google/osv-scanner/releases"),
    ("trivy", "trivy", REQ, ["--version"], "release binary: https://github.com/aquasecurity/trivy/releases"),
    ("deptry", "deptry", OPT, ["--version"], "pip install deptry"),
    ("vulture", "vulture", OPT, ["--version"], "pip install vulture"),
]

# npm tools, checked without downloading anything (npx --no-install)
NPX_TOOLS = [
    ("knip", "knip", REQ, "npm install -g knip"),
    ("depcheck", "depcheck", REQ, "npm install -g depcheck"),
    ("eslint", "eslint", OPT, "npm install -g eslint (plus eslint-plugin-jsx-a11y in the audited project's config)"),
    ("lighthouse", "lighthouse", OPT, "npm install -g lighthouse (stretch: needs Chrome)"),
]

# (display name, import name, kind, install hint)
PY_PACKAGES = [
    ("litellm", "litellm", REQ, "pip install litellm"),
    ("pydantic", "pydantic", REQ, "pip install pydantic"),
    ("PyYAML", "yaml", REQ, "pip install pyyaml"),
    ("Jinja2", "jinja2", REQ, "pip install jinja2"),
    ("python-dotenv", "dotenv", REQ, "pip install python-dotenv"),
    ("beautifulsoup4", "bs4", REQ, "pip install beautifulsoup4"),
    ("lxml", "lxml", REQ, "pip install lxml"),
    ("tinycss2", "tinycss2", REQ, "pip install tinycss2"),
    ("Pillow", "PIL", REQ, "pip install pillow"),
    ("pygount", "pygount", REQ, "pip install pygount"),
    ("psutil", "psutil", REQ, "pip install psutil"),
    ("pytest", "pytest", OPT, "pip install pytest"),
    ("setfit", "setfit", OPT, "pip install setfit sentence-transformers (heavy: pulls PyTorch)"),
    ("torch", "torch", OPT, "CPU build: pip install torch --index-url https://download.pytorch.org/whl/cpu"),
    ("playwright", "playwright", OPT, "pip install playwright, then: playwright install chromium (stretch)"),
]

results = []


def add(group, name, status, kind, detail="", hint=""):
    """status: ok | missing | skip. kind: required | optional."""
    results.append({"group": group, "name": name, "status": status, "kind": kind, "detail": detail, "hint": hint})


def run_version(cmd, args):
    try:
        out = subprocess.run([cmd] + args, capture_output=True, text=True, timeout=15)
        text = (out.stdout or out.stderr).strip().splitlines()
        return text[0][:60] if text else ""
    except Exception:
        return ""


def check_python():
    v = sys.version_info
    ok = v >= (3, 11)
    add("runtime", "python >= 3.11", "ok" if ok else "missing", REQ, f"{v.major}.{v.minor}.{v.micro}",
        "" if ok else "install Python 3.11 or newer")


def check_binaries():
    for name, exe, kind, vargs, hint in BINARIES:
        path = shutil.which(exe)
        add("tools", name, "ok" if path else "missing", kind, run_version(path, vargs) if path else "", hint)
    npx = shutil.which("npx")
    for name, exe, kind, hint in NPX_TOOLS:
        if not npx:
            add("tools", name, "missing", kind, "npx not found", hint)
            continue
        try:
            r = subprocess.run([npx, "--no-install", exe, "--version"], capture_output=True, text=True, timeout=45)
            ok = r.returncode == 0
            add("tools", name, "ok" if ok else "missing", kind, (r.stdout.strip().splitlines() or [""])[0][:60] if ok else "", hint)
        except Exception:
            add("tools", name, "missing", kind, "", hint)


def check_python_packages():
    for name, mod, kind, hint in PY_PACKAGES:
        ok = importlib.util.find_spec(mod) is not None
        add("python packages", name, "ok" if ok else "missing", kind, "", hint)


def http_json(url, timeout=5):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode())


def check_models(ram_gb):
    models_cfg = load_layered("models")
    endpoints = models_cfg.get("endpoints", {})
    registry = models_cfg.get("models", {})
    installed_by_endpoint = {}
    for ep_name, ep in endpoints.items():
        url = endpoint_url(ep)
        try:
            names = {m["name"] for m in http_json(f"{url}/api/tags").get("models", [])}
            installed_by_endpoint[ep_name] = names
            add("ollama", f"endpoint {ep_name}", "ok", REQ, f"{url} ({len(names)} models)")
        except Exception as e:
            installed_by_endpoint[ep_name] = None
            add("ollama", f"endpoint {ep_name}", "missing", REQ, f"{url} unreachable",
                "start it with `ollama serve`, or fix the URL in settings/models.local.yaml")
    hf_cache = Path(os.environ.get("HF_HUB_CACHE") or (Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub"))
    for alias, m in registry.items():
        if m.get("enabled") is False or m.get("backend") == "cloud":
            continue
        needed = fits(m, ram_gb)
        kind = REQ if needed else OPT
        label = f"{alias} ({m.get('id')})"
        if m["backend"] == "ollama":
            names = installed_by_endpoint.get(m.get("endpoint"))
            if names is None:
                add("models", label, "skip", kind, "endpoint unreachable")
                continue
            have = m["id"] in names or f"{m['id']}:latest" in names
            detail = "" if needed else f"needs {m.get('min_ram_gb')} GB RAM; not required on this machine"
            if not have:
                base = m["id"].split(":")[0]
                close = sorted(n for n in names if n.split(":")[0] == base)
                detail += (f" Ollama at {m.get('endpoint')} has {close} but not exactly '{m['id']}'. Pull that tag, or set "
                           f"`id:` for {alias} in settings/models.local.yaml." if close else
                           f" Ollama at {m.get('endpoint')} lists: {sorted(names)[:10] or 'no models'}.")
            add("models", label, "ok" if have else "missing", kind, detail.strip(), f"python scripts/pull_models.py --only {alias}")
        elif m["backend"] == "setfit":
            cached = (hf_cache / ("models--" + m["id"].replace("/", "--"))).exists()
            add("models", label, "ok" if cached else "missing", kind,
                "downloaded" if cached else f"not an Ollama model: it comes from Hugging Face and is not in the cache ({hf_cache})",
                "python scripts/pull_models.py --only " + alias + "   (needs: pip install setfit sentence-transformers)")


def check_keys():
    models_cfg = load_layered("models")
    env = load_env()
    for name, p in models_cfg.get("providers", {}).items():
        if p.get("enabled") is False:
            continue
        var = p.get("api_key_env", "")
        ok = bool(env.get(var))
        add("api keys", f"{name} ({var})", "ok" if ok else "missing", OPT, "set" if ok else "",
            f"put {var}=... in .env (copy .env.example). An API key with credits is needed; a chat subscription is not enough")


def check_machine(ram_gb):
    if ram_gb:
        add("runtime", "RAM", "ok", OPT, f"{ram_gb:.1f} GB total")
    add("runtime", "CPU threads", "ok", OPT, str(os.cpu_count()))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--required-only", action="store_true", help="hide all optional items")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--ram-gb", type=float, default=None, help="override detected RAM (decides which models are required)")
    args = ap.parse_args()

    ram = args.ram_gb or total_ram_gb()
    check_python()
    check_machine(ram)
    check_binaries()
    check_python_packages()
    check_models(ram)
    check_keys()

    missing_required = [r for r in results if r["status"] == "missing" and r["kind"] == REQ]
    if args.json:
        print(json.dumps({"ram_gb": ram, "results": results, "missing_required": len(missing_required)}, indent=2))
        sys.exit(1 if missing_required else 0)

    marks = {"ok": "OK     ", "missing": "MISSING", "skip": "SKIPPED"}
    group = None
    for r in results:
        if args.required_only and r["kind"] == OPT:
            continue
        if r["group"] != group:
            group = r["group"]
            print(f"\n[{group}]")
        tag = "" if r["kind"] == REQ else " (optional)"
        line = f"  {marks[r['status']]} {r['name']}{tag}"
        if r["detail"]:
            line += f"  - {r['detail']}"
        print(line)
        if r["status"] == "missing" and r["hint"]:
            print(f"           -> {r['hint']}")
    optional_missing = [r for r in results if r["status"] == "missing" and r["kind"] == OPT]
    print(f"\n{len(missing_required)} required item(s) missing, {len(optional_missing)} optional item(s) missing.")
    print("READY" if not missing_required else "NOT READY")
    sys.exit(1 if missing_required else 0)


if __name__ == "__main__":
    main()
