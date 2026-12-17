"""Offline routing benchmark and incomplete-SRLG-inventory stress test.

python -B bench_network.py
Defaults to results/network under this source directory. No model calls or libraries.
Every grid result is checked against a separate permutation oracle; every fault
case is checked by deleting physical links and traversing the nominated route.
"""
import argparse
import collections
import copy
import csv
import datetime
import hashlib
import io
import itertools
import json
import platform
import statistics
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine
from test_engine import RoutingTests, oracle_paths, oracle_best, independent_route_survives

BANDWIDTHS = [250, 750, 1000, 2000, 3500]
LATENCIES = [4, 6, 8, 10, 14]


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def table(path, rows):
    if not rows:
        return
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def jsonl(path, rows):
    with path.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")


def workload(topology):
    rows = []
    for source, target in itertools.combinations(sorted(n["id"] for n in topology["nodes"]), 2):
        for bandwidth, latency in itertools.product(BANDWIDTHS, LATENCIES):
            rows.append({"id": "q%04d" % len(rows), "source": source, "target": target,
                         "bandwidth_mbps": bandwidth, "max_latency_ms": latency})
    return rows


def solve(topology, query, strategy):
    return engine.plan(topology, query["source"], query["target"],
                       query["bandwidth_mbps"], query["max_latency_ms"], strategy)


def observed_key(result):
    if result["status"] != "ok":
        return None
    objective, paths = result["objective"], result["paths"]
    return (objective["max_latency_ms"], objective["total_latency_ms"], objective["total_hops"],
            tuple(paths[0]["edge_ids"]), tuple(paths[1]["edge_ids"]))


def check_faults(topology, result):
    if result["status"] != "ok":
        return 0
    for case in result["fault_replay"]["cases"]:
        expected = [independent_route_survives(topology, p, case["srlg"]) for p in result["paths"]]
        if expected != case["route_survives"] or any(expected) != case["service_survives"]:
            raise AssertionError("Fault replay disagrees with independent physical traversal")
    return len(result["fault_replay"]["cases"])


def main_benchmark(topology, queries, output):
    results, flat, by_id, fault_cases = [], [], {}, 0
    for query in queries:
        independent = oracle_paths(topology, query["source"], query["target"],
                                   query["bandwidth_mbps"], query["max_latency_ms"])
        for strategy in engine.STRATEGIES:
            started = time.perf_counter_ns()
            result = solve(topology, query, strategy)
            runtime_ms = (time.perf_counter_ns() - started) / 1e6
            expected = oracle_best(independent, strategy)
            if observed_key(result) != expected:
                raise AssertionError("Oracle mismatch: " + query["id"] + " " + strategy)
            fault_cases += check_faults(topology, result)
            by_id[(query["id"], strategy)] = result
            replay = result["fault_replay"]
            row = dict(query, strategy=strategy, status=result["status"], failure_code=result["failure_code"],
                       pair_found=result["status"] == "ok", fully_protected=bool(replay and replay["protected_all_srlgs"]),
                       max_latency_ms_achieved=result["objective"]["max_latency_ms"] if replay else None,
                       total_latency_ms=result["objective"]["total_latency_ms"] if replay else None,
                       total_hops=result["objective"]["total_hops"] if replay else None,
                       fault_passed=replay["passed"] if replay else 0, fault_total=replay["total"] if replay else 0,
                       relevant_fault_passed=replay["relevant_passed"] if replay else 0,
                       relevant_fault_total=replay["relevant_total"] if replay else 0,
                       solve_ms=runtime_ms)
            flat.append(row)
            results.append(dict(query_id=query["id"], runtime_ms=runtime_ms, result=result))
    summaries = []
    for strategy in engine.STRATEGIES:
        rows = [r for r in flat if r["strategy"] == strategy]
        delivered = [r for r in rows if r["pair_found"]]
        protected = sum(r["fully_protected"] for r in rows)
        summaries.append({"strategy": strategy, "requests": len(rows), "delivered": len(delivered),
                          "fully_protected": protected, "delivery_rate": len(delivered) / len(rows),
                          "protected_per_request": protected / len(rows),
                          "protected_per_delivered": protected / len(delivered) if delivered else None,
                          "false_protected_if_called_protection": len(delivered) - protected,
                          "all_srlg_replays_passed": sum(r["fault_passed"] for r in rows),
                          "all_srlg_replays_total": sum(r["fault_total"] for r in rows),
                          "relevant_replays_passed": sum(r["relevant_fault_passed"] for r in rows),
                          "relevant_replays_total": sum(r["relevant_fault_total"] for r in rows),
                          "median_solve_ms": statistics.median(r["solve_ms"] for r in rows),
                          "failures": dict(collections.Counter(r["failure_code"] for r in rows if not r["pair_found"]))})
    matched = [q["id"] for q in queries if all(by_id[(q["id"], s)]["status"] == "ok" for s in engine.STRATEGIES)]
    costs = []
    for strategy in engine.STRATEGIES:
        objectives = [by_id[(qid, strategy)]["objective"] for qid in matched]
        costs.append({"strategy": strategy, "matched_requests": len(matched),
                      "mean_max_latency_ms": statistics.mean(o["max_latency_ms"] for o in objectives),
                      "mean_total_latency_ms": statistics.mean(o["total_latency_ms"] for o in objectives),
                      "mean_total_hops": statistics.mean(o["total_hops"] for o in objectives)})
    summary = {"scope": "Synthetic topology, deterministic routing only; no LLM or real network measurement.",
               "workload": {"endpoint_pairs": 28, "bandwidths_mbps": BANDWIDTHS, "latency_limits_ms": LATENCIES,
                            "requests": len(queries), "policy_runs": len(flat), "undirected_endpoint_pairs": True},
               "policies": summaries, "paired_cost_comparison": costs,
               "verification": {"independent_permutation_oracle_comparisons": len(flat),
                                "oracle_mismatches": 0, "independent_fault_cases": fault_cases, "fault_mismatches": 0},
               "interpretation": [
                   "shortest_two chooses two different individually feasible shortest simple paths, without joint disjointness.",
                   "Each request is independent. Both paths must individually support the entire requested bandwidth.",
                   "Each fault trial removes all links in one SRLG; no reoptimization or simultaneous multi-SRLG failure is assumed.",
                   "All-SRLG replay includes groups not used by the pair. Relevant replay includes only groups affecting at least one route.",
                   "Replay ratios are deterministic coverage counts, not empirical failure probability or availability.",
                   "Mean costs use only requests feasible under all three policies, to avoid different-population comparisons.",
                   "Timing is one local CPU run, excludes oracle and I/O, and is not a scalable-network performance claim."
               ]}
    jsonl(output / "per_request.jsonl", results)
    table(output / "per_request.csv", flat)
    dump(output / "summary.json", summary)
    table(output / "policy_summary.csv", [{k: v for k, v in row.items() if k != "failures"} for row in summaries])
    table(output / "paired_costs.csv", costs)
    failure_rows = [{"strategy": s["strategy"], "failure_code": code, "count": count}
                    for s in summaries for code, count in sorted(s["failures"].items())]
    table(output / "failure_counts.csv", failure_rows)
    return by_id, summary


def split_inventory(topology, groups):
    """Same physical edges; planners mistakenly believe co-duct links independent."""
    changed = copy.deepcopy(topology)
    changed["srlgs"] = [r for r in changed["srlgs"] if r["id"] not in groups]
    for edge in changed["edges"]:
        new_groups = []
        for risk in edge["srlgs"]:
            if risk in groups:
                new_id = risk + "__" + edge["id"]
                new_groups.append(new_id)
                changed["srlgs"].append({"id": new_id, "label": "错误独立化:" + risk + "/" + edge["id"]})
            else:
                new_groups.append(risk)
        edge["srlgs"] = new_groups
    return engine.validate_topology(changed)


def sensitivity(topology, queries, original_results, output):
    output.mkdir(exist_ok=True)
    edge_counts = collections.Counter(r for e in topology["edges"] for r in e["srlgs"])
    shared_groups = sorted(r for r, count in edge_counts.items() if count > 1)
    scenarios = [("complete_inventory", [])] + [("split_" + r, [r]) for r in shared_groups] + [("split_all_shared", shared_groups)]
    summaries, detailed = [], []
    true_feasible = sum(original_results[(q["id"], "srlg_disjoint")]["status"] == "ok" for q in queries)
    for scenario, groups in scenarios:
        view = split_inventory(topology, groups)
        dump(output / (scenario + "_topology.json"), view)
        delivered = false_safe = new_delivered = corrupted_previously_feasible = 0
        for query in queries:
            result = solve(view, query, "srlg_disjoint")
            original_feasible = original_results[(query["id"], "srlg_disjoint")]["status"] == "ok"
            actual_safe, failed_groups, actual_routes = None, [], []
            if result["status"] == "ok":
                delivered += 1
                if not result["fault_replay"]["protected_all_srlgs"]:
                    raise AssertionError("Planner did not satisfy its own inventory")
                # Audit reconstructs all SRLG labels from TRUE physical topology,
                # ignoring the candidate's modeled srlgs and claimed metrics.
                inspection = engine.audit_routes(topology, result["paths"], query["bandwidth_mbps"], query["max_latency_ms"])
                if not inspection["constraints_ok"]:
                    raise AssertionError("Inventory change altered physical route constraints")
                actual_safe = inspection["fault_replay"]["protected_all_srlgs"]
                actual_routes = [r["computed"] for r in inspection["routes"]]
                failed_groups = [r["srlg"] for r in inspection["fault_replay"]["cases"] if not r["service_survives"]]
                for case in inspection["fault_replay"]["cases"]:
                    physical = [independent_route_survives(topology, p, case["srlg"]) for p in result["paths"]]
                    if physical != case["route_survives"]:
                        raise AssertionError("Sensitivity fault traversal mismatch")
                false_safe += int(not actual_safe)
                new_delivered += int(not original_feasible)
                corrupted_previously_feasible += int(original_feasible and not actual_safe)
            detailed.append({"scenario": scenario, "query_id": query["id"], "query": query,
                             "split_groups": groups, "complete_inventory_feasible": original_feasible,
                             "status": result["status"], "failure_code": result["failure_code"],
                             "modeled_paths": result["paths"], "true_paths": actual_routes,
                             "actually_protected": actual_safe, "failing_true_srlgs": failed_groups})
        summaries.append({"scenario": scenario, "split_groups": ",".join(groups), "requests": len(queries),
                          "delivered": delivered, "actually_protected": delivered - false_safe,
                          "falsely_protected": false_safe, "false_protection_per_delivered": false_safe / delivered if delivered else None,
                          "delivery_delta_vs_complete": delivered - true_feasible, "newly_delivered": new_delivered,
                          "false_protection_on_previously_feasible": corrupted_previously_feasible,
                          "protected_delta_vs_complete": delivered - false_safe - true_feasible})
    summary = {"scope": "Incomplete SRLG inventory stress test; not observed infrastructure defects or fault probabilities.",
               "shared_groups": shared_groups, "same_requests": len(queries), "true_inventory_feasible": true_feasible,
               "scenarios": summaries, "interpretation": [
                   "Each split scenario assigns distinct modeled SRLG IDs to links actually sharing the specified group.",
                   "No geometry, physical links, delay or bandwidth is changed. The optimal planner runs against this incomplete inventory.",
                   "Delivered pairs are reconstructed on the true topology and replayed under every true single-SRLG failure.",
                   "False-protection denominator is delivered pairs within that scenario, not all requests.",
                   "This tests dependence on accurate risk inventories, not a defect in the exact path-pair optimizer."]}
    dump(output / "summary.json", summary)
    table(output / "summary.csv", summaries)
    jsonl(output / "per_request.jsonl", detailed)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parent / "results" / "network")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    log = io.StringIO()
    tests = unittest.TextTestRunner(stream=log, verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(RoutingTests))
    (output / "tests.log").write_text(log.getvalue(), encoding="utf-8")
    if not tests.wasSuccessful():
        raise SystemExit("Regression failure; see tests.log")
    topology = engine.load_topology()
    queries = workload(topology)
    dump(output / "workload.json", queries)
    results, main_summary = main_benchmark(topology, queries, output)
    sensitivity_summary = sensitivity(topology, queries, results, output / "inventory_sensitivity")
    typical = {strategy: engine.plan(topology, "A", "H", 1000, 10, strategy) for strategy in engine.STRATEGIES}
    dump(output / "typical_case.json", typical)
    failures = {
        "no_topological_path": engine.plan(topology, "A", "H", 1000, 10, failed_srlgs=["R1", "R6"]),
        "bandwidth_infeasible": engine.plan(topology, "A", "H", 3500, 10),
        "latency_infeasible": engine.plan(topology, "A", "H", 1000, 5),
        "insufficient_distinct_paths": engine.plan(topology, "A", "H", 1000, 6.1),
        "no_srlg_disjoint_pair": engine.plan(topology, "A", "H", 1000, 7)}
    dump(output / "failure_examples.json", failures)
    source_dir = Path(__file__).parent
    manifest = {"created_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "python": sys.version, "platform": platform.platform(), "elapsed_seconds": time.perf_counter() - started,
                "tests": {"run": tests.testsRun, "failures": len(tests.failures), "errors": len(tests.errors)},
                "source_sha256": {name: hashlib.sha256((source_dir / name).read_bytes()).hexdigest()
                                  for name in ["engine.py", "topology.json", "test_engine.py", "bench_network.py"]},
                "dependencies": "Python standard library only", "model_calls": 0}
    dump(output / "manifest.json", manifest)
    print(json.dumps({"output": str(output), "elapsed_seconds": manifest["elapsed_seconds"],
                      "policies": main_summary["policies"], "verification": main_summary["verification"],
                      "inventory_sensitivity": sensitivity_summary["scenarios"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
