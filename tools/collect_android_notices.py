"""Collect resolved release-runtime artifact notices and POM license declarations.

Usage: backend/.venv/Scripts/python.exe tools/collect_android_notices.py <artifact-json> <gradle-user-home>
"""
from pathlib import Path
import io
import json
import re
import sys
import xml.etree.ElementTree as ET
import zipfile

root = Path(__file__).resolve().parents[1]
artifacts = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
cache = Path(sys.argv[2])/'caches/modules-2/files-2.1'
out = root/'licenses/android'
out.mkdir(parents=True, exist_ok=True)
records, notices = [], []

def declared_licenses(group, name, version):
    pom_paths = list((cache/group/name/version).glob('*/*.pom'))
    found = []
    for pom in pom_paths:
        doc = ET.fromstring(pom.read_bytes())
        found.extend({child.tag.split('}')[-1]:child.text for child in lic}
                     for lic in doc.findall('.//{*}licenses/{*}license'))
        if not found:
            parent = doc.find('{*}parent')
            if parent is not None:
                found.extend(declared_licenses(*(parent.findtext('{*}'+key) for key in ('groupId','artifactId','version'))))
    return found

def texts(data, prefix=''):
    found = []
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for name in archive.namelist():
            if name.endswith('/'):
                continue
            if re.search(r'(^|/)(license|licence|notice|copying)', name, re.I):
                found.append((prefix+name, archive.read(name).decode('utf-8', errors='replace')))
            elif name.endswith('.jar'):
                found.extend(texts(archive.read(name), prefix+name+'/'))
    return found

for item in artifacts:
    coordinate = ':'.join(item[k] for k in ('group','name','version'))
    declared = declared_licenses(item['group'],item['name'],item['version'])
    extracted = texts(Path(item['file']).read_bytes())
    record={k:item[k] for k in ('group','name','version')}
    record['licenses']=declared
    record['embedded_notices']=[label for label,_ in extracted]
    records.append(record)
    notices.append(coordinate+'\n'+json.dumps(declared,ensure_ascii=False,indent=2)+'\n'+'\n\n'.join(f'{label}\n{text}' for label,text in extracted))
app_license = (root/'LICENSE').read_text(encoding='utf-8')
standard=(root/'licenses/upstream/Gradle-Apache-2.0.txt').read_text(encoding='utf-8')
# The APK contains these texts and an index without developer cache paths.
(out/'THIRD_PARTY_NOTICES.txt').write_text(
    'Readio app license\n\n' + app_license + '\n'
    + 'Android release runtime dependencies\n\n' + '\n\n'.join(notices)
    + '\n\nApache 2.0 reference and Gradle wrapper notice\n' + standard,
    encoding='utf-8',
)
(out/'index.json').write_text(json.dumps(records,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
missing=[r for r in records if not r['licenses'] and not r['embedded_notices']]
print(f'{len(records)} runtime artifacts, {len(missing)} without license metadata/notices')
for record in missing: print(record['group']+':'+record['name'])
