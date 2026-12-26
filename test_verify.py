"""A new miniature synthetic envelope. No product, user or broker inputs."""
import hashlib
import html
import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path


PLUGIN = "Desktop/plugins/kpb-quant-review/"
GRANTS = PLUGIN + "server/grants.json"


def hash_of(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def make_case(*, synthetic=True, false_zero=False, broken_ref=False, broken_link=False,
              bad_parent=False, missing_row=False, cash_in_net=False, row_drift=False,
              evidence_error=None):
    # Two economic closes (+6, -2), a correction, and a lost endpoint.
    # These are inert strings for exercising the envelope, never broker statements.
    data, claims, index, allow = {}, [], {}, {}
    build = {k: hash_of(k.encode())[:40] for k in ("head", "tree")}
    core = hash_of(b"synthetic core")[:40]
    original = None
    for name in ("before", "after", "partial"):
        unknown = name == "before"
        missing = name == "partial"
        sample = ("opaque synthetic test bytes " + name).encode()
        key = hash_of(sample)
        source = dict(name=name + ".pdf", bytes=len(sample), occurrence=1, sha256=key)
        run = hash_of(name.encode())[:24]
        period = dict(start="T0", end="T2")
        report = dict(candidate=core, run_id=run, config_hash=hash_of(b"test"),
                      definition_sha256=hash_of(b"toy definition"), period=period,
                      method={"version": "isolated-mt5/3"}, inputs=[source])
        identity = dict(run=run, core=core, method=report["method"]["version"],
                        inputs=[source], definitions=report["definition_sha256"],
                        period=period, config=report["config_hash"],
                        account="synthetic", currency="USD")
        held = unknown or missing
        net = "-1.00" if cash_in_net and name == "after" else "4.00"
        ledger = dict(**period, account="synthetic", currency="USD",
                      opening_balance=None if missing else "20.00", closing_balance="19.00",
                      realized_net=net, observed_realized_net=net,
                      external_net=None if unknown else "-5.00",
                      internal_net=None if unknown else "0", administrative_net=None if unknown else "0",
                      explained_balance=None if held else "19.00",
                      residual="0.00" if not held or false_zero else None,
                      status="UNKNOWN" if held else "MATCH", refs=[],
                      reason_code="FLOW_COVERAGE" if unknown else ("BALANCE_ENDPOINTS" if missing else None))
        rows = []
        for i, (gross, outcome) in enumerate([("7.00", "6.00"), ("-1.00", "-2.00")]):
            def fill(n):
                return dict(id=n, broker_id="test"+str(n), at="T1",
                            commission="-0.50", deal_fee="0", swap="0",
                            refs=[key + ":p1:L" + str(n)])
            item = dict(id=i, gross=gross, fee="-1.00", net=outcome,
                        legs=[dict(entry=fill(2*i+1), exit=fill(2*i+2))])
            if row_drift and name == "after":
                item.update(direction="changed")
            rows.append(item)
        facts = dict(identity=identity, ledger=ledger, rows=rows, hold=None)
        fields = dict(opening=ledger["opening_balance"], balance="19.00", realized_net=net,
                      external_net=ledger["external_net"], residual=ledger["residual"],
                      explained_balance=ledger["explained_balance"], fees="-2.00")
        controls = {k: dict(value_exact=v, status="HOLD" if v is None else "RELEASED")
                    for k, v in fields.items()}
        posting = dict(classification="unclassified" if unknown else "withdrawal",
                       phase="before_valuation", at="T2", ticket="fixture", amount="-5.00",
                       ref=key + (":p2:L5" if broken_ref else ":p1:L5"), row="p1:L5")
        basis = dict(source_class="GENERATED_SYNTHETIC" if synthetic else "UNSUPPORTED",
                     cohort_grain="complete_flat_to_flat_campaign", posting=posting,
                     controls=controls, gross="6.00", signed_costs="-2.00",
                     balance_change=None if missing else "-1.00")
        events = []
        for row in rows:
            for side in ("entry", "exit"):
                fill_record = row["legs"][0][side]
                events.append(dict(**fill_record, account="synthetic", currency="USD", kind="fill"))
        events.append(dict(kind=posting["classification"], broker_id=posting["ticket"],
                           amount=posting["amount"], boundary_phase=posting["phase"], at=posting["at"],
                           currency="USD", account="synthetic", refs=[posting["ref"]],
                           field_refs={"amount": [posting["ref"]]}))
        report["tables"] = dict(accounts=[dict(roll_forward=dict(ledger))], events=events)
        report["evidence"] = {ev["refs"][0]: dict(row=ev["refs"][0].split(":", 1)[1],
                               sha256=key, source_names=[source["name"]]) for ev in events}
        if name == "after":
            if evidence_error == "amount":
                events[-1]["amount"] = "-6.00"
            if evidence_error == "commission":
                events[0]["commission"] = "0"
            if evidence_error == "row":
                del report["evidence"][posting["ref"]]
            if evidence_error == "balance":
                report["tables"]["accounts"][0]["roll_forward"]["closing_balance"] = "0"
        raw = encode(report)
        data["Cases/" + source["name"]] = sample
        data["Evidence/" + name + "-report/report.json"] = raw
        identity["report"] = hash_of(raw)
        prior = original if name == "after" and not broken_link else None
        if unknown:
            original = dict(identity=identity, controls=controls, posting=posting,
                            reason="FLOW_COVERAGE", status="UNKNOWN", external_net=None, residual=None)
        previous = parent = None
        for num in range(1, 2 if missing else 3):
            stem = name + "-R" + str(num)
            window = dict(start="T0" if num == 1 else "T1", end="T2")
            if num == 2 and bad_parent:
                parent = hash_of(b"other parent")
            count = 2 if num == 1 else 1
            result = dict(included=[0] if missing_row else list(range(count)),
                          all=dict(count=count, net="4.00" if num == 1 else "6.00",
                                   gains="6.00", pain="2.00" if count == 2 else "0",
                                   pf={"n": "3", "d": "1"} if count == 2 else None))
            doc = dict(schema="kpb.review/1", review_build=build, number=num, parent=parent,
                       previous=previous, facts=facts, statement=basis, result=result, window=window,
                       classification_from=prior, options={})
            rev = hash_of(encode(doc))
            mark = "Revision SHA-256 " + rev + "<br>Parent " + (parent or "Original report") + "</code>"
            packet = (mark+"<pre>"+html.escape(encode(doc).decode())+"</pre>").encode()
            pin = hash_of(packet)
            data["Evidence/"+stem+".html"] = data[PLUGIN+"packets/"+stem+".html"] = packet
            claim = dict(schema="kpb.review.read/1", build=build, number=num, identity=identity, revision=rev,
                         parent=parent, packet_sha256=pin,
                         uri=f"kpb-review://runs/{run}/reviews/{rev}/packet/{pin}",
                         window=window, selected=result, previous=previous, basis=basis,
                         classification_from=prior, ledger={k: v for k, v in ledger.items() if k != "refs"})
            claims.append(claim)
            allow[stem+".html"] = dict(run=run, revision=rev, sha256=pin, size=len(packet),
                                       number=num, canonical_sha256=hash_of(encode(claim)))
            index[stem] = dict(bytes=len(packet), rev=rev, number=num, run=run, report=hash_of(raw),
                               sha256=pin, source=key, route=f"/api/runs/{run}/reviews/{rev}/packet/{pin}")
            previous = dict(window=window, result=result, number=num)
            parent = rev
    data[GRANTS] = encode(dict(format="kpb-grants/1", core=core, build=build, allow=allow))
    data["H3.json"] = encode(dict(**build, core=core, first=index["before-R1"], packet_index=index))
    data["Evidence/producer.json"] = encode(list(reversed(claims)))
    return data


def pack(data):
    members = {k: dict(sha256=hash_of(v), bytes=len(v)) for k, v in data.items()}
    grants = json.loads(data[GRANTS])
    manifest = dict(format="kpb-private-standalone/1", files=members, core=grants["core"], **grants["build"])
    sink = io.BytesIO()
    with zipfile.ZipFile(sink, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("MANIFEST.json", encode(manifest))
        for name, raw in data.items():
            archive.writestr(name, raw)
    return sink.getvalue()


class SavedEvidence(unittest.TestCase):
    def invoke(self, raw, pin=None):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"fixture.zip"
            path.write_bytes(raw)
            proc = subprocess.run(
                [sys.executable, "-ISB", str(Path(__file__).with_name("verify.py")),
                 str(path), "--sha256", pin or hash_of(raw), "--json"],
                cwd=directory, capture_output=True, check=False, timeout=10)
            self.assertEqual(path.read_bytes(), raw)
            self.assertEqual(list(Path(directory).iterdir()), [path])
            return proc

    def rejects(self, code, raw, pin=None):
        result = self.invoke(raw, pin)
        self.assertEqual((result.returncode, result.stdout, result.stderr.strip()),
                         (2, b"", code.encode()))

    def test_changed_source_preserves_execution_outcome(self):
        result = self.invoke(pack(make_case()))
        self.assertEqual(result.returncode, 0, result.stderr[:110])
        doc = json.loads(result.stdout)
        self.assertEqual(doc["resources"], 5)
        for name, count in (("before", 2), ("after", 2), ("partial", 1)):
            case = doc["cases"][name]
            self.assertEqual(case["realized_cents"], 400)
            self.assertEqual(len(case["revisions"]), count)
            self.assertEqual(case["residual_cents"], 0 if name == "after" else None)
        self.assertIsNone(doc["cases"]["before"]["flow_cents"])
        self.assertIsNone(doc["cases"]["partial"]["opening_cents"])
        self.assertIsNone(doc["cases"]["after"]["revisions"][1]["pf"])
        self.assertNotIn(b"kpb-review:", result.stdout)

    def test_package_pin(self):
        self.rejects("PACKAGE_HASH", pack(make_case()), hash_of(b"unrelated"))

    def test_no_statement_file_even_when_packets_are_identical(self):
        data = make_case()
        del data["Cases/after.pdf"]
        self.rejects("MISSING_SOURCE", pack(data))

    def test_resource_bytes_even_if_manifest_is_resealed(self):
        data = make_case()
        data[PLUGIN+"packets/after-R2.html"] += b" "
        self.rejects("RESOURCE_MISMATCH", pack(data))

    def test_wrong_pdf_with_same_length(self):
        data = make_case()
        data["Cases/after.pdf"] = b"x"*len(data["Cases/after.pdf"])
        self.rejects("SOURCE_MISMATCH", pack(data))

    def test_report_or_claim_replaced(self):
        data = make_case()
        data["Evidence/partial-report/report.json"] += b"\n"
        self.rejects("REPORT_MISMATCH", pack(data))
        data = make_case()
        claims = json.loads(data["Evidence/producer.json"])
        claims[0]["uri"] = claims[-1]["uri"]
        data["Evidence/producer.json"] = encode(claims)
        self.rejects("CLAIM_MISMATCH", pack(data))

    def test_identity_and_financial_invariants_after_resealing(self):
        for args, code in ((dict(synthetic=False), "UNSUPPORTED_SCOPE"),
                           (dict(false_zero=True), "LEDGER_MISMATCH"),
                           (dict(broken_ref=True), "SOURCE_MISMATCH"),
                           (dict(broken_link=True), "LINK_MISMATCH"),
                           (dict(bad_parent=True), "REVISION_MISMATCH"),
                           (dict(missing_row=True), "SELECTION_MISMATCH"),
                           (dict(cash_in_net=True), "LEDGER_MISMATCH"),
                           (dict(row_drift=True), "LINK_MISMATCH")):
            with self.subTest(args=args):
                self.rejects(code, pack(make_case(**args)))

    def test_corrupt_archive_and_duplicate_json(self):
        self.rejects("INVALID_ARCHIVE", b"synthetic")
        data = make_case()
        data["H3.json"] = b'{"first":1,"first":2}'
        self.rejects("INVALID_JSON", pack(data))

    def test_colliding_report_evidence_despite_coherent_packet_hashes(self):
        for defect in ("amount", "commission", "row", "balance"):
            with self.subTest(defect=defect):
                self.rejects("EVIDENCE_MISMATCH", pack(make_case(evidence_error=defect)))

    def test_reject_path_alias(self):
        data = make_case()
        data["Cases/../after.pdf"] = b""
        self.rejects("UNSAFE_MEMBER", pack(data))


if __name__ == "__main__":
    unittest.main(verbosity=2)
