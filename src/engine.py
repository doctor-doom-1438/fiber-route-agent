"""Exact, deterministic single-demand protected routing; Python 3.9 stdlib only.

All simple paths are enumerated after bandwidth and latency filtering. Joint
policies minimize (maximum latency, total latency, total hops), with a stable
edge-ID tie break. No node-disjointness, multi-demand reservation, restoration
time, random failure probability, or physical-distance model is assumed.
"""
import argparse
import json
import math
from itertools import combinations
from pathlib import Path

STRATEGIES = ("shortest_two", "edge_disjoint", "srlg_disjoint")
EPS = 1e-9
MAX_REQUEST_VALUE = 1_000_000


def _number(value, name, allow_zero=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(name + " 必须是数值")
    if not math.isfinite(value) or value < 0 or (value == 0 and not allow_zero):
        raise ValueError(name + " 必须是有限正数")
    return float(value)


def validate_topology(topology):
    """Reject ambiguous parallel links and malformed/missing risk metadata."""
    if not isinstance(topology, dict):
        raise ValueError("topology 必须是字典")
    nodes, edges, risks = (topology.get(k) for k in ("nodes", "edges", "srlgs"))
    if not isinstance(nodes, list) or not nodes or not isinstance(edges, list):
        raise ValueError("nodes/edges 必须为列表，nodes不可为空")
    if not isinstance(risks, list):
        raise ValueError("srlgs 必须为风险组列表")
    def ids(rows, name):
        values = [r.get("id") if isinstance(r, dict) else None for r in rows]
        if any(not isinstance(x, str) or not x for x in values):
            raise ValueError(name + " ID必须是非空字符串")
        if len(set(values)) != len(values):
            raise ValueError(name + " ID重复")
        return set(values)
    node_ids, risk_ids = ids(nodes, "节点"), ids(risks, "风险组")
    ids(edges, "链路")
    pairs = set()
    for edge in edges:
        u, v = edge.get("source"), edge.get("target")
        if u not in node_ids or v not in node_ids or u == v:
            raise ValueError("链路端点不存在或为自环")
        key = frozenset((u, v))
        if key in pairs:
            raise ValueError("当前实现不接受平行物理链路")
        pairs.add(key)
        _number(edge.get("latency_ms"), "链路时延")
        _number(edge.get("bandwidth_mbps"), "链路带宽", allow_zero=True)
        groups = edge.get("srlgs")
        if not isinstance(groups, list) or not groups or any(not isinstance(r, str) for r in groups):
            raise ValueError("每条链路必须声明至少一个SRLG")
        if len(set(groups)) != len(groups) or not set(groups) <= risk_ids:
            raise ValueError("链路含重复或未定义SRLG")
    return topology


def load_topology(path=None):
    path = Path(path) if path is not None else Path(__file__).with_name("topology.json")
    return validate_topology(json.loads(path.read_text(encoding="utf-8-sig")))


def _path_key(path):
    return (path["latency_ms"], path["hops"], tuple(path["edge_ids"]), tuple(path["nodes"]))


def _path(nodes, edges):
    return {"nodes": list(nodes), "edge_ids": [e["id"] for e in edges],
            "latency_ms": round(math.fsum(e["latency_ms"] for e in edges), 9),
            "bottleneck_mbps": min(e["bandwidth_mbps"] for e in edges),
            "srlgs": sorted({r for e in edges for r in e["srlgs"]}), "hops": len(edges)}


def _adjacency(topology, bandwidth=0, failed=()):
    adj = {n["id"]: [] for n in topology["nodes"]}
    for e in topology["edges"]:
        if e["bandwidth_mbps"] + EPS < bandwidth or set(e["srlgs"]) & set(failed):
            continue
        adj[e["source"]].append((e["target"], e))
        adj[e["target"]].append((e["source"], e))
    for entries in adj.values():
        entries.sort(key=lambda item: (item[0], item[1]["id"]))
    return adj


def _reachable(adj, source, target):
    pending, seen = [source], {source}
    while pending:
        u = pending.pop()
        if u == target:
            return True
        for v, _ in adj[u]:
            if v not in seen:
                seen.add(v)
                pending.append(v)
    return False


def enumerate_paths(topology, source, target, bandwidth_mbps=0,
                    max_latency_ms=math.inf, failed_srlgs=()):
    """Enumerate simple paths. Caller must validate endpoints/topology first."""
    adj = _adjacency(topology, bandwidth_mbps, failed_srlgs)
    found = []
    def visit(u, nodes, edges, latency):
        if u == target:
            if edges:
                found.append(_path(nodes, edges))
            return
        for v, e in adj[u]:
            new_latency = latency + e["latency_ms"]
            if v not in nodes and new_latency <= max_latency_ms + EPS:
                visit(v, nodes + [v], edges + [e], new_latency)
    visit(source, [source], [], 0.0)
    return sorted(found, key=_path_key)


def _canonical_path(topology, candidate):
    """Recompute path properties from topology, never trust candidate metrics."""
    if not isinstance(candidate, dict):
        raise ValueError("路由应为字典")
    nodes = candidate.get("nodes")
    if not isinstance(nodes, list) or len(nodes) < 2 or any(not isinstance(n, str) for n in nodes):
        raise ValueError("路由nodes应为至少两个节点的列表")
    if len(set(nodes)) != len(nodes):
        raise ValueError("路由不是简单路径")
    lookup = {frozenset((e["source"], e["target"])): e for e in topology["edges"]}
    edges = []
    for u, v in zip(nodes, nodes[1:]):
        edge = lookup.get(frozenset((u, v)))
        if edge is None:
            raise ValueError("路径中不存在物理链路: " + u + "-" + v)
        edges.append(edge)
    computed = _path(nodes, edges)
    if "edge_ids" in candidate and candidate["edge_ids"] != computed["edge_ids"]:
        raise ValueError("路由edge_ids与节点顺序不一致")
    return computed


def simulate_failure(topology, paths, srlg):
    """Replay loss of every physical link in one SRLG; no automatic rerouting."""
    if srlg not in {r["id"] for r in topology["srlgs"]}:
        raise ValueError("未知风险组: " + str(srlg))
    canonical = [_canonical_path(topology, p) for p in paths]
    survives = [srlg not in p["srlgs"] for p in canonical]
    return {"srlg": srlg,
            "failed_edge_ids": sorted(e["id"] for e in topology["edges"] if srlg in e["srlgs"]),
            "route_survives": survives,
            "surviving_routes": [i for i, alive in enumerate(survives) if alive],
            "service_survives": any(survives)}


def replay_failures(topology, paths):
    cases = [simulate_failure(topology, paths, r["id"]) for r in topology["srlgs"]]
    passed = sum(c["service_survives"] for c in cases)
    relevant = [c for c in cases if not all(c["route_survives"])]
    return {"cases": cases, "passed": passed, "total": len(cases),
            "protected_all_srlgs": bool(paths) and passed == len(cases),
            "relevant_passed": sum(c["service_survives"] for c in relevant),
            "relevant_total": len(relevant)}


def audit_routes(topology, paths, bandwidth_mbps, max_latency_ms):
    """Independent-of-claimed-fields physical validation of exactly two routes."""
    validate_topology(topology)
    bandwidth = _number(bandwidth_mbps, "请求带宽")
    latency = _number(max_latency_ms, "时延上限")
    if not isinstance(paths, list):
        raise ValueError("paths必须为列表")
    records, canonical = [], []
    for i, candidate in enumerate(paths):
        errors = []
        try:
            actual = _canonical_path(topology, candidate)
            canonical.append(actual)
            if actual["bottleneck_mbps"] + EPS < bandwidth:
                errors.append("bandwidth_exceeded")
            if actual["latency_ms"] > latency + EPS:
                errors.append("latency_exceeded")
        except ValueError as error:
            actual = None
            errors.append(str(error))
        records.append({"route_index": i, "valid": not errors, "errors": errors, "computed": actual})
    same_endpoints = len(canonical) == 2 and (canonical[0]["nodes"][0], canonical[0]["nodes"][-1]) == (canonical[1]["nodes"][0], canonical[1]["nodes"][-1])
    shared_edges = sorted(set(canonical[0]["edge_ids"]) & set(canonical[1]["edge_ids"])) if len(canonical) == 2 else []
    shared_srlgs = sorted(set(canonical[0]["srlgs"]) & set(canonical[1]["srlgs"])) if len(canonical) == 2 else []
    pair_valid = len(paths) == 2 and all(r["valid"] for r in records) and same_endpoints
    return {"routes": records, "constraints_ok": bool(pair_valid), "same_endpoints": bool(same_endpoints),
            "shared_edge_ids": shared_edges, "shared_srlgs": shared_srlgs,
            "edge_disjoint": bool(pair_valid and not shared_edges),
            "srlg_disjoint": bool(pair_valid and not shared_srlgs),
            "fault_replay": replay_failures(topology, canonical) if pair_valid else None}


def _objective(a, b):
    a, b = sorted((a, b), key=_path_key)
    return (max(a["latency_ms"], b["latency_ms"]),
            round(a["latency_ms"] + b["latency_ms"], 9), a["hops"] + b["hops"],
            tuple(a["edge_ids"]), tuple(b["edge_ids"]))


def plan(topology, source, target, bandwidth_mbps, max_latency_ms,
         strategy="srlg_disjoint", failed_srlgs=None):
    """Return JSON-ready structured success/failure; topology errors raise ValueError."""
    validate_topology(topology)
    request = {"source": source, "target": target, "bandwidth_mbps": bandwidth_mbps,
               "max_latency_ms": max_latency_ms, "failed_srlgs": failed_srlgs if failed_srlgs is not None else []}
    result = {"status": "infeasible", "failure_code": None, "message": "", "request": request,
              "strategy": strategy, "paths": [], "objective": None, "diagnostics": {}, "fault_replay": None}
    try:
        node_ids = {n["id"] for n in topology["nodes"]}
        if not isinstance(source, str) or not isinstance(target, str) or source not in node_ids or target not in node_ids:
            raise ValueError("起点和终点必须为拓扑中的合法节点")
        if source == target:
            raise ValueError("起点与终点不能相同")
        bandwidth = _number(bandwidth_mbps, "请求带宽")
        latency = _number(max_latency_ms, "时延上限")
        if max(bandwidth, latency) > MAX_REQUEST_VALUE:
            raise ValueError("请求数值超出支持范围(0,1000000]")
        if strategy not in STRATEGIES:
            raise ValueError("未知选路策略")
        if failed_srlgs is not None and (not isinstance(failed_srlgs, (list, tuple)) or any(not isinstance(r, str) for r in failed_srlgs)):
            raise ValueError("failed_srlgs必须为风险ID列表")
        if not set(failed_srlgs or []) <= {r["id"] for r in topology["srlgs"]}:
            raise ValueError("存在未知故障风险组")
    except (ValueError, TypeError) as error:
        result.update(status="invalid_request", failure_code="invalid_request", message=str(error))
        return result
    failed = set(failed_srlgs or [])
    topological = _reachable(_adjacency(topology, failed=failed), source, target)
    capacity = _reachable(_adjacency(topology, bandwidth, failed), source, target)
    paths = enumerate_paths(topology, source, target, bandwidth, latency, failed) if capacity else []
    diagnostics = result["diagnostics"]
    diagnostics.update(topologically_connected=topological, bandwidth_connected=capacity,
                       feasible_path_count=len(paths), feasible_pair_count=0)
    def fail(code, message):
        result.update(failure_code=code, message=message)
        return result
    if not topological:
        return fail("no_topological_path", "故障后的物理拓扑不连通")
    if not capacity:
        return fail("bandwidth_infeasible", "不存在满足请求带宽的路径")
    if not paths:
        return fail("latency_infeasible", "存在足够带宽的路径，但均超过单程时延上限")
    if len(paths) < 2:
        return fail("insufficient_distinct_paths", "仅有一条满足带宽和时延的简单路径")
    edge_sets = [set(p["edge_ids"]) for p in paths]
    risk_sets = [set(p["srlgs"]) for p in paths]
    best, best_key, edge_pairs = None, None, 0
    for i, j in combinations(range(len(paths)), 2):
        separated = not edge_sets[i] & edge_sets[j]
        edge_pairs += int(separated)
        permitted = strategy == "shortest_two" or (separated and (strategy == "edge_disjoint" or not risk_sets[i] & risk_sets[j]))
        if permitted:
            diagnostics["feasible_pair_count"] += 1
            key = _objective(paths[i], paths[j])
            if best_key is None or key < best_key:
                best, best_key = (paths[i], paths[j]), key
    diagnostics["edge_disjoint_pair_count"] = edge_pairs
    if best is None:
        if not edge_pairs:
            return fail("no_edge_disjoint_pair", "可行路径无法组成物理链路不相交的双路由")
        return fail("no_srlg_disjoint_pair", "存在链路不交双路由，但所有候选对仍有共管道风险")
    selected = sorted(best, key=_path_key)
    inspection = audit_routes(topology, selected, bandwidth, latency)
    result.update(status="ok", message="已找到满足该策略约束的最优路径对", paths=selected,
                  objective={"max_latency_ms": best_key[0], "total_latency_ms": best_key[1], "total_hops": best_key[2]},
                  audit=inspection, fault_replay=inspection["fault_replay"])
    diagnostics.update(shared_edge_ids=inspection["shared_edge_ids"], shared_srlgs=inspection["shared_srlgs"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topology")
    parser.add_argument("--source", default="A")
    parser.add_argument("--target", default="H")
    parser.add_argument("--bandwidth", type=float, default=1000)
    parser.add_argument("--latency", type=float, default=10)
    parser.add_argument("--strategy", choices=STRATEGIES, default="srlg_disjoint")
    parser.add_argument("--failed-srlg", action="append", default=[])
    args = parser.parse_args()
    print(json.dumps(plan(load_topology(args.topology), args.source, args.target,
                          args.bandwidth, args.latency, args.strategy, args.failed_srlg), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
