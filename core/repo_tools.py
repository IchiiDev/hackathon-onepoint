"""Read-only access to the target repository, exposed to skills as ctx.tools.

Nothing here writes to the repo. Paths given by skills are repo-relative and are checked to stay inside it.
"""
import functools
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Iterator, Optional


# ----------------------------------------------------------------------------- glob matching
@functools.lru_cache(maxsize=512)
def glob_to_regex(pattern: str) -> re.Pattern:
    """gitignore-like globs: ** crosses directories, * and ? do not. '**/x' also matches 'x' at the root."""
    p = pattern.replace("\\", "/")
    out, i = "", 0
    while i < len(p):
        if p.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif p.startswith("**", i):
            out += ".*"
            i += 2
        elif p[i] == "*":
            out += "[^/]*"
            i += 1
        elif p[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(p[i])
            i += 1
    return re.compile("^" + out + "$")


def _compile(patterns) -> list:
    return [glob_to_regex(p) for p in (patterns or [])]


# ----------------------------------------------------------------------------- redaction
# Shape-preserving masks: a model can still judge "real or placeholder?" from prefix and length without the value.
_KNOWN = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S), "PRIVATE-KEY"),
    (re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b"), None),
    (re.compile(r"\b(sk_live_|sk_test_|rk_live_|pk_live_)[A-Za-z0-9]{8,}"), None),
    (re.compile(r"\b(sk-ant-|sk-proj-|sk-)[A-Za-z0-9_\-]{16,}"), None),
    (re.compile(r"\b(ghp_|gho_|ghu_|ghs_|ghr_|github_pat_)[A-Za-z0-9_]{16,}"), None),
    (re.compile(r"\b(xox[abprs]-)[A-Za-z0-9\-]{10,}"), None),
    (re.compile(r"\b(AIza)[0-9A-Za-z_\-]{30,}"), None),
    (re.compile(r"\b(xai-)[A-Za-z0-9]{20,}"), None),
    (re.compile(r"\b(eyJ)[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"), None),
]
# key = "value" where the key name suggests a credential
_KEYNAME = r"[\w.\-]*(?:secret|passw(?:or)?d|passwd|pwd|token|api[_\-]?key|apikey|access[_\-]?key|private[_\-]?key|credential)[\w.\-]*"
_ASSIGN = re.compile(
    r"(?P<key>" + _KEYNAME + r")(?P<sep>\s*[\"']?\s*[:=]\s*)"
    r"(?:(?P<q>[\"'])(?P<qv>[^\"'\n]{6,})(?P=q)|(?P<uv>[^\s\"',;)}\]]{6,}))",
    re.I,
)
# user:password@host in URLs
_URL_CRED = re.compile(r"(?P<pre>[a-z][a-z0-9+.\-]*://[^/\s:@]+:)(?P<val>[^@\s/]+)(?P<post>@)", re.I)


_PLACEHOLDER = re.compile(
    r"example|change[_\-]?me|placeholder|your[_\-]|dummy|sample|fake|xxx|todo|redacted|<[^>]+>|\$\{|%\(|^password$|^secret$|^test",
    re.I,
)


def _mask(prefix: str, value: str) -> str:
    return f"{prefix}***[len={len(value)}]"


def redact(text: str) -> str:
    if not text:
        return text

    def known(m, label):
        whole = m.group(0)
        if label:
            return f"<{label} redacted, len={len(whole)}>"
        return _mask(m.group(1), whole[len(m.group(1)):])

    for pat, label in _KNOWN:
        text = pat.sub(lambda m, l=label: known(m, l), text)
    text = _URL_CRED.sub(lambda m: f"{m.group('pre')}{_mask('', m.group('val'))}{m.group('post')}", text)

    def assign(m):
        val = m.group("qv") or m.group("uv")
        if "***[len=" in val or val.startswith("<") or _PLACEHOLDER.search(val):
            return m.group(0)  # already masked, or an obvious placeholder (no secret; triage needs to see it)
        if m.group("uv") and "(" in val:
            return m.group(0)  # a function call, not a literal
        q = m.group("q") or ""
        return f"{m.group('key')}{m.group('sep')}{q}{_mask('', val)}{q}"

    return _ASSIGN.sub(assign, text)


# ----------------------------------------------------------------------------- tools
class RepoTools:
    def __init__(self, repo: Path, scan_cfg: Optional[dict] = None):
        self.repo = Path(repo).resolve()
        scan_cfg = scan_cfg or {}
        self.default_exclude = _compile(scan_cfg.get("content_exclude"))
        self.max_file_bytes = int(scan_cfg.get("max_file_bytes", 1_000_000))
        self.follow_symlinks = bool(scan_cfg.get("follow_symlinks", False))
        self.redact = redact
        # A fresh clone contains only tracked files, so by default untracked and git-ignored files are invisible.
        self.tracked = self._tracked_files() if scan_cfg.get("tracked_only", True) else None

    def _tracked_files(self):
        if not (self.repo / ".git").exists() or not shutil.which("git"):
            return None
        r = subprocess.run(["git", "-C", str(self.repo), "ls-files", "-z"], capture_output=True, text=True,
                           errors="replace", timeout=120)
        return set(p for p in r.stdout.split("\0") if p) if r.returncode == 0 else None

    # -- matching
    def match_any(self, rel, patterns) -> bool:
        """True if the repo-relative path matches any of the glob patterns (same syntax as include/exclude)."""
        rel = str(rel).replace("\\", "/")
        return any(glob_to_regex(p).match(rel) for p in (patterns or []))

    # -- paths
    def _abs(self, rel) -> Path:
        p = (self.repo / str(rel)).resolve()
        if self.repo != p and self.repo not in p.parents:
            raise ValueError(f"path escapes the repository: {rel}")
        return p

    def exists(self, rel) -> bool:
        try:
            return self._abs(rel).exists()
        except ValueError:
            return False

    def file_size(self, rel) -> Optional[int]:
        try:
            return self._abs(rel).stat().st_size
        except (OSError, ValueError):
            return None

    # -- walking
    def iter_files(self, include=None, exclude=None, ignore_scan_excludes: bool = False) -> Iterator[Path]:
        """Yield repo-relative Paths. include=None means everything. `exclude` is added to the scan.content_exclude defaults
        unless ignore_scan_excludes=True (inventory skills use that: a committed node_modules is itself a finding).
        The .git directory is always skipped."""
        inc = _compile(include)
        exc = _compile(exclude) + ([] if ignore_scan_excludes else self.default_exclude)
        for dirpath, dirnames, filenames in os.walk(self.repo, followlinks=self.follow_symlinks):
            rel_dir = Path(dirpath).relative_to(self.repo).as_posix()
            prefix = "" if rel_dir == "." else rel_dir + "/"
            keep = []
            for d in sorted(dirnames):
                if d == ".git":
                    continue
                if any(r.match(f"{prefix}{d}/x") for r in exc):
                    continue
                keep.append(d)
            dirnames[:] = keep
            for name in sorted(filenames):
                rel = prefix + name
                if self.tracked is not None and rel not in self.tracked:
                    continue
                if any(r.match(rel) for r in exc):
                    continue
                if inc and not any(r.match(rel) for r in inc):
                    continue
                if not self.follow_symlinks and (Path(dirpath) / name).is_symlink():
                    continue
                yield Path(rel)

    # -- reading
    def read_bytes(self, rel, limit: Optional[int] = None) -> Optional[bytes]:
        try:
            p = self._abs(rel)
            with open(p, "rb") as f:
                return f.read(limit) if limit else f.read()
        except (OSError, ValueError):
            return None

    def is_binary(self, rel) -> bool:
        head = self.read_bytes(rel, 8000)
        return head is None or b"\0" in head

    def read_text(self, rel, max_bytes: Optional[int] = None) -> Optional[str]:
        """Text of a file, or None if binary, unreadable or larger than max_bytes (default scan.max_file_bytes)."""
        size = self.file_size(rel)
        if size is None or size > (max_bytes or self.max_file_bytes) or self.is_binary(rel):
            return None
        data = self.read_bytes(rel)
        return None if data is None else data.decode("utf-8", errors="replace")

    def read_lines(self, rel) -> Optional[list]:
        text = self.read_text(rel)
        return None if text is None else text.splitlines()

    def read_context(self, rel, line: Optional[int], radius: int = 8) -> str:
        """Code around a 1-based line, redacted, with line numbers. Whole head of the file if line is None."""
        lines = self.read_lines(rel)
        if lines is None:
            return "(file not readable as text)"
        if not line:
            lo, hi = 0, min(len(lines), 2 * radius + 1)
        else:
            lo, hi = max(0, line - 1 - radius), min(len(lines), line + radius)
        return "\n".join(f"{i + 1:>5}  {redact(lines[i])}" for i in range(lo, hi))

    # -- running external tools (scanners). Never run anything from the target repo.
    def which(self, exe: str) -> Optional[str]:
        return shutil.which(exe)

    def run(self, cmd: list, timeout: int = 300, cwd: Optional[Path] = None) -> subprocess.CompletedProcess:
        """Run an external scanner. Arguments are a list (no shell). cwd defaults to the repo root."""
        return subprocess.run(cmd, cwd=str(cwd or self.repo), capture_output=True, text=True, timeout=timeout,
                              errors="replace")

    def git(self, *args, timeout: int = 120) -> Optional[str]:
        """Read-only git query. Returns stdout, or None if this is not a git repo or git fails."""
        if not (self.repo / ".git").exists() or not shutil.which("git"):
            return None
        r = subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True, text=True, timeout=timeout,
                           errors="replace")
        return r.stdout if r.returncode == 0 else None
