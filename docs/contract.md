# Independent acceptance record

Written in the isolated checkout before reading the verifier, its tests or its README.
This specification fixes expectations for the reviewer edition. Upstream support must be measured separately.

The machine-readable starting ledger is `cases/open.json`. All figures are invented.
One closed USD period, three sequential long round trips in a fictional instrument.
Each row is one fully matched pair of fills. No fees, carry, taxes, open positions, leverage or FX.
Cash moves at period end. Each trade contributes units × (exit − entry).

* F1 earns 96.00, F2 loses 40.00, F3 earns 24.00. Total +80.00. Gross wins 120.00,
  gross losses 40.00, profit factor 3. Opening-normalized trading return +2.00% on 4000.00.
  No time-weighted or investor return claim.
* Complete evidence, no flows, close 4080.00 gives zero residual. Save an actual package,
  pin its bytes independently and replay after restart with no input editor state.
* Add W1, a documented withdrawal of 225.00, and observe close 3855.00.
  The balance fell 145.00. Net external flow is −225.00. Trading stays +80.00 and +2.00%.
  With complete records and the same close but no W1, the −225.00 is unexplained.
  Do not infer a transfer from a gap.
* Change only the baseline closing observation to 4093.37. The residual becomes +13.37.
  Preserve every fill byte and trade result. No balancing entry.
* Erase the opening observation or mark the flow record incomplete. Either makes
  reconciliation and residual UNKNOWN even when the numbers happen to fit.
  Missing opening also makes the normalized return UNKNOWN. Preserve known trade results.
* Replace F2 exit with 34.00. Wins 120.00, losses zero. PF is undefined, never infinite.
  Confirm another out-of-sample change during testing.
* Distinguish damaged archive, wrong external digest, inconsistent claims even with
  refreshed hashes, absent required source and unrecognized profile. None can pass
  the corresponding evidence check. Separate those failures from a valid unknown.

Deliver an English local walkthrough with editable inputs, evidence links and comparison,
a deterministic package builder, executable checks and explicit limits. Report new and
upstream behavior separately, including any upstream gaps. No real records or services.
