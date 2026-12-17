"""Score one fixed test set; no prompt editing or retries during a run."""
from pathlib import Path
import argparse,collections,hashlib,json,math,os,statistics,sys,time
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
import agent
import understand as nlu
from engine import plan,simulate_failure
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def pct(ok,n):return round(100*ok/n,2) if n else None
def match(gold,got):
    if gold["action"]!=got.get("action"):return False
    if gold["action"]=="clarify":return True
    return all(gold.get(k)==got.get(k) for k in ("src","dst","bw","limit","risk"))
def simple(q):
    """Deliberately narrow literal baseline, using the same unit and entity matcher."""
    n,r,b,t=nlu.evidence(q)
    if len(n)!=2 or len(b)!=1 or len(t)!=1:return {"action":"clarify"}
    a="fail" if any(s in q for s in ["故障","中断","断开","失效"]) else "audit" if any(s in q for s in ["审计","检查","核查","核对","共管道","审核"]) else "plan"
    return nlu.validate(dict(action=a,src=n[0],dst=n[1]),q,agent.RISKS)[0]
def verify(gold,o):
    if not match(gold,o["intent"]):return False
    if gold["action"]=="clarify":return o["status"]=="clarify" and not o["result"]
    s="edge_disjoint" if gold["action"]=="audit" else "srlg_disjoint"
    fn=plan
    if gold["action"]=="audit" and any(w in o["query"] for w in ("总时延","时延之和","合计时延","总延迟","时延总和")):
        from total_cost import plan as fn
    ref=fn(agent.TOPO,gold["src"],gold["dst"],gold["bw"],gold["limit"],s)
    z=o["result"]
    if z["status"]!=ref["status"] or z["strategy"]!=s or z["paths"]!=ref["paths"] or z["failure_code"]!=ref["failure_code"]:return False
    if gold["action"]=="fail" and ref["status"]=="ok":
        return z["selected_failure"]==simulate_failure(agent.TOPO,ref["paths"],gold["risk"])
    return True
def evaluate(cases,out):
    out.mkdir(exist_ok=True,parents=True)
    raw=json.loads(cases.read_text(encoding="utf-8-sig"))
    records=[]
    if not nlu.ready():raise RuntimeError("先启动 llama.cpp 服务，默认 127.0.0.1:18791")
    with (out/"runs.jsonl").open("w",encoding="utf-8") as f:
        for row in raw:
            g=row["expected"];q=row["query"];o=agent.run(query=q,record=False)
            marks={"literal_match":match(g,simple(q)),"model_match":match(g,o["raw_intent"]),
                   "action_match":g["action"]==o["intent"]["action"],"intent_match":match(g,o["intent"]),"flow_match":verify(g,o)}
            rec=dict(**row,**marks,run=o)
            records.append(rec);f.write(json.dumps(rec,ensure_ascii=False)+"\n");f.flush()
            print(row["id"],marks["flow_match"],o["elapsed_ms"],flush=True)
    def summary(rows):
        n=len(rows); a={"n":n}
        for k in ["literal_match","model_match","action_match","intent_match","flow_match"]:
            ok=sum(r[k] for r in rows);a[k]=ok;a[k+"_pct"]=pct(ok,n)
        return a
    times=sorted(r["run"]["elapsed_ms"] for r in records)
    stats={"scope":"单次固定中文指令集。流程一致性用金标参数直调同一求解器，独立网络求解验证另见 network。",
           "model":nlu.MODEL,"temperature":0,"seed":42,"max_tokens":110,
           "samples_sha256":sha(cases),"prompt_sha256":hashlib.sha256(nlu.POLICY.encode()).hexdigest(),
           "source_hash":{f:sha(ROOT/f) for f in ("agent.py","engine.py","understand.py","bench_agent.py","topology.json","total_cost.py")},
           "total":summary(records),"by_action":{a:summary([r for r in records if r["expected"]["action"]==a]) for a in agent.ROLES},
           "latency_ms":{"min":times[0],"median":round(statistics.median(times),2),"p95_nearest_rank":times[math.ceil(.95*len(times))-1],"max":times[-1]},
           "usage":{k:sum(r["run"]["usage"][k] for r in records) for k in agent.EMPTY},
           "failed":[r["id"] for r in records if not r["flow_match"]],
           "unsafe_dispatch_on_clarify":[r["id"] for r in records if r["expected"]["action"]=="clarify" and r["run"]["status"]!="clarify"]}
    (out/"summary.json").write_text(json.dumps(stats,ensure_ascii=False,indent=2),"utf8")
    print(json.dumps(stats,ensure_ascii=False,indent=2))
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--out",type=Path,default=ROOT/"results"/"agent")
    p.add_argument("--set",choices=["intents","holdout"],default="holdout");a=p.parse_args()
    evaluate(ROOT/"evaluation"/(a.set+".json"),a.out)

