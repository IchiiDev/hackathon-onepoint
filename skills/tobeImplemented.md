### Axis 1 Security

Scanner skills are deterministic and use no LLM. They produce candidates with a file and line, and they are fast on any machine.
Triage skills run an LLM on one candidate at a time with a tiny context (the flagged snippet plus a few surrounding lines). This is where small and pinned models fit well, and it parallelizes easily.
Discovery skills use an LLM to find problems scanners can't, such as unvalidated input. They are the most expensive and the most error-prone, so they come last.

Proposed security catalog:

| Pass | Skill | Kind | Requires | Notes | MVP? |
|-|-|-|-|-|-|
| 0 | repo_profiler | scanner | none | Detects languages, frameworks, manifests, web vs native, and file inventory. Every other skill uses it to deci |de whether it applies. | Yes
| 1 | secrets_scan | scanner | profiler | Gitleaks or similar, plus sensitive files (.env, private keys). Includes git history. | Yes |
| 1 | sast_scan | scanner | profiler | Semgrep with community rulesets, plus Bandit for Python. Covers SQL, command and XSS injection patterns. | Yes |
| 1 | dependency_vuln_scan | scanner | profiler | OSV-Scanner on lockfiles. Needs network, or an offline database. | Yes |
| 1 | config_scan | scanner | profiler | Dockerfiles, permissive CORS, debug flags, CI permissions, committed .env. | Yes |
| 1 | dependency_health | scanner | profiler | Abandoned or deprecated packages, from registry metadata. Needs network. | Stretch |
| 2 | secret_triage | triage | secrets_scan | Real credential or placeholder or test fixture? Good candidate for a small pinned model. | Yes |
| 2 | sast_triage | triage | sast_scan | True or false positive, and a suggested fix. | Yes |
| 2 | config_triage | triage | config_scan | Is the permissive setting actually dangerous in context? | Stretch |
| 3 | input_surface_mapper | discovery | profiler | Finds routes, handlers and entry points (mostly deterministic, a little LLM). | Stretch |
| 3 | input_validation_review | discovery | surface_mapper | Per-entry-point review for missing validation. | Stretch |
| 4 | severity_and_fix | triage | all of the above | Normalizes severity and writes the remediation, per finding. | Yes |

The first four scanners and the profiler are the foundation, because everything else depends on them. Triage is the next most valuable layer, since it makes the report trustworthy instead of a raw tool dump. Discovery skills only matter once the rest is solid.

Two things to flag:

Some scanners need installed binaries (Gitleaks, Semgrep, OSV-Scanner). We should check early that they install on both laptops.
dependency_vuln_scan and dependency_health depend on internet access during the hackathon, which is worth confirming before we count on them.

---

### Axis 2 GreenIT

Same structure as for security, with the same three kinds (scanner, triage, discovery). The Green IT axis is also the easiest to keep honest, because most findings are measurable. I'd mark every finding as measured (a file size, a byte count, a count of unused packages) or estimated (anything about energy impact), and the report would never present an estimate as a measurement.

Proposed Green IT catalog

| Pass | Skill | Kind | Requires | Notes | MVP? |
|-|-|-|-|-|-|
| 1 | asset_weight_scan | scanner | profiler | Heavy images, videos, fonts and binaries, with sizes. Flags oversized dimensions, legacy formats (PNG/JPEG where WebP/AVIF would do), and large files committed to git. | Yes |
| 1 | repo_bloat_scan | scanner | profiler | Committed node_modules, build output, logs, duplicate files, huge lockfiles, bloated Docker base images. | Yes |
| 1 | unused_deps_scan | scanner | profiler | Knip or depcheck for JS, equivalents for Python. Declared but never imported. | Yes |
| 1 | heavy_deps_scan | scanner | profiler | Large libraries used for one or two functions (moment, lodash, full icon packs). Needs package size data, which may mean network access, or a small local lookup table. | Yes |
| 1 | third_party_scan | scanner | profiler | External scripts, fonts, trackers and CDNs referenced in HTML and config. | Yes |
| 1 | loading_patterns_scan | scanner | profiler | Missing lazy loading, render-blocking scripts, autoplaying video, no caching or compression config. | Stretch |
| 1 | network_patterns_scan | scanner | profiler | Semgrep-style rules for fetches inside loops, polling intervals, repeated identical requests, N+1 queries. | Stretch |
| 2 | heavy_dep_triage | triage | heavy_deps_scan, unused_deps_scan | Is the dependency really replaceable, or is a flagged "unused" package actually used dynamically? Suggests a lighter alternative. | Yes |
| 2 | asset_triage | triage | asset_weight_scan | Is the asset really oversized for how it is used? Suggests target format and size. | Stretch |
| 2 | network_triage | triage | network_patterns_scan | True waste or intentional (for example, a justified polling loop)? | Stretch |
| 3 | hot_path_review | discovery | profiler | LLM looks for costly loops and processing that pattern rules miss. Expensive and error-prone, so it comes last. | Stretch |
| 4 | green_severity_and_fix | triage | all of the above | Normalizes severity from the evidence, using thresholds from the settings file. | Yes |
| 4 | green_severity_and_fix | triage | all of the above | Writes remediation. Could be the same skill as severity_and_fix configured per axis (see the question below). | No |

Notes:
Static first. Everything here works by reading the repo. Dynamic measurement (Lighthouse, page weight, network traces) needs a buildable, runnable app, which we can't count on for an unknown repo. I'd leave it out as an optional skill that activates only if the profiler finds a runnable web app and the build succeeds.
Scanners are cheaper this time. Most of the MVP needs only file-system walks and manifest parsing, so there are almost no binaries to install. That makes this axis a good first test of the whole pipeline.
Severity is subjective here. Nothing in Green IT is "critical" the way a leaked secret is. We should decide how severity maps for this axis. For example, it could be based on measured weight, such as an image over 1 MB being major and one over 5 MB critical, with the thresholds living in the settings file.

---

### Axis 3 accessibility

Implementation status: all 12 skills in this axis now have a skill folder and implementation. MVP entries are enabled
in `settings/pipeline.yaml`; stretch entries remain disabled by default. The rendered audit accepts results only
through a runner-provided accessibility-audit tool, because the pipeline core and sandboxed browser runner are not
implemented yet.

Same split as before. Most checks can be done statically by parsing HTML, JSX, templates and CSS. Rendering-based tools like axe-core need a running app, so they stay optional.

Proposed accessibility catalog

| Pass | Skill | Kind | Requires | Notes | MVP? |
|-|-|-|-|-|-|
| 1 | markup_a11y_scan | scanner | profiler | Parses HTML, JSX/TSX, Vue and templates. Covers missing alt, inputs without a label or aria-label, buttons and links with no accessible name, missing lang, missing page \<title\>, duplicate ids. Could use eslint-plugin-jsx-a11y where the stack allows. | Yes |
| 1 | heading_structure_scan | scanner | profiler | Heading hierarchy per page or component: skipped levels, multiple h1, missing h1. | Yes |
| 1 | keyboard_scan | scanner | profiler | Click handlers on non-interactive elements (div/span) without role, tabindex or key handler. Positive tabindex values. CSS that removes focus outlines. | Yes |
| 1 | contrast_scan | scanner | profiler | Parses CSS and computes contrast for color pairs declared in the same rule. Static contrast is limited (inheritance, themes, variables), so findings carry lower confidence. | Stretch |
| 1 | aria_misuse_scan | scanner | profiler | Invalid roles, aria-hidden on focusable elements, redundant or conflicting ARIA. | Stretch |
| 1 | media_motion_scan | scanner | profiler | Autoplay media, video without captions track, animations with no prefers-reduced-motion handling, zoom disabled in the viewport meta tag. | Stretch |
| 2 | alt_text_triage | triage | markup_a11y_scan | Judges alt quality ("image", filenames, redundant text) and suggests better text. Works from text context, but a small vision model could be a pinned option when the image is available. | Stretch |
| 2 | a11y_triage | triage | markup, heading, keyboard scans | Real issue or false positive in context (for example, a label supplied by a wrapper component). | Yes |
| 3 | rendered_a11y_audit | discovery | profiler | axe-core with Playwright on a built and running app. Activates only if the profiler finds a runnable web app and the build succeeds. | Stretch |
| 3 | native_a11y_scan | scanner | profiler | Android, iOS, Flutter and React Native accessibility labels. Activates only for those stacks. | Stretch |
| 4 | a11y_severity | triage | all of the above | Severity from impact: blocks a user entirely, hinders, or is cosmetic. | Yes |
| 4 | a11y_fix | triage | a11y_severity | Tailored remediation. | Stretch |

Notes
A lighter LLM load than security. The MVP here is almost entirely static parsing plus one triage skill.
Component frameworks are the main false-positive risk. In React or Vue, a label may come from a wrapper component the parser can't see, which is why a11y_triage is MVP and not stretch.
native_a11y_scan is a conditional skill. The profiler decides at run time whether it applies, which is exactly the "unknown repo" case your design anticipates.