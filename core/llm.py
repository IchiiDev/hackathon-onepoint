"""Model routing: resolves a skill's model spec to an ordered list of candidates and calls them with failover.

Skills never see this module. They call ctx.llm(...), which the runner binds to ModelRouter.call(...).

Backends
  ollama  direct HTTP to the endpoint (/api/chat), with schema-constrained JSON and the `think` switch
  cloud   LiteLLM (anthropic/..., xai/...); JSON is requested in the prompt and validated here
  setfit  in-process classifier, only usable when pinned; maps its label to a triage verdict
"""
import json
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, ValidationError

LOCAL_BACKENDS = {"ollama", "setfit"}


class AllModelsFailed(RuntimeError):
    pass


class NoModelAvailable(RuntimeError):
    pass


@dataclass
class LLMResponse:
    text: str
    data: object
    model: str  # "alias(id)" actually used
    alias: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    attempts: list = field(default_factory=list)


# ----------------------------------------------------------------------------- helpers
def classify_error(exc: Exception) -> str:
    """Map an exception to a failover category from models.yaml."""
    name, msg = type(exc).__name__.lower(), str(exc).lower()
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 404:
            return "model_unavailable"
        if exc.code == 429:
            return "rate_limit"
        if exc.code in (401, 403):
            return "auth_error"
        return "server_error"
    if any(w in msg for w in ("quota", "credit balance", "insufficient", "billing", "exceeded your current")):
        return "quota_exhausted"
    if "ratelimit" in name or "rate limit" in msg or "429" in msg or "too many requests" in msg:
        return "rate_limit"
    if "auth" in name or "permission" in name or "api key" in msg or "401" in msg or "unauthorized" in msg:
        return "auth_error"
    if "timeout" in name or "timed out" in msg or isinstance(exc, TimeoutError):
        return "timeout"
    if "notfound" in name or "model not found" in msg or "not found" in msg:
        return "model_unavailable"
    if isinstance(exc, (ValidationError, ValueError, json.JSONDecodeError)):
        return "invalid_output"
    return "server_error"


def extract_json(text: str):
    """Parse the first JSON object in a model reply (tolerates code fences and surrounding prose)."""
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except Exception:
        pass
    start = text.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(text)):
            depth += text[i] == "{"
            depth -= text[i] == "}"
            if depth == 0:
                try:
                    return json.loads(text[start:i + 1])
                except Exception:
                    break
        start = text.find("{", start + 1)
    raise ValueError("no JSON object found in model reply")


def _http_json(url, payload=None, timeout=60):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"},
                                 method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _endpoint_url(ep: dict) -> str:
    url = (ep.get("url") or "").strip().rstrip("/")
    return url if url.startswith("http") else "http://" + url


# ----------------------------------------------------------------------------- router
class ModelRouter:
    def __init__(self, models_cfg: dict, mode: str, concurrency: dict, env: dict, run_dir: Optional[Path] = None,
                 store_prompts: bool = True, log_enabled: bool = True):
        self.cfg = models_cfg
        self.registry = models_cfg.get("models", {}) or {}
        self.tiers = models_cfg.get("tiers", {}) or {}
        self.endpoints = models_cfg.get("endpoints", {}) or {}
        self.providers = models_cfg.get("providers", {}) or {}
        self.failover = models_cfg.get("failover", {}) or {}
        self.mode = mode
        self.env = env
        self.store_prompts = store_prompts
        self.log_path = (Path(run_dir) / "llm_log.jsonl") if (run_dir and log_enabled) else None
        self._lock = threading.Lock()
        self._rr = {}  # tier -> counter for spread
        self._cooldown = {}  # provider -> unix time until which it is skipped
        self._unavailable = {}  # alias -> reason (decided at startup or after model_unavailable)
        self._setfit = {}
        self._sems = {}
        self._conc = concurrency or {}
        self.usage = {}  # alias -> {"calls":n,"failures":n,"prompt_tokens":n,"completion_tokens":n}

    # -- startup
    def startup_checks(self) -> dict:
        """Probe endpoints and keys. Returns {alias: reason} for models that cannot be used this run."""
        installed = {}
        for name, ep in self.endpoints.items():
            try:
                tags = _http_json(f"{_endpoint_url(ep)}/api/tags", timeout=5)
                installed[name] = {m["name"] for m in tags.get("models", [])}
            except Exception as e:
                installed[name] = None
                self._log({"event": "endpoint_unreachable", "endpoint": name, "error": str(e)})
        for alias, m in self.registry.items():
            reason = self._static_unavailable(alias, m)
            if not reason and m["backend"] == "ollama":
                have = installed.get(m.get("endpoint"))
                if have is None:
                    reason = f"endpoint {m.get('endpoint')} unreachable"
                elif m["id"] not in have and f"{m['id']}:latest" not in have:
                    reason = "model not pulled"
            if not reason and m["backend"] == "setfit":
                try:
                    import setfit  # noqa: F401
                except ImportError:
                    reason = "setfit not installed"
            if reason:
                self._unavailable[alias] = reason
        return dict(self._unavailable)

    def _static_unavailable(self, alias, m) -> Optional[str]:
        if m.get("enabled") is False:
            return "disabled"
        if m["backend"] == "cloud":
            p = self.providers.get(m.get("provider"), {})
            if p.get("enabled") is False:
                return "provider disabled"
            if not self.env.get(p.get("api_key_env", "")):
                return f"{p.get('api_key_env')} not set"
        return None

    # -- resolution
    def _mode_ok(self, alias) -> bool:
        local = self.registry[alias]["backend"] in LOCAL_BACKENDS
        return not ((self.mode == "local_only" and not local) or (self.mode == "cloud_only" and local))

    def _usable(self, alias) -> bool:
        if alias not in self.registry or alias in self._unavailable or not self._mode_ok(alias):
            return False
        prov = self.registry[alias].get("provider")
        return not (prov and self._cooldown.get(prov, 0) > time.time())

    def _tier_candidates(self, tier: str) -> list:
        t = self.tiers.get(tier)
        if t is None:
            raise KeyError(f"unknown tier {tier!r}")
        prefer = [a for a in (t.get("prefer") or []) if self._usable(a)]
        if t.get("spread") and len(prefer) > 1:
            with self._lock:
                n = self._rr.get(tier, 0)
                self._rr[tier] = n + 1
            k = n % len(prefer)
            prefer = prefer[k:] + prefer[:k]
        fallback = [a for a in (t.get("fallback") or []) if self._usable(a) and a not in prefer]
        return prefer + fallback

    def resolve(self, spec: Optional[dict], tier: Optional[str] = None) -> list:
        """Ordered usable aliases for a skill's model spec ({tier:..} or {pin:[..], fallback_tier:..})."""
        if tier:
            spec = {"tier": tier}
        spec = spec or {}
        out = [a for a in (spec.get("pin") or []) if self._usable(a)]
        if spec.get("tier"):
            out += self._tier_candidates(spec["tier"])
        elif spec.get("fallback_tier"):
            out += self._tier_candidates(spec["fallback_tier"])
        seen, res = set(), []
        for a in out:
            if a not in seen:
                seen.add(a)
                res.append(a)
        return res

    def can_serve(self, spec: Optional[dict]) -> tuple:
        if not spec:
            return True, ""
        try:
            ok = bool(self.resolve(spec))
        except KeyError as e:
            return False, str(e)
        if ok:
            return True, ""
        parts = []
        for a in spec.get("pin") or []:
            parts.append(f"{a}: {self._unavailable.get(a, 'filtered by run mode or cooling down')}")
        for tier in [spec.get("tier"), spec.get("fallback_tier")]:
            if tier and tier in self.tiers:
                t = self.tiers[tier]
                for a in (t.get("prefer") or []) + (t.get("fallback") or []):
                    parts.append(f"tier {tier} / {a}: {self._unavailable.get(a, 'filtered by run mode or cooling down')}")
        return False, "no usable model (" + "; ".join(parts) + ")"

    # -- calling
    def _sem(self, alias):
        m = self.registry[alias]
        key = ("ep", m.get("endpoint")) if m["backend"] in LOCAL_BACKENDS else ("prov", m.get("provider"))
        limit = int(self._conc.get("local_llm" if key[0] == "ep" else "cloud_llm", 1))
        with self._lock:
            return self._sems.setdefault(key, threading.Semaphore(max(1, limit)))

    def call(self, skill: str, spec: Optional[dict], prompt: str, system: Optional[str] = None,
             schema: Optional[type] = None, tier: Optional[str] = None, text: Optional[str] = None) -> LLMResponse:
        candidates = self.resolve(spec, tier)
        if not candidates:
            raise NoModelAvailable(self.can_serve(spec if not tier else {"tier": tier})[1] or "no candidates")
        retries = int(self.failover.get("retries", 2))
        backoff = float(self.failover.get("backoff_s", 2))
        fallback_on = set(self.failover.get("fallback_on", []))
        attempts = []
        for alias in candidates:
            if not self._usable(alias):
                continue
            err_note = ""
            for attempt in range(retries + 1):
                t0 = time.time()
                try:
                    with self._sem(alias):
                        resp = self._call_one(alias, prompt + err_note, system, schema, text)
                    resp.attempts = attempts
                    self._record(skill, alias, resp, time.time() - t0, tier or (spec or {}).get("tier"), ok=True)
                    return resp
                except Exception as e:
                    cat = classify_error(e)
                    attempts.append({"alias": alias, "category": cat, "error": str(e)[:300]})
                    self._record(skill, alias, None, time.time() - t0, tier, ok=False, error=f"{cat}: {e}"[:400])
                    self._on_failure(alias, cat)
                    if cat == "invalid_output" and attempt < retries:
                        err_note = f"\n\nYour previous reply was not valid ({str(e)[:200]}). Reply with ONLY the JSON object."
                        continue
                    if cat in ("timeout", "server_error") and attempt < retries:
                        time.sleep(backoff * (attempt + 1))
                        continue
                    break  # next candidate
        raise AllModelsFailed("; ".join(f"{a['alias']}:{a['category']}" for a in attempts) or "no candidate was usable")

    def _on_failure(self, alias, cat):
        prov = self.registry[alias].get("provider")
        cool = float(self.failover.get("provider_cooldown_s", 900))
        if cat in ("rate_limit", "quota_exhausted") and prov:
            self._cooldown[prov] = time.time() + cool
        elif cat == "auth_error" and prov:
            self._cooldown[prov] = time.time() + 10 * 3600  # a bad key will not fix itself mid-run
        elif cat == "model_unavailable":
            self._unavailable[alias] = "model not found (runtime)"

    def _call_one(self, alias, prompt, system, schema, text) -> LLMResponse:
        m = self.registry[alias]
        label = f"{alias}({m['id']})"
        if m["backend"] == "setfit":
            return self._call_setfit(alias, m, label, prompt, schema, text)
        if m["backend"] == "ollama":
            raw, pt, ct = self._call_ollama(m, prompt, system, schema)
        else:
            raw, pt, ct = self._call_cloud(m, prompt, system, schema)
        data = None
        if schema is not None:
            data = schema.model_validate(extract_json(raw))  # ValidationError / ValueError => invalid_output
        return LLMResponse(raw, data, label, alias, pt, ct)

    def _call_ollama(self, m, prompt, system, schema):
        ep = self.endpoints[m["endpoint"]]
        params = dict(m.get("params") or {})
        options = {k: params[k] for k in ("temperature", "num_ctx", "top_p", "seed") if k in params}
        if "max_tokens" in params:
            options["num_predict"] = params["max_tokens"]
        payload = {"model": m["id"], "stream": False, "options": options,
                   "messages": ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]}
        if "think" in params:
            payload["think"] = params["think"]
        if schema is not None:
            payload["format"] = schema.model_json_schema()
        timeout = (self.failover.get("timeout_s") or {}).get("local", 600)
        try:
            out = _http_json(f"{_endpoint_url(ep)}/api/chat", payload, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code == 400 and "think" in payload:  # model without a thinking switch
                payload.pop("think")
                out = _http_json(f"{_endpoint_url(ep)}/api/chat", payload, timeout=timeout)
            else:
                raise
        return out.get("message", {}).get("content", ""), out.get("prompt_eval_count", 0), out.get("eval_count", 0)

    def _call_cloud(self, m, prompt, system, schema):
        import litellm  # lazy: not needed for local-only runs
        params = dict(m.get("params") or {})
        sys_text = system or ""
        if schema is not None:
            sys_text += ("\n\nReply with ONLY one JSON object, no other text, matching this JSON schema:\n"
                         + json.dumps(schema.model_json_schema()))
        messages = ([{"role": "system", "content": sys_text.strip()}] if sys_text.strip() else []) + \
                   [{"role": "user", "content": prompt}]
        timeout = (self.failover.get("timeout_s") or {}).get("cloud", 120)
        resp = litellm.completion(model=f"{m['provider']}/{m['id']}", messages=messages, timeout=timeout,
                                  api_key=self.env.get(self.providers[m["provider"]]["api_key_env"]),
                                  **{k: v for k, v in params.items() if k in ("temperature", "max_tokens", "top_p")})
        usage = getattr(resp, "usage", None)
        return (resp.choices[0].message.content or "", getattr(usage, "prompt_tokens", 0) or 0,
                getattr(usage, "completion_tokens", 0) or 0)

    def _call_setfit(self, alias, m, label, prompt, schema, text):
        with self._lock:
            if alias not in self._setfit:
                from setfit import SetFitModel
                self._setfit[alias] = SetFitModel.from_pretrained(m["id"])
        model = self._setfit[alias]
        snippet = text if text is not None else prompt
        max_chars = int(m.get("max_input_tokens", 256)) * 4
        label_out = str(model.predict([snippet[:max_chars]])[0])
        try:
            proba = float(max(model.predict_proba([snippet[:max_chars]])[0]))
        except Exception:
            proba = 0.5
        verdict = (m.get("label_to_verdict") or {}).get(label_out, "uncertain")
        reason = f"classifier label {label_out}"
        data = None
        if schema is not None:
            fields = schema.model_fields
            if {"verdict", "confidence", "reason"} <= set(fields):
                data = schema(verdict=verdict, confidence=proba, reason=reason)
            else:
                raise ValueError("a setfit classifier can only fill a schema with verdict, confidence and reason")
        return LLMResponse(json.dumps({"label": label_out, "verdict": verdict, "confidence": proba}), data, label, alias)

    # -- logging
    def _record(self, skill, alias, resp, dur, tier, ok, error=None):
        with self._lock:
            u = self.usage.setdefault(alias, {"calls": 0, "failures": 0, "prompt_tokens": 0, "completion_tokens": 0})
            u["calls" if ok else "failures"] += 1
            if resp:
                u["prompt_tokens"] += resp.prompt_tokens
                u["completion_tokens"] += resp.completion_tokens
        entry = {"event": "call", "skill": skill, "alias": alias, "tier": tier, "ok": ok,
                 "duration_s": round(dur, 2)}
        if resp:
            entry.update(prompt_tokens=resp.prompt_tokens, completion_tokens=resp.completion_tokens)
            if self.store_prompts:
                entry["response"] = resp.text[:2000]
        else:
            entry["error"] = error
        self._log(entry)

    def _log(self, entry):
        if not self.log_path:
            return
        entry = {"ts": round(time.time(), 2), **entry}
        with self._lock:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
