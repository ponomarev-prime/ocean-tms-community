from tms.presentation import msg
"""Adapter for the existing nightly-evidence Generic Packages contract."""
import json
import pathlib
import zipfile
from .bundles import file_hash,unpack,MAX_BYTES

def full_manifest(compact,directory):
    unpack(compact,directory)
    paths=list(pathlib.Path(directory).rglob('full-evidence.json'))
    if len(paths)>1:raise ValueError(msg('diagnostic.18eb5f5bf016'))
    return json.loads(paths[0].read_text()) if paths else None

def download_full(client,conn,manifest,directory):
    if manifest.get('schema')!=1 or manifest.get('project')!=conn.remote_project:raise ValueError(msg('diagnostic.087ed8048d8f'))
    job=int(manifest['job']);pipeline=int(manifest['pipeline'])
    authoritative=client.json(f'/projects/{conn.remote_project}/jobs/{job}')
    if authoritative['pipeline']['id']!=pipeline:raise ValueError(msg('diagnostic.82bb3f5e2ea0'))
    base=f'/projects/{conn.remote_project}/packages/generic/nightly-evidence/p{pipeline}-j{job}/'
    remote=client.json(base+'manifest.json')
    if remote!=manifest:raise ValueError(msg('diagnostic.d6e43bf625dc'))
    if not 0<manifest['archive_bytes']<=MAX_BYTES:raise ValueError(msg('diagnostic.19616270c067'))
    target=pathlib.Path(directory)/'full.zip'
    with target.open('wb') as output:
        total=0
        for index,part in enumerate(manifest['parts']):
            name=f'evidence.zip.part{index:05d}'
            if part['name']!=name or not 0<part['bytes']<=8*1024*1024:raise ValueError(msg('diagnostic.7dd7c5e84834'))
            local=pathlib.Path(directory)/name
            digest=client.download(base+name,local,limit=8*1024*1024)
            if digest!=part['sha256'] or local.stat().st_size!=part['bytes']:raise ValueError(msg('diagnostic.49d9574d3f0e'))
            with local.open('rb') as source:
                while data:=source.read(1024*1024):output.write(data)
            total+=part['bytes'];local.unlink()
            if total>manifest['archive_bytes']:raise ValueError(msg('diagnostic.cd69ff696453'))
    if target.stat().st_size!=manifest['archive_bytes'] or file_hash(target)!=manifest['archive_sha256']:raise ValueError(msg('diagnostic.f44f9d2c71a4'))
    with zipfile.ZipFile(target) as z:
        if len(z.infolist())!=manifest['files']:raise ValueError(msg('diagnostic.1fbe87568be8'))
    unpack(target,pathlib.Path(directory)/'validated')
    return target
