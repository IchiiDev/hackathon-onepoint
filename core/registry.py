"""Skill registry: discovers skill folders, merges their config with pipeline.yaml, and plans the execution order.

Planning rules
  - The catalog is `skills:` in pipeline.yaml. A catalog entry that is enabled but has no folder is "not_implemented".
  - A skill whose `requires` are ALL unavailable (disabled, not implemented, skipped, failed) is skipped.
    If only some are unavailable it runs with the others (e.g. a severity skill when one triage skill is off).
  - Execution order is derived from `requires`; ties are broken by axis priority, then catalog order.
"""
from dataclasses import dataclass, field

from .config import discover_skills, resolve_skill


@dataclass
class SkillSpec:
    name: str
    path: object  # Path or None when there is no folder
    cfg: dict
    enabled: bool
    implemented: bool
    order: int  # tie-break: axis priority then catalog position
    requires: list = field(default_factory=list)


def build_specs(pipe: dict) -> dict:
    found = discover_skills()
    catalog = list((pipe.get("skills") or {}).keys())
    axes = list((pipe.get("axes") or {}).keys())
    names = list(dict.fromkeys(catalog + list(found)))
    specs = {}
    for i, name in enumerate(names):
        folder = found.get(name)
        cfg = resolve_skill(name, folder["yaml"] if folder else {}, pipe) if folder else \
            {"enabled": (pipe.get("skills", {}).get(name, {}) or {}).get("enabled", False), "requires": []}
        axis = cfg.get("axis", "core")
        axis_rank = -1 if axis == "core" else (axes.index(axis) if axis in axes else len(axes))
        specs[name] = SkillSpec(name=name, path=folder["path"] if folder else None, cfg=cfg,
                                enabled=bool(cfg.get("enabled")), implemented=folder is not None,
                                order=axis_rank * 1000 + i, requires=list(cfg.get("requires") or []))
    return specs


def select(specs: dict, only=None) -> set:
    """Names that should run: enabled and implemented, restricted to `only` plus its transitive requires if given."""
    live = {n for n, s in specs.items() if s.enabled and s.implemented}
    if not only:
        return live
    wanted, stack = set(), list(only)
    while stack:
        n = stack.pop()
        if n in wanted or n not in specs:
            continue
        wanted.add(n)
        stack.extend(specs[n].requires)
    return live & wanted


def topo_order(specs: dict, names: set) -> list:
    """Stable topological order over `names`. Raises ValueError on a cycle."""
    deps = {n: [d for d in specs[n].requires if d in names] for n in names}
    done, out, visiting = set(), [], set()

    def visit(n):
        if n in done:
            return
        if n in visiting:
            raise ValueError(f"dependency cycle through {n}")
        visiting.add(n)
        for d in sorted(deps[n], key=lambda x: specs[x].order):
            visit(d)
        visiting.discard(n)
        done.add(n)
        out.append(n)

    for n in sorted(names, key=lambda x: specs[x].order):
        visit(n)
    return out


def levels(specs: dict, names: set) -> list:
    """Passes: groups of skills that can start together. Used by `plan`."""
    order = topo_order(specs, names)
    depth = {}
    for n in order:
        ds = [depth[d] for d in specs[n].requires if d in names]
        depth[n] = (max(ds) + 1) if ds else 0
    out = {}
    for n in order:
        out.setdefault(depth[n], []).append(n)
    return [out[k] for k in sorted(out)]


def applies(applies_when: dict, profile) -> tuple:
    """Check applies_when against profile.json. Returns (ok, reason)."""
    if not applies_when:
        return True, ""
    if not profile:
        return False, "applies_when needs a repository profile but none is available"
    keymap = {"stack": "stacks", "language": "languages", "framework": "frameworks", "manifest": "manifests"}
    for key, wanted in applies_when.items():
        have = profile.get(keymap.get(key, key))
        have = set(have.keys()) if isinstance(have, dict) else set([have] if isinstance(have, (str, bool)) else (have or []))
        wanted = set(wanted if isinstance(wanted, list) else [wanted])
        if not (wanted & have):
            return False, f"profile {key} {sorted(have) or 'none'} does not match {sorted(wanted)}"
    return True, ""
