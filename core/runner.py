"""The runner: builds the execution plan from skill `requires`, runs skills (parallel where independent), stores every
result as JSON in the run directory, resumes interrupted runs, and calls the report builder.

Skills never import this module. They only receive a Ctx.
"""
import importlib.util
import json
import os
import subprocess
import threading
import time
import traceback
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from . import registry
from .config import ROOT, load_models
from .llm import ModelRouter
from .repo_tools import RepoTools
from .schema import Finding, SkillResult, merge_findings

PROFILER = "repo_profiler"


def _abs(p) -> Path:
    p = Path(p)
    return p if p.is_absolute() else ROOT / p


class Ctx:
    """What a skill sees. See the docstring of skills/_template/run.py for the contract."""

    def __init__(self, runner, spec, requires, profile):
        self._runner, self._spec = runner, spec
        self.name, self.axis, self.kind = spec.name, spec.cfg.get("axis", "core"), spec.cfg.get("kind", "scanner")
        self.repo = runner.repo
        self.profile = profile
        self.requires = list(requires)
        self.settings = spec.cfg.get("settings", {})
        self.workdir = runner.run_dir / "work" / spec.name
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.tools = runner.tools
        self._model_spec = spec.cfg.get("model")
        self._jinja = Environment(loader=FileSystemLoader(str(spec.path)), keep_trailing_newline=True)

    def findings_from(self, skill_name: str) -> list:
        """Findings as they stand after `skill_name` (it and everything it requires, merged by id)."""
        if skill_name not in self.requires:
            raise KeyError(f"{self.name} reads findings from {skill_name!r} but does not list it in `requires`")
        return [f.model_copy() for f in self._runner.views[skill_name]]

    def data_from(self, skill_name: str) -> dict:
        if skill_name not in self.requires:
            raise KeyError(f"{self.name} reads data from {skill_name!r} but does not list it in `requires`")
        return self._runner.results[skill_name].data

    def llm(self, prompt, *, system=None, schema=None, tier=None, text=None):
        """Model call with routing and failover. `text` is the raw snippet for pinned classifiers (setfit)."""
        return self._runner.router.call(self.name, self._model_spec, prompt, system=system, schema=schema,
                                        tier=tier, text=text)

    def render_prompt(self, name, **variables) -> str:
        return self._jinja.get_template(name).render(**variables)

    def map(self, fn, items):
        limit = max(1, int((self.spec_fan_out().get("max_parallel") or 1)))
        items = list(items)
        if limit == 1 or len(items) <= 1:
            return [fn(i) for i in items]
        with ThreadPoolExecutor(limit) as ex:
            return list(ex.map(fn, items))

    def spec_fan_out(self) -> dict:
        return self._spec.cfg.get("fan_out") or {}

    def log(self, message: str):
        self._runner.trace(self.name, message)


class Runner:
    def __init__(self, pipe: dict, env: dict, only=None, run_id=None, rerun=None, models_cfg=None):
        self.pipe, self.env = pipe, env
        run_cfg = pipe.get("run") or {}
        self.mode = run_cfg.get("mode", "hybrid")
        self.only = only
        self.run_id = run_id or run_cfg.get("run_id") or datetime.now().strftime("%Y%m%d-%H%M%S")
        self.resume = bool(run_cfg.get("resume", True))
        self.rerun = set(rerun if rerun is not None else (run_cfg.get("rerun") or []))
        self.run_dir = _abs(run_cfg.get("runs_dir", "runs")) / self.run_id
        self.results_dir = _abs(run_cfg.get("results_dir", "results"))
        self.max_parallel = int(run_cfg.get("max_parallel_skills", 3))
        self.models_cfg = models_cfg or load_models()
        self.specs = registry.build_specs(pipe)
        self.results, self.views, self.status = {}, {}, {}
        self.manifest = {}
        self._lock = threading.Lock()
        self.repo = None
        self.tools = None
        self.router = None
        self.profile = None

    # -- infrastructure
    def trace(self, skill, message):
        line = f"{datetime.now().strftime('%H:%M:%S')} [{skill}] {message}"
        with self._lock:
            with open(self.run_dir / "trace.log", "a", encoding="utf-8") as f:
                f.write(line + "\n")

    def say(self, message):
        print(message, flush=True)

    def _write_manifest(self):
        tmp = self.run_dir / "manifest.json.tmp"
        tmp.write_text(json.dumps(self.manifest, indent=2, default=str), encoding="utf-8")
        os.replace(tmp, self.run_dir / "manifest.json")

    def prepare_target(self):
        t = self.pipe.get("target") or {}
        path = _abs(t.get("path", "target_repo"))
        if not path.exists():
            if not t.get("url"):
                raise SystemExit(f"Target repository not found at {path}. Clone it there, or set target.url in the settings.")
            self.say(f"Cloning {t['url']} into {path} ...")
            subprocess.run(["git", "clone", t["url"], str(path)], check=True)
        if t.get("ref"):
            subprocess.run(["git", "-C", str(path), "checkout", str(t["ref"])], check=True, capture_output=True)
        self.repo = path.resolve()
        self.tools = RepoTools(self.repo, self.pipe.get("scan") or {})

    # -- planning
    def plan(self):
        names = registry.select(self.specs, self.only)
        order = registry.topo_order(self.specs, names)
        return names, order

    def _blocked(self, name, names):
        """Reason a skill cannot run based on its dependencies, or ''."""
        reqs = self.specs[name].requires
        if not reqs:
            return ""
        ok = [d for d in reqs if d in names and self.status.get(d) == "ok"]
        if ok:
            return ""
        why = []
        for d in reqs:
            if d not in self.specs or not self.specs[d].implemented:
                why.append(f"{d}: not implemented")
            elif d not in names:
                why.append(f"{d}: disabled")
            else:
                why.append(f"{d}: {self.status.get(d, 'not run')}")
        return "no required skill available (" + ", ".join(why) + ")"

    # -- running
    def run(self) -> dict:
        t_start = time.time()
        names, order = self.plan()
        self.run_dir.mkdir(parents=True, exist_ok=True)
        (self.run_dir / "artifacts").mkdir(exist_ok=True)
        self.prepare_target()

        previous = {}
        mf = self.run_dir / "manifest.json"
        if self.resume and mf.exists():
            previous = json.loads(mf.read_text(encoding="utf-8")).get("skills", {})
            self.say(f"Resuming run {self.run_id}")
        redo = self._expand_rerun(names)

        self.router = ModelRouter(self.models_cfg, self.mode, self.pipe.get("concurrency") or {}, self.env,
                                  run_dir=self.run_dir, store_prompts=(self.pipe.get("trace") or {}).get("store_prompts", True),
                                  log_enabled=(self.pipe.get("trace") or {}).get("llm_log", True))
        unavailable = self.router.startup_checks() if (self.models_cfg.get("failover") or {}).get("startup_checks", True) else {}

        self.manifest = {
            "run_id": self.run_id, "started": datetime.now().isoformat(timespec="seconds"), "mode": self.mode,
            "target": str(self.repo), "only": sorted(self.only) if self.only else None,
            "config": {"run": self.pipe.get("run"), "report": self.pipe.get("report"), "privacy": self.pipe.get("privacy"),
                       "enabled_skills": sorted(names), "tiers": self.models_cfg.get("tiers")},
            "models_unavailable": unavailable, "skills": {}, "finished": None,
        }
        # record skills that will never run
        for n, s in self.specs.items():
            if n in names:
                continue
            if (self.pipe.get("skills") or {}).get(n) is None and not s.implemented:
                continue
            st = "not_implemented" if (s.enabled and not s.implemented) else ("disabled" if not s.enabled else "not_selected")
            if st == "not_selected" and not self.only:
                st = "disabled"
            self.manifest["skills"][n] = {"status": st, "axis": s.cfg.get("axis"), "kind": s.cfg.get("kind"),
                                          "notes": "no skill folder yet" if st == "not_implemented" else ""}
        self._write_manifest()
        self.say(f"Run {self.run_id}: {len(order)} skill(s), mode={self.mode}, target={self.repo}")
        if unavailable:
            self.say("Models unavailable this run: " + ", ".join(f"{a} ({r})" for a, r in unavailable.items()))

        pending = list(order)
        running = {}
        with ThreadPoolExecutor(max(1, self.max_parallel)) as pool:
            while pending or running:
                progressed = False
                for n in list(pending):
                    deps = [d for d in self.specs[n].requires if d in names]
                    if any(d not in self.status for d in deps):
                        continue
                    pending.remove(n)
                    progressed = True
                    reuse = self._try_reuse(n, previous, redo)
                    if reuse:
                        continue
                    blocked = self._blocked(n, names)
                    if blocked:
                        self._finish(n, SkillResult(status="skipped", notes=blocked), 0.0)
                        continue
                    running[pool.submit(self._execute, n, names)] = n
                if running:
                    done, _ = wait(list(running), timeout=None if not progressed else 0.05, return_when=FIRST_COMPLETED)
                    for fut in done:
                        running.pop(fut)
                elif pending and not progressed:
                    raise RuntimeError(f"scheduler stalled with pending skills: {pending}")

        final = self._final_findings(order)
        self.manifest["finished"] = datetime.now().isoformat(timespec="seconds")
        self.manifest["duration_s"] = round(time.time() - t_start, 1)
        self.manifest["model_usage"] = self.router.usage
        self.manifest["findings"] = {"total": len(final), **{s: sum(1 for f in final if f.status == s)
                                                            for s in ("candidate", "confirmed", "dismissed")}}
        self._write_manifest()
        (self.run_dir / "findings.json").write_text(
            json.dumps([f.model_dump() for f in final], indent=2), encoding="utf-8")
        return self.manifest

    def _expand_rerun(self, names):
        """Skills to redo: those requested plus everything downstream of them."""
        redo = set(self.rerun)
        changed = True
        while changed:
            changed = False
            for n in names:
                if n not in redo and any(d in redo for d in self.specs[n].requires):
                    redo.add(n)
                    changed = True
        return redo

    def _artifact(self, n) -> Path:
        d = self.run_dir / "artifacts" / n
        d.mkdir(parents=True, exist_ok=True)
        return d / "result.json"

    def _try_reuse(self, n, previous, redo) -> bool:
        if n in redo or (previous.get(n) or {}).get("status") != "ok":
            return False
        art = self._artifact(n)
        if not art.exists():
            return False
        try:
            result = SkillResult.model_validate_json(art.read_text(encoding="utf-8"))
        except Exception:
            return False
        self.say(f"  {n}: reused from previous run")
        self._finish(n, result, (previous[n] or {}).get("duration_s", 0.0), reused=True)
        return True

    def _execute(self, n, names):
        spec = self.specs[n]
        t0 = time.time()
        try:
            avail = [d for d in spec.requires if d in names and self.status.get(d) == "ok"]
            ok, why = registry.applies(spec.cfg.get("applies_when") or {}, self.profile) if n != PROFILER else (True, "")
            if not ok:
                return self._finish(n, SkillResult(status="skipped", notes=why), 0.0)
            if spec.cfg.get("kind", "scanner") != "scanner" and spec.cfg.get("model"):
                can, why = self.router.can_serve(spec.cfg["model"])
                if not can:
                    return self._finish(n, SkillResult(status="skipped", notes=why), 0.0)
            mod = self._load(spec)
            ctx = Ctx(self, spec, avail, None if n == PROFILER else self.profile)
            result = mod.run(ctx)
            if not isinstance(result, SkillResult):
                result = SkillResult.model_validate(result)
        except Exception:
            result = SkillResult(status="failed", notes=traceback.format_exc()[-1500:])
        self._finish(n, result, time.time() - t0)

    def _load(self, spec):
        s = importlib.util.spec_from_file_location(f"audit_skill_{spec.name}", spec.path / "run.py")
        mod = importlib.util.module_from_spec(s)
        s.loader.exec_module(mod)
        if not hasattr(mod, "run"):
            raise AttributeError(f"{spec.path / 'run.py'} defines no run(ctx)")
        return mod

    def _finish(self, n, result: SkillResult, dur, reused=False):
        spec = self.specs[n]
        with self._lock:
            self.results[n] = result
            self.status[n] = result.status
            avail = [d for d in spec.requires if d in self.results and self.status.get(d) == "ok"]
            base = []
            for d in avail:
                base = merge_findings(base, self.views.get(d, []))
            self.views[n] = merge_findings(base, result.findings) if result.status == "ok" else base
            if n == PROFILER and result.status == "ok":
                self.profile = result.data
                (self.run_dir / "profile.json").write_text(json.dumps(result.data, indent=2), encoding="utf-8")
            if not reused:
                self._artifact(n).write_text(result.model_dump_json(indent=2), encoding="utf-8")
            self.manifest["skills"][n] = {
                "status": result.status, "axis": spec.cfg.get("axis"), "kind": spec.cfg.get("kind"),
                "notes": result.notes[:600], "stats": result.stats, "findings": len(result.findings),
                "duration_s": round(dur, 1)}
            self._write_manifest()
        tail = f" - {result.notes.splitlines()[0][:100]}" if result.notes and result.status != "ok" else ""
        if not reused:
            self.say(f"  {n}: {result.status} ({dur:.1f}s, {len(result.findings)} finding(s)){tail}")

    def _final_findings(self, order) -> list:
        final = []
        for n in order:
            r = self.results.get(n)
            if r and r.status == "ok":
                final = merge_findings(final, r.findings)
        return final

    # -- report
    def build_report(self):
        from .report import write_report
        findings = [Finding.model_validate(d) for d in json.loads((self.run_dir / "findings.json").read_text(encoding="utf-8"))]
        return write_report(findings, self.manifest, self.pipe, self.run_dir / "report", self.results_dir)
