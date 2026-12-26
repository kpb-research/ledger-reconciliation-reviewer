"""New writer for the narrow five-packet envelope. No product code or ingestion."""
import copy
import html
import io
import re
import zipfile
from fractions import Fraction

import verify as v
from ledger import ROOT, compute, require, totals, usd

# Required wire identifiers. These label simulated resources, never Git commits.
def token(label):
    return v.sha(("fictional-usd/v1/" + label).encode())


BUILD = {key: token(key)[:40] for key in ("head", "tree")}
CORE = token("core")[:40]
GRANTS = v.PLUGIN + "server/grants.json"
PERIOD = dict(start="T0", end="T8")
ACCOUNT = dict(account="fictional", currency="USD")
ROLES = ("unclassified", "withdrawal", "missing")


def archive(files):
    """Use stored entries, fixed timestamps, permissions and member order."""
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as out:
        for key, value in sorted(files.items()):
            info = zipfile.ZipInfo(key, (2000, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            out.writestr(info, value)
    return stream.getvalue()


def seal(members):
    index = {k: dict(bytes=len(b), sha256=v.sha(b)) for k, b in members.items()}
    manifest = dict(format="kpb-private-standalone/1", files=index, core=CORE, **BUILD)
    return archive({**members, "MANIFEST.json": v.canonical(manifest)})


def companion(data, role):
    require(role in ROLES, "Unknown packet role")
    item = copy.deepcopy(data)
    if role == "unclassified":
        item["coverage"] = "partial"
    if role == "missing":
        item["opening"] = None
    return item


def page_lines(data):
    lines = []
    for trade in data["fills"]:
        for side in ("entry", "exit"):
            lines.append(f"T{len(lines)+1}   {trade['id']}   {side:<6} {trade['units']:>5} units at {trade[side]} USD")
    label = "withdrawal" if data["coverage"] == "complete" else "unclassified"
    lines += ["T7   W1   "+label+"   "+data["flows"][0]["amount"]+" USD",
              "T0   Opening   "+(data["opening"] or "UNKNOWN"),
              "T8   Closing   "+data["closing"]]
    return lines


def source_page(data):
    raw = (ROOT / "form.pdf").read_bytes()
    for n, line in enumerate(page_lines(data), 1):
        key = f"SLOT_{n}".ljust(64, "_").encode()
        # Byte-for-byte width preserves both stream length and xref positions.
        require(raw.count(key) == 1 and re.fullmatch(r"[A-Za-z0-9. -]{1,64}", line),
                "Invalid form or evidence line")
        raw = raw.replace(key, line.ljust(64).encode())
    return raw


def fill_rows(data, result, digest):
    rows = []
    for trade, value in zip(data["fills"], result["trades"]):
        leg = {}
        for side in ("entry", "exit"):
            number = len(rows)*2 + len(leg) + 1
            ident = trade["id"] + "-" + side
            leg[side] = dict(id=ident, at=f"T{number}", broker_id=ident, price=trade[side],
                             units=trade["units"], commission="0.00", deal_fee="0.00", swap="0.00",
                             refs=[digest + f":p1:L{number}"])
        net = usd(value["net_cents"])
        rows.append(dict(id=trade["id"], gross=net, fee="0.00", net=net, legs=[leg]))
    return rows


def statement(data, result, key):
    unknown = result["flow_cents"] is None
    zero = None if unknown else "0.00"
    net = usd(result["full"]["net_cents"])
    ledger = dict(**ACCOUNT, **PERIOD, opening_balance=data["opening"], closing_balance=data["closing"],
                  realized_net=net, observed_realized_net=net, external_net=usd(result["flow_cents"]),
                  internal_net=zero, administrative_net=zero, residual=usd(result["residual_cents"]),
                  explained_balance=usd(result["explained_cents"]), status=result["status"],
                  reason_code=next(iter(result["reasons"]), None), refs=[key+":p1:L8", key+":p1:L9"])
    posting = dict(amount=data["flows"][0]["amount"], ticket="W1", at="T7", row="p1:L7",
                   ref=key+":p1:L7", phase="before_valuation",
                   classification="unclassified" if unknown else "withdrawal")
    fields = {k: ledger[k] for k in ("external_net", "realized_net", "residual", "explained_balance")}
    fields.update(opening=data["opening"], balance=data["closing"], fees="0.00")
    controls = {k: dict(value_exact=x, status="HOLD" if x is None else "RELEASED")
                for k, x in fields.items()}
    basis = dict(source_class="GENERATED_SYNTHETIC", cohort_grain="complete_flat_to_flat_campaign",
                 posting=posting, controls=controls, gross=net, signed_costs="0.00",
                 balance_change=usd(result["change_cents"]))
    return ledger, basis


def evidence_report(identity, rows, ledger, post):
    source = identity["inputs"][0]
    events = [dict(**fill, **ACCOUNT, kind="fill") for row in rows for fill in row["legs"][0].values()]
    events.append(dict(**ACCOUNT, at=post["at"], kind=post["classification"], amount=post["amount"],
                       broker_id=post["ticket"], boundary_phase=post["phase"], refs=[post["ref"]],
                       field_refs={"amount": [post["ref"]]}))
    refs = [e["refs"][0] for e in events] + ledger["refs"]
    evidence = {ref: dict(row=ref.split(":", 1)[1], sha256=source["sha256"], source_names=[source["name"]])
                for ref in refs}
    return dict(candidate=CORE, run_id=identity["run"], period=PERIOD, inputs=[source],
                definition_sha256=identity["definitions"], config_hash=identity["config"],
                method={"version": identity["method"]}, evidence=evidence,
                tables=dict(accounts=[dict(roll_forward=ledger)], events=events))


def selected(rows):
    part = totals([v.cents(row["net"]) for row in rows])
    pf = Fraction(part["pf"]) if part["pf"] is not None else None
    ratio = None if pf is None else dict(n=str(pf.numerator), d=str(pf.denominator))
    return dict(included=[r["id"] for r in rows],
                all=dict(count=len(rows), gains=usd(part["positive_cents"]),
                         pain=usd(part["absolute_negative_cents"]), net=usd(part["net_cents"]), pf=ratio))


def packet_bytes(doc, rev):
    parent = doc["parent"] or "Original report"
    return (f'<!doctype html><meta charset="utf-8"><title>Synthetic receipt</title>'
            f'<code>Revision SHA-256 {rev}<br>Parent {parent}</code>'
            f'<pre>{html.escape(v.canonical(doc).decode())}</pre>').encode()


class Writer:
    def __init__(self):
        self.files, self.grants, self.index, self.claims = {}, {}, {}, []

    def emit(self, name, doc):
        rev = v.sha(v.canonical(doc))
        packet = packet_bytes(doc, rev)
        size, digest = len(packet), v.sha(packet)
        for folder in ("Evidence/", v.PLUGIN+"packets/"):
            self.files[folder+name+".html"] = packet
        identity = doc["facts"]["identity"]
        run, number = identity["run"], doc["number"]
        path = f"runs/{run}/reviews/{rev}/packet/{digest}"
        ledger = {k: val for k, val in doc["facts"]["ledger"].items() if k != "refs"}
        claim = dict(schema="kpb.review.read/1", build=BUILD, revision=rev,
                     packet_sha256=digest, uri="kpb-review://"+path, identity=identity,
                     ledger=ledger, basis=doc["statement"], selected=doc["result"])
        for key in ("number", "window", "parent", "previous", "classification_from"):
            claim[key] = doc[key]
        self.claims.append(claim)
        self.index[name] = dict(number=number, bytes=size, rev=rev, route="/api/"+path, run=run,
                                sha256=digest, source=identity["inputs"][0]["sha256"],
                                report=identity["report"])
        self.grants[name+".html"] = dict(number=number, size=size, run=run, revision=rev,
                                        sha256=digest, canonical_sha256=v.sha(v.canonical(claim)))
        return rev

    def add(self, role, data, correction):
        result = compute(data)
        pdf = source_page(data)
        key = v.sha(pdf)
        source = dict(name=role+".pdf", occurrence=1, bytes=len(pdf), sha256=key)
        self.files["Cases/"+source["name"]] = pdf
        identity = dict(**ACCOUNT, period=PERIOD, inputs=[source], method="isolated-mt5/3",
                        core=CORE, run=token(key)[:24], definitions=token("paired-long"),
                        config=token("cost-free"))
        ledger, basis = statement(data, result, key)
        rows = fill_rows(data, result, key)
        report = v.canonical(evidence_report(identity, rows, ledger, basis["posting"]))
        self.files["Evidence/"+role+"-report/report.json"] = report
        identity["report"] = v.sha(report)
        facts = dict(rows=rows, ledger=ledger, identity=identity, hold=None)
        previous = parent = None
        for number in ([1] if role == "missing" else [1, 2]):
            window = PERIOD if number == 1 else dict(start="T0", end="T2")
            selection = selected(rows if number == 1 else rows[:1])
            doc = dict(schema="kpb.review/1", review_build=BUILD, facts=facts, statement=basis,
                       options={}, classification_from=correction, previous=previous, parent=parent,
                       result=selection, window=window, number=number)
            parent = self.emit(f"{role}-R{number}", doc)
            previous = dict(number=number, window=window, result=selection)
        return dict(identity=identity, controls=basis["controls"], posting=basis["posting"],
                    status=ledger["status"], reason=ledger["reason_code"],
                    external_net=ledger["external_net"], residual=ledger["residual"])

    def members(self, data):
        link = self.add("unclassified", companion(data, "unclassified"), None)
        self.add("withdrawal", data, link)
        self.add("missing", companion(data, "missing"), None)
        self.files[GRANTS] = v.canonical(dict(format="kpb-grants/1", core=CORE, build=BUILD,
                                            allow=self.grants))
        self.files["Evidence/producer.json"] = v.canonical(self.claims)
        self.files["H3.json"] = v.canonical(dict(**BUILD, core=CORE, packet_index=self.index,
                                                first=self.index["unclassified-R1"]))
        return self.files


def build(data):
    result = compute(data)
    require(result["build_limit"] is None, result["build_limit"])
    return seal(Writer().members(data))
