from pathlib import Path
import json
from core.models import Inventory
from core.safety import inside

EXT = {'.py':'Python','.js':'JavaScript','.jsx':'JavaScript','.ts':'TypeScript','.tsx':'TypeScript','.html':'HTML','.css':'CSS','.vue':'Vue','.java':'Java','.go':'Go','.rb':'Ruby','.php':'PHP'}
DEFAULT_EXCLUDES = {'node_modules','vendor','dist','build','.git','.venv','venv','coverage','__pycache__'}
def discover(root: Path, excludes: set[str] | None = None) -> Inventory:
    excluded = DEFAULT_EXCLUDES | (excludes or set()); inv = Inventory(root=str(root))
    for p in root.rglob('*'):
        if any(x in excluded for x in p.relative_to(root).parts):
            if p.is_file(): inv.skipped.append(str(p.relative_to(root)))
            continue
        if not p.is_file() or not inside(root,p): continue
        # Keep binary assets in the inventory: Green IT rules need their real size.
        if p.stat().st_size > 15_000_000:
            inv.skipped.append(str(p.relative_to(root)) + ' (over 15MB)'); continue
        rel=str(p.relative_to(root)); inv.files.append(rel)
        lang=EXT.get(p.suffix.lower())
        if lang: inv.languages[lang]=inv.languages.get(lang,0)+1
        if p.name in {'package.json','requirements.txt','pyproject.toml','Dockerfile','vite.config.js','next.config.js'}: inv.entry_points.append(rel)
        if p.name == 'package.json':
            try:
                d=json.loads(p.read_text()); inv.dependencies += list(d.get('dependencies',{}))+list(d.get('devDependencies',{}))
                if 'react' in d.get('dependencies',{}): inv.frameworks.append('React')
            except Exception: pass
        if p.name == 'requirements.txt': inv.dependencies += [x.split('=')[0].split('>')[0] for x in p.read_text().splitlines() if x and not x.startswith('#')]
    inv.files.sort(); return inv
