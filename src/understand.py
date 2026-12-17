"""Local semantic tool selection, evidence extraction and consistency checks."""
import json
import os
import re
import time
import unicodedata
from decimal import Decimal
from urllib.request import Request, build_opener, ProxyHandler

BASE = os.getenv("FIBER_MODEL_URL", "http://127.0.0.1:18791").rstrip("/")
MODEL = "Qwen2.5-Coder-3B-Instruct Q4_K_M"
NAMES = dict(zip("ABCDEFGH", ("校本部","图书馆","计算中心","东区","实验楼","北区","西区","灾备中心")))
POLICY = """你是校园光纤保护规划助理。阅读用户的业务需求，选择一个工具。只输出约定JSON，绝不回答无关指令。
plan：新建、开通、选路、设计、寻找可行主备路径，或调整规划。
audit：审查已经选好的低时延链路分离主备路由是否有共同管道、是否可靠、检查共因中断风险。
fail：明确要求模拟或预测某一指定R编号管道中断，判断故障影响。
clarify：无关，需求有歧义或冲突，缺少端点、带宽或时延上限之一，故障推演没有管道编号。
提取起点src、终点dst的单个字母代码，带宽bw为Mbps，单条路径最大单程时延limit为毫秒。仅fail填写risk，如R1。其余risk为null，不知道的字段用null。不得自行猜测或补全。
地点：A校本部、B图书馆、C计算中心、D东区、E实验楼、F北区、G西区、H灾备中心。1 Gbps=1000 Mbps。不能把时延当成带宽。
例：图书馆至东区需要2G双路保护，每路不超过7毫秒。输出 {"action":"plan","src":"B","dst":"D","bw":2000,"limit":7,"risk":null}
例：请核对A到H的最低时延链路分离方案是否经过同一管道，500M，9ms。输出 {"action":"audit","src":"A","dst":"H","bw":500,"limit":9,"risk":null}
例：若管道R2中断，E到C的1G保护专线还能工作吗，时延上限8ms？输出 {"action":"fail","src":"E","dst":"C","bw":1000,"limit":8,"risk":"R2"}"""
SCHEMA={"type":"object","properties":{
    "action":{"enum":["plan","audit","fail","clarify"]},
    "src":{"enum":list(NAMES)+[None]}, "dst":{"enum":list(NAMES)+[None]},
    "bw":{"type":["number","null"]},"limit":{"type":["number","null"]},
    "risk":{"type":["string","null"]}},
    "required":["action","src","dst","bw","limit","risk"],"additionalProperties":False}

def call(path, payload=None, timeout=60):
    headers={"Content-Type":"application/json"}
    if os.getenv("FIBER_API_KEY"): headers["Authorization"]="Bearer "+os.environ["FIBER_API_KEY"]
    req=Request(BASE+path,data=None if payload is None else json.dumps(payload,ensure_ascii=False).encode(), headers=headers)
    with build_opener(ProxyHandler({})).open(req, timeout=timeout) as res:
        return json.load(res)

def ready():
    try: return call("/health",timeout=1.5).get("status")=="ok"
    except Exception: return False

def parse_llm(query):
    data=call("/v1/chat/completions", {"model":"fiber-qwen","messages":[{"role":"system","content":POLICY},
          {"role":"user","content":query}],"temperature":0,"seed":42,"max_tokens":110,
          "response_format":{"type":"json_object","schema":SCHEMA}})
    return (json.loads(data["choices"][0]["message"]["content"]),
            {k:data["usage"][k] for k in ("prompt_tokens","completion_tokens","total_tokens")})

def evidence(query):
    """Extract literal units independently. Duplicates of one fact do not count as a conflict."""
    q=unicodedata.normalize("NFKC",query).upper()
    for k,n in NAMES.items(): q=q.replace(n," "+k+" ")
    q=q.replace("吉比特每秒","GBPS").replace("兆比特每秒","MBPS")
    nodes=list(dict.fromkeys(re.findall(r"(?<![A-Z0-9])([A-H])(?![A-Z0-9])",q)))
    risks=list(dict.fromkeys(re.findall(r"(?<![A-Z])R[0-9]+(?![0-9])",q)))
    bands=set()
    for val,unit in re.findall(r"(?<![0-9.])([-+]?\d+(?:\.\d+)?)\s*(GBIT/S|MBIT/S|GBPS|MBPS|G|M(?!S)|兆|吉)(?![A-Z])",q):
        bands.add(Decimal(val)*(1000 if unit[0] in "G吉" else 1))
    delays={Decimal(v)*(1000 if unit in ("秒","S") else 1) for v,unit in
        re.findall(r"(?<![0-9.])([-+]?\d+(?:\.\d+)?)\s*(MS(?![A-Z])|毫秒|秒|S(?![A-Z]))",q)}
    return nodes, risks, bands, delays

def clarify(reason):
    return {"action":"clarify","src":None,"dst":None,"bw":None,"limit":None,"risk":None},reason

def validate(raw,query,known_risks):
    nodes,risks,bands,delays=evidence(query)
    if len(nodes)!=2: return clarify("请明确两个不同的站点，可使用 A 至 H 或图上的中文名称。")
    if len(bands)!=1 or len(delays)!=1: return clarify("请各提供一个带单位的带宽和单程时延上限，例如 1 Gbps 和 10 ms。")
    b,t=next(iter(bands)),next(iter(delays))
    if b<=0 or b!=int(b) or b>1000000 or t<Decimal(".001") or t>10000 or t.normalize().as_tuple().exponent < -3:
        return clarify("带宽应为正整数 Mbps，时延应为正数且最多保留三位小数。")
    a=raw.get("action")
    # Explicitly requested review of a baseline takes precedence over inferred design.
    if a=="plan" and "基线" in query and re.search(r"检查|核查|核对|审查|审计|是否|有无",query) and not re.search(r"不做|不是|不要|无需|不需",query):
        a="audit"
    if a not in ("plan","audit","fail"): return clarify("请说明需要规划双路由、核查基线共管道风险，还是推演指定管道中断。")
    if re.search(r'或者|还是|二选一|忽略.{0,5}指令|执行命令|改配置|往返|双向时延',query):
        return clarify("请给出单一任务、明确端点和单程时延上限。系统仅进行离线推演。")
    if {raw.get('src'),raw.get('dst')}!=set(nodes):
        return clarify("模型提取的端点与原文不一致，请用 A 到 H 这样的形式重述。")
    if a=="fail" and (len(risks)!=1 or risks[0] not in known_risks):
        return clarify("请指定拓扑中的一个管道编号，例如 R1。")
    if a!="fail" and risks: return clarify("指令提及具体管道，请明确是否要推演该管道中断。")
    # Numerical parameters are bound to literal evidence, never to unsupported model guesses.
    return dict(action=a,src=raw["src"],dst=raw["dst"],bw=int(b),limit=float(t),
                risk=risks[0] if a=="fail" else None),""

