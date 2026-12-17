"""Independent permutation oracle, physical fault traversal and regressions.

Run: python -B -m unittest -v test_engine
Oracle uses no engine traversal, candidate metrics, objective or audit helper.
"""
import copy
import itertools
import math
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine


def oracle_paths(topology, source, target, bandwidth, latency, failed=()):
    """Enumerate ordered subsets of intermediate nodes, not engine's DFS."""
    adjacency = {}
    for e in topology["edges"]:
        if any(r in failed for r in e["srlgs"]):
            continue
        adjacency[(e["source"], e["target"])] = e
        adjacency[(e["target"], e["source"])] = e
    middle = sorted(n["id"] for n in topology["nodes"] if n["id"] not in (source, target))
    result = []
    for length in range(len(middle) + 1):
        for perm in itertools.permutations(middle, length):
            nodes = (source,) + perm + (target,)
            edges = [adjacency.get((u, v)) for u, v in zip(nodes, nodes[1:])]
            if any(e is None or e["bandwidth_mbps"] < bandwidth for e in edges):
                continue
            delay = round(math.fsum(e["latency_ms"] for e in edges), 9)
            if delay > latency + 1e-9:
                continue
            result.append({"nodes": nodes, "edges": tuple(e["id"] for e in edges),
                           "delay": delay, "risk": frozenset(r for e in edges for r in e["srlgs"])})
    return result


def oracle_best(paths, strategy):
    best = None
    for a, b in itertools.combinations(paths, 2):
        if strategy != "shortest_two" and set(a["edges"]) & set(b["edges"]):
            continue
        if strategy == "srlg_disjoint" and a["risk"] & b["risk"]:
            continue
        pair = sorted((a, b), key=lambda p: (p["delay"], len(p["edges"]), p["edges"], p["nodes"]))
        key = (max(a["delay"], b["delay"]), round(a["delay"] + b["delay"], 9),
               len(a["edges"]) + len(b["edges"]), pair[0]["edges"], pair[1]["edges"])
        if best is None or key < best:
            best = key
    return best


def independent_route_survives(topology, path, risk):
    """Remove SRLG links, then traverse the nominated route edge by edge."""
    available = {(e["source"], e["target"]) for e in topology["edges"] if risk not in e["srlgs"]}
    available |= {(v, u) for u, v in tuple(available)}
    return all((u, v) in available for u, v in zip(path["nodes"], path["nodes"][1:]))


class RoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.top = engine.load_topology()

    def test_typical_shared_duct_and_safe_detour(self):
        edge = engine.plan(self.top, "A", "H", 1000, 10, "edge_disjoint")
        safe = engine.plan(self.top, "A", "H", 1000, 10)
        self.assertEqual([p["nodes"] for p in edge["paths"]], [["A", "B", "D", "H"], ["A", "C", "E", "H"]])
        self.assertEqual([p["latency_ms"] for p in edge["paths"]], [6, 6.2])
        self.assertEqual(edge["diagnostics"]["shared_srlgs"], ["R1"])
        self.assertEqual([p["nodes"] for p in safe["paths"]], [["A", "B", "D", "H"], ["A", "G", "E", "H"]])
        self.assertEqual([p["latency_ms"] for p in safe["paths"]], [6, 7.4])
        self.assertFalse(engine.simulate_failure(self.top, edge["paths"], "R1")["service_survives"])
        self.assertTrue(safe["fault_replay"]["protected_all_srlgs"])

    def test_independent_oracle_all_pairs(self):
        # 28 endpoint pairs x 4 constraint combinations x 3 policies = 336 comparisons.
        for source, target in itertools.combinations("ABCDEFGH", 2):
            for bandwidth, latency in [(250, 14), (1000, 10), (2000, 8), (3500, 4)]:
                paths = oracle_paths(self.top, source, target, bandwidth, latency)
                found = engine.enumerate_paths(self.top, source, target, bandwidth, latency)
                self.assertEqual({tuple(p["nodes"]) for p in found}, {p["nodes"] for p in paths})
                for strategy in engine.STRATEGIES:
                    with self.subTest(source=source, target=target, bandwidth=bandwidth, latency=latency, strategy=strategy):
                        expected = oracle_best(paths, strategy)
                        actual = engine.plan(self.top, source, target, bandwidth, latency, strategy)
                        self.assertEqual(actual["status"] == "ok", expected is not None)
                        if expected is not None:
                            o, p = actual["objective"], actual["paths"]
                            key = (o["max_latency_ms"], o["total_latency_ms"], o["total_hops"], tuple(p[0]["edge_ids"]), tuple(p[1]["edge_ids"]))
                            self.assertEqual(key, expected)

    def test_independent_physical_fault_replay(self):
        for source, target in itertools.combinations("ABCDEFGH", 2):
            for strategy in engine.STRATEGIES:
                result = engine.plan(self.top, source, target, 250, 14, strategy)
                if result["status"] != "ok":
                    continue
                for case in result["fault_replay"]["cases"]:
                    expected = [independent_route_survives(self.top, p, case["srlg"]) for p in result["paths"]]
                    self.assertEqual(case["route_survives"], expected)
                    self.assertEqual(case["service_survives"], any(expected))
                if strategy == "srlg_disjoint":
                    self.assertTrue(result["fault_replay"]["protected_all_srlgs"])

    def test_failure_taxonomy(self):
        self.assertEqual(engine.plan(self.top, "A", "H", 1000, 10, failed_srlgs=["R1", "R6"])["failure_code"], "no_topological_path")
        self.assertEqual(engine.plan(self.top, "A", "H", 3500, 10)["failure_code"], "bandwidth_infeasible")
        self.assertEqual(engine.plan(self.top, "A", "H", 1000, 5)["failure_code"], "latency_infeasible")
        self.assertEqual(engine.plan(self.top, "A", "H", 1000, 6.1)["failure_code"], "insufficient_distinct_paths")
        self.assertEqual(engine.plan(self.top, "A", "H", 1000, 7)["failure_code"], "no_srlg_disjoint_pair")
        small = {"nodes": [{"id": n} for n in "ABCDE"], "srlgs": [{"id": "R1"}], "edges": []}
        for i, (u, v) in enumerate([("A", "B"), ("B", "C"), ("C", "E"), ("B", "D"), ("D", "E")]):
            small["edges"].append(dict(id=str(i), source=u, target=v, latency_ms=1, bandwidth_mbps=1000, srlgs=["R1"]))
        self.assertEqual(engine.plan(small, "A", "E", 100, 10)["failure_code"], "no_edge_disjoint_pair")

    def test_bad_requests(self):
        for source, target, bw, delay, failed in [("Z", "H", 1000, 10, []), ("A", "A", 1000, 10, []),
                ("A", "H", True, 10, []), ("A", "H", -1, 10, []), ("A", "H", float("nan"), 10, []),
                ("A", "H", 1000, float("inf"), []), ("A", "H", 1000, 0, []),
                ("A", "H", 1000001, 10, []), ("A", "H", 1000, 10, ["RX"]),
                ("A", "H", 1000, 10, 123), ("A", "H", 1000, 10, "R1")]:
            self.assertEqual(engine.plan(self.top, source, target, bw, delay, failed_srlgs=failed)["status"], "invalid_request")

    def test_invalid_topology(self):
        for mutation in ("duplicate", "risk", "negative", "parallel"):
            changed = copy.deepcopy(self.top)
            if mutation == "duplicate": changed["edges"][1]["id"] = changed["edges"][0]["id"]
            if mutation == "risk": changed["edges"][0]["srlgs"] = ["R999"]
            if mutation == "negative": changed["edges"][0]["latency_ms"] = -1
            if mutation == "parallel": changed["edges"].append(dict(changed["edges"][0], id="another"))
            with self.assertRaises(ValueError): engine.validate_topology(changed)

    def test_audit_recomputes_and_rejects_invalid_paths(self):
        result = engine.plan(self.top, "A", "H", 1000, 10)
        paths = copy.deepcopy(result["paths"])
        paths[1]["latency_ms"] = 0  # forged metadata cannot hide real 7.4ms delay
        self.assertFalse(engine.audit_routes(self.top, paths, 1000, 7)["constraints_ok"])
        paths[1]["edge_ids"] = ["e01"]
        self.assertFalse(engine.audit_routes(self.top, paths, 1000, 10)["constraints_ok"])
        self.assertFalse(engine.audit_routes(self.top, [{"nodes": ["A", "A", "H"]}], 1000, 10)["constraints_ok"])
        self.assertFalse(engine.audit_routes(self.top, [], 1000, 10)["constraints_ok"])

    def test_multiple_srlgs_per_link(self):
        changed = copy.deepcopy(self.top)
        changed["edges"][6]["srlgs"].append("R1")
        self.assertEqual(engine.plan(changed, "A", "H", 1000, 10)["failure_code"], "no_srlg_disjoint_pair")

    def test_order_invariance_and_no_mutation(self):
        changed = copy.deepcopy(self.top)
        random.Random(42).shuffle(changed["edges"])
        random.Random(11).shuffle(changed["nodes"])
        original = copy.deepcopy(changed)
        for strategy in engine.STRATEGIES:
            a = engine.plan(self.top, "A", "H", 1000, 10, strategy)
            b = engine.plan(changed, "A", "H", 1000, 10, strategy)
            self.assertEqual(a["paths"], b["paths"])
            self.assertEqual(a["objective"], b["objective"])
        self.assertEqual(changed, original)

    def test_exact_boundary_and_undirected_links(self):
        self.assertEqual(engine.plan(self.top, "A", "H", 1500, 8)["status"], "ok")
        self.assertEqual(engine.plan(self.top, "H", "A", 1500, 8)["status"], "ok")
        self.assertEqual(engine.plan(self.top, "A", "H", 1500.01, 8)["status"], "infeasible")
        with self.assertRaises(ValueError): engine.simulate_failure(self.top, [], "RX")


if __name__ == "__main__":
    unittest.main(verbosity=2)
