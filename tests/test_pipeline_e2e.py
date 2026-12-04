"""Whole pipeline on a fixture repo: real skills, real runner, mocked model server."""
import json

from core.config import load_pipeline
from core.report import render_markdown
from core.runner import Runner
from core.schema import Finding
from conftest import RAW_SECRETS


def make_runner(repo, tmp_path, run_id="t", **kw):
    pipe, env = load_pipeline([f"target.path={repo}", f"run.runs_dir={tmp_path / 'runs'}",
                               f"run.results_dir={tmp_path / 'results'}"])
    return Runner(pipe, env, run_id=run_id, **kw), pipe


def findings_of(runner):
    return [Finding.model_validate(d) for d in json.loads((runner.run_dir / "findings.json").read_text())]


def test_full_run_finds_planted_problems(repo, tmp_path, mock_ollama):
    runner, pipe = make_runner(repo, tmp_path)
    manifest = runner.run()
    st = {n: s["status"] for n, s in manifest["skills"].items()}
    assert all(st[n] == "ok" for n in ("repo_profiler", "secrets_scan", "config_scan", "secret_triage", "security_severity"))
    by = {(f.rule_id, f.file): f for f in findings_of(runner)}
    assert by[("stripe-live-key", "src/config.py")].severity == "critical"
    assert by[("url-credentials", "src/config.py")].status == "confirmed"
    assert by[("env-style-credential", ".env")].status == "confirmed"
    assert ("sensitive-file", ".env") in by
    assert not any(f.file == "src/config.py" and f.line_start == 4 and f.rule_id == "hardcoded-credential" and f.evidence.endswith("environ[\"APP_PASSWORD\"]") for f in by.values())
    assert ("ci-write-all", ".github/workflows/ci.yml") in by        # dot-directory regression
    assert ("ci-unpinned-action", ".github/workflows/ci.yml") in by
    assert not any(f.file == "secrets/server.pem" for f in by.values())  # git-ignored
    assert by[("hardcoded-credential", "tests/test_auth.py")].status == "dismissed"


def test_severity_skill_downgrades_docs_and_it_is_recorded(repo, tmp_path, mock_ollama):
    runner, _ = make_runner(repo, tmp_path)
    runner.run()
    f = next(f for f in findings_of(runner) if f.file == "docs/setup.md")
    assert f.severity == "minor" and "Severity major -> minor" in f.explanation and "security_severity:rules" in f.produced_by


def test_no_raw_secret_reaches_a_model_or_the_report(repo, tmp_path, mock_ollama):
    runner, pipe = make_runner(repo, tmp_path)
    runner.run()
    runner.build_report()
    assert mock_ollama.calls > 0
    for prompt in mock_ollama.prompts:
        assert not any(s in prompt for s in RAW_SECRETS)
    for out in ((runner.results_dir / "report.md"), (runner.results_dir / "findings.json"), runner.run_dir / "findings.json",
                runner.run_dir / "llm_log.jsonl", runner.run_dir / "manifest.json"):
        text = out.read_text()
        assert not any(s in text for s in RAW_SECRETS), out


def test_resume_reuses_finished_skills_and_rerun_redoes_downstream(repo, tmp_path, mock_ollama):
    runner, _ = make_runner(repo, tmp_path)
    runner.run()
    first_calls = mock_ollama.calls
    make_runner(repo, tmp_path)[0].run()
    assert mock_ollama.calls == first_calls                              # nothing redone
    r3, _ = make_runner(repo, tmp_path, rerun=["secret_triage"])
    r3.run()
    assert mock_ollama.calls > first_calls                               # triage redone (security_severity with it)


def test_model_outage_fails_triage_but_keeps_candidates_and_report_says_so(repo, tmp_path, mock_ollama):
    mock_ollama.mode = "down"
    runner, pipe = make_runner(repo, tmp_path)
    m = runner.run()
    assert m["skills"]["secret_triage"]["status"] == "failed"
    assert m["skills"]["secrets_scan"]["status"] == "ok"
    assert all(f.status == "candidate" for f in findings_of(runner) if f.rule_id in ("stripe-live-key", "private-key"))
    runner.build_report()
    md = (runner.results_dir / "report.md").read_text()
    assert "unverified" in md and "| `secret_triage` | failed |" in md


def test_axis_with_no_completed_skill_is_reported_as_not_assessed(repo, tmp_path, mock_ollama):
    runner, pipe = make_runner(repo, tmp_path)
    runner.run()
    md = render_markdown(findings_of(runner), runner.manifest, pipe)
    assert "Not assessed" in md.split("## Green IT")[1].split("##")[0]


def test_measured_metrics_are_shown_in_the_report(repo, tmp_path, mock_ollama):
    runner, pipe = make_runner(repo, tmp_path)
    f = Finding(id="m1", axis="green_it", rule_id="heavy-image", title="Heavy image", severity="major",
                metrics={"size_bytes": 2400000}, file="a.png")
    md = render_markdown([f], {"skills": {}}, pipe)
    assert "size_bytes = 2.4e+06" in md or "size_bytes = 2400000" in md
