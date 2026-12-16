"""Shared presentation catalog. Wire IDs and stored user content are not translated."""
import json
from functools import lru_cache
from pathlib import Path
import re

_BUNDLED=Path(__file__).with_name('locales')
_SOURCE=Path(__file__).resolve().parents[2]/'frontend/src/i18n'
_ROOT=_BUNDLED if _BUNDLED.is_dir() else _SOURCE
SUPPORTED_LOCALES=('ru',)

@lru_cache
def catalog(locale='ru'):
    # Only reviewed and shipped locales may be selected; never construct a path
    # from arbitrary client input. English is intentionally not advertised yet.
    language=locale if locale in SUPPORTED_LOCALES else 'ru'
    return json.loads((_ROOT/(language+'.json')).read_text(encoding='utf-8'))

@lru_cache
def branding():
    identity=json.loads((_ROOT/'brand.json').read_text(encoding='utf-8'))
    return {**identity,'fullName':identity['name']+' '+identity['suffix']}

def msg(key, *, locale='ru', **params):
    pattern=catalog(locale)[key]
    brand=branding()
    values={'brand':brand['fullName'],'brandName':brand['name'],**params}
    def replace(match):
        value=values[match[1]]
        return '' if value is None else str(value)
    return re.sub(r'\{([a-zA-Z][a-zA-Z0-9_]*)\}',replace,pattern)
