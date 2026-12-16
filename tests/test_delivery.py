"""Real HTTP checks against the isolated nginx build, not the user's local app."""
import hashlib
import json
import os
from urllib.request import urlopen

import pytest


def fetch(path):
    base = os.environ['TMS_TEST_FRONTEND']
    assert base == 'http://frontend:8080', 'Only the isolated test service is allowed'
    with urlopen(base + path, timeout=10) as response:
        return response.read(), response.headers


def test_index_and_manifest_identify_the_same_build():
    raw, headers = fetch('/?app=pytest-fresh-document')
    manifest, _ = fetch('/build.json')
    build = json.loads(manifest)
    assert f'name="tms-build" content="{build["id"]}"' in raw.decode()
    assert headers['Cache-Control'] == 'no-store'
    for filename in build['assets'].values():
        assert f'/{filename}' in raw.decode()
    assert headers['X-Content-Type-Options'] == 'nosniff'


@pytest.mark.parametrize('asset,mime', [('main.js', 'javascript'), ('styles.css', 'text/css'), ('material.css', 'text/css')])
def test_assets_have_matching_content_fingerprints(asset, mime):
    manifest, _ = fetch('/build.json')
    filename = json.loads(manifest)['assets'][asset]
    raw, headers = fetch('/' + filename)
    digest = hashlib.sha256(raw).hexdigest()[:16]
    assert f'.{digest}.' in filename
    assert mime in headers['Content-Type']
    assert len(raw) > 100


def test_full_navigation_keeps_current_bootstrap():
    root, _ = fetch('/')
    fresh, _ = fetch('/?app=force-full-navigation')
    assert root == fresh
