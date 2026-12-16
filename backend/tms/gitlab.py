from tms.presentation import msg
import hashlib
import json
import urllib.parse
import urllib.request
from cryptography.fernet import Fernet
from django.conf import settings
from rest_framework.exceptions import ValidationError

def encrypt(value):
    if not settings.TMS_ENCRYPTION_KEY:raise ValidationError(msg('server.2f150b86d00e'))
    return Fernet(settings.TMS_ENCRYPTION_KEY.encode()).encrypt(value.encode()).decode()

def validate_url(url):
    parts=urllib.parse.urlsplit(url)
    if parts.scheme!='https' or parts.hostname not in settings.TMS_ALLOWED_GITLAB_HOSTS or parts.username or parts.password or parts.query or parts.fragment or parts.path not in ['', '/'] or parts.port not in [None,443]:
        raise ValidationError(msg('server.873f742c3d4c'))
    return url.rstrip('/')

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

class GitLab:
    def __init__(self,credential,timeout=60):
        if not credential.owner.is_active or credential.state=='revoked' or not credential.ciphertext:raise ValueError(msg('diagnostic.fa527c8f3238'))
        self.timeout=timeout
        self.base=validate_url(credential.base_url)+'/api/v4'
        self.token=Fernet(settings.TMS_ENCRYPTION_KEY.encode()).decrypt(credential.ciphertext.encode()).decode()
        self.opener=urllib.request.build_opener(NoRedirect())
    def open(self,path):
        if not path.startswith('/') or '..' in path:raise ValueError(msg('diagnostic.d37f7c1585b4'))
        return self.opener.open(urllib.request.Request(self.base+path,headers={'PRIVATE-TOKEN':self.token}),timeout=self.timeout)
    def json(self,path):
        with self.open(path) as response:
            raw=response.read(8*1024*1024+1)
            if len(raw)>8*1024*1024:raise ValueError(msg('diagnostic.bc66e1954875'))
            return json.loads(raw)
    def download(self,path,target,limit=2*1024**3):
        digest=hashlib.sha256();size=0
        with self.open(path) as source,open(target,'wb') as destination:
            while chunk:=source.read(1024*1024):
                size+=len(chunk)
                if size>limit:raise ValueError(msg('diagnostic.a0f1f0e16f3e'))
                digest.update(chunk);destination.write(chunk)
        return digest.hexdigest()
