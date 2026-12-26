"""Check a pinned synthetic receipt archive without extracting or running it."""

import argparse
import hashlib
import html
import io
import json
import os
import re
import stat
import sys
import zipfile
import zlib
from fractions import Fraction

PLUGIN = "Desktop/plugins/kpb-quant-review/"
MAX_ARCHIVE = 48 * 1024 * 1024
MAX_MEMBER = 3 * 1024 * 1024  # Applies to the documents actually opened.
HEX = r"[a-f0-9]{64}"


class Refusal(Exception):
    """Public error code. Do not pass untrusted content as the message."""


def require(condition, code):
    if not condition:
        raise Refusal(code)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def decode(raw):
    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), "INVALID_JSON")
        return result

    def invalid(_):
        raise Refusal("INVALID_JSON")

    try:
        value = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)
        canonical(value)  # Also rejects overflow to infinity and invalid UTF-8.
        return value
    except (ValueError, RecursionError) as exc:
        raise Refusal("INVALID_JSON") from exc


def pinned_bytes(path, pin):
    require(re.fullmatch(HEX, pin), "PACKAGE_HASH")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= MAX_ARCHIVE, "INVALID_ARCHIVE")
        raw = f.read(MAX_ARCHIVE + 1)
    require(len(raw) == info.st_size and sha(raw) == pin, "PACKAGE_HASH")
    return raw


class Documents:
    """Read a bounded subset, by exact member name, from one immutable byte string."""

    def __init__(self, archive):
        self.archive = archive
        items = archive.infolist()
        require(1 <= len(items) <= 512, "INVALID_ARCHIVE")
        seen = set()
        for item in items:
            name = item.filename.rstrip("/")
            mode = stat.S_IFMT(item.external_attr >> 16)
            require(item.orig_filename == item.filename and "\\" not in name
                    and ":" not in name and name.casefold() not in seen
                    and all(part not in ("", ".", "..") for part in name.split("/"))
                    and not item.flag_bits & 1 and mode in (0, stat.S_IFREG, stat.S_IFDIR),
                    "UNSAFE_MEMBER")
            seen.add(name.casefold())
        self.manifest = decode(self.raw("MANIFEST.json"))
        self.index = self.manifest["files"]
        require(self.manifest["format"] == "kpb-private-standalone/1", "UNSUPPORTED_SCOPE")

    def raw(self, name, code="MISSING_MEMBER"):
        try:
            item = self.archive.getinfo(name)
        except KeyError as exc:
            raise Refusal(code) from exc
        require(not item.is_dir() and 0 < item.file_size <= MAX_MEMBER, "INVALID_ARCHIVE")
        with self.archive.open(item) as f:
            data = f.read(MAX_MEMBER + 1)
        require(len(data) == item.file_size, "INVALID_ARCHIVE")
        return data

    def read(self, name, missing="MISSING_MEMBER"):
        raw = self.raw(name, missing)
        require(self.index.get(name) == {"bytes": len(raw), "sha256": sha(raw)}, "MANIFEST_MISMATCH")
        return raw

    def json(self, name):
        return decode(self.read(name))


def unpack(data):
    text = data.decode("utf-8")
    require(text.count("<pre>") == text.count("</pre>") == 1, "INVALID_PACKET")
    body = text.partition("<pre>")[2].partition("</pre>")[0]
    receipt = decode(html.unescape(body))
    revision = sha(canonical(receipt))
    parent = receipt["parent"] or "Original report"
    mark = f"Revision SHA-256 {revision}<br>Parent {parent}</code>"
    require(text.count(mark) == 1, "REVISION_MISMATCH")
    require(receipt["schema"] == "kpb.review/1" and
            receipt["statement"]["source_class"] == "GENERATED_SYNTHETIC" and
            receipt["statement"]["cohort_grain"] == "complete_flat_to_flat_campaign"
            and not receipt["facts"]["hold"], "UNSUPPORTED_SCOPE")
    return receipt, revision


def crosscheck_report(report, facts, posting, source):
    """Require independent agreement of the report tables and the saved presentation."""
    error = "EVIDENCE_MISMATCH"
    ledger, tables = facts["ledger"], report["tables"]
    require(len(tables["accounts"]) == 1, error)
    full = tables["accounts"][0]["roll_forward"]
    require(all(k in full and canonical(full[k]) == canonical(v) for k, v in ledger.items()), error)

    def check_locator(ref):
        evidence = report["evidence"].get(ref)
        require(evidence and evidence["sha256"] == source["sha256"]
                and evidence["source_names"] == [source["name"]]
                and ref == source["sha256"] + ":" + evidence["row"], error)

    events = tables["events"]
    require(all(e["account"] == ledger["account"] and
                e["currency"] == ledger["currency"] for e in events), error)
    cash = [e for e in events if e["kind"] != "fill"]
    require(len(cash) == 1, error)
    movement, pointer = cash[0], posting["ref"]
    check_locator(pointer)
    require(pointer in movement["refs"] and pointer in movement["field_refs"]["amount"]
            and all(movement[key] == posting[claim] for key, claim in (
                ("at", "at"), ("broker_id", "ticket"), ("boundary_phase", "phase"),
                ("amount", "amount"), ("kind", "classification"))), error)

    # This profile has one statement and no repeated fill identifiers in the report.
    by_id = {e["id"]: e for e in events if e["kind"] == "fill"}
    require(len(by_id) == len(events) - 1, error)
    represented = set()
    for row in facts["rows"]:
        for leg in row["legs"]:
            for side in ("entry", "exit"):
                fill = leg[side]
                event = by_id.get(fill["id"])
                require(event and all(event[k] == fill[k] for k in
                        ("at", "broker_id", "commission", "deal_fee", "swap")), error)
                represented.add(fill["id"])
                for ref in fill["refs"]:
                    require(ref in event["refs"], error)
                    check_locator(ref)
    require(represented == by_id.keys(), error)


def source_check(files, stem, doc):
    facts = doc["facts"]
    identity, ledger = facts["identity"], facts["ledger"]
    require(identity["currency"] == "USD" and identity["method"] == "isolated-mt5/3",
            "UNSUPPORTED_SCOPE")
    require(len(identity["inputs"]) == 1, "SOURCE_MISMATCH")
    record = identity["inputs"][0]
    pdf_name = stem + ".pdf"
    raw = files.read("Cases/" + pdf_name, "MISSING_SOURCE")
    key = sha(raw)
    require(record == dict(sha256=key, name=pdf_name, bytes=len(raw), occurrence=1)
            and type(record["occurrence"]) is int, "SOURCE_MISMATCH")
    posting = doc["statement"]["posting"]
    require(re.fullmatch(r"p[1-9]\d*:L[1-9]\d*", posting["row"])
            and posting["ref"] == key + ":" + posting["row"], "SOURCE_MISMATCH")
    raw = files.read(f"Evidence/{stem}-report/report.json", "MISSING_REPORT")
    require(sha(raw) == identity["report"], "REPORT_MISMATCH")
    report = decode(raw)
    require(all(report[k] == identity[field] for k, field in (
        ("candidate", "core"), ("run_id", "run"), ("definition_sha256", "definitions"),
        ("config_hash", "config"), ("period", "period"), ("inputs", "inputs")))
        and report["method"]["version"] == identity["method"], "REPORT_MISMATCH")
    require(identity["core"] == files.manifest["core"] and
            identity["period"] == {k: ledger[k] for k in ("start", "end")} and
            all(identity[k] == ledger[k] for k in ("account", "currency")), "IDENTITY_MISMATCH")
    crosscheck_report(report, facts, posting, record)
    return key


def resource(files, filename, grant, index, claims, build):
    pattern = re.fullmatch(r"([a-z0-9][a-z0-9_-]{0,63})-R([12])\.html", filename)
    require(pattern is not None, "UNSUPPORTED_SCOPE")
    stem, num = pattern[1], int(pattern[2])
    raw = files.read("Evidence/" + filename)
    packet = sha(raw)
    require(files.read(PLUGIN + "packets/" + filename) == raw, "RESOURCE_MISMATCH")
    doc, rev = unpack(raw)
    identity = doc["facts"]["identity"]
    run = identity["run"]
    require(doc["review_build"] == build and type(doc["number"]) is int and doc["number"] == num
            and re.fullmatch(r"[a-f0-9]{24}", run), "IDENTITY_MISMATCH")
    key = source_check(files, stem, doc)
    path = f"runs/{run}/reviews/{rev}/packet/{packet}"
    expected = dict(run=run, rev=rev, report=identity["report"], source=key,
                    number=num, bytes=len(raw), sha256=packet, route="/api/" + path)
    require(canonical(index[filename[:-5]]) == canonical(expected), "INDEX_MISMATCH")
    claim = claims.pop(packet, None)
    require(claim is not None and claim["schema"] == "kpb.review.read/1"
            and claim["uri"] == "kpb-review://" + path and claim["revision"] == rev
            and claim["build"] == build and claim["identity"] == identity
            and claim["selected"] == doc["result"] and claim["basis"] == doc["statement"]
            and claim["ledger"] == {k: v for k, v in doc["facts"]["ledger"].items() if k != "refs"}
            and all(claim[k] == doc[k] for k in
                    ("number", "parent", "previous", "window", "classification_from")),
            "CLAIM_MISMATCH")
    authorized = dict(run=run, number=num, revision=rev, size=len(raw), sha256=packet,
                      canonical_sha256=sha(canonical(claim)))
    require(canonical(grant) == canonical(authorized), "GRANT_MISMATCH")
    return stem, num, doc, rev


def cents(value):
    if value is None:
        return None
    require(isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,16}(?:\.[0-9]{1,2})?", value),
            "INVALID_AMOUNT")
    whole, _, frac = value.lstrip("-").partition(".")
    return (-1 if value.startswith("-") else 1) * (int(whole) * 100 + int(frac.ljust(2, "0")))


def ledger_check(doc):
    """Cross-foot saved figures for the single-posting, two-endpoint profile only."""
    facts, basis = doc["facts"], doc["statement"]
    ledger = facts["ledger"]
    post = basis["posting"]
    verify_fields = dict(opening="opening_balance", balance="closing_balance",
                         external_net="external_net", realized_net="realized_net",
                         residual="residual", explained_balance="explained_balance")
    shown_values = {k: ledger[v] for k, v in verify_fields.items()}
    shown_values["fees"] = basis["signed_costs"]
    for field, value in shown_values.items():
        shown = basis["controls"][field]
        require(shown["value_exact"] == value and
                shown["status"] == ("HOLD" if value is None else "RELEASED"), "LEDGER_MISMATCH")
    opening, close = cents(ledger["opening_balance"]), cents(ledger["closing_balance"])
    flow, net = cents(ledger["external_net"]), cents(ledger["realized_net"])
    gap, explained = cents(ledger["residual"]), cents(ledger["explained_balance"])
    change, gross, costs = (cents(basis[k]) for k in ("balance_change", "gross", "signed_costs"))
    amount = cents(post["amount"])
    require(net == gross + costs == cents(ledger["observed_realized_net"])
            and close is not None and change == (None if opening is None else close - opening),
            "LEDGER_MISMATCH")
    require(amount < 0 and post["phase"] == "before_valuation"
            and post["classification"] in ("unclassified", "withdrawal"), "UNSUPPORTED_SCOPE")
    if post["classification"] == "unclassified":
        require(opening is not None and flow is None and gap is None and explained is None,
                "LEDGER_MISMATCH")
        status, reason = "UNKNOWN", "FLOW_COVERAGE"
    else:
        require(flow == amount and cents(ledger["internal_net"]) == 0
                and cents(ledger["administrative_net"]) == 0, "LEDGER_MISMATCH")
        if opening is None:
            require(gap is None and explained is None, "LEDGER_MISMATCH")
            status, reason = "UNKNOWN", "BALANCE_ENDPOINTS"
        else:
            require(opening + net + flow == explained == close and gap == 0, "LEDGER_MISMATCH")
            status, reason = "MATCH", None
    require((ledger["status"], ledger["reason_code"]) == (status, reason), "LEDGER_MISMATCH")
    return dict(classification=post["classification"], opening_cents=opening, closing_cents=close,
                flow_cents=flow, change_cents=change, gross_cents=gross, costs_cents=costs,
                realized_cents=net, ledger_status=status, reason=reason, residual_cents=gap,
                observation_cents=amount, source_row=post["row"])


def execution_rows(doc):
    """Remove only the changed source digest from the two fill locators."""
    facts = doc["facts"]
    source = facts["identity"]["inputs"][0]["sha256"]
    rows = decode(canonical(facts["rows"]))
    require(0 < len(rows) <= 1000, "SELECTION_MISMATCH")
    for row in rows:
        require(cents(row["gross"]) + cents(row["fee"]) == cents(row["net"]), "LEDGER_MISMATCH")
        require(row["legs"], "SOURCE_MISMATCH")
        for leg in row["legs"]:
            for side in ("entry", "exit"):
                refs = leg[side]["refs"]
                require(refs and all(re.fullmatch(source + r":p[1-9]\d*:L[1-9]\d*", x) for x in refs),
                        "SOURCE_MISMATCH")
                leg[side]["refs"] = [x[65:] for x in refs]
    return rows


def selection(doc):
    rows, result = doc["facts"]["rows"], doc["result"]
    chosen = result["included"]
    indices = {r["id"]: cents(r["net"]) for r in rows}
    require(chosen and len(indices) == len(rows) and len(chosen) == len(set(chosen)) and
            set(chosen) <= indices.keys(), "SELECTION_MISMATCH")
    if doc["number"] == 1:
        require(len(chosen) == len(rows), "SELECTION_MISMATCH")
        require(all(doc["window"][k] == doc["facts"]["identity"]["period"][k]
                    for k in ("start", "end")), "SELECTION_MISMATCH")
    pos = sum(max(0, indices[k]) for k in chosen)
    neg = sum(max(0, -indices[k]) for k in chosen)
    part = result["all"]
    require(type(part["count"]) is int and part["count"] == len(chosen)
            and cents(part["gains"]) == pos and cents(part["pain"]) == neg
            and cents(part["net"]) == pos - neg, "SELECTION_MISMATCH")
    pf = Fraction(pos, neg) if neg else None
    expected = None if pf is None else {"n": str(pf.numerator), "d": str(pf.denominator)}
    require(part["pf"] == expected, "SELECTION_MISMATCH")
    return dict(count=len(chosen), positive_cents=pos, absolute_negative_cents=neg,
                net_cents=pos-neg, pf=str(pf) if pf is not None else None)


def compare_correction(before, after):
    link = after["classification_from"]
    old, current = before["facts"], after["facts"]
    require(link and link["identity"] == old["identity"]
            and link["posting"] == before["statement"]["posting"]
            and link["controls"] == before["statement"]["controls"]
            and link["reason"] == old["ledger"]["reason_code"]
            and all(link[k] == old["ledger"][k] for k in ("status", "residual", "external_net")),
            "LINK_MISMATCH")
    for field in ("identity", "ledger"):
        keep = ("account", "currency", "config", "period", "definitions") if field == "identity" else (
            "opening_balance", "closing_balance", "realized_net")
        require(all(old[field][k] == current[field][k] for k in keep), "LINK_MISMATCH")
    require(all(before["statement"]["posting"][k] == after["statement"]["posting"][k]
                for k in ("at", "amount", "phase", "ticket", "row"))
            and all(before["statement"][k] == after["statement"][k] for k in ("gross", "signed_costs"))
            and execution_rows(before) == execution_rows(after), "LINK_MISMATCH")


def review(files):
    h3, grants = files.json("H3.json"), files.json(PLUGIN+"server/grants.json")
    build = {k: h3[k] for k in ("head", "tree")}
    require(all(re.fullmatch(r"[a-f0-9]{40}", h3[k]) and files.manifest[k] == h3[k]
                for k in ("head", "tree", "core")) and grants["build"] == build
            and grants["core"] == h3["core"] and grants["format"] == "kpb-grants/1", "IDENTITY_MISMATCH")
    index = h3["packet_index"]
    projections = files.json("Evidence/producer.json")
    claims = {x["packet_sha256"]: x for x in projections}
    require(len(grants["allow"]) == len(index) == len(projections) == len(claims) == 5, "COUNT_MISMATCH")
    records = {}
    for filename, grant in grants["allow"].items():
        stem, number, doc, rev = resource(files, filename, grant, index, claims, build)
        records.setdefault(stem, {})[number] = (doc, rev)
    require(len(records) == 3 and not claims, "COUNT_MISMATCH")
    cases, roles, sources, runs = {}, {}, set(), set()
    for stem, versions in records.items():
        require(1 in versions, "REVISION_MISMATCH")
        parent, rev = versions[1]
        require(parent["parent"] is None and parent["previous"] is None, "REVISION_MISMATCH")
        facts = parent["facts"]
        sources.add(facts["identity"]["inputs"][0]["sha256"])
        runs.add(facts["identity"]["run"])
        outcome = ledger_check(parent)
        role = outcome["reason"] or "MATCH"
        require(role not in roles and (role == "MATCH") == bool(parent["classification_from"]),
                "LINK_MISMATCH")
        roles[role] = stem
        rows = execution_rows(parent)
        require(sum(cents(x["gross"]) for x in rows) == outcome["gross_cents"]
                and sum(cents(x["fee"]) for x in rows) == outcome["costs_cents"], "LEDGER_MISMATCH")
        outcome["revisions"] = [selection(parent)]
        if role != "BALANCE_ENDPOINTS":
            require(2 in versions, "REVISION_MISMATCH")
            child = versions[2][0]
            require(child["parent"] == rev and child["window"] != parent["window"]
                    and child["previous"] == {k: parent[k] for k in ("number", "result", "window")}
                    and all(canonical(child[k]) == canonical(parent[k]) for k in
                            ("facts", "statement", "options", "classification_from")), "REVISION_MISMATCH")
            outcome["revisions"].append(selection(child))
        else:
            require(len(versions) == 1, "REVISION_MISMATCH")
        cases[stem] = outcome
    require(len(runs) == len(sources) == 3, "LINK_MISMATCH")
    start, fixed = roles["FLOW_COVERAGE"], roles["MATCH"]
    compare_correction(records[start][1][0], records[fixed][1][0])
    for rev in (1, 2):
        require(all(records[start][rev][0][k] == records[fixed][rev][0][k] for k in ("window", "result")),
                "LINK_MISMATCH")
    require(h3["first"] == index[start+"-R1"], "INDEX_MISMATCH")
    return dict(scope="synthetic saved evidence", resources=len(index), cases=cases,
                packets={k: {f: v[src] for f, src in (
                    ("bytes", "bytes"), ("sha256", "sha256"), ("input_sha256", "source"),
                    ("report_sha256", "report"), ("revision", "rev"))} for k, v in index.items()})


def display(record):
    def money(value):
        if value is None:
            return "UNKNOWN"
        return ("-" if value < 0 else "") + f"{abs(value)//100:,}.{abs(value)%100:02d}"

    lines = ["SAVED REVIEW  /  Synthetic evidence in USD",
             "5 packet resources match the supplied archive and their linked source bytes."]
    order = {"FLOW_COVERAGE": 0, None: 1, "BALANCE_ENDPOINTS": 2}
    for name, item in sorted(record["cases"].items(), key=lambda kv: order[kv[1]["reason"]]):
        label = item["reason"] or "MATCH"
        title = "MATCH" if label == "MATCH" else "UNKNOWN / " + label
        lines.append(f"\n{name}.pdf   {item['source_row']}   {title}")
        lines.append("  Balance    " + money(item["opening_cents"]) + " to " + money(item["closing_cents"])
                     + "    Change " + money(item["change_cents"]))
        lines.append("  Posting    " + money(item["observation_cents"]) + "    Classified flow "
                     + money(item["flow_cents"]) + "    Residual " + money(item["residual_cents"]))
        lines.append("  Trading    Gross " + money(item["gross_cents"]) + "    Costs "
                     + money(item["costs_cents"]) + "    Net " + money(item["realized_cents"]))
        for num, view in enumerate(item["revisions"], 1):
            mode = "Full" if num == 1 else "Filtered"
            lines.append(f"  R{num} {mode:<8} {view['count']} closes    net {money(view['net_cents'])}"
                         f"    PF {view['pf'] or 'UNKNOWN'}")
        lines.append("  " + {
            "FLOW_COVERAGE": "Cash is unclassified. Do not count it as trading profit or loss.",
            "MATCH": "A documented withdrawal closes the gap. The trades and their results are unchanged.",
            "BALANCE_ENDPOINTS": "The source exists but has no opening balance. The gap cannot be computed.",
        }[label])
    lines.extend(["", "PF divides positive closed net by absolute negative closed net.",
                  "Filters affect closes only. The ledger covers the full period.",
                  "Byte and receipt checks only. No PDF interpretation, account performance or native call."])
    return "\n".join(lines)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive")
    cli.add_argument("--sha256", required=True, help="independently trusted SHA-256 of the release ZIP")
    cli.add_argument("--json", action="store_true", help="include resource hashes and integer cents")
    args = cli.parse_args()
    try:
        raw = pinned_bytes(args.archive, args.sha256)
        with zipfile.ZipFile(io.BytesIO(raw), "r") as archive:
            record = review(Documents(archive))
        result = canonical(record).decode() if args.json else display(record)
    except Refusal as exc:
        code = str(exc)
    except (OSError, zipfile.BadZipFile, EOFError, NotImplementedError, zlib.error, RuntimeError):
        code = "INVALID_ARCHIVE"
    except (KeyError, IndexError, TypeError, ValueError, RecursionError, AttributeError, OverflowError):
        code = "INVALID_RECORD"
    else:
        print(result)
        return 0
    print(code, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
