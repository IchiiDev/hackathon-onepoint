# Settings

| File | Committed | Purpose |
|---|---|---|
| `pipeline.yaml` | yes | What runs and how: target repo, run mode, axes, scan limits, privacy, report options, the skill catalog with its overrides. |
| `models.yaml` | yes | Which models exist, where they run, and which one a tier resolves to, with failover rules. |
| `models.local.example.yaml` | yes | Template for per-machine overrides. |
| `models.local.yaml`, `pipeline.local.yaml` | no | Your machine's overrides (LAN endpoint, models that do not fit, local target path). |
| `../.env` | no | API keys. Copy `../.env.example`. |

## Precedence (later wins)

`skill.yaml` defaults, then `pipeline.yaml`, then `pipeline.local.yaml`, then CLI `--set key=value`.
Models: `models.yaml`, then `models.local.yaml`. Dicts merge key by key; lists are replaced.

## Common changes

| I want to... | Change |
|---|---|
| Continue after online tokens ran out | `run.mode: local_only`, `run.run_id: <same id>`, `run.rerun: [<weak skills>]` |
| Turn a stretch skill on | `skills.<name>.enabled: true` |
| Use another model for one skill | `skills.<name>.model: {pin: [alias], fallback_tier: ...}` |
| Change what a tier uses | edit `tiers.<tier>` in `models.yaml` |
| Use the big laptop from the small one | endpoint override in `models.local.yaml` |
| Show dismissed findings in the report | `report.dismissed_appendix: true` |
| Tune Green IT severity | `skills.asset_weight_scan.settings.thresholds_bytes` |

Run `python scripts/validate_settings.py` after any edit.
