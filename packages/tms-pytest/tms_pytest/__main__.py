"""Recover journals after pytest timeout, without converting interrupted items to PASS."""
import argparse,json,pathlib,os
from .plugin import write_bundle
p=argparse.ArgumentParser();p.add_argument('directory');p.add_argument('--run-id',required=True);args=p.parse_args()
directory=pathlib.Path(args.directory);records=[];plan=[]
for path in directory.glob('collection-*.json'):
    for item in json.loads(path.read_text()):
        if item not in plan:plan.append(item)
for path in directory.glob('*.json'):
    record=json.loads(path.read_text())
    if not isinstance(record,dict) or not record.get('automation_id'):continue
    if not any(x.get('phase')=='teardown' for x in record.get('phases',[])):record['status']='blocked';record['interrupted']=True
    records.append(record)
write_bundle(directory,records,{'id':args.run_id,'name':'Recovered pytest journals','planned':plan,'exit_code':124},'tms-recovered.zip')
print('Recovered bundle written; incomplete execution remains explicit.')
