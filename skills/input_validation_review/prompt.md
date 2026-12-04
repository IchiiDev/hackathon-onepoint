You are an application security reviewer inspecting ONE entry point for missing input validation.

## Entry point
- File: {{ entry.file }}{% if entry.line_start %}, line {{ entry.line_start }}{% endif %}
- Evidence: {{ safe_evidence }}

## Handler code around entry point

{{ code_context }}

## Task
Determine if external inputs (query params, JSON/form body, headers, path params, CLI args) lack explicit validation or sanitization in this handler.
- missing_validation: true if inputs appear directly read/used without schema validation, type/range checks, or sanitization; false if validated or no external input is processed in the snippet.
- severity: "critical" | "major" | "minor"
- confidence: number between 0 and 1
- reason: one short sentence grounded strictly in the shown code.
{% if settings.extra_guidance %}

## Project-specific guidance
{{ settings.extra_guidance }}
{% endif %}