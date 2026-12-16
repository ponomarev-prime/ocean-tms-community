"""Check tracked content before publication. Uses only the Python standard library.

This is a narrow guard, not a claim that every possible secret can be detected.
It reports filenames and rule names, never matching values.
"""
import os
from pathlib import Path
import re
import subprocess

root = Path(__file__).resolve().parents[1]
paths = subprocess.check_output(['git', 'ls-files', '-z'], cwd=root).decode().split('\0')
patterns = {
    'private-key': re.compile(rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----'),
    'github-token': re.compile(rb'(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})'),
    'gitlab-token': re.compile(rb'glpat-[A-Za-z0-9_-]{20,}'),
}
env_values = []
env = root / '.env'
if env.exists():
    for line in env.read_text().splitlines():
        key, separator, value = line.partition('=')
        if separator and any(part in key.upper() for part in ('PASSWORD', 'SECRET', 'TOKEN', 'ENCRYPTION_KEY', 'TMS_AI_KEY_', 'TMS_AI_ROLES')) and len(value) >= 12:
            env_values.append(value.encode())
errors = []
for name in filter(None, paths):
    path = root / name
    if path.name == '.env' or path.name.startswith('.env.') and path.name != '.env.example':
        errors.append((name, 'environment-file'))
    if any(part in path.relative_to(root).parts for part in ('backups', 'media', '.runtime', 'test-results', 'acceptance')):
        errors.append((name, 'runtime-artifact'))
    if not path.is_file():
        continue
    data = path.read_bytes()
    for rule, regex in patterns.items():
        if regex.search(data):
            errors.append((name, rule))
    if any(value in data for value in env_values):
        errors.append((name, 'local-secret-value'))
if errors:
    for name, rule in errors:
        print(f'{name}: {rule}')
    raise SystemExit('Repository publication guard failed')
print(f'Repository publication guard passed for {len(list(filter(None, paths)))} tracked files.')
