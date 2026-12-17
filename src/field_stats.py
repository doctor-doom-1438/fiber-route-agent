"""Field accuracy on non-clarification targets and confusion matrices."""
import json,csv,sys
from pathlib import Path
root=Path(__file__).resolve().parents[1]
actions=['plan','audit','fail','clarify']
def main(base,out):
    out.mkdir(exist_ok=True,parents=True)
    matrix=[['split','stage','gold',*actions]]
    fields=[['split','stage','field','correct','count','rate']]
    pairs=[['split','id','action','keyword','raw','validated','strict','run_id','token_count','elapsed_ms']]
    strict={r['id']:r['strict_match'] for r in json.loads((base/'holdout/strict.json').read_text('utf8'))['records']}
    for part in ('agent','regression','holdout'):
        rows=[json.loads(line) for line in (base/part/'runs.jsonl').read_text('utf8').splitlines()]
        for r in rows:
            run=r['run']
            pairs.append([part,r['id'],r['expected']['action'],r['literal_match'],r['model_match'],r['intent_match'],strict.get(r['id'],''),run['run_id'],run['usage']['total_tokens'],run['elapsed_ms']])
        for stage in ('raw_intent','intent'):
            for a in actions:
                counts=[sum(x['expected']['action']==a and x['run'][stage]['action']==b for x in rows) for b in actions]
                matrix.append([part,stage,a,*counts])
            for key in ('action','src','dst','bw','limit','risk'):
                valid=[x for x in rows if key=='action' or x['expected']['action']!='clarify']
                ok=sum(x['expected'][key]==x['run'][stage][key] for x in valid)
                fields.append([part,stage,key,ok,len(valid),round(ok/len(valid),6)])
    for filename,table in [('confusion.csv',matrix),('fields.csv',fields),('cases.csv',pairs)]:
        with (out/filename).open('w',encoding='utf-8-sig',newline='') as f:csv.writer(f).writerows(table)
if __name__=='__main__':main(root/'experiments',Path(sys.argv[1]) if len(sys.argv)>1 else root/'_work'/'stats')
