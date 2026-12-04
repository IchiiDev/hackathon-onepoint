# Repository audit report

- **Target**: `/home/krt/dev/hackathon-onepoint/target_repo`
- **Date**: 2026-12-04T15:58:43
- **Run**: `20261204-155547`, Run mode: `hybrid`

## Summary

| Axis | Critical | Major | Minor | Total |
|---|---:|---:|---:|---:|
| Security | 0 | 0 | 0 | 0 |
| Green IT | 0 | 0 | 1 | 1 |
| Accessibility | 0 | 1 | 0 | 1 |
| General practices | 0 | 0 | 0 | 0 |

2 finding(s): 1 verified by triage, 1 reported by a scanner, not reviewed.

## Security

No finding.

## Green IT

### [MINOR] External external resource reference (unverified)

Location: `public/index.html:70` · Rule: `GREEN-THIRD-PARTY` · Basis: measured · Confidence: 0.60

**Evidence**

```
<a href="https://www.transports.example/lignes/21" rel="noopener noreferrer" target="_blank">
```

**Why it matters**: Source references www.transports.example; transfer volume and runtime requests were not measured.

**Suggested fix** (standard guidance): Review necessity, caching, and self-hosting options where license and maintenance allow.

_Produced by: third_party_scan:tool_

## Accessibility

### [MAJOR] Image has no alt attribute

Location: `public/index.html:68` · Rule: `A11Y-IMG-ALT-MISSING` · Basis: measured · Confidence: 0.95

**Evidence**

```
<img src="img/plan.svg" width="480" height="300">
```

**Why it matters**: Images without an alt attribute may be announced as filenames or URLs.  
Accessibility triage: The HTML element <img src="img/plan.svg" width="480" height="300"> explicitly lacks the required 'alt' attribute, and the surrounding context confirms this is a decorative or informational image (a map) rather than purely decorative, as it provides address details but no alternative text description.  
Accessibility impact: The image contains no alt attribute, preventing screen readers from describing the map to visually impaired users who rely on it for navigation information. While the task is not blocked entirely (the text address and bus details are present), the absence of accessible imagery significantly hinders independent use of the content.

**Suggested fix** (standard guidance): Add meaningful alternative text, or alt="" for a decorative image.

_Produced by: markup_a11y_scan:tool > a11y_triage:local-small(qwen3.5:4b) > a11y_severity:local-small(qwen3.5:4b)_

## General practices

**Not assessed: no skill of this axis completed in this run, so this absence of findings is not a clean result.**

## Coverage and method

Deterministic scanners find candidate issues with a file and line. Language models then triage each candidate on a small code excerpt. Evidence is redacted: secrets never appear in this report. Findings marked 'estimated' are inferences, not measurements.

| Skill | Status | Notes |
|---|---|---|
| `a11y_severity` | ok |  |
| `a11y_triage` | ok |  |
| `asset_weight_scan` | ok |  |
| `config_scan` | ok |  |
| `dependency_vuln_scan` | ok |  |
| `heading_structure_scan` | ok |  |
| `heavy_dep_triage` | ok |  |
| `heavy_deps_scan` | ok |  |
| `keyboard_scan` | ok |  |
| `markup_a11y_scan` | ok |  |
| `repo_bloat_scan` | ok |  |
| `repo_profiler` | ok |  |
| `sast_scan` | ok |  |
| `sast_triage` | ok |  |
| `secret_triage` | ok |  |
| `secrets_scan` | ok | Git history is not scanned by this built-in scanner. |
| `secrets_triage` | ok |  |
| `security_severity` | ok |  |
| `severity_and_fix` | skipped | No active findings to normalize severity and fix. |
| `third_party_scan` | ok |  |
| `unused_deps_scan` | ok |  |

**Catalog skills not implemented yet** (1): `green_severity`

**Models used**

- `code-risk-classifier`: 1 calls, 0 failed calls
- `local-mid-8b`: 1 calls, 0 failed calls
- `local-small`: 6 calls, 0 failed calls

**Models not available in this run**: `local-mid-oss` (model not pulled), `cloud-sonnet` (ANTHROPIC_API_KEY not set), `cloud-haiku` (ANTHROPIC_API_KEY not set), `cloud-opus` (disabled), `cloud-grok` (XAI_API_KEY not set)
