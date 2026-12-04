# Repository audit report

- **Target**: `/home/krt/dev/hackathon-onepoint/target_repo`
- **Date**: 2026-12-04T15:32:11
- **Run**: `20261204-153027`, Run mode: `hybrid`

## Summary

| Axis | Critical | Major | Minor | Total |
|---|---:|---:|---:|---:|
| Security | 0 | 0 | 0 | 0 |
| Green IT | 0 | 0 | 0 | 0 |
| Accessibility | 0 | 0 | 0 | 0 |
| General practices | 0 | 0 | 0 | 0 |

0 finding(s): 0 verified by triage, 0 reported by a scanner, not reviewed.

## Security

No finding.

## Green IT

**Not assessed: no skill of this axis completed in this run, so this absence of findings is not a clean result.**

## Accessibility

**Not assessed: no skill of this axis completed in this run, so this absence of findings is not a clean result.**

## General practices

**Not assessed: no skill of this axis completed in this run, so this absence of findings is not a clean result.**

## Coverage and method

Deterministic scanners find candidate issues with a file and line. Language models then triage each candidate on a small code excerpt. Evidence is redacted: secrets never appear in this report. Findings marked 'estimated' are inferences, not measurements.

| Skill | Status | Notes |
|---|---|---|
| `config_scan` | ok |  |
| `dependency_vuln_scan` | ok |  |
| `repo_profiler` | ok |  |
| `sast_scan` | ok |  |
| `sast_triage` | ok |  |
| `secret_triage` | ok |  |
| `secrets_scan` | ok | Git history is not scanned by this built-in scanner. |
| `secrets_triage` | ok |  |
| `security_severity` | ok |  |
| `severity_and_fix` | skipped | No active findings to normalize severity and fix. |

**Catalog skills not implemented yet** (12): `a11y_severity`, `a11y_triage`, `asset_weight_scan`, `green_severity`, `heading_structure_scan`, `heavy_dep_triage`, `heavy_deps_scan`, `keyboard_scan`, `markup_a11y_scan`, `repo_bloat_scan`, `third_party_scan`, `unused_deps_scan`

**Models used**

- `code-risk-classifier`: 1 calls, 0 failed calls
- `local-mid-8b`: 1 calls, 0 failed calls
- `local-small`: 3 calls, 0 failed calls

**Models not available in this run**: `local-mid-oss` (model not pulled), `cloud-sonnet` (ANTHROPIC_API_KEY not set), `cloud-haiku` (ANTHROPIC_API_KEY not set), `cloud-opus` (disabled), `cloud-grok` (XAI_API_KEY not set)
