"""Exercise the existing plugin through a separate isolated pytest process."""
import json
import os
import subprocess
import sys


def collect(tmp_path, code):
    root=tmp_path/'repo';suite=root/'Atlas';suite.mkdir(parents=True)
    (suite/'test_sample.py').write_text(code,encoding='utf-8')
    output=tmp_path/'catalog.json'
    env={**os.environ,'CI_COMMIT_SHA':'a'*40,'CI_COMMIT_REF_NAME':'dev','PYTEST_DISABLE_PLUGIN_AUTOLOAD':'1'}
    result=subprocess.run([sys.executable,'-m','pytest','-p','tms_pytest.plugin','--collect-only','--atlas-catalog',str(output),
        '--rootdir',str(suite),'--atlas-repository-root',str(root),'--atlas-complete-catalog','--atlas-profile','nightly',str(suite)],cwd=root,env=env,capture_output=True,text=True,timeout=30)
    return result, json.loads(output.read_text()) if output.exists() else None


def test_catalog_parameters_are_one_card_with_docstring(tmp_path):
    result,data=collect(tmp_path,'import pytest\n@pytest.mark.tms("stable")\n@pytest.mark.parametrize("value", [1,2])\ndef test_values(value):\n    """Two inputs, one scenario."""\n    assert value\n')
    assert result.returncode==0,result.stdout+result.stderr
    assert data['complete'] and data['commit']=='a'*40 and data['profile']=='nightly'
    assert len(data['tests'])==1
    item=data['tests'][0]
    assert item['automation_id']=='stable' and item['path']=='Atlas/test_sample.py'
    assert item['description']=='Two inputs, one scenario.' and len(item['parameters'])==2


def test_catalog_duplicate_ids_fail_instead_of_merging_tests(tmp_path):
    result,data=collect(tmp_path,'import pytest\n@pytest.mark.tms("same")\ndef test_one(): pass\n@pytest.mark.tms("same")\ndef test_two(): pass\n')
    assert result.returncode!=0
    assert data is None and 'duplicate automation_id' in result.stdout+result.stderr


def test_catalog_legacy_id_uses_repository_root_not_pytest_rootdir(tmp_path):
    result,data=collect(tmp_path,'import pytest\n@pytest.mark.parametrize("value", [1,2])\ndef test_values(value): assert value\n')
    assert result.returncode==0,result.stdout+result.stderr
    assert len(data['tests'])==1
    assert data['tests'][0]['automation_id']=='Atlas/test_sample.py::test_values'
    assert data['tests'][0]['nodeid']=='test_sample.py::test_values'
