from __future__ import annotations
import re
import json
import struct
from pathlib import Path
from bs4 import BeautifulSoup
from core.models import Axis, Finding, Severity, Inventory
from core.safety import redact

def line(text: str, needle: str) -> int: return text[:text.find(needle)].count('\n')+1 if needle in text else 1
def finding(axis,title,severity,path,text,evidence,impact,remediation,method='Static analysis'):
    return Finding(id=f'{axis.value}:{path}:{line(text,evidence)}:{title}',axis=axis,title=title,severity=severity,confidence='high',path=path,line=line(text,evidence),evidence=redact(evidence[:300]),impact=impact,remediation=remediation,method=method)
def accessibility(root: Path, inv: Inventory) -> list[Finding]:
    out=[]
    for rel in inv.files:
        if Path(rel).suffix not in {'.html','.htm','.jsx','.tsx','.vue','.css'}: continue
        text=(root/rel).read_text(errors='ignore')
        for tag in re.findall(r'<img\b[^>]*>',text,re.I):
            if not re.search(r'\balt\s*=',tag,re.I): out.append(finding(Axis.accessibility,'Image lacks alternative text',Severity.major,rel,text,tag,'Screen-reader users cannot understand the image.','Add meaningful alt text, or alt="" for decorative images.'))
        for tag in re.findall(r'<input\b[^>]*>',text,re.I):
            ident=re.search(r'\bid\s*=\s*["\']([^"\']+)',tag,re.I)
            named=re.search(r'\b(aria-label|aria-labelledby|title)\s*=',tag,re.I)
            hidden_or_button=re.search(r'\btype\s*=\s*["\']?(hidden|submit|button)',tag,re.I)
            has_label=bool(ident and re.search(r'<label[^>]*\b(?:for|htmlFor)\s*=\s*["\']'+re.escape(ident.group(1))+r'["\']',text,re.I))
            if not (hidden_or_button or named or has_label): out.append(finding(Axis.accessibility,'Form control lacks an accessible label',Severity.major,rel,text,tag,'Form controls need an accessible name.','Associate a label or add aria-label.'))
        if re.search(r'<html(\s|>)',text,re.I) and not re.search(r'<html[^>]*\blang\s*=',text,re.I): out.append(finding(Axis.accessibility,'Document language missing',Severity.major,rel,text,re.search(r'<html[^>]*>',text,re.I).group(),'Screen readers may use incorrect pronunciation.','Set a valid lang attribute on html.'))
        heads=[int(x) for x in re.findall(r'<h([1-6])\b',text,re.I)]
        if any(b>a+1 for a,b in zip(heads,heads[1:])): out.append(finding(Axis.accessibility,'Heading hierarchy skips levels',Severity.minor,rel,text,'<h','Heading navigation becomes confusing.','Use sequential heading levels.'))
        for tag in re.findall(r'<[^>]+\baria-[\w-]+=[^>]+>',text,re.I):
            if 'aria-hidden="true"' in tag and re.search(r'<(button|a|input)',tag,re.I): out.append(finding(Axis.accessibility,'Interactive element hidden from assistive technology',Severity.major,rel,text,tag,'Keyboard and assistive-technology access can break.','Remove aria-hidden from focusable controls.'))
        # JSX/TSX also needs source-level checks; these rules deliberately require an
        # unambiguous interactive pattern to avoid flagging ordinary containers.
        for tag in re.findall(r'<(?:div|span)\b[^>]*(?:onClick|onKeyDown|onKeyUp)\s*=[^>]*>',text,re.I):
            if not re.search(r'\b(role\s*=|tabIndex\s*=)',tag,re.I): out.append(finding(Axis.accessibility,'Clickable non-semantic element lacks keyboard semantics',Severity.major,rel,text,tag,'Mouse-only controls exclude keyboard users.','Use button, or add role, tabIndex, and keyboard handling.'))
        for tag in re.findall(r'<button\b[^>]*>\s*</button>|<button\b[^>]*></button>',text,re.I):
            if not re.search(r'aria-label|aria-labelledby|title',tag,re.I): out.append(finding(Axis.accessibility,'Button lacks an accessible name',Severity.major,rel,text,tag,'Assistive technology cannot identify the control.','Add visible text or aria-label.'))
        for tag in re.findall(r'<a\b[^>]*>\s*(?:click here|read more|here)\s*</a>',text,re.I): out.append(finding(Axis.accessibility,'Non-descriptive link text',Severity.minor,rel,text,tag,'Link purpose is unclear out of context.','Use text that describes the destination.'))
        ids=set(re.findall(r'\bid\s*=\s*["\']([^"\']+)',text,re.I))
        for tag in re.findall(r'<[^>]+\baria-labelledby\s*=\s*["\'][^"\']+["\'][^>]*>',text,re.I):
            ref=re.search(r'aria-labelledby\s*=\s*["\']([^"\']+)',tag,re.I)
            if ref and any(x not in ids for x in ref.group(1).split()): out.append(finding(Axis.accessibility,'ARIA label reference does not exist',Severity.major,rel,text,tag,'Assistive technology cannot resolve the referenced label.','Point aria-labelledby to an existing element id.'))
        if Path(rel).suffix.lower()=='.css':
            for m in re.finditer(r':focus[^\{]*\{[^}]*outline\s*:\s*(?:none|0)',text,re.I): out.append(finding(Axis.accessibility,'Focus indicator is removed',Severity.major,rel,text,m.group(),'Keyboard focus may not be visible.','Provide a visible, high-contrast focus style.'))
            for m in re.finditer(r'(?:color|background)\s*:\s*#(?:e{6}|f{6})\b',text,re.I): out.append(finding(Axis.accessibility,'Potential insufficient color contrast',Severity.major,rel,text,m.group(),'Very light foreground or background colors can fail contrast requirements.','Verify the color pair and use a contrast-compliant alternative.'))
    return out
def security(root: Path, inv: Inventory) -> list[Finding]:
    out=[]
    patterns=[(r'\beval\s*\(', 'Use of eval', Severity.major,'Dynamic evaluation can execute attacker-controlled code.','Avoid eval; use strict parsers.'),(r'(innerHTML\s*=|dangerouslySetInnerHTML)', 'Unsafe HTML sink',Severity.major,'Untrusted HTML can cause DOM XSS.','Use textContent or sanitize trusted HTML.'),(r'\bcors\s*\(\s*\)', 'Permissive CORS configuration',Severity.major,'Default CORS middleware may allow arbitrary origins.','Restrict CORS to explicit trusted origins.'),(r'\bcors\s*\([^)]*origin\s*:\s*["\']\*', 'Permissive CORS configuration',Severity.major,'Any origin may access protected responses.','Restrict CORS to explicit trusted origins.'),(r'(md5|sha1)\s*\(', 'Weak cryptographic hash',Severity.minor,'Weak hashes are unsuitable for security-sensitive use.','Use a modern password hash or SHA-256 where appropriate.'),(r'(password|secret|api[_-]?key|token)\s*[:=]\s*["\'][^"\']{6,}', 'Potential hardcoded credential',Severity.critical,'Secrets in source can be exposed.','Remove, rotate, and load from environment/secret storage.'),(r'\b(exec|execSync|spawn)\s*\([^\n]*(req\.|request\.|argv)', 'User-controlled command execution',Severity.critical,'Untrusted input can execute operating-system commands.','Use an allowlist and argument-array APIs; never concatenate input into commands.'),(r'(SELECT|INSERT|UPDATE|DELETE)[^\n;]*(\+|f["\']|\.format\()', 'SQL query built by concatenation',Severity.critical,'Untrusted input can alter database queries.','Use parameterized queries with bound values.'),(r'\.cookie\s*\([^\n]*\)', 'Cookie missing explicit security attributes',Severity.major,'Session cookies may be exposed or sent cross-site.','Set httpOnly, secure, sameSite and a suitable maxAge explicitly.')]
    for rel in inv.files:
        if Path(rel).suffix not in {'.py','.js','.ts','.jsx','.tsx','.html','.java','.php','.rb','.go','.json','.yml','.yaml','.sql'}: continue
        text=(root/rel).read_text(errors='ignore')
        for pat,title,sev,impact,fix in patterns:
            for m in re.finditer(pat,text,re.I): out.append(finding(Axis.security,title,sev,rel,text,text[m.start():text.find('\n',m.start()) if text.find('\n',m.start())>0 else len(text)],impact,fix))
        for m in re.finditer(r'\b[a-f0-9]{32}\b',text,re.I): out.append(finding(Axis.security,'Weak password hash stored',Severity.major,rel,text,m.group(),'Fast hashes are unsuitable for password storage.','Migrate credentials to Argon2id or bcrypt with per-password salts.'))
        for m in re.finditer(r'app\.delete\s*\([^\n]+',text):
            if not re.search(r'auth|admin|permission',m.group(),re.I): out.append(finding(Axis.security,'Destructive endpoint lacks visible authorization check',Severity.critical,rel,text,m.group(),'An unauthorised caller may modify or delete data.','Require authentication and explicit authorization before destructive actions.'))
        for m in re.finditer(r'res\.(?:send|json)\([^\n]*(?:process\.env|config|require\([^)]*config)',text,re.I): out.append(finding(Axis.security,'Endpoint exposes configuration or environment',Severity.critical,rel,text,m.group(),'Responses can disclose secrets and deployment details.','Remove the endpoint or return an allowlisted public status only.'))
    return out
def green(root: Path, inv: Inventory) -> list[Finding]:
    out=[]
    for rel in inv.files:
        p=root/rel; size=p.stat().st_size; ext=p.suffix.lower(); text=p.read_text(errors='ignore') if ext in {'.html','.js','.jsx','.ts','.tsx','.css'} else ''
        if ext in {'.png','.jpg','.jpeg'} and size>200_000: out.append(finding(Axis.green_it,'Large raster asset',Severity.major,rel,'',rel,f'{size} byte asset increases transfer cost.','Compress and consider AVIF/WebP with responsive sizes.'))
        if ext in {'.js','.jsx','.ts','.tsx'} and size>250_000: out.append(finding(Axis.green_it,'Large JavaScript file',Severity.major,rel,text,text[:40],f'{size} byte script increases download and execution cost.','Split code and remove unused code.'))
        if ext=='.html':
            for tag in re.findall(r'<img\b[^>]*>',text,re.I):
                if 'loading=' not in tag.lower(): out.append(finding(Axis.green_it,'Image missing lazy loading',Severity.minor,rel,text,tag,'Offscreen images may be fetched unnecessarily.','Use loading="lazy" for below-the-fold images.'))
            if len(re.findall(r'<script\b',text,re.I))>8: out.append(finding(Axis.green_it,'Many script requests',Severity.minor,rel,text,'<script','Many requests can increase transfer overhead.','Bundle, defer, or remove unnecessary scripts.'))
        if ext in {'.js','.jsx','.ts','.tsx'}:
            for tag in re.findall(r'<img\b[^>]*>',text,re.I):
                if 'loading=' not in tag.lower(): out.append(finding(Axis.green_it,'Image missing lazy loading',Severity.minor,rel,text,tag,'Offscreen images may be fetched unnecessarily.','Use loading="lazy" for below-the-fold images.'))
            if re.search(r'setInterval\s*\([^,]+,\s*(?:[1-9]\d{0,3})\s*\)',text):
                m=re.search(r'setInterval[^\n]+',text); out.append(finding(Axis.green_it,'Frequent polling request',Severity.major,rel,text,m.group(),'Short polling intervals can repeatedly transfer and execute data.','Use events, backoff, visibility checks, or a longer interval.'))
            fetches=re.findall(r'fetch\(\s*["\']([^"\']+)',text)
            for url in set(fetches):
                if fetches.count(url)>1: out.append(finding(Axis.green_it,'Repeated network request',Severity.minor,rel,text,url,'The same endpoint is requested repeatedly in one module.','Cache, deduplicate, or share the request where freshness permits.'))
            if re.search(r'\.map\([^\n]+\.map\([^\n]+\.map\(',text):
                m=re.search(r'\.map\([^\n]+\.map\([^\n]+\.map\(',text); out.append(finding(Axis.green_it,'Deep nested collection iteration',Severity.major,rel,text,m.group(),'Nested iteration grows rapidly with collection size.','Precompute, limit inputs, or use a more efficient algorithm.'))
            if re.search(r'useEffect\s*\([^\n]+\[[^\]]*(?:products|items|data)\.length',text):
                m=re.search(r'useEffect\s*\([^\n]+',text); out.append(finding(Axis.green_it,'Effect may refetch on rendered data changes',Severity.major,rel,text,m.group(),'Data updates can retrigger effects and duplicate network work.','Use stable dependencies and separate refresh state.'))
            if re.search(r'useEffect\s*\([^\n]+\[[^\]]*\bq\b',text):
                m=re.search(r'useEffect\s*\([^\n]+',text); out.append(finding(Axis.green_it,'Search-triggered request lacks visible debounce',Severity.major,rel,text,m.group(),'Each input change can issue a network request.','Debounce input and cancel obsolete requests.'))
            if re.search(r'\bconst\s+\w+\s*=\s*\w+\.map\(',text) and 'useMemo' not in text:
                m=re.search(r'\bconst\s+\w+\s*=\s*\w+\.map\([^\n]+',text); out.append(finding(Axis.green_it,'Collection computation runs on every render',Severity.major,rel,text,m.group(),'A derived collection is recomputed on each render.','Memoize the result or eliminate unnecessary work.'))
            for m in re.finditer(r'\.repeat\(\s*([1-9]\d{5,})\s*\)',text): out.append(finding(Axis.green_it,'Large client-side string allocation',Severity.major,rel,text,m.group(),'Large runtime allocations increase memory use and transfer work.','Load only required data and avoid constructing large client payloads.'))
            urls=re.findall(r'https?://[^\'"\s,\]]+',text)
            if len(set(urls))>=3:
                m=re.search(r'https?://[^\'"\s,\]]+',text); out.append(finding(Axis.green_it,'Multiple third-party network resources',Severity.major,rel,text,m.group(),'Several external resources add network transfer and execution overhead.','Remove, consolidate, or self-host nonessential third-party resources.'))
        if ext=='.css':
            selectors=re.findall(r'([^{}]+)\{',text)
            for s in set(selectors):
                if selectors.count(s)>1: out.append(finding(Axis.green_it,'Repeated CSS selector',Severity.minor,rel,text,s,'Repeated rules increase stylesheet parsing and maintenance cost.','Merge duplicate selectors and declarations.'))
    return out
