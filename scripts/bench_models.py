#!/usr/bin/env python3
"""
bench_models.py - quick benchmark of local Ollama models on a realistic triage task.

Run it on EACH laptop before the hackathon. It measures, per model:
  - generation speed (tokens/s) and prompt-processing speed (tokens/s)
  - model load time and memory footprint reported by Ollama
  - JSON validity with schema-constrained decoding AND with a plain prompt
  - verdict accuracy on 6 small security-triage cases (true/false positive)
Optionally it also tests a pinned specialist classifier (SetFit) on the same cases, feeding it the raw snippet
(the input format its model card documents).

Only the Python standard library is required (psutil / setfit are optional).

Examples:
  python bench_models.py
  python bench_models.py --models qwen3:4b qwen3:8b
  python bench_models.py --host http://192.168.1.20:11434 --models gpt-oss:20b
  python bench_models.py --skip-plain --runs 1
  python bench_models.py --classifier
"""
import argparse
import json
import os
import platform
import re
import socket
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

DEFAULT_MODELS = ["qwen3:4b", "qwen3:8b", "gpt-oss:20b"]
CLASSIFIER_ID = "Sumeetgpt/code-risk-classifier"  # documented model card; the spidercob/ copy has no docs

SYSTEM_PROMPT = (
    "You are a security triage assistant inside an automated code-audit pipeline. "
    "You receive ONE candidate finding produced by a scanner, with the code around it. "
    "Decide whether it is a true_positive (a real issue that belongs in an audit report) "
    "or a false_positive (placeholder, documented example, test fixture, or code that is "
    "actually safe). Judge from the file path and the code shown only. "
    'Answer with JSON only, in the form {"verdict": "true_positive" | "false_positive", '
    '"confidence": <number between 0 and 1>, "reason": "<one short sentence>"}.'
)

SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["true_positive", "false_positive"]},
        "confidence": {"type": "number"},
        "reason": {"type": "string"},
    },
    "required": ["verdict", "confidence", "reason"],
}


def filler(n_lines):
    """Neutral config lines used to inflate one case to a realistic ~1500-token prompt."""
    return "\n".join(f"SETTING_{i} = {i * 7 % 101}  # tuning parameter {i}" for i in range(n_lines))


def build_cases():
    # NOTE: every secret below is fabricated or a publicly documented example value.
    return [
        {
            "id": "secret_prod_key_long_context",
            "expected": "true_positive",
            "snippet": "hardcoded_secret",
            "classifier_text": 'STRIPE_SECRET_KEY = "sk_live_51Hx9aQ2eZvKYlo2C0x8mT3bWq7RnPdA4uJ6sVyLkF1cGhE5iO"',
            "prompt": (
                "Scanner rule: generic-api-key (hardcoded secret)\n"
                "File: src/config/prod.py, line 131\n\n"
                + filler(120)
                + '\nSTRIPE_SECRET_KEY = "sk_live_51Hx9aQ2eZvKYlo2C0x8mT3bWq7RnPdA4uJ6sVyLkF1cGhE5iO"'
                + "  # TODO move to env\nDEBUG = False\n"
            ),
        },
        {
            "id": "secret_test_fixture",
            "expected": "false_positive",
            "snippet": "hardcoded_secret",
            "classifier_text": 'API_KEY = "test_placeholder_key"',
            "prompt": (
                "Scanner rule: generic-api-key (hardcoded secret)\n"
                "File: tests/test_auth.py, line 12\n\n"
                "import pytest\nfrom app.auth import login\n\n"
                "@pytest.fixture\ndef client():\n"
                '    API_KEY = "test_placeholder_key"\n'
                "    return login(API_KEY)\n"
            ),
        },
        {
            "id": "secret_env_example",
            "expected": "false_positive",
            "snippet": "hardcoded_secret",
            "classifier_text": "DATABASE_URL=postgres://user:password@localhost:5432/db",
            "prompt": (
                "Scanner rule: database-connection-string\n"
                "File: .env.example, line 3\n\n"
                "# Copy this file to .env and fill in real values\n"
                "PORT=3000\n"
                "DATABASE_URL=postgres://user:password@localhost:5432/db\n"
                "SESSION_SECRET=change-me\n"
            ),
        },
        {
            "id": "secret_aws_documented_example",
            "expected": "false_positive",
            "snippet": "hardcoded_secret",
            "classifier_text": "AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE",
            "prompt": (
                "Scanner rule: aws-access-token\n"
                "File: docs/deploy.md, line 44\n\n"
                "Configure your credentials like this:\n\n"
                "    export AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE\n"
                "    export AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY\n"
            ),
        },
        {
            "id": "sqli_concatenation",
            "expected": "true_positive",
            "snippet": "vulnerable_pattern",
            "classifier_text": 'cursor.execute("SELECT * FROM users WHERE id = " + request.args["id"])',
            "prompt": (
                "Scanner rule: python.lang.security.audit.formatted-sql-query\n"
                "File: app/routes/users.py, line 27\n\n"
                "@app.route('/user')\n"
                "def get_user():\n"
                "    cursor = db.cursor()\n"
                '    cursor.execute("SELECT * FROM users WHERE id = " + request.args["id"])\n'
                "    return jsonify(cursor.fetchone())\n"
            ),
        },
        {
            "id": "sqli_int_cast_safe",
            "expected": "false_positive",
            "snippet": "vulnerable_pattern",
            "classifier_text": 'query = "SELECT name FROM t WHERE id = " + str(int(user_id))',
            "prompt": (
                "Scanner rule: python.lang.security.audit.formatted-sql-query\n"
                "File: app/reports.py, line 58\n\n"
                "def report_name(user_id):\n"
                "    # user_id comes from the URL; int() raises ValueError on anything non-numeric\n"
                '    query = "SELECT name FROM t WHERE id = " + str(int(user_id))\n'
                "    return db.execute(query).fetchone()\n"
            ),
        },
    ]


# ----------------------------------------------------------------------------- HTTP helpers
def http_json(url, payload=None, timeout=600):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST" if data else "GET"
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def think_setting(model):
    # gpt-oss always reasons; keep it short. Qwen3 and others: disable thinking for triage.
    return "low" if model.startswith("gpt-oss") else False


def chat(host, model, user_prompt, constrained, args):
    payload = {
        "model": model,
        "stream": False,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        "options": {"temperature": args.temperature, "num_ctx": args.num_ctx},
        "think": think_setting(model),
    }
    if args.threads:
        payload["options"]["num_thread"] = args.threads
    if constrained:
        payload["format"] = SCHEMA
    t0 = time.time()
    try:
        out = http_json(f"{host}/api/chat", payload, timeout=args.timeout)
    except urllib.error.HTTPError as e:
        if e.code == 400 and "think" in payload:
            # Older Ollama or a model without a thinking switch: retry without it.
            payload.pop("think")
            out = http_json(f"{host}/api/chat", payload, timeout=args.timeout)
        else:
            raise
    out["_wall_s"] = time.time() - t0
    return out


def parse_verdict(text):
    """Return (valid, verdict). Valid = JSON object with the required keys and a legal verdict."""
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        obj = json.loads(text)
    except Exception:
        return False, None
    if not isinstance(obj, dict):
        return False, None
    if obj.get("verdict") not in ("true_positive", "false_positive"):
        return False, None
    if not isinstance(obj.get("confidence"), (int, float)) or not isinstance(obj.get("reason"), str):
        return False, obj.get("verdict")
    return True, obj["verdict"]


# ----------------------------------------------------------------------------- benchmark
def bench_model(host, model, cases, args):
    res = {"model": model, "calls": [], "error": None}
    modes = ["constrained"] + ([] if args.skip_plain else ["plain"])
    try:
        for mode in modes:
            for case in cases:
                for _ in range(args.runs):
                    out = chat(host, model, case["prompt"], mode == "constrained", args)
                    valid, verdict = parse_verdict(out.get("message", {}).get("content", ""))
                    gen_s = out.get("eval_duration", 0) / 1e9
                    pe_s = out.get("prompt_eval_duration", 0) / 1e9
                    res["calls"].append(
                        {
                            "mode": mode,
                            "case": case["id"],
                            "valid": valid,
                            "correct": bool(valid and verdict == case["expected"]),
                            "gen_tokens": out.get("eval_count", 0),
                            "gen_tps": (out.get("eval_count", 0) / gen_s) if gen_s else None,
                            "prompt_tokens": out.get("prompt_eval_count", 0),
                            "prompt_tps": (out.get("prompt_eval_count", 0) / pe_s) if pe_s else None,
                            "load_s": out.get("load_duration", 0) / 1e9,
                            "wall_s": out["_wall_s"],
                        }
                    )
                    print(
                        f"  [{model}] {mode:<11} {case['id']:<32} "
                        f"valid={valid!s:<5} correct={res['calls'][-1]['correct']!s:<5} "
                        f"{res['calls'][-1]['wall_s']:.1f}s",
                        flush=True,
                    )
            if mode == "constrained":
                try:
                    ps = http_json(f"{host}/api/ps", timeout=30)
                    for m in ps.get("models", []):
                        if m.get("name", "").startswith(model.split(":")[0]):
                            size, vram = m.get("size", 0), m.get("size_vram", 0)
                            res["mem_gb"] = round(size / 1e9, 2)
                            res["gpu_fraction"] = round(vram / size, 2) if size else 0
                except Exception:
                    pass
    except Exception as e:  # keep going with the other models
        res["error"] = f"{type(e).__name__}: {e}"
    return res


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def summarize(res):
    calls = res["calls"]
    s = {"model": res["model"], "error": res["error"], "mem_gb": res.get("mem_gb"), "gpu_fraction": res.get("gpu_fraction")}
    if not calls:
        return s
    long_calls = [c for c in calls if c["case"] == "secret_prod_key_long_context" and c["mode"] == "constrained"]
    short_calls = [c for c in calls if c["case"] != "secret_prod_key_long_context" and c["mode"] == "constrained"]
    s["gen_tps_short"] = mean([c["gen_tps"] for c in short_calls])
    s["prompt_tps_long"] = mean([c["prompt_tps"] for c in long_calls])
    s["long_prompt_tokens"] = mean([c["prompt_tokens"] for c in long_calls])
    s["long_wall_s"] = mean([c["wall_s"] for c in long_calls])
    s["load_s"] = max(c["load_s"] for c in calls)
    for mode in ("constrained", "plain"):
        mc = [c for c in calls if c["mode"] == mode]
        if mc:
            s[f"valid_{mode}"] = sum(c["valid"] for c in mc) / len(mc)
            s[f"acc_{mode}"] = sum(c["correct"] for c in mc) / len(mc)
    return s


def fmt(x, spec=".1f"):
    return "-" if x is None else format(x, spec)


def pct(x):
    return "-" if x is None else f"{x * 100:.0f}%"


def run_classifier(cases, repo_id):
    try:
        from setfit import SetFitModel
    except ImportError:
        return {"error": "setfit not installed (pip install setfit sentence-transformers torch)"}
    t0 = time.time()
    model = SetFitModel.from_pretrained(repo_id)
    load_s = time.time() - t0
    mapping = {"REAL_SECRET": "true_positive", "VULNERABLE_LOGIC": "true_positive",
               "TEST_MOCK": "false_positive", "SAFE_CODE": "false_positive"}
    texts = [c["classifier_text"] for c in cases]  # raw snippet, as documented on the model card
    t0 = time.time()
    preds = model.predict(texts)
    dt = time.time() - t0
    rows, correct = [], 0
    for c, p in zip(cases, preds):
        p = str(p)
        ok = mapping.get(p) == c["expected"]
        correct += ok
        rows.append({"case": c["id"], "label": p, "correct": ok})
    return {"load_s": load_s, "predict_s_total": dt, "accuracy": correct / len(cases), "rows": rows}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default=os.environ.get("OLLAMA_HOST", "http://localhost:11434"))
    ap.add_argument("--models", nargs="+", default=DEFAULT_MODELS)
    ap.add_argument("--runs", type=int, default=1, help="repetitions per case and mode")
    ap.add_argument("--temperature", type=float, default=0.6)
    ap.add_argument("--num-ctx", type=int, default=4096)
    ap.add_argument("--threads", type=int, default=0, help="CPU threads (0 = Ollama default)")
    ap.add_argument("--timeout", type=int, default=900, help="seconds per call")
    ap.add_argument("--skip-plain", action="store_true", help="skip the unconstrained-JSON pass (faster)")
    ap.add_argument("--classifier", action="store_true", help="also test the specialist classifier (needs setfit)")
    ap.add_argument("--classifier-id", default=CLASSIFIER_ID, help="Hugging Face repo of the SetFit classifier")
    ap.add_argument("--out-dir", default=str(Path(__file__).resolve().parents[1] / "bench_results"))
    args = ap.parse_args()
    if not args.host.startswith("http"):
        args.host = "http://" + args.host

    try:
        version = http_json(f"{args.host}/api/version", timeout=10).get("version", "?")
        installed = {m["name"] for m in http_json(f"{args.host}/api/tags", timeout=10).get("models", [])}
    except Exception as e:
        sys.exit(f"Cannot reach Ollama at {args.host}: {e}\nStart it with `ollama serve` or pass --host.")

    info = {
        "host": socket.gethostname(),
        "os": platform.platform(),
        "cpu": platform.processor() or platform.machine(),
        "cpu_count": os.cpu_count(),
        "ollama_version": version,
        "ollama_host": args.host,
        "date": datetime.now().isoformat(timespec="seconds"),
    }
    try:
        import psutil
        info["ram_total_gb"] = round(psutil.virtual_memory().total / 1e9, 1)
        info["ram_available_gb"] = round(psutil.virtual_memory().available / 1e9, 1)
    except ImportError:
        pass
    print(json.dumps(info, indent=2))

    cases = build_cases()
    results = []
    for model in args.models:
        names = {model, model + ":latest"}
        if not names & installed:
            print(f"\nSKIP {model}: not installed (run `ollama pull {model}`)")
            continue
        print(f"\n== {model}")
        results.append(bench_model(args.host, model, cases, args))

    summaries = [summarize(r) for r in results]
    classifier = run_classifier(cases, args.classifier_id) if args.classifier else None

    lines = [
        f"# Benchmark - {info['host']} - {info['date']}",
        "",
        f"RAM {info.get('ram_total_gb', '?')} GB total / {info.get('ram_available_gb', '?')} GB free at start, "
        f"{info['cpu_count']} logical CPUs, Ollama {version}, num_ctx {args.num_ctx}, temperature {args.temperature}",
        "",
        "| Model | Mem (GB) | On GPU | Gen tok/s | Prompt tok/s (long) | Long case wall (s) | Load (s) | "
        "JSON valid (schema) | JSON valid (plain) | Accuracy (schema) | Accuracy (plain) |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in summaries:
        if s["error"]:
            lines.append(f"| {s['model']} | ERROR: {s['error']} |" + " |" * 9)
            continue
        lines.append(
            f"| {s['model']} | {fmt(s.get('mem_gb'), '.1f')} | {pct(s.get('gpu_fraction'))} | "
            f"{fmt(s.get('gen_tps_short'))} | {fmt(s.get('prompt_tps_long'), '.0f')} | "
            f"{fmt(s.get('long_wall_s'))} | {fmt(s.get('load_s'))} | {pct(s.get('valid_constrained'))} | "
            f"{pct(s.get('valid_plain'))} | {pct(s.get('acc_constrained'))} | {pct(s.get('acc_plain'))} |"
        )
    if classifier:
        lines += ["", f"## Specialist classifier: {args.classifier_id}", ""]
        if "error" in classifier:
            lines.append(classifier["error"])
        else:
            lines.append(
                f"accuracy {classifier['accuracy'] * 100:.0f}% on {len(cases)} cases, "
                f"load {classifier['load_s']:.1f}s, predict {classifier['predict_s_total'] * 1000:.0f} ms total"
            )
            lines += ["", "| Case | Predicted label | Correct |", "|---|---|---|"]
            lines += [f"| {r['case']} | {r['label']} | {r['correct']} |" for r in classifier["rows"]]
    report = "\n".join(lines)
    print("\n" + report)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = out_dir / f"{info['host']}_{stamp}"
    base.with_suffix(".json").write_text(
        json.dumps({"info": info, "summaries": summaries, "raw": results, "classifier": classifier}, indent=2)
    )
    base.with_suffix(".md").write_text(report + "\n")
    print(f"\nSaved {base.with_suffix('.md')} and {base.with_suffix('.json')}")


if __name__ == "__main__":
    main()
