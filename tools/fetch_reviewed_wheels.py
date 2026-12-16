"""Download audited wheel bytes using stdlib HTTPS, never execute package code.

Every install happens in a separate network-disabled Docker build step. uv is
offline-only because its age-eligible release has a bundled-CA advisory.
"""
import concurrent.futures
import datetime as dt
import hashlib
import json
from pathlib import Path
import sys
import urllib.parse
import urllib.request

UV_OFFLINE_ADVISORIES = {'GHSA-hq85-5cpj-mr62', 'PYSEC-2026-4321'}


def fetch(package, destination):
    name, version = package['name'], package['version']
    url = f'https://pypi.org/pypi/{name}/{version}/json'
    with urllib.request.urlopen(url, timeout=90) as response:
        metadata = json.load(response)
    file = next(f for f in metadata['urls'] if f['url'] == package['url'])
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=14)
    uploaded = dt.datetime.fromisoformat(file['upload_time_iso_8601'].replace('Z', '+00:00'))
    assert uploaded <= cutoff and not file.get('yanked'), f'{name}: age or yanked'
    assert file['packagetype'] == 'bdist_wheel', f'{name}: wheels only'
    assert file['digests']['sha256'] == package['sha256'], f'{name}: registry hash changed'
    advisories = {v['id'] for v in metadata.get('vulnerabilities', []) if not v.get('withdrawn')}
    allowed = UV_OFFLINE_ADVISORIES if name.lower() == 'uv' and version == '0.13.0' else set()
    assert advisories <= allowed, f'{name}: unreviewed advisory {advisories - allowed}'
    assert urllib.parse.urlparse(file['url']).hostname == 'files.pythonhosted.org'
    target = destination / file['filename']
    with urllib.request.urlopen(file['url'], timeout=180) as response:
        data = response.read()
    assert hashlib.sha256(data).hexdigest() == package['sha256'], f'{name}: wheel checksum'
    target.write_bytes(data)
    return name


def main():
    destination = Path(sys.argv[1]); destination.mkdir(parents=True, exist_ok=True)
    packages = []
    for path in sys.argv[2:]:
        packages.extend(json.loads(Path(path).read_text(encoding='utf-8-sig'))['packages'])
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        names = list(pool.map(lambda p: fetch(p, destination), packages))
    print(f'Verified {len(names)} wheels: official publication dates, hashes and advisories. No code executed.')


if __name__ == '__main__':
    main()
