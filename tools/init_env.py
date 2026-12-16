"""Generate deployment secrets using only the Python standard library. Never print secrets."""
import base64
import os
from pathlib import Path
import secrets
import sys

root=Path(__file__).resolve().parents[1]
path=root/'.env'
if path.exists():raise SystemExit('.env already exists; refusing to replace keys')
local='--local' in sys.argv
values={
    'POSTGRES_DB':'tms','POSTGRES_USER':'tms','POSTGRES_PASSWORD':secrets.token_urlsafe(36),
    'DJANGO_SECRET_KEY':secrets.token_urlsafe(64),'TMS_ENCRYPTION_KEY':base64.urlsafe_b64encode(os.urandom(32)).decode(),
    'ALLOW_HTTP':'1' if local else '0','ALLOWED_HOSTS':'localhost,127.0.0.1,backend,host.docker.internal',
    'CSRF_TRUSTED_ORIGINS':'http://localhost:8097,http://host.docker.internal:8097' if local else 'https://tms.example.org',
    'TMS_PUBLIC_URL':'http://localhost:8097' if local else 'https://tms.example.org',
    'TMS_ALLOWED_GITLAB_HOSTS':'gitlab.example.com','SMTP_HOST':'localhost','SMTP_PORT':'587','SMTP_TLS':'1',
}
fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
with os.fdopen(fd,'w') as stream:stream.write('\n'.join(f'{k}={v}' for k,v in values.items())+'\n')
print('Created .env. Keep an encrypted backup of its encryption key outside the database.')
