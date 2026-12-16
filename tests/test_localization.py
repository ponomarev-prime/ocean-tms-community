"""Presentation changes must preserve data, report escaping and wire identity."""
import ast
import copy
import json
from io import StringIO
from pathlib import Path
import re

import pytest

from tms.presentation import branding, catalog, msg, SUPPORTED_LOCALES


def test_catalog_has_no_duplicate_keys_or_empty_messages():
    from tms import presentation
    def unique(pairs):
        result={}
        for key,value in pairs:
            assert key not in result, key
            result[key]=value
        return result
    loaded=json.loads((presentation._ROOT/'ru.json').read_text(encoding='utf-8'),object_pairs_hook=unique)
    assert loaded==catalog()
    assert all(isinstance(v,str) and v.strip() for v in loaded.values())
    assert SUPPORTED_LOCALES==('ru',)


def test_brand_and_fallback_never_treat_locale_as_a_file_path():
    assert branding()=={'name':'Ocean','suffix':'TMS','mark':'O','fullName':'Ocean TMS'}
    for language in ('en','../../secret','ru-RU',None):
        assert catalog(language)==catalog('ru')


@pytest.mark.parametrize('value',['<script>alert(1)</script>','{brand}','Текст 🐳','',None,0])
def test_interpolation_preserves_literal_user_content(value):
    key=next(k for k,v in catalog().items() if v=='Кейс: {p0} / {p1}')
    expected='' if value is None else str(value)
    assert msg(key,p0=value,p1=value)=='Кейс: '+expected+' / '+expected


def test_missing_key_or_argument_is_a_configuration_error():
    with pytest.raises(KeyError):msg('missing.key')
    key=next(k for k,v in catalog().items() if v=='Кейс: {p0} / {p1}')
    with pytest.raises(KeyError):msg(key,p0='one')


def test_server_catalog_calls_have_all_named_arguments_and_no_inline_russian():
    from tms import presentation
    root=Path(presentation.__file__).parent
    checked=0
    for path in root.glob('*.py'):
        if path.name == 'tests.py':continue
        tree=ast.parse(path.read_text(encoding='utf-8'))
        docstrings=set()
        for n in ast.walk(tree):
            if isinstance(n,(ast.Module,ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)) and n.body and isinstance(n.body[0],ast.Expr):
                docstrings.add(id(n.body[0].value))
        for n in ast.walk(tree):
            if isinstance(n,ast.Constant) and isinstance(n.value,str) and id(n) not in docstrings:
                assert not re.search('[А-Яа-яЁё]',n.value),(path.name,n.lineno)
            if not isinstance(n,ast.Call) or not isinstance(n.func,ast.Name) or n.func.id!='msg':continue
            if not n.args or not isinstance(n.args[0],ast.Constant):continue
            key=n.args[0].value
            required=set(re.findall(r'\{([a-zA-Z][a-zA-Z0-9_]*)\}',catalog()[key]))-{'brand','brandName'}
            assert required<={k.arg for k in n.keywords},(path.name,n.lineno,key,required)
            checked+=1
    assert checked>500


def test_ocean_report_and_template_escape_values_and_preserve_historical_snapshot(world,execution):
    from django.template import Context,Template
    from tms.html_reports import write_html_report
    from tms.models import Execution,ExportJob
    ex=Execution.objects.get(pk=execution['id'])
    ex.snapshot['description']='Atlas user-owned historical description <script>stored</script>'
    ex.save()
    snapshot=copy.deepcopy(ex.snapshot)
    job=ExportJob.objects.create(project=world.project,author=world.users['owner'],format='html',options={'run':str(ex.run_id)})
    out=StringIO();write_html_report(job,out);report=out.getvalue()
    assert 'К прогону в Ocean TMS' in report
    assert 'Открыть попытку в Ocean TMS' in report
    assert 'Зарегистрирован в Ocean TMS' in report
    assert 'Atlas user-owned historical description &lt;script&gt;stored&lt;/script&gt;' in report
    ex.refresh_from_db();assert ex.snapshot==snapshot
    key=next(k for k,v in catalog().items() if v=='Кейс: {p0} / {p1}')
    rendered=Template('{% load ocean_i18n %}{% msg key p0=value p1=value %}').render(Context({'key':key,'value':'<img src=x>'}))
    assert '<img' not in rendered and '&lt;img src=x&gt;' in rendered


def test_legacy_sharing_contract_keeps_its_wire_identity(world,scenario):
    from tms.models import CaseVersion
    from tms.sharing import case_document
    version=CaseVersion.objects.get(pk=scenario['id'])
    document=case_document(version)
    assert document['format']=='atlas.case'
    assert document['case']['payload']==version.payload
