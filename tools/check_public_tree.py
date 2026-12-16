"""Check tracked source paths and common secret formats; never print matched values."""
from pathlib import Path
import re
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DENIED_DIRS = {'dev_book', 'VoiceDesign', 'VoiceCollect', 'analysis-output', 'output', 'source', 'projects', 'user_data', 'temp', '.venv', 'node_modules'}
MEDIA = {'.epub', '.pdf', '.abk', '.wav', '.mp3', '.ogg', '.opus', '.flac', '.mp4', '.mkv', '.png', '.jpg', '.jpeg', '.ico', '.safetensors', '.pt', '.pth', '.ckpt', '.jks', '.keystore', '.p12', '.pfx', '.pem'}
MEDIA.update({'.audiobook', '.zip', '.7z', '.rar', '.m4b', '.aac', '.mov', '.avi', '.bin', '.jar', '.webp', '.gif', '.ttf', '.otf'})
ALLOWED = {'frontend/icons/app-icon.png', 'frontend/icons/app-icon.ico', 'mobile/app/src/androidTest/assets/readio-v1.abk', 'mobile/app/src/androidTest/assets/readio-v2.abk', 'mobile/app/src/androidTest/assets/readio-reading-v1.abk', 'mobile/app/src/androidTest/assets/readio-reading-v2.abk'}
ALLOWED.update({
    'docs/images/studio-library.png',
    'docs/images/studio-player.png',
    'docs/images/studio-production.png',
})
ALLOWED.add('mobile/gradle/wrapper/gradle-wrapper.jar')
ALLOWED.update({'samples/too-many-detectives/images/cover.jpg', 'samples/too-many-detectives/images/cover-art.jpg', 'samples/too-many-detectives/images/frontispiece.jpg', 'samples/too-many-detectives/images/illust-01.jpg', 'samples/too-many-detectives/images/illust-02.jpg', 'samples/too-many-detectives/images/illust-03.jpg', 'samples/too-many-detectives/images/illust-04.jpg', 'samples/too-many-detectives/images/illust-05.jpg', 'samples/too-many-detectives/images/paw.png', 'samples/too-many-detectives/images/gaiji-shikaru.png'})
ALLOWED.add('samples/public-domain/kaze-no-matasaburo.epub')
SECRETS = [rb'AIza[0-9A-Za-z_-]{35}', rb'gh[pousr]_[0-9A-Za-z]{30,}', rb'github_pat_[0-9A-Za-z_]{50,}', rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----']

def inspect(path, data):
    errors = []
    if any(re.search(pattern, data) for pattern in SECRETS): errors.append('credential pattern')
    if path.suffix == '.abk':
        import io
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            for name in package.namelist():
                if any(re.search(pattern, package.read(name)) for pattern in SECRETS):
                    errors.append('credential pattern in fixture archive')
    return errors

def main():
    paths = subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT).decode().split('\0')
    failures = []
    count = 0
    for rel in filter(None, paths):
        path = ROOT / rel
        if not path.is_file(): continue
        count += 1
        parts = Path(rel).parts
        if any(part in DENIED_DIRS for part in parts): failures.append((rel, 'private/build directory'))
        if path.suffix.lower() in MEDIA and rel not in ALLOWED: failures.append((rel, 'unreviewed binary/data'))
        if path.name in {'local_config.json', '.api_key', 'signing.properties', 'key.properties'} or (path.name.startswith('.env') and not path.name.endswith(('.example', '.template'))):
            failures.append((rel, 'local configuration'))
        failures.extend((rel, issue) for issue in inspect(path, path.read_bytes()))
    for rel, reason in failures: print(f'{rel}: {reason}')
    print(f'Checked {count} tracked files; {len(failures)} findings. Historical refs are outside this check.')
    return bool(failures)

if __name__ == '__main__': sys.exit(main())
