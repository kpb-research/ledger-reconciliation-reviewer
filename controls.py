"""Run isolated mutations against the new package through the unchanged verifier CLI."""
import json
from unittest.mock import patch

import package as p
import verify as v
from ledger import read, require
from replay import invoke, saved


def run():
    valid, record = saved()
    data = read("withdrawal")
    checks = []

    def refused(label, raw, expected, pin=None):
        result = invoke(raw, pin or v.sha(raw))
        require((result.returncode, result.stdout, result.stderr) ==
                (2, b"", (expected+"\n").encode()), label+" did not fail closed")
        checks.append(dict(control=label, outcome=expected, exit=2, stdout_bytes=0))

    refused("Truncated ZIP, matching digest", valid[:-24], "INVALID_ARCHIVE")
    refused("Intact ZIP, stale digest", valid, "PACKAGE_HASH", v.sha(valid+b"!"))
    files = p.Writer().members(data)
    files.pop("Cases/withdrawal.pdf")
    refused("Required source removed", p.seal(files), "MISSING_SOURCE")
    files = p.Writer().members(data)
    files["Cases/withdrawal.pdf"] += b" "
    refused("Changed source, refreshed manifest", p.seal(files), "SOURCE_MISMATCH")
    files = p.Writer().members(data)
    files["Evidence/withdrawal-R1.html"] += b" "
    refused("Changed packet copy", p.seal(files), "RESOURCE_MISMATCH")

    # Mutate a single semantic field BEFORE computing report / revision / grant hashes.
    report = p.evidence_report

    def contradictory(*args):
        obj = report(*args)
        obj["tables"]["events"][-1]["amount"] = "-0.01"
        return obj

    with patch.object(p, "evidence_report", contradictory):
        refused("Contradictory cash evidence, hashes refreshed", p.build(data), "EVIDENCE_MISMATCH")

    statement = p.statement

    def unsupported(*args):
        ledger, basis = statement(*args)
        basis["source_class"] = "OTHER_PROFILE"
        return ledger, basis

    with patch.object(p, "statement", unsupported):
        refused("Unsupported source profile", p.build(data), "UNSUPPORTED_SCOPE")

    selected = p.selected

    def fake_pf(rows):
        part = selected(rows)
        if len(rows) == 1:
            part["all"]["pf"] = {"n": "1", "d": "1"}
        return part

    with patch.object(p, "selected", fake_pf):
        refused("Invented PF with zero losses", p.build(data), "SELECTION_MISMATCH")
    data["closing"] = "3855.01"
    refused("Nonzero residual sent to original", p.seal(p.Writer().members(data)), "LEDGER_MISMATCH")
    r2 = record["cases"]["withdrawal"]["revisions"][1]
    require(r2["absolute_negative_cents"] == 0 and r2["pf"] is None, "PF must be unknown")
    checks.append(dict(control="Zero PF denominator", outcome="UNKNOWN (null)", exit=0))
    return checks


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
