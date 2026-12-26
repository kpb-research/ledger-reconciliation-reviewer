"""Contract, fresh-process, integrity and loopback checks for the new layer."""
import copy
import http.client
import io
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if sys.flags.isolated:
    sys.path.insert(0, str(ROOT))

import controls
import ledger as l
import package as p
import replay
import reviewer
import verify as v


def cli(*args, cwd=None):
    return subprocess.run([sys.executable, "-ISB", str(ROOT/"reviewer.py"), *args],
                          capture_output=True, cwd=cwd, timeout=20)


def normalized(raw, role="withdrawal"):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        doc, _ = v.unpack(z.read("Evidence/"+role+"-R1.html"))
    return v.execution_rows(doc)


class Economics(unittest.TestCase):
    def test_independent_contract(self):
        base = l.compute(l.scenario("open"))
        self.assertEqual([x["net_cents"] for x in base["trades"]], [9600, -4000, 2400])
        self.assertEqual(base["full"], dict(count=3, net_cents=8000, positive_cents=12000,
                                            absolute_negative_cents=4000, pf="3"))
        for name, status, flow, change, gap, rate in (
                ("open", "MATCH", 0, 8000, 0, "2.00"),
                ("withdrawal", "MATCH", -22500, -14500, 0, "2.00"),
                ("gap", "UNEXPLAINED", 0, 9337, 1337, "2.00"),
                ("missing", "UNKNOWN", -22500, None, None, None),
                ("unclassified", "UNKNOWN", None, -14500, None, "2.00")):
            with self.subTest(name=name):
                r = l.compute(l.scenario(name))
                self.assertEqual((r["status"], r["flow_cents"], r["change_cents"],
                                  r["residual_cents"], r["return_pct"]), (status, flow, change, gap, rate))
                self.assertEqual(r["fills_sha256"], base["fills_sha256"])
                self.assertEqual(r["full"], base["full"])

    def test_never_infer_cash_or_false_zero(self):
        raw = l.read("withdrawal")
        raw["flows"] = []
        self.assertEqual(l.compute(raw)["residual_cents"], -22500)
        raw["coverage"] = "partial"
        raw["closing"] = "4080.00"
        r = replay.inspect(raw)
        self.assertIsNone(r["evidence"])
        for key in ("residual_cents", "explained_cents", "flow_cents"):
            self.assertIsNone(r["result"][key])
        raw["opening"] = None
        self.assertEqual(l.compute(raw)["reasons"], ["BALANCE_ENDPOINTS", "FLOW_COVERAGE"])
        self.assertIsNone(l.compute(raw)["return_pct"])

    def test_no_leverage_and_overdraft(self):
        data = l.read("withdrawal")
        data.update(opening="1.00",closing="0.00",flows=[{"id":"W1","amount":"-81.00"}])
        with self.assertRaisesRegex(l.Invalid,"F1 requires"):
            p.build(data)
        data["opening"] = "504.00"
        data["fills"][1]["units"] = 18
        with self.assertRaisesRegex(l.Invalid,"F2 requires"):
            l.compute(data)
        data = l.read("withdrawal")
        data["flows"][0]["amount"] = "-4080.01"
        with self.assertRaisesRegex(l.Invalid,"exceeds"):
            l.compute(data)

    def test_new_cash_edit_and_companion(self):
        data = l.read("withdrawal")
        base, _ = replay.saved()
        data["flows"][0]["amount"] = "-316.42"
        changed = replay.inspect(data)
        self.assertIsNone(changed["evidence"])
        self.assertEqual(changed["result"]["residual_cents"], 9142)
        self.assertEqual(changed["changed"], ["flows"])
        with self.assertRaises(l.Invalid):
            p.build(data)
        data["closing"] = "3763.58"
        raw = p.build(data)
        record = replay.verify_package(data, raw, v.sha(raw))
        self.assertNotEqual(v.sha(raw), v.sha(base))
        for role in p.ROLES:
            self.assertEqual(normalized(base), normalized(raw, role))
            self.assertEqual(record["cases"][role]["realized_cents"], 8000)
        current = record["cases"]["withdrawal"]
        self.assertEqual((current["flow_cents"], current["change_cents"], current["residual_cents"]),
                         (-31642, -23642, 0))

    def test_one_price_edit_and_selection(self):
        data = l.read("withdrawal")
        data["fills"][2]["exit"] = "54.71"
        result = replay.inspect(data)
        self.assertEqual(result["result"]["residual_cents"], 174)
        self.assertEqual(result["changed"], ["F3.exit"])
        self.assertIsNone(result["evidence"])
        data["closing"] = "3853.26"
        raw = p.build(data)
        base, previous = replay.saved()
        self.assertEqual(normalized(base)[:2], normalized(raw)[:2])
        self.assertNotEqual(normalized(base)[2], normalized(raw)[2])
        record = replay.verify_package(data, raw, v.sha(raw))
        r1, r2 = record["cases"]["withdrawal"]["revisions"]
        self.assertEqual(r1["net_cents"], 7826)
        self.assertEqual(r2, previous["cases"]["withdrawal"]["revisions"][1])

    def test_pf_all_no_losses(self):
        data = l.scenario("no-loss")
        record = replay.inspect(data)["evidence"]["replay"]
        for case in record["cases"].values():
            for part in case["revisions"]:
                self.assertIsNone(part["pf"])
            self.assertEqual(case["realized_cents"], 12000)

    def test_strict_synthetic_input(self):
        base = l.read("withdrawal")
        for key, value in (("currency", "EUR"), ("opening", 4000.0), ("closing", "0.005"),
                           ("flows", [{"id": "W1", "amount": "5.00"}]), ("flows", [{},{}]),
                           ("coverage","maybe"), ("extra", "note"), ("fills", [])):
            with self.subTest(key=key), self.assertRaises(l.Invalid):
                l.compute({**base,key:value})
        for key, value in (("id","F2"), ("units",True), ("entry","0.00"), ("exit","2e9")):
            item = copy.deepcopy(base)
            item["fills"][0][key] = value
            with self.assertRaises(l.Invalid):
                l.compute(item)


class Replay(unittest.TestCase):
    def test_fresh_process_reproducible(self):
        with tempfile.TemporaryDirectory() as home:
            for n in ("first", "second"):
                folder = Path(home)/n
                proc = cli("build", ROOT/"cases/withdrawal.json", folder, cwd=home)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stdout, (ROOT/"saved/pin.txt").read_bytes())
                for file in ("pin.txt", "review.zip", "replay.json"):
                    self.assertEqual((folder/file).read_bytes(), (ROOT/"saved"/file).read_bytes())
                rerun = cli("replay", cwd=home)
                self.assertEqual(rerun.returncode, 0, rerun.stderr)
                self.assertEqual(rerun.stdout, (folder/"replay.json").read_bytes())
            self.assertNotEqual(cli("build", ROOT/"cases/withdrawal.json", folder).returncode, 0)
            unsupported = cli("build", ROOT/"cases/open.json", Path(home)/"no-cash")
            self.assertNotEqual(unsupported.returncode, 0)
            self.assertFalse((Path(home)/"no-cash").exists())

    def test_source_lines_and_coverage(self):
        raw, record = replay.saved()
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(len(z.namelist()), 20)
            for role in p.ROLES:
                data = l.scenario(role)
                pdf = z.read("Cases/"+role+".pdf")
                report = v.decode(z.read("Evidence/"+role+"-report/report.json"))
                for i, line in enumerate(p.page_lines(data), 1):
                    self.assertIn(line.encode(), pdf)
                    loc = "p1:L"+str(i)
                    self.assertEqual(report["evidence"][v.sha(pdf)+":"+loc]["row"], loc)
                self.assertEqual(record["packets"][role+"-R1"]["input_sha256"], v.sha(pdf))
                self.assertEqual(normalized(raw, role), normalized(raw))
        self.assertEqual([record["cases"][r]["reason"] for r in p.ROLES],
                         ["FLOW_COVERAGE", None, "BALANCE_ENDPOINTS"])

    def test_unread_extra_member_distinguishes_layers(self):
        data = l.read("withdrawal")
        files = p.Writer().members(data)
        files["note.txt"] = b"unreferenced synthetic entry"
        raw = p.seal(files)
        self.assertEqual(replay.invoke(raw, v.sha(raw)).returncode, 0)
        with self.assertRaisesRegex(l.Invalid, "complete deterministic rebuild"):
            replay.verify_package(data, raw, v.sha(raw))

    def test_original_refusal_controls(self):
        actual = controls.run()
        self.assertEqual([c["exit"] for c in actual], [2]*9+[0])
        self.assertEqual([c["stdout_bytes"] for c in actual[:-1]], [0]*9)


class Local(unittest.TestCase):
    def test_only_local_review(self):
        server = reviewer.LocalServer(("127.0.0.1", 0), reviewer.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        origin = f"http://127.0.0.1:{server.server_port}"

        def request(method, path, status, body=b"{}", **kwargs):
            conn = http.client.HTTPConnection(*server.server_address, timeout=10)
            try:
                conn.request(method, path, body, {"Content-Type":"application/json",
                                                  "Origin":origin, **kwargs})
                resp = conn.getresponse()
                self.assertEqual(resp.status, status)
                self.assertIn("default-src 'none'", resp.getheader("Content-Security-Policy"))
                return resp.read()
            finally:
                conn.close()

        request("GET","/",200)
        request("GET","/saved/review.zip",404)
        request("GET","/",403,Host="other.invalid")
        request("POST","/review",403,Origin="null")
        request("POST","/review",413,b" "*4097)
        request("POST","/review",422,b'{"closing":0,"closing":1}')
        request("POST","/controls",422,b'{"input":1}')
        record = json.loads(request("POST","/review",200,v.canonical(l.read("withdrawal"))))
        self.assertEqual(record["evidence"]["digest"], (ROOT/"saved/pin.txt").read_text().strip())


if __name__ == "__main__":
    unittest.main(verbosity=2)
