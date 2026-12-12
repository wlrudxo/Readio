"""Collect installed dependency license files without bundling dependency code.

Run with backend/.venv Python after npm ci. Output is part of source releases.
"""
from importlib.metadata import distributions
from pathlib import Path
import json
import re

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'licenses'
OUT.mkdir(exist_ok=True)
records = []

def save(group, name, version, files):
    slug = re.sub(r'[^a-zA-Z0-9_.-]', '_', name)
    texts = []
    for label, path in files:
        if path.is_file():
            texts.append(f'--- {label} ---\n{path.read_text(encoding="utf-8", errors="replace")}')
    if not texts:
        raise RuntimeError(f'Missing license text: {name}')
    relative = f'{group}/{slug}-{version}.txt'
    dest = OUT / relative
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(f'{name} {version}\n\n'+ '\n\n'.join(texts), encoding='utf-8')
    records.append({'package': name, 'version': version, 'ecosystem': group, 'license_file': relative})

for dist in sorted(distributions(), key=lambda d: d.metadata['Name'].lower()):
    name = dist.metadata['Name']
    if name.lower() == 'pip': continue
    files = [(str(f), Path(dist.locate_file(f))) for f in (dist.files or [])
             if re.match(r'^(licen[cs]e|copying|notice|ofl)(?:[._-]|$)', f.name, re.I)
             and f.suffix.lower() not in {'.py', '.pyc', '.pyo'}]
    save('python', name, dist.version, files)

lock = json.loads((ROOT / 'frontend/package-lock.json').read_text(encoding='utf-8'))
for rel, package in sorted(lock['packages'].items()):
    if not rel or package.get('dev', False): continue
    base = ROOT / 'frontend' / rel
    name = rel.split('node_modules/')[-1]
    files = [(p.name,p) for p in base.iterdir() if p.is_file() and re.match(r'(licen[cs]e|copying|notice|ofl)',p.name,re.I)]
    if name == '@vue/devtools-api' and package['version'] == '6.6.4':
        files = [('MIT', OUT/'upstream/vue-devtools-MIT.txt')]
    save('npm', name, package['version'], files)

electron = ROOT/'frontend/node_modules/electron'
save('bundled', 'electron', json.loads((electron/'package.json').read_text())['version'],
     [('LICENSE',electron/'LICENSE')])
(OUT/'index.json').write_text(json.dumps(records,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(f'Collected {len(records)} dependency license records')
