"""Recompute the network study and rescore the archived responses without a model."""
from pathlib import Path
import hashlib,json,shutil,subprocess,sys,os,datetime
src=Path(__file__).resolve().parent
root=src.parent
observed=root/'experiments'
work=root/'_work'/'verify'/datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
work.mkdir(parents=True)
for k in ('TMP','TEMP','TMPDIR','XDG_CACHE_HOME'):os.environ[k]=str(work)
sys.path.insert(0,str(src))
def read(p):return json.loads(p.read_text('utf-8-sig'))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def check(ok,note):
    if not ok:raise RuntimeError('不一致：'+note)
    print('通过  '+note,flush=True)
def call(name,*args):
    with (work/(name+'.log')).open('w',encoding='utf8') as log:
        subprocess.run([sys.executable,'-B','-X','utf8',str(src/name),*map(str,args)],
             stdout=log,stderr=subprocess.STDOUT,check=True,cwd=work)
def main():
    print('重新计算网络实验并复评保存的模型输出。本次不启动大模型。',flush=True)
    for part in ['network/manifest','total_cost/summary','holdout/summary','regression/summary','agent/summary']:
        original=read(observed/(part+'.json'))
        directory=observed/'agent/snapshot' if part=='agent/summary' else src
        hashes=original.get('source_hash',original.get('source_sha256',{}))
        check(hashes and all(sha(directory/f)==v for f,v in hashes.items()),part+' 源码指纹')
        if 'samples_sha256' in original:
            f='holdout.json' if part=='holdout/summary' else 'intents.json'
            check(sha(directory/'evaluation'/f)==original['samples_sha256'],part+' 题集指纹')
    call('bench_network.py','--output',work/'network')
    r=read(work/'network/summary.json')
    key=lambda t:[(p['strategy'],p['delivered'],p['fully_protected'],p['relevant_replays_passed']) for p in t['policies']]
    check(key(r)==key(read(observed/'network/summary.json')),'700 条请求、3 种策略的交付与保护计数')
    check(r['verification']=={'independent_permutation_oracle_comparisons':2100,'oracle_mismatches':0,'independent_fault_cases':14448,'fault_mismatches':0},'2 100 次独立穷举核对和 14 448 次故障核对')
    inv='network/inventory_sensitivity/summary.json'
    check(read(work/inv)==read(observed/inv),'6 组物理台账对照')
    call('test_total_cost.py','--output',work/'total_cost')
    check(read(work/'total_cost/summary.json')['all_tests_passed'],'总时延目标适配器')
    out=work/'holdout';out.mkdir()
    shutil.copyfile(observed/'holdout/runs.jsonl',out/'runs.jsonl')
    call('score_holdout.py',out)
    a=read(out/'strict.json')
    check(a==read(observed/'holdout/strict.json') and a['strict_correct']==20,'留出集严格评分为 20/24')
    print('输出目录',work)
if __name__=='__main__':main()
