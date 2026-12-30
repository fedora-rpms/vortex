"""Generate verified offline inputs from the upstream pnpm lockfile."""
import json
from pathlib import Path
import subprocess
import sys
import tarfile

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parent))
from offline import make_manifest, verify_entry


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
    manifest = make_manifest(lock, here / 'extras.json')
    download(manifest['sources'], dest)
    (dest / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
