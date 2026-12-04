"""Command line: python -m core <command>

  run      run the pipeline            python -m core run [--set key=value] [--only a,b] [--run-id ID] [--rerun a,b] [--no-report]
  plan     show what would run         python -m core plan [--only a,b] [--check-models]
  report   rebuild a run's report      python -m core report --run-id ID
  skills   list the skill catalog      python -m core skills
"""
import argparse
import json
import sys

from . import registry
from .config import load_models, load_pipeline
from .runner import Runner


def _csv(v):
    return [x.strip() for x in v.split(",") if x.strip()] if v else None


def _check_only(only, specs):
    unknown = [n for n in (only or []) if n not in specs]
    if unknown:
        sys.exit(f"Unknown skill(s): {', '.join(unknown)}. See: python -m core skills")


def cmd_plan(args, pipe, env):
    specs = registry.build_specs(pipe)
    only = _csv(args.only)
    _check_only(only, specs)
    names = registry.select(specs, only)
    passes = registry.levels(specs, names)
    print(f"mode: {pipe.get('run', {}).get('mode')}   target: {pipe.get('target', {}).get('path')}")
    for i, group in enumerate(passes):
        print(f"\npass {i}:")
        for n in group:
            m = specs[n].cfg.get("model") or {}
            model = f"tier={m['tier']}" if m.get("tier") else (f"pin={m.get('pin')}" if m.get("pin") else "no model")
            print(f"  {n:<26} {specs[n].cfg.get('axis', ''):<18} {specs[n].cfg.get('kind', ''):<10} {model}")
    skipped = [n for n, s in specs.items() if s.enabled and not s.implemented]
    off = [n for n, s in specs.items() if not s.enabled and s.implemented]
    if skipped:
        print(f"\nenabled but not implemented yet ({len(skipped)}): " + ", ".join(skipped))
    if off:
        print(f"\nimplemented but disabled ({len(off)}): " + ", ".join(off))
    if args.check_models:
        from .llm import ModelRouter
        r = ModelRouter(load_models(), pipe["run"]["mode"], pipe.get("concurrency"), env)
        bad = r.startup_checks()
        print("\nmodels unavailable: " + (", ".join(f"{a} ({why})" for a, why in bad.items()) or "none"))
        for n in sorted(names):
            m = specs[n].cfg.get("model")
            if m and specs[n].cfg.get("kind") != "scanner":
                ok, why = r.can_serve(m)
                print(f"  {n}: {'ok -> ' + ', '.join(r.resolve(m)) if ok else 'WILL BE SKIPPED: ' + why}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m core", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "plan", "report", "skills"):
        p = sub.add_parser(name)
        p.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="override a pipeline.yaml value")
        p.add_argument("--only", help="comma-separated skills (their requires are added)")
        p.add_argument("--run-id")
        p.add_argument("--rerun", help="comma-separated skills to redo (and everything downstream)")
        p.add_argument("--no-report", action="store_true")
        p.add_argument("--check-models", action="store_true")
    args = ap.parse_args(argv)
    pipe, env = load_pipeline(args.set)

    if args.cmd == "plan":
        return cmd_plan(args, pipe, env)
    if args.cmd == "skills":
        specs = registry.build_specs(pipe)
        for n, s in specs.items():
            state = "not implemented" if not s.implemented else ("enabled" if s.enabled else "disabled")
            print(f"{n:<26} {s.cfg.get('axis', ''):<18} {s.cfg.get('kind', ''):<10} {state}")
        return 0
    if args.cmd == "run":
        _check_only(_csv(args.only), registry.build_specs(pipe))
    runner = Runner(pipe, env, only=_csv(args.only), run_id=args.run_id, rerun=_csv(args.rerun))
    if args.cmd == "report":
        if not args.run_id and not pipe.get("run", {}).get("run_id"):
            sys.exit("report needs --run-id")
        runner.prepare_target()
        runner.manifest = json.loads((runner.run_dir / "manifest.json").read_text(encoding="utf-8"))
        print(runner.build_report())
        return 0
    manifest = runner.run()
    counts = {}
    for s in manifest["skills"].values():
        counts[s["status"]] = counts.get(s["status"], 0) + 1
    print("\nskills: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())))
    print(f"findings: {manifest['findings']}")
    if not args.no_report:
        runner.build_report()
        print(f"report: {runner.results_dir / 'report.md'}")
    print(f"run directory: {runner.run_dir}")
    failed = [n for n, s in manifest["skills"].items() if s["status"] == "failed"]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
