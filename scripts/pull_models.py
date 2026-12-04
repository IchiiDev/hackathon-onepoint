#!/usr/bin/env python3
"""
pull_models.py - download the models this machine needs, before the hackathon.

Reads the registry in settings/models.yaml (merged with models.local.yaml) and selects every enabled local model
whose min_ram_gb fits this machine. Ollama models are pulled through the endpoint's HTTP API (so the Ollama CLI
is not required, and an endpoint on another machine works too). The SetFit classifier is downloaded from Hugging Face
into the local cache. Models already present are skipped. Cloud models are ignored.

Usage:
  python scripts/pull_models.py --dry-run              # show the plan and download sizes, change nothing
  python scripts/pull_models.py                        # pull what fits this machine's RAM
  python scripts/pull_models.py --ram-gb 24            # pretend this machine has 24 GB
  python scripts/pull_models.py --only local-small code-risk-classifier
  python scripts/pull_models.py --all                  # ignore RAM limits
  python scripts/pull_models.py --skip-classifier
"""
import argparse
import json
import sys
import urllib.error
import urllib.request

from _common import endpoint_url, fits, load_env, load_layered, total_ram_gb


def http_json(url, payload=None, timeout=30):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"},
                                 method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def installed_models(url):
    return {m["name"] for m in http_json(f"{url}/api/tags").get("models", [])}


def pull_ollama(url, model_id):
    """Stream /api/pull and print coarse progress."""
    req = urllib.request.Request(
        f"{url}/api/pull",
        data=json.dumps({"model": model_id, "stream": True}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    last_status, last_bucket = None, -1
    with urllib.request.urlopen(req, timeout=3600) as resp:
        for raw in resp:
            line = raw.decode().strip()
            if not line:
                continue
            msg = json.loads(line)
            if "error" in msg:
                raise RuntimeError(msg["error"])
            status = msg.get("status", "")
            total, done = msg.get("total"), msg.get("completed")
            if total and done is not None:
                bucket = int(done * 100 / total) // 10
                if status != last_status or bucket != last_bucket:
                    print(f"    {status}: {done * 100 // total}% of {total / 1e9:.1f} GB", flush=True)
                    last_status, last_bucket = status, bucket
            elif status != last_status:
                print(f"    {status}", flush=True)
                last_status = status


def pull_hf(repo_id):
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        raise RuntimeError("huggingface_hub is not installed. Run: pip install setfit sentence-transformers")
    path = snapshot_download(repo_id)
    print(f"    cached at {path}", flush=True)


def hf_cached(repo_id):
    try:
        from huggingface_hub import try_to_load_from_cache  # noqa: F401
        from huggingface_hub.constants import HF_HUB_CACHE
    except ImportError:
        return False
    from pathlib import Path
    return (Path(HF_HUB_CACHE) / ("models--" + repo_id.replace("/", "--"))).exists()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--ram-gb", type=float, default=None, help="override detected RAM")
    ap.add_argument("--only", nargs="+", metavar="ALIAS", help="pull only these registry aliases")
    ap.add_argument("--all", action="store_true", help="ignore RAM limits")
    ap.add_argument("--skip-classifier", action="store_true")
    args = ap.parse_args()

    cfg = load_layered("models")
    registry, endpoints, env = cfg.get("models", {}), cfg.get("endpoints", {}), load_env()
    ram = args.ram_gb or total_ram_gb()
    print(f"Machine RAM: {ram:.1f} GB" if ram else "Machine RAM: unknown (install psutil, or pass --ram-gb)")

    if args.only:
        unknown = [a for a in args.only if a not in registry]
        if unknown:
            sys.exit(f"Unknown alias(es): {', '.join(unknown)}. Known: {', '.join(registry)}")
        chosen = {a: registry[a] for a in args.only}
    else:
        chosen = {
            a: m for a, m in registry.items()
            if m.get("enabled") is not False and m.get("backend") in ("ollama", "setfit")
            and (args.all or fits(m, ram))
        }
    if args.skip_classifier:
        chosen = {a: m for a, m in chosen.items() if m["backend"] != "setfit"}
    skipped_ram = [a for a, m in registry.items()
                   if m.get("backend") in ("ollama", "setfit") and a not in chosen and m.get("enabled") is not False
                   and not args.only and not args.skip_classifier and not fits(m, ram)]
    if skipped_ram:
        print("Not pulled (needs more RAM than this machine has): " + ", ".join(skipped_ram))

    # Plan
    installed_cache, plan = {}, []
    for alias, m in chosen.items():
        if m["backend"] == "ollama":
            ep = endpoints.get(m.get("endpoint"))
            if ep is None:
                plan.append((alias, m, "error", f"unknown endpoint {m.get('endpoint')}"))
                continue
            url = endpoint_url(ep, env)
            if url not in installed_cache:
                try:
                    installed_cache[url] = installed_models(url)
                except Exception as e:
                    installed_cache[url] = None
                    installed_cache[url + "#err"] = str(e)
            have = installed_cache[url]
            if have is None:
                plan.append((alias, m, "error", f"{url} unreachable ({installed_cache[url + '#err']}). Start `ollama serve` first."))
            elif m["id"] in have or f"{m['id']}:latest" in have:
                plan.append((alias, m, "present", url))
            else:
                plan.append((alias, m, "pull", url))
        else:
            plan.append((alias, m, "present" if hf_cached(m["id"]) else "pull", "huggingface"))

    total_gb = sum(m.get("approx_gb", 0) for _, m, status, _ in plan if status == "pull")
    print("\nPlan:")
    for alias, m, status, where in plan:
        print(f"  {status.upper():<8} {alias:<22} {m['id']:<36} ~{m.get('approx_gb', '?')} GB   {where if status != 'present' else ''}")
    print(f"To download: ~{total_gb:.1f} GB")
    if args.dry_run:
        return

    failures = 0
    for alias, m, status, where in plan:
        if status == "error":
            print(f"\nERROR {alias}: {where}")
            failures += 1
        elif status == "pull":
            print(f"\nPulling {alias} ({m['id']}) ...", flush=True)
            try:
                pull_ollama(where, m["id"]) if m["backend"] == "ollama" else pull_hf(m["id"])
                print("    done")
            except Exception as e:
                print(f"    FAILED: {e}")
                failures += 1
    print("\nAll done." if not failures else f"\n{failures} problem(s). Fix them and run again; finished downloads are skipped.")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
