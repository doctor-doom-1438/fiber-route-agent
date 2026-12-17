"""Loopback API checks. No external service or model is needed."""
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server


class LocalApiTests(unittest.TestCase):
    def setUp(self):
        work = Path(__file__).resolve().parents[1] / "_work"
        work.mkdir(exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=work)
        self.addCleanup(folder.cleanup)
        self.log_dir = Path(folder.name)
        logger = patch.object(server.agent, "LOG_DIR", self.log_dir)
        logger.start()
        self.addCleanup(logger.stop)
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        worker = threading.Thread(target=self.httpd.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(worker.join, 2)
        self.addCleanup(self.httpd.shutdown)

    def post(self, data, endpoint="/api/solve", **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=5)
        try:
            conn.request("POST", endpoint, json.dumps(data).encode(),
                         {"Content-Type": "application/json", **headers})
            reply = conn.getresponse()
            return reply.status, json.loads(reply.read())
        finally:
            conn.close()

    def test_single_duct_failure(self):
        status, report = self.post(dict(action="fail", src="A", dst="H", bw=1000, limit=10, risk="R1"))
        self.assertEqual(status, 200)
        self.assertEqual(report["mode"], "manual")
        self.assertEqual(report["usage"]["total_tokens"], 0)
        self.assertEqual(report["result"]["selected_failure"]["surviving_routes"], [1])
        self.assertEqual(report["alternatives"]["edge_disjoint"]["audit"]["shared_srlgs"], ["R1"])
        self.assertEqual(report["result"]["audit"]["shared_srlgs"], [])

    def test_limit_bound(self):
        code, report = self.post(dict(src="A", dst="H", bw=1000, limit=7))
        self.assertEqual(code, 200)
        self.assertEqual(report["result"]["failure_code"], "no_srlg_disjoint_pair")
        self.assertEqual(report["result"]["minimum_limit_ms"], 7.4)

    def test_missing_model(self):
        with patch.object(server.understand, "ready", return_value=False):
            code, result = self.post({"query": "规划双路由"}, "/api/ask")
        self.assertEqual(code, 503)
        self.assertFalse(result["ok"])

    def test_reject_invalid_requests(self):
        req = dict(src="A", dst="H", bw=1000, limit=10)
        self.assertEqual(self.post({**req, "bw": -1})[0], 400)
        self.assertEqual(self.post({**req, "dst": "A"})[0], 400)
        self.assertEqual(self.post(req, Origin="https://other.invalid")[0], 403)
        self.assertFalse((self.log_dir / "agent.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
