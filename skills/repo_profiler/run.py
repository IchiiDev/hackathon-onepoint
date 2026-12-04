"""repo_profiler: one pass over the repo to describe it. Output goes in SkillResult.data (profile.json)."""
import json
from collections import Counter

from core.schema import SkillResult

LANGS = {
    ".py": "python", ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".tsx": "typescript", ".java": "java", ".kt": "kotlin", ".swift": "swift", ".dart": "dart",
    ".go": "go", ".rs": "rust", ".rb": "ruby", ".php": "php", ".cs": "csharp", ".c": "c", ".h": "c", ".cpp": "cpp",
    ".html": "html", ".htm": "html", ".css": "css", ".scss": "css", ".sass": "css", ".less": "css",
    ".vue": "vue", ".svelte": "svelte", ".sh": "shell", ".sql": "sql", ".tf": "terraform",
}
MARKUP_EXT = {".html", ".htm", ".jsx", ".tsx", ".vue", ".svelte", ".php", ".erb", ".ejs", ".hbs", ".njk"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".svg", ".ico", ".bmp", ".tiff"}
MANIFESTS = {
    "package.json": "npm", "requirements.txt": "pip", "pyproject.toml": "python", "Pipfile": "pipenv",
    "pom.xml": "maven", "build.gradle": "gradle", "build.gradle.kts": "gradle", "go.mod": "go", "Cargo.toml": "cargo",
    "composer.json": "composer", "Gemfile": "bundler", "pubspec.yaml": "pub", "Dockerfile": "docker",
    "docker-compose.yml": "docker", "docker-compose.yaml": "docker", "Package.swift": "swiftpm", "Podfile": "cocoapods",
}
LOCKFILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "Pipfile.lock", "Cargo.lock",
             "composer.lock", "Gemfile.lock", "go.sum", "pubspec.lock", "Podfile.lock"}
JS_FRAMEWORKS = {"react": "react", "vue": "vue", "@angular/core": "angular", "svelte": "svelte", "next": "next",
                 "nuxt": "nuxt", "express": "express", "fastify": "fastify", "@nestjs/core": "nestjs",
                 "react-native": "react-native", "electron": "electron", "jquery": "jquery", "bootstrap": "bootstrap"}
PY_FRAMEWORKS = ["django", "flask", "fastapi", "tornado", "streamlit", "pyramid"]


def run(ctx) -> SkillResult:
    t = ctx.tools
    cfg = ctx.settings
    langs, by_ext = Counter(), Counter()
    lang_bytes = Counter()
    sizes, manifests, lockfiles, ci = [], [], [], []
    markup = images = total_bytes = n_files = 0
    for rel in t.iter_files():
        n_files += 1
        size = t.file_size(rel) or 0
        total_bytes += size
        sizes.append((size, str(rel)))
        ext = rel.suffix.lower()
        by_ext[ext] += 1
        if ext in LANGS:
            langs[LANGS[ext]] += 1
            lang_bytes[LANGS[ext]] += size
        markup += ext in MARKUP_EXT
        images += ext in IMAGE_EXT
        if rel.name in MANIFESTS:
            manifests.append(str(rel))
        if rel.name in LOCKFILES:
            lockfiles.append(str(rel))
        p = rel.as_posix()
        if p.startswith(".github/workflows/") or rel.name in (".gitlab-ci.yml", "Jenkinsfile", "azure-pipelines.yml", ".travis.yml"):
            ci.append(p)

    frameworks, deps = set(), {}
    for m in manifests:
        name = m.rsplit("/", 1)[-1]
        text = t.read_text(m) or ""
        if name == "package.json":
            try:
                pkg = json.loads(text)
            except ValueError:
                continue
            found = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
            deps[m] = {"count": len(pkg.get("dependencies", {})), "dev_count": len(pkg.get("devDependencies", {}))}
            for dep, fw in JS_FRAMEWORKS.items():
                if dep in found:
                    frameworks.add(fw)
        elif name in ("requirements.txt", "pyproject.toml", "Pipfile"):
            low = text.lower()
            for fw in PY_FRAMEWORKS:
                if fw in low:
                    frameworks.add(fw)
        elif name in ("pom.xml", "build.gradle", "build.gradle.kts"):
            if "spring" in text.lower():
                frameworks.add("spring")
            if "com.android" in text:
                frameworks.add("android")
        elif name == "pubspec.yaml" and "flutter" in text.lower():
            frameworks.add("flutter")

    stacks = set()
    if markup or "css" in langs or "html" in langs:
        stacks.add("web")
    if frameworks & {"react", "vue", "angular", "svelte", "next", "nuxt", "jquery", "bootstrap"}:
        stacks.add("web")
    if any(m.endswith("package.json") for m in manifests):
        stacks.add("node")
    if "python" in langs:
        stacks.add("python")
    if "java" in langs or "kotlin" in langs:
        stacks.add("jvm")
    if any(m.endswith("Dockerfile") or "docker-compose" in m for m in manifests):
        stacks.add("docker")
    if frameworks & {"react-native", "flutter", "android"} or "swift" in langs or "dart" in langs:
        stacks.add("mobile")
    if "terraform" in langs:
        stacks.add("infrastructure")

    vendor = []
    for d in cfg["vendor_dirs"]:
        if t.exists(d):
            tracked = t.git("ls-files", "--", d)
            vendor.append({"dir": d, "tracked_by_git": None if tracked is None else bool(tracked.strip())})

    profile = {
        "file_count": n_files, "total_bytes": total_bytes,
        "languages": {k: {"files": v, "bytes": lang_bytes[k]} for k, v in langs.most_common()},
        "extensions": dict(by_ext.most_common(15)),
        "stacks": sorted(stacks), "frameworks": sorted(frameworks),
        "web": "web" in stacks, "native": "mobile" in stacks,
        "manifests": manifests, "lockfiles": lockfiles, "dependency_counts": deps, "ci": ci,
        "markup_files": markup, "image_files": images, "has_git": t.exists(".git"),
        "vendor_dirs_present": vendor,
        "largest_files": [{"path": p, "bytes": s} for s, p in sorted(sizes, reverse=True)[: cfg["top_largest_files"]]],
    }
    if n_files == 0:
        return SkillResult(status="failed", notes="No files found in the target repository (empty or wrong path?).")
    return SkillResult(data=profile, stats={"files": n_files, "languages": len(langs), "stacks": sorted(stacks)})
