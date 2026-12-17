"""Post-score recorded results against independent objective labels. No inference."""
from pathlib import Path
import json,sys
root=Path(__file__).resolve().parent
sys.path.insert(0,str(root))
import engine,total_cost
def matches(gold, pred):
    if gold['action'] != pred.get('action'):
        return False
    return gold['action'] == 'clarify' or all(gold[k] == pred.get(k) for k in ('src','dst','bw','limit','risk'))

def score(folder):
    truth=json.loads((root/'evaluation'/'holdout.json').read_text('utf-8-sig'))
    entries=[json.loads(s) for s in (folder/'runs.jsonl').read_text('utf-8').splitlines()]
    assert [r['id'] for r in entries]==[t['id'] for t in truth]
    topology=engine.load_topology()
    rows=[]
    for r,t in zip(entries,truth):
        assert t['query']==r['query'] and r['expected']==t['expected']
        out=r['run'];gold=t['expected'];pred=out['intent']
        intent_ok=matches(gold,pred)
        actual=pred.get('objective_mode','min_max') if pred['action']=='audit' else None
        expected=t.get('audit_objective')
        if gold['action']=='clarify':
            result_ok=out['status']=='clarify' and out['result'] is None
        else:
            solve=total_cost.plan if expected=='min_sum' else engine.plan
            strategy='edge_disjoint' if gold['action']=='audit' else 'srlg_disjoint'
            ref=solve(topology,gold['src'],gold['dst'],gold['bw'],gold['limit'],strategy)
            result_ok=out['result'] is not None and all(out['result'][k]==ref[k] for k in ('status','strategy','paths','failure_code'))
            if result_ok and ref['status']=='ok' and gold['action']=='fail':
                result_ok=out['result']['selected_failure']==engine.simulate_failure(topology,ref['paths'],gold['risk'])
        rows.append(dict(id=t['id'],action=gold['action'],intent_match=intent_ok,gold_objective=expected,
            selected_objective=actual,result_match=result_ok,strict_match=intent_ok and expected==actual and result_ok))
    report=dict(n=len(rows),strict_correct=sum(x['strict_match'] for x in rows),failed=[x['id'] for x in rows if not x['strict_match']],
       definition='Six-field match, objective when specified by independent labels, and corresponding result. Clarifications require no solver output.',records=rows)
    print(report['strict_correct'],report['n'],report['failed'])
    (folder/'strict.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf-8')
if __name__=='__main__':
    score(Path(sys.argv[1]) if len(sys.argv)>1 else root/'results'/'agent')

