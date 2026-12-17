"""Minimum-total-latency variant of the frozen routing engine (stdlib only).

The feasible set, response schema, fault replay and failure taxonomy are the
same as engine.plan. Only the pair objective changes, in this exact order:
  (total latency, maximum latency, total hops, canonical first/second edge IDs).
No change is made to engine.py or its published benchmark.
"""
import argparse
import itertools
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine


def _path_order(path):
    return (path["latency_ms"], path["hops"], tuple(path["edge_ids"]), tuple(path["nodes"]))


def plan(topology, source, target, bandwidth_mbps, max_latency_ms,
         strategy="srlg_disjoint", failed_srlgs=None):
    """Drop-in variant of engine.plan with objective_mode='min_sum'.

We intentionally reuse the frozen engine's validation and feasibility pass;
successful requests are reoptimized over the same complete simple-path set.
This small-network adapter prioritizes protocol consistency over avoiding a
second search. Endpoint/path ordering remains canonical, with shorter first.
"""
    result = engine.plan(topology, source, target, bandwidth_mbps,
                         max_latency_ms, strategy, failed_srlgs)
    result["objective_mode"] = "min_sum"
    if result["status"] != "ok":
        return result
    paths = engine.enumerate_paths(topology, source, target, bandwidth_mbps,
                                   max_latency_ms, failed_srlgs or ())
    edge_sets = [set(p["edge_ids"]) for p in paths]
    risk_sets = [set(p["srlgs"]) for p in paths]
    best_key, selected = None, None
    for i, j in itertools.combinations(range(len(paths)), 2):
        if strategy != "shortest_two" and edge_sets[i] & edge_sets[j]:
            continue
        if strategy == "srlg_disjoint" and risk_sets[i] & risk_sets[j]:
            continue
        a, b = sorted((paths[i], paths[j]), key=_path_order)
        key = (round(a["latency_ms"] + b["latency_ms"], 9),
               max(a["latency_ms"], b["latency_ms"]),
               a["hops"] + b["hops"], tuple(a["edge_ids"]), tuple(b["edge_ids"]))
        if best_key is None or key < best_key:
            best_key, selected = key, [a, b]
    if selected is None:
        raise RuntimeError("Frozen engine and min-sum adapter disagree about feasibility")
    audit = engine.audit_routes(topology, selected, bandwidth_mbps, max_latency_ms)
    result.update(paths=selected, audit=audit, fault_replay=audit["fault_replay"],
                  message="已找到满足该策略约束的最小总时延路径对",
                  objective={"max_latency_ms": best_key[1], "total_latency_ms": best_key[0],
                             "total_hops": best_key[2]})
    result["diagnostics"].update(shared_edge_ids=audit["shared_edge_ids"],
                                 shared_srlgs=audit["shared_srlgs"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topology")
    parser.add_argument("--source", default="A")
    parser.add_argument("--target", default="H")
    parser.add_argument("--bandwidth", type=float, default=1000)
    parser.add_argument("--latency", type=float, default=10)
    parser.add_argument("--strategy", choices=engine.STRATEGIES, default="srlg_disjoint")
    parser.add_argument("--failed-srlg", action="append", default=[])
    args = parser.parse_args()
    result = plan(engine.load_topology(args.topology), args.source, args.target,
                  args.bandwidth, args.latency, args.strategy, args.failed_srlg)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
