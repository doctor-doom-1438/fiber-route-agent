"""纤路 | campus fiber planning agent. No external network calls by default."""
from pathlib import Path
from datetime import datetime, timezone
import json,math,os,threading,time,uuid
import engine
import understand as nlu

ROOT=Path(__file__).resolve().parent
TOPO=engine.load_topology()
RISKS=[x["id"] for x in TOPO["srlgs"]]
LOG_DIR=Path(os.getenv("FIBER_LOG_DIR",str(ROOT/"logs")))
LOCK=threading.Lock()
ROLES={"plan":"规划异管道主备路由","audit":"核查链路分离基线","fail":"推演单管道中断","clarify":"澄清需求"}
EMPTY={"prompt_tokens":0,"completion_tokens":0,"total_tokens":0}

def check_manual(d):
    if not isinstance(d,dict): raise ValueError("请求必须包含结构化参数。")
    v={k:d.get(k) for k in ("src","dst","bw","limit","risk")}
    v["action"]=d.get("action","plan")
    if v["action"]=="audit" and d.get("objective_mode")=="min_sum":v["objective_mode"]="min_sum"
    if v["action"] not in ("plan","audit","fail"): raise ValueError("未定义的工具。")
    if any(str(v[k]) not in nlu.NAMES for k in ("src","dst")) or v["src"]==v["dst"]:
        raise ValueError("请选择两个不同的拓扑节点。")
    if v["action"]=="fail" and v["risk"] not in RISKS: raise ValueError("请选择有效的管道。")
    if v["action"]!="fail": v["risk"]=None
    for k in ("bw","limit"):
        if isinstance(v[k],bool) or not isinstance(v[k],(int,float)) or not 0<v[k]<=(1000000 if k=="bw" else 10000):
            raise ValueError("请提供有效的正带宽和单程时延上限。")
    if int(v["bw"])!=v["bw"]: raise ValueError("带宽以正整数 Mbps 输入。")
    if v["limit"]<.001 or round(v["limit"],3)!=v["limit"]:raise ValueError("时延最小为 0.001 ms，最多保留三位小数。")
    v["bw"]=int(v["bw"])
    return v

def execute(intent,trace):
    i=check_manual(intent)
    def invoke(step,fun,detail):
        t=time.perf_counter()
        out=fun()
        trace.append(dict(step=step,ms=round((time.perf_counter()-t)*1000,3),detail=detail(out)))
        return out
    def solve(strategy,limit=None):
        solve_fn=engine.plan
        if i.get("objective_mode")=="min_sum" and limit is None:
            from total_cost import plan as solve_fn
        return solve_fn(TOPO,i["src"],i["dst"],i["bw"],limit if limit is not None else i["limit"],strategy)
    strategies={"shortest_two":"两条最快路径","edge_disjoint":"链路分离","srlg_disjoint":"管道分离"}
    alt={}
    for k,label in strategies.items():
        alt[k]=invoke(label,lambda:solve(k),lambda r: str(r["diagnostics"]["feasible_pair_count"])+" 对可行" if r["status"]=="ok" else r["message"])
    base,safe=alt["edge_disjoint"],alt["srlg_disjoint"]
    active=base if i["action"]=="audit" else safe
    head=f'{i["src"]} 至 {i["dst"]}，{i["bw"]} Mbps，单程上限 {i["limit"]:g} ms。'
    lines=["按两路总时延最小选取方案。"] if i.get("objective_mode")=="min_sum" else []
    if active["status"]!="ok":
        lines.append(active["message"]+"。")
        if active["failure_code"]!="bandwidth_infeasible":
            relaxed=invoke("求解时延下界",lambda:solve(active["strategy"],10000),
                lambda r: (str(r["objective"]["max_latency_ms"])+" ms") if r["status"]=="ok" else "仅放宽时延仍无可行解")
            if relaxed["status"]=="ok":
                lower=relaxed["objective"]["max_latency_ms"]
                lines.append(f"保持带宽不变，单程上限至少需 {lower:g} ms。")
                active["minimum_limit_ms"]=lower
            else: lines.append("仅放宽时延仍不可行，需要调整带宽或增加独立通道。")
        else: lines.append("请降低带宽需求或核实链路可用容量。")
    else:
        p,q=active["paths"]
        common=active["audit"]["shared_srlgs"]
        if i["action"]=="fail":
            event=invoke("单管道故障回放",lambda:engine.simulate_failure(TOPO,active["paths"],i["risk"]),
                lambda e: i["risk"]+" 中断，存活 "+str(len(e["surviving_routes"]))+" 路")
            active["selected_failure"]=event
            survivors="、".join(["主路","备路"][j] for j in event["surviving_routes"])
            lines.append(i["risk"]+" 中断后，"+(survivors+"仍可用。" if survivors else "两路均中断。"))
            control=engine.simulate_failure(TOPO,base["paths"],i["risk"])
            if not control["service_survives"]: lines.append("同一故障会使链路分离基线的两条路径同时中断。")
        elif common:
            lines.append("两路没有共用链路，但共用管道 "+"、".join(common)+"。其中任一管道中断都会导致业务中断。")
            if safe["status"]=="ok": lines.append(f'改用管道分离方案后，较慢一路的时延为 {safe["objective"]["max_latency_ms"]:g} ms。')
            else: lines.append("当前约束下没有管道分离替代方案。")
        else:
            rep=active["fault_replay"]
            lines.append(f'两路无共用管道。逐一断开 {rep["total"]} 个管道组，每次均有路径可用。')
            if i["action"]=="plan" and base["audit"]["shared_srlgs"]:
                extra=active["objective"]["max_latency_ms"]-base["objective"]["max_latency_ms"]
                lines.append(f'较慢一路比链路分离基线增加 {extra:g} ms，消除了 '+"、".join(base["audit"]["shared_srlgs"])+" 的共因中断风险。")
        check=invoke("复核路径与约束",lambda:engine.audit_routes(TOPO,[{"nodes":p["nodes"]},{"nodes":q["nodes"]}],i["bw"],i["limit"]),
              lambda r: "按原拓扑复算时延、瓶颈和管道交集")
        if not check["constraints_ok"] or (active is safe and not check["srlg_disjoint"]):
            raise RuntimeError("独立路径属性复算失败")
    return dict(status="ok",result=active,alternatives=alt,answer=head+"".join(lines))

def run(query=None,manual=None,record=True):
    start=time.perf_counter()
    trace=[]; usage=dict(EMPTY); raw=None
    if manual is None:
        if not isinstance(query,str) or not query.strip() or len(query)>500: raise ValueError("请输入 1 至 500 字的规划或核查需求。")
        raw,usage=nlu.parse_llm(query)
        trace.append(dict(step="本地模型解析",ms=round((time.perf_counter()-start)*1000,2),detail=nlu.MODEL+" · "+ROLES[raw["action"]]))
        t=time.perf_counter()
        intent,reason=nlu.validate(raw,query,RISKS)
        if intent["action"]=="audit" and any(w in query for w in ("总时延","时延之和","合计时延","总延迟","时延总和")):
            intent["objective_mode"]="min_sum"
        changed=[k for k in ("action","bw","limit","risk") if raw.get(k)!=intent.get(k)]
        trace.append(dict(step="核对原文证据",ms=round((time.perf_counter()-t)*1000,3),
             detail=reason or ("按原文绑定 "+", ".join(changed) if changed else "端点、单位与参数一致")))
    else:
        intent=check_manual(manual);reason=""
        trace.append(dict(step="直接输入参数",ms=0,detail="未调用语言模型"))
    result=execute(intent,trace) if not reason else dict(status="clarify",answer=reason,result=None,alternatives={})
    out=dict(ok=True,run_id=uuid.uuid4().hex[:12],time=datetime.now(timezone.utc).isoformat(),query=query,
          mode="manual" if manual is not None else "llm",intent=intent,raw_intent=raw,usage=usage,
          trace=trace,elapsed_ms=round((time.perf_counter()-start)*1000,2),**result)
    if record:
        with LOCK:
            LOG_DIR.mkdir(parents=True,exist_ok=True)
            with (LOG_DIR/"agent.jsonl").open("a",encoding="utf8") as f:
                f.write(json.dumps(out,ensure_ascii=False,separators=(",",":"))+"\n")
    return out

if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("query")
    print(json.dumps(run(p.parse_args().query),ensure_ascii=False,indent=2))

