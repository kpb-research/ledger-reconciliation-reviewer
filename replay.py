"""New bridge. Run the original CLI, then add exact generator and input comparisons."""
import base64
import io
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import package as p
import verify as v
from ledger import ROOT, compute, read, require, totals


def invoke(raw, pin):
    with tempfile.TemporaryDirectory() as directory:
        target = Path(directory) / "review.zip"
        target.write_bytes(raw)
        return subprocess.run([sys.executable, "-ISB", str(ROOT/"verify.py"), str(target),
                               "--sha256", pin, "--json"],
                              timeout=15, cwd=directory, capture_output=True)


def verify_package(data, raw, pin):
    proc = invoke(raw, pin)
    if proc.returncode or proc.stderr:
        code = proc.stderr.decode(errors="replace").strip()
        raise v.Refusal(code if proc.returncode == 2 and not proc.stdout else "REPLAY_FAILED")
    record = v.decode(proc.stdout)
    require(p.build(data) == raw, "Bytes differ from the complete deterministic rebuild")
    for role in p.ROLES:
        case = record["cases"][role]
        expected = compute(p.companion(data, role))
        for field in ("opening_cents", "closing_cents", "observation_cents",
                      "change_cents", "flow_cents", "residual_cents"):
            require(case[field] == expected[field], "Replay disagrees on "+field)
        revisions = [expected["full"]]
        if role != "missing":
            revisions.append(totals([expected["trades"][0]["net_cents"]]))
        require(case["ledger_status"] == expected["status"]
                and case["reason"] == next(iter(expected["reasons"]), None)
                and case["realized_cents"] == expected["full"]["net_cents"]
                and case["revisions"] == revisions, "Ledger or selection mismatch")
    return record


def saved():
    folder = ROOT/"saved"
    pin = (folder/"pin.txt").read_text(encoding="ascii").strip()
    raw = v.pinned_bytes(folder/"review.zip", pin)
    data = read("withdrawal")
    record = verify_package(data, raw, pin)
    require(v.canonical(record)+b"\n" == (folder/"replay.json").read_bytes(),
            "Saved replay output is stale")
    return raw, record


def comparison(data):
    baseline = read("withdrawal")
    result = compute(data)
    original = compute(baseline)
    changes = []
    for key in ("opening", "closing", "flows", "coverage"):
        if data[key] != baseline[key]:
            changes.append(key)
    for x, y in zip(data["fills"], baseline["fills"]):
        changes += [x["id"]+"."+key for key in ("units", "entry", "exit") if x[key] != y[key]]
    return dict(result=result, baseline=original, changed=changes,
                input_sha256=v.sha(v.canonical(data)))


def b64(raw):
    return base64.b64encode(raw).decode("ascii")


def inspect(data):
    comparison_data = comparison(data)
    comparison_data["input_bytes"] = b64(v.canonical(data))
    base = read("withdrawal")
    role = next((r for r in p.ROLES if p.companion(base, r) == data), None)
    if role:
        raw, record = saved()
        origin = "saved"
    elif comparison_data["result"]["build_limit"] is None:
        raw = p.build(data)
        record = verify_package(data, raw, v.sha(raw))
        role, origin = "withdrawal", "rebuilt"
    else:
        return dict(**comparison_data, evidence=None)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        pdf = archive.read(f"Cases/{role}.pdf")
        report = v.decode(archive.read(f"Evidence/{role}-report/report.json"))
        packets = {}
        for key in record["packets"]:
            if key.startswith(role+"-"):
                doc, revision = v.unpack(archive.read(f"Evidence/{key}.html"))
                require(revision == record["packets"][key]["revision"], "Revision mismatch")
                packets[key] = doc
    return dict(**comparison_data, evidence=dict(
        origin=origin, role=role, digest=v.sha(raw), zip=b64(raw), pdf=b64(pdf),
        report=report, packets=packets, lines=p.page_lines(data), replay=record))
