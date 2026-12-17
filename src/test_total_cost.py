"""Independent min-sum cross-check and objective-separation regression.

python -B -X utf8 test_total_cost.py --output path/to/results
Tests can also be imported by unittest; writing occurs only in this script's main.
"""
import argparse
import copy
import datetime
import hashlib
import io
import itertools
import json
import platform
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine
import total_cost
from test_engine import oracle_paths, independent_route_survives


def min_sum_oracle(paths, strategy):
    best = None
    for a, b in itertools.combinations(paths, 2):
        if strategy in ("edge_disjoint", "srlg_disjoint") and set(a["edges"]) & set(b["edges"]):
            continue
        if strategy == "srlg_disjoint" and a["risk"] & b["risk"]:
            continue
        first, second = sorted((a, b), key=lambda p: (p["delay"], len(p["edges"]), p["edges"], p["nodes"]))
        candidate = (round(a["delay"] + b["delay"], 9), max(a["delay"], b["delay"]),
                     len(a["edges"]) + len(b["edges"]), first["edges"], second["edges"])
        if best is None or candidate < best:
            best = candidate
    return best


def actual_key(result):
    if result["status"] != "ok":
        return None
    o, a, b = result["objective"], result["paths"][0], result["paths"][1]
    return (o["total_latency_ms"], o["max_latency_ms"], o["total_hops"],
            tuple(a["edge_ids"]), tuple(b["edge_ids"]))


def objective_counterexample():
    # Four separate A-H corridors. Only (B,C) and (D,E) are risk-disjoint.
    # Corridors have latency 1/4/3/3, respectively; this separates min-sum
    # (1+4=5, max4) from min-max (3+3=6, max3) without changing constraints.
    topology = {"metadata": {"origin": "hand-constructed objective regression fixture"},
                "nodes": [{"id": n} for n in "ABCDEH"],
                "srlgs": [{"id": r} for r in ("R1", "R2", "R3", "R4")], "edges": []}
    for middle, latency, risks in [("B", 1, ["R1", "R2"]), ("C", 4, ["R3", "R4"]),
                                   ("D", 3, ["R1", "R3"]), ("E", 3, ["R2", "R4"])]:
        for u, v in [("A", middle), (middle, "H")]:
            topology["edges"].append({"id": u + v, "source": u, "target": v,
                                      "latency_ms": latency / 2, "bandwidth_mbps": 1000,
                                      "srlgs": risks[:]})
    return topology


class TotalCostTests(unittest.TestCase):
    comparison_rows = []
    fault_checks = 0

    @classmethod
    def setUpClass(cls):
        cls.topology = engine.load_topology()
        cls.comparison_rows = []
        cls.fault_checks = 0

    def test_crosscheck_against_independent_permutations(self):
        for source, target in itertools.combinations("ABCDEFGH", 2):
            for bandwidth, latency in [(250, 14), (1000, 10), (2000, 8), (3500, 4)]:
                paths = oracle_paths(self.topology, source, target, bandwidth, latency)
                for strategy in engine.STRATEGIES:
                    result = total_cost.plan(self.topology, source, target, bandwidth, latency, strategy)
                    expected = min_sum_oracle(paths, strategy)
                    with self.subTest(source=source, target=target, bandwidth=bandwidth, latency=latency, strategy=strategy):
                        self.assertEqual(actual_key(result), expected)
                        self.assertEqual(result["objective_mode"], "min_sum")
                        original = engine.plan(self.topology, source, target, bandwidth, latency, strategy)
                        self.assertEqual(result["status"], original["status"])
                        self.assertEqual(result["failure_code"], original["failure_code"])
                        self.assertEqual(set(result) - {"objective_mode"}, set(original))
                        self.assertEqual(set(result["diagnostics"]), set(original["diagnostics"]))
                        if expected is not None:
                            self.assertLessEqual(result["objective"]["total_latency_ms"], original["objective"]["total_latency_ms"])
                            for case in result["fault_replay"]["cases"]:
                                physical = [independent_route_survives(self.topology, p, case["srlg"]) for p in result["paths"]]
                                self.assertEqual(physical, case["route_survives"])
                                self.assertEqual(any(physical), case["service_survives"])
                                type(self).fault_checks += 1
                        type(self).comparison_rows.append({"source": source, "target": target,
                            "bandwidth_mbps": bandwidth, "max_latency_ms": latency, "strategy": strategy,
                            "status": result["status"], "oracle_match": True,
                            "min_sum_objective": result["objective"], "min_max_objective": original["objective"],
                            "min_sum_paths": result["paths"], "min_max_paths": original["paths"]})

    def test_objective_difference_fixture(self):
        topology = objective_counterexample()
        mm = engine.plan(topology, "A", "H", 1000, 10)
        ms = total_cost.plan(topology, "A", "H", 1000, 10)
        self.assertEqual(mm["objective"], {"max_latency_ms": 3, "total_latency_ms": 6, "total_hops": 4})
        self.assertEqual(ms["objective"], {"max_latency_ms": 4, "total_latency_ms": 5, "total_hops": 4})
        self.assertTrue(mm["fault_replay"]["protected_all_srlgs"])
        self.assertTrue(ms["fault_replay"]["protected_all_srlgs"])
        expected = min_sum_oracle(oracle_paths(topology, "A", "H", 1000, 10), "srlg_disjoint")
        self.assertEqual(actual_key(ms), expected)

    def test_failure_and_bad_request_contract(self):
        for args in [("A", "H", 1000, 5, "srlg_disjoint", None),
                     ("A", "H", 3500, 10, "srlg_disjoint", None),
                     ("A", "H", 1000, 6.1, "srlg_disjoint", None),
                     ("A", "H", 1000, 7, "srlg_disjoint", None),
                     ("A", "H", 1000, 10, "srlg_disjoint", ["R1", "R6"]),
                     ("A", "A", 1000, 10, "srlg_disjoint", None),
                     ("Z", "H", 1000, 10, "srlg_disjoint", None),
                     ("A", "H", -1, 10, "srlg_disjoint", None),
                     ("A", "H", 1000, 10, "unknown", None)]:
            original = engine.plan(self.topology, *args)
            result = total_cost.plan(self.topology, *args)
            self.assertEqual(result.pop("objective_mode"), "min_sum")
            self.assertEqual(result, original)

    def test_failed_links_and_reversed_endpoints(self):
        for source, target in [("A", "H"), ("H", "A")]:
            for failed in [["R2"], ["R8"], []]:
                for strategy in engine.STRATEGIES:
                    result = total_cost.plan(self.topology, source, target, 250, 14, strategy, failed)
                    paths = oracle_paths(self.topology, source, target, 250, 14, failed)
                    self.assertEqual(actual_key(result), min_sum_oracle(paths, strategy))
                    for path in result["paths"]:
                        self.assertFalse(set(path["srlgs"]) & set(failed))

    def test_typical_and_order_invariance(self):
        snapshot = copy.deepcopy(self.topology)
        shuffled = copy.deepcopy(self.topology)
        random.Random(73).shuffle(shuffled["edges"])
        for strategy in engine.STRATEGIES:
            result = total_cost.plan(self.topology, "A", "H", 1000, 10, strategy)
            other = total_cost.plan(shuffled, "A", "H", 1000, 10, strategy)
            self.assertEqual(result["paths"], other["paths"])
            self.assertEqual(result["objective"], other["objective"])
        self.assertEqual(self.topology, snapshot)
        result = total_cost.plan(self.topology, "A", "H", 1000, 10)
        self.assertEqual(result["objective"]["total_latency_ms"], 13.4)
        self.assertTrue(result["fault_replay"]["protected_all_srlgs"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parent / "results" / "total_cost")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    log = io.StringIO()
    result = unittest.TextTestRunner(stream=log, verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(TotalCostTests))
    (args.output / "tests.log").write_text(log.getvalue(), encoding="utf-8")
    def write(name, obj):
        (args.output / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    with (args.output / "crosscheck.jsonl").open("w", encoding="utf-8") as stream:
        for row in TotalCostTests.comparison_rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    differences = [r for r in TotalCostTests.comparison_rows if r["min_sum_objective"] != r["min_max_objective"]]
    fixture = objective_counterexample()
    write("objective_counterexample.json", {"scope": "Separate synthetic regression fixture, not the frozen campus network.",
          "topology": fixture, "min_max": engine.plan(fixture, "A", "H", 1000, 10),
          "min_sum": total_cost.plan(fixture, "A", "H", 1000, 10)})
    write("campus_examples.json", {"objective_differences": differences[:6],
          "typical_min_sum": total_cost.plan(engine.load_topology(), "A", "H", 1000, 10)})
    source = Path(__file__).resolve().parent
    summary = {"created_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
               "python": sys.version, "platform": platform.platform(), "objective_mode": "min_sum",
               "tests_run": result.testsRun, "test_failures": len(result.failures), "test_errors": len(result.errors),
               "grid_oracle_comparisons": len(TotalCostTests.comparison_rows),
               "grid_objective_differences": len(differences), "independent_fault_checks": TotalCostTests.fault_checks,
               "additional_oracle_checks": 19, "all_tests_passed": result.wasSuccessful(),
               "source_sha256": {name: hashlib.sha256((source / name).read_bytes()).hexdigest()
                                 for name in ["engine.py", "topology.json", "test_engine.py", "total_cost.py", "test_total_cost.py"]},
               "scope": "Adapter verification only; original network benchmark unchanged. No model calls."}
    write("summary.json", summary)
    print(log.getvalue())
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if not result.wasSuccessful():
        raise SystemExit(1)


if __name__ == "__main__":
    main()
