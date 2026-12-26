# Offline receipt check

Verify a saved synthetic review in memory without installing the application. Keep the archive outside this checkout and obtain its trusted digest separately.

## Run

Use Python 3.10 or later with the standard library and zlib on a local POSIX filesystem.

    python3 -ISB test_verify.py
    python3 -ISB verify.py "$ARCHIVE" --sha256 "$TRUSTED_SHA256"
    python3 -ISB verify.py "$ARCHIVE" --sha256 "$TRUSTED_SHA256" --json

ARCHIVE points to the original ZIP. TRUSTED_SHA256 is the 64-character lowercase digest from the independent delivery receipt. A digest from an unknown archive cannot establish its provenance. The tests build inert, fictional examples in a temporary directory. They require no product input.

## Read the result

The verifier supports a narrow synthetic USD profile with three statements and five saved packets. It requires one negative posting before valuation, two linked reviews with two revisions each, and one review lacking an opening balance. The first revision covers all closes. The second changes the selection. The statement ledger must stay unchanged. A withdrawal changes the cash classification while the trading result stays fixed.

UNKNOWN / FLOW_COVERAGE means the movement was observed without adequate classification. UNKNOWN / BALANCE_ENDPOINTS means the opening balance is missing. A zero residual requires a complete reconciliation. JSON represents an unknown amount as null. Money in JSON uses integer cents. PF is the ratio of positive net outcomes to absolute negative net outcomes over the selected closes. A zero denominator leaves PF unknown.

## What a successful check establishes

The program pins the archive before reading its ZIP directory. It cross-checks the saved source bytes, evidence pointers, fills and cash event in the report, the period ledger, selected amounts, correction link, revisions, claims and HTML resource bytes. It prints only a complete result. JSON output includes the resource hashes for comparison to a separate delivery record.

It reads a bounded subset of the approved archive. It does not execute archived code, extract files, render HTML, call a service, load a database, parse a PDF or run the original evaluator. It does not test native clients, rederive fills from broker statements or authenticate the author. Use only a trusted synthetic archive. The archive limit is 48 MiB and each opened document is limited to 3 MiB.

Exit 0 indicates consistency within this profile. Exit 2 with empty standard output indicates refusal. MISSING_SOURCE means the required file is absent. EVIDENCE_MISMATCH indicates conflicting report evidence. PACKAGE_HASH means the archive differs from the trusted receipt. Preserve the original and obtain a verified copy. Do not edit the digest to make the check pass.

## Review scope

This independent source-only tool has no engine, historical Git ancestry, credentials, product data or release authority. The operator provides the synthetic release and its pin at runtime.
