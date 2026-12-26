"""Build and inspect the exact allowlisted candidate using the standard library."""
import argparse
import hashlib
import io
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import ledger
import package as p
import replay

FILES = sorted("""
README.md cases/open.json cases/withdrawal.json controls.py docs/contract.md
docs/provenance.md docs/upstream.md form.pdf ledger.py package.py replay.py reviewer.py
saved/pin.txt saved/replay.json saved/review.zip test_reviewer.py test_verify.py
tools/browser_check.py tools/form.py tools/release.py verify.py web/app.js web/index.html web/style.css
""".split())
UPSTREAM = {
    "docs/upstream.md": "c8fe24cf2886bcc183b0dc801fff4536d18aacdd1293cc89d979fbe66ae5d157",
    "test_verify.py": "07ab8cca3bca47716f4d8971a0b7d87f4b9bcb4355092daadd9d383def940506",
    "verify.py": "72bbd536cd911fa4a0f10a8e609b914652336ec9ed34374d421d8f075a8513d6",
}
NAME = "ledger-review.zip"
PIN = "f7015054d5bc2d85c723249cb0848ad5e5dae9655f642c1fd370cf4f51e4608d"
PATTERNS = {
    "mailbox": rb"(?i)[a-z0-9._%+-]+@[a-z0-9.-]+[.][a-z]{2,}",
    "local path": rb"(?:/(?:Users|workspace|home|private|Volumes)/|[a-zA-Z]:\\Users\\)",
    "secret markers": rb"(?i)(?:-----BEGIN [ A-Z]*PRIVATE KEY|AKIA[A-Z0-9]{16}|github_pat_[a-z0-9_]{24,}|gh[pousr]_[A-Za-z0-9]{25,}|sk-[a-z0-9_-]{24,}|Bearer [a-z0-9_.-]{18,})",
    "remote URL": rb"(?i)https?://(?!127[.]0[.]0[.]1(?=[:/]))[a-z0-9]",
    "private key material": rb'(?i)(?:password|api_key|access_token|secret_key)\s*[:=]\s*["\x27][^"\x27]{6,}',
}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def entry(raw):
    return {"bytes":len(raw), "sha256":digest(raw)}


def encoded(obj):
    return (json.dumps(obj, indent=2, sort_keys=True)+"\n").encode()


def scan(path, raw):
    for label, pattern in PATTERNS.items():
        check(not re.search(pattern, raw), path+" failed scan for "+label)
    if path.endswith(".pdf"):
        check(raw.startswith(b"%PDF-") and raw.rstrip().endswith(b"%%EOF"), path+" PDF boundary")
        check(not re.search(rb"/(JavaScript|JS|URI|EmbeddedFile|Launch|OpenAction|AA|Encrypt|Filter)\b", raw),
              path+" unexpected PDF feature")
    elif not path.endswith(".zip"):
        raw.decode("utf-8")
        check(b"\x00" not in raw, "NUL in "+path)
        if path.endswith(".html"):
            check(not re.search(rb"(?i)<(?:iframe|object|embed|base|formaction)\b",raw),
                  "Active embedding in "+path)
            if path != "web/index.html":
                check(b"<script" not in raw.lower(), "Active receipt")


def unpack(raw, names):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        check(z.namelist() == sorted(names) and not z.comment, "Member inventory mismatch")
        check(z.testzip() is None, "CRC mismatch")
        files = {}
        for info in z.infolist():
            check(info.external_attr == 0o100644 << 16 and not info.extra and not info.comment
                  and info.compress_type == zipfile.ZIP_STORED, "Unexpected metadata")
            raw_member = z.read(info)
            scan(info.filename, raw_member)
            files[info.filename] = raw_member
        return files


def candidate():
    payload = {}
    for name in FILES:
        target = ROOT/name
        check(target.resolve() == target and target.is_file(), "Missing or linked file "+name)
        payload[name] = target.read_bytes()
    for name, expected in UPSTREAM.items():
        check(digest(payload[name]) == expected, "Source drift "+name)
    check(digest(payload["saved/review.zip"]) == PIN, "Unexpected saved archive")
    replay.saved()
    index = {path: {**entry(raw), "origin":"upstream" if path in UPSTREAM else "new"}
             for path, raw in payload.items()}
    payload["SOURCE_MANIFEST.json"] = encoded({
        "scope":"Payload only. This generated inventory excludes itself.",
        "base":"7455b7036bb2b254ce746a38da1b90b0095647de",
        "base_tree":"8e0f149cfccdc33c6bf809acdee9f846b1c84fd3", "files":index})
    return p.archive(payload)


def audit(raw, expected):
    check(raw == expected, "Candidate differs from allowlisted rebuild")
    outer = unpack(raw, FILES+["SOURCE_MANIFEST.json"])
    saved = outer["saved/review.zip"]
    names = list(p.Writer().members(ledger.read("withdrawal")))+["MANIFEST.json"]
    inner = unpack(saved, names)
    check(len(inner)==20, "Expected 20 receipt members")
    manifest = json.loads(inner["MANIFEST.json"])
    for k, val in inner.items():
        if k != "MANIFEST.json":
            check(manifest["files"][k] == entry(val), "Inner manifest mismatch")
    check(len(manifest["files"]) == 19, "Unexpected manifest key")
    return dict(archive=entry(raw), files={k:entry(val) for k,val in outer.items()},
                receipt_members={k:entry(val) for k,val in inner.items()},
                checks=["allowlist and exact rebuild","original source pins","nested inventory",
                        "saved replay", "ZIP metadata and CRC","PDF active content","inert receipt HTML",
                        *PATTERNS],
                scope="Bounded checks on known synthetic bytes. No authorship or publication decision.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="new output folder, or ZIP for --check")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    raw = candidate()
    if args.check:
        print(encoded(audit(args.path.read_bytes(),raw)).decode(),end="")
        return
    args.path.mkdir()
    archive = args.path/NAME
    archive.write_bytes(raw)
    report = audit(archive.read_bytes(),raw)
    (args.path/"release-scan.json").write_bytes(encoded(report))
    with zipfile.ZipFile(archive) as z:
        (args.path/"SOURCE_MANIFEST.json").write_bytes(z.read("SOURCE_MANIFEST.json"))
    (args.path/"SHA256SUMS").write_text(digest(raw)+"  "+NAME+"\n",encoding="ascii")
    print(digest(raw),NAME)


if __name__ == "__main__":
    main()
