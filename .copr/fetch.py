"""Generate verified offline inputs from the upstream pnpm lockfile."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import yaml

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parent))
from offline import verify_entry


def packages(lock):
    data = list(yaml.load_all(lock, Loader=getattr(yaml, 'CSafeLoader', yaml.SafeLoader)))[-1]
    for key, pkg in data['packages'].items():
        if key == 'node@runtime:24.22.3':
            continue
        if any((pkg.get(field) and target not in pkg[field] and
                any(not x.startswith('!') for x in pkg[field])) or
               '!' + target in pkg.get(field, []) for field, target in
               [('os', 'linux'), ('cpu', 'x64'), ('libc', 'glibc')]):
            continue
        res = pkg['resolution']
        url = res.get('tarball')
        if not url:
            name, version = key.rsplit('@', 1)
            url = f'https://registry.npmjs.org/{name}/-/{name.split("/")[-1]}-{version}.tgz'
        if not url.startswith(('https://codeload.github.com/', 'https://registry.npmjs.org/')):
            raise ValueError(url)
        filename = 'npm-' + hashlib.sha256(key.encode()).hexdigest()[:20] + '.tgz'
        yield dict(key=key, filename=filename, url=url, integrity=res['integrity'], kind='npm')


def download(entries, dest):
    config = []
    for entry in entries:
        url = entry['url']
        if not url.startswith('https://') or any(c in url for c in '\r\n"\\'):
            raise ValueError(url)
        if not (dest / entry['filename']).exists():
            config.extend([f'url = "{url}"', f'output = "{entry["filename"]}"'])
    if config:
        subprocess.run(['curl', '--parallel', '--parallel-max', '16', '--globoff',
                        '-fsSL', '--proto', '=https', '--retry', '4', '--connect-timeout',
                        '30', '--max-time', '600', '--config', '-'],
                       input='\n'.join(config) + '\n', text=True, cwd=dest, check=True)
    for entry in entries:
        verify_entry(dest / entry['filename'], entry['integrity'])


if __name__ == '__main__':
    source, dest = map(Path, sys.argv[1:])
    dest.mkdir(exist_ok=True)
    with tarfile.open(source) as tar:
        lock = tar.extractfile('Vortex-2.12.0/pnpm-lock.yaml').read()
    entries = json.loads((here / 'extras.json').read_text()) + list(packages(lock))
    manifest = dict(version='2.12.0', original_lock_sha256=hashlib.sha256(lock).hexdigest(), sources=entries)
    download(entries, dest)
    (dest / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
