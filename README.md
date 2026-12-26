# Ledger review

A fictional USD account closes **$145 lower** after earning **$80 from trading**. The difference is a documented **$225 withdrawal**. Remove the classification and the unexplained amount becomes **UNKNOWN**. An observed posting alone cannot establish its purpose.

This independent reviewer edition pairs a new ledger editor and package generator with an unchanged, source-only receipt verifier. Every observation is synthetic. Use only the supplied example or fictional edits. There is no broker input, original trading engine, native integration, live trading or evidence of an investment edge.

## Run locally

Extract the candidate ZIP into a new directory. In the extracted directory containing this README, use Python 3.10+ on a local POSIX filesystem with the standard library and zlib. No installation or network service is required.

```sh
python3 -ISB reviewer.py serve
```

Open **http://127.0.0.1:8765/**. Stop with Ctrl+C. If that port is in use, append `--port 0` and open the printed address. The server binds only to IPv4 loopback. It reads the saved package on startup and uses fresh verifier processes. Use a trusted local machine. The editor keeps no history and accepts no uploaded archives.

## A five-minute review

1. Start on **Withdrawal**. Follow **Observed W1** to row **p1:L7**. Compare the source PDF, event report and receipt. Open **Original verifier output** to see the three cases and five packet hashes.
2. Switch to **Unclassified cash**. The same −$225 observation is still present. Its classification is incomplete. The withdrawal view records the correction without altering any fills. Compare both to **Missing opening**, where the cash classification is known but the balance change cannot be computed.
3. Try **No cash flow**, then **Unexplained gap**. Only the observed closing amount changes between these two examples. The latter leaves $13.37 unexplained. Neither case fits the saved receipt profile. The page labels these results **Ledger calculation only**.
4. Return to **Withdrawal**. Change the posting to `-173.63` and choose **Recalculate & replay**. The residual becomes −$51.37 with all trades unchanged. Set the observed close to `3906.37` and recalculate. A new five-packet ZIP now reconciles. Download the input, ZIP, digest and JSON for replay.
5. Change F2 exit to `28.75`. P&L falls to $78, leaving $2 unexplained. Set close to `3904.37` to reconcile again. Compare the per-trade hashes and the PDF line **p1:L4**. Only F2 changed.
6. Choose **Zero losses**. Profit factor (PF) is unknown even though P&L is positive. Run **Controls** to exercise the refusal paths against temporary variations of the saved example.

The table always compares the current input with the saved documented withdrawal. **Reset case** restores the last chosen preset. Choosing a case replaces the draft. Amounts use exactly two decimal places. Leave opening blank for unknown, and leave posting blank for no observation. A blank cash list implies zero only under complete coverage.

## Expected outcomes

| Case | Opening → close | Trading | Net external | Balance change | Residual | Evidence |
|---|---|---:|---:|---:|---:|---|
| Documented W1 | 4,000 → 3,855 | +80 | −225 | −145 | 0 | Saved MATCH |
| Unclassified W1 | 4,000 → 3,855 | +80 | UNKNOWN | −145 | UNKNOWN | Saved FLOW_COVERAGE |
| Missing opening | ? → 3,855 | +80 | −225 | UNKNOWN | UNKNOWN | Saved BALANCE_ENDPOINTS |
| No cash flow | 4,000 → 4,080 | +80 | 0 | +80 | 0 | Ledger only |
| Unexplained gap | 4,000 → 4,093.37 | +80 | 0 | +93.37 | +13.37 | Ledger only |
| Zero losses | 4,000 → 3,895 | +120 | −225 | −105 | 0 | Regenerated MATCH |

The independently specified [acceptance record](docs/contract.md) fixes the example before inspection of the upstream examples. Each input row represents a fully matched long trade. The formula `units × (exit − entry)` gives +96, −40 and +24. The example has no costs or open positions. The new ledger checks funding at each entry and before a classified withdrawal when opening is available. With a missing opening, funding is unverified.

* **Trading return** is full-period trading P&L divided by positive opening cash, rounded half up to two percentage decimals. $80 ÷ $4,000 gives 2.00%. Cash moves after all trades. This simple exercise does not estimate time-weighted or investor returns.
* **Explained close** is opening + full-period P&L + net external cash. **Residual** is observed close − explained close. With an unknown opening or insufficient flow coverage, the residual stays null. A complete record with no W1 and close 3,855 would instead leave −225 unexplained.
* **PF** is positive net outcomes divided by absolute negative net outcomes over selected closes. R1 spans T0–T8 and gives 120/40 = 3. R2 spans T0–T2 and selects F1, giving +96 with a zero denominator and null PF. The period ledger does not change. The missing-opening case has only R1.

## Replay and edit without the browser

The saved inner ZIP has SHA-256 `f7015054d5bc2d85c723249cb0848ad5e5dae9655f642c1fd370cf4f51e4608d`. The **candidate** ZIP is a different file. Compare its external digest before running anything. The bundled pin supports reproducibility. For independent trust, use a digest obtained separately from a trusted reviewer. Never replace a stale pin with the hash of an unknown ZIP.

```sh
python3 -ISB verify.py saved/review.zip --sha256 "$(cat saved/pin.txt)"
python3 -ISB reviewer.py replay > actual.json
cmp actual.json saved/replay.json
python3 -ISB reviewer.py compare cases/open.json
python3 -ISB reviewer.py build cases/withdrawal.json rebuilt
cmp rebuilt/review.zip saved/review.zip
python3 -ISB reviewer.py controls
python3 -ISB test_verify.py
python3 -ISB test_reviewer.py
```

Use a new output folder for each build. For a downloaded input use `python3 -ISB reviewer.py compare ledger.json`. To check a balanced withdrawal, run `python3 -ISB reviewer.py build ledger.json edited`, compare the resulting ZIP byte for byte with the download, then run `verify.py` with the retained digest and optional `--json`. JSON money in verifier output is integer cents. Input amounts are decimal strings. Input fingerprints cover compact, key-sorted UTF-8 JSON. The browser downloads exactly those input bytes.

**Build boundary.** A new archive requires one complete documented negative posting and a zero residual. The writer constructs the other two views from that case. A saved unclassified or missing-opening input describes one view. Rebuild its entire archive from `cases/withdrawal.json`. Arbitrary incomplete edits, no-posting inputs and nonzero residuals get arithmetic only. Neither an unknown value nor an unexplained gap is a successful upstream reconciliation. The ledger accepts exactly three ordered F1–F3 pairs, one optional W1, 1–10,000 units, positive prices, and USD strings with up to eight whole digits. It rejects extra fields.

## What is checked

* [verify.py](verify.py), [test_verify.py](test_verify.py) and the [original documentation](docs/upstream.md) are byte-identical to the three upstream files. See [provenance](docs/provenance.md) for hashes, field meanings and new code.
* The verifier cross-checks a bounded subset of pinned bytes, linked claims and arithmetic. It cannot read PDF meaning, authenticate the writer, independently price a fill or prove date-window membership. A digest alone cannot prove a statement true. Neither a simulated URI nor a grant file implies a running product.
* The new adapter additionally requires an exact rebuild and compares ledger values with the original CLI output. Matching is a consistency test of this synthetic example. A generator and its own replay can share mistakes. The independent contract and mutation tests address that risk within the stated scope.
* Controls require exit 2 and no standard output for a truncated archive, stale digest, missing or replaced PDF, mismatched packet copy, contradictory event, unsupported class, invented PF or nonzero residual. A valid zero denominator yields null with exit 0. See [controls.py](controls.py).
* Optional browser acceptance requires a separate QA setup with Playwright and Chromium. Run `python3 -B tools/browser_check.py captures` in an isolated test environment. The shipped form needs no PDF library at runtime.

## Check the candidate files

`SOURCE_MANIFEST.json` lists the 24 payload files and their origins. The outer receipt covers that generated inventory too. From a trusted copy of the edition, use the following commands to reproduce the complete distribution or compare a retained candidate with an exact rebuild.

```sh
python3 -ISB tools/release.py new-release
python3 -ISB tools/release.py --check new-release/ledger-review.zip
```

The release script checks original blob pins, the saved replay, the candidate allowlist, inner inventory and hashes, archive metadata, embedded PDF features and selected sensitive text patterns. Its scan has bounded coverage. It cannot certify privacy, establish licensing or authorize redistribution.
