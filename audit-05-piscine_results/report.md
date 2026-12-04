# Repository audit report

- **Target**: `/home/krt/dev/hackathon-onepoint/target_repo`
- **Date**: 2026-12-04T15:44:35
- **Run**: `20261204-154145`, Run mode: `hybrid`

## Summary

| Axis | Critical | Major | Minor | Total |
|---|---:|---:|---:|---:|
| Security | 0 | 0 | 0 | 0 |
| Green IT | 0 | 0 | 2 | 2 |
| Accessibility | 0 | 1 | 0 | 1 |
| General practices | 0 | 0 | 0 | 0 |

3 finding(s): 2 verified by triage, 1 reported by a scanner, not reviewed.

## Security

No finding.

## Green IT

### [MINOR] Possibly unused dependency: eslint

Location: `package.json:25` · Rule: `GREEN-UNUSED-DEP` · Basis: estimated · Confidence: 1.00

**Evidence**

```
"eslint": "9.17.0"
```

**Why it matters**: No matching static import of eslint was found in the project scope; dynamic, CLI, plugin, and config use may be missed.  
Triage: No visible usage of eslint in configuration files, imports, or plugins indicates the package is unused.

**Suggested fix** (standard guidance): Confirm runtime and tool usage before removing the dependency; then update the manifest and lockfile.

_Produced by: unused_deps_scan:tool > heavy_dep_triage:local-small(qwen3.5:4b)_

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
Accessibility triage: The provided code snippet explicitly shows an `<img>` element with `src`, dimensions, and surrounding text content (address and bus hours), but lacks the mandatory `alt` attribute. Since images in HTML must have descriptive alt attributes to be accessible for screen readers and other assistive technologies, this is a confirmed barrier.  
Accessibility impact: The image displays an accessible map in a context where users need to locate the bus stop location. Without an alt attribute, screen reader users cannot perceive this visual information, making it impossible for them to understand the purpose of the image and potentially hindering their ability to complete the task of locating the facility.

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
