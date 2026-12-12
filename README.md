# Postfiatd Persistence and Online-Delete Evidence Pack

Source-referenced assessment of postfiatd node-object storage and
key derivation, ledger header/state/transaction persistence paths,
history retention and complete-range tracking, online-delete and
advisory-delete rules, historical fetch/backfill planning, and
database backend configuration, pinned to postfiatd commit
`0085a1ff885d6a446369cf73a4430f75af22be55`, with a script-extracted
inventory and a deterministic model of the extracted rules.

**Measured totals.** 46 pinned input files, 47 function anchors,
7 store sites, 5 node object types, 4 backend factory
implementations (RocksDB build-conditional), 13 shipped config
profiles. Harness: 208 deterministic cases,
0 failures, covering rotation eligibility boundaries, advisory
`can_delete` semantics, SQL deletion batches, history/fetch
configuration parsing and clamping, complete-range gaps,
validated-range shrinking, backfill planning, node-object framing,
codec sizing, and two-backend rotation retention. Every case
prints a full SHA-256 over case-id + case-name + inputs + result;
all 208 digests are distinct, asserted in the harness.

**Headline.** Deletion is governed solely by online delete
(interval + `canDelete` + health gates; two backend generations
span roughly two intervals), while `ledger_history` only targets
backfill — and `ledger_history=full` throws at startup with any
ordinary `online_delete` value below uint32 max. The `earliest_seq` code default is 1, not
the 32570 the shipped config comments describe. See
`persistence-report.md`.

## Contents

- `persistence-report.md` — assessment, claims C1-C19, implemented
  vs assumed, open questions.
- `persistence-inventory.md` — generated inventory (types, codec,
  backends, constants, config profiles, store sites, anchors).
- `claim-evidence-index.md` — every claim mapped to a runnable
  check or pinned source permalink.
- `PERMALINKS.md` — pinned source permalinks and pack-file templates.
- `fresh-clone-repro.md` — clean-checkout reproduction.
- `scripts/extract_inventory.py` — inventory extractor (stdlib only).
- `scripts/persistence_harness.py` — persistence/online-delete
  model + cases.
- `scripts/run_all.sh` — suite driver with digest verification and
  tamper negative tests.
- `scripts/outputs/` — unedited logs, `inventories.json`, `SHA256SUMS`.
- `.github/workflows/ci.yml` — assess + pages jobs.

## Reproduce

```sh
cd scripts
sh run_all.sh --verify-digests
```

Expected: exit 0, final line `run_all: ALL HARNESSES PASSED`.
Committed deterministic outputs are verified against `SHA256SUMS`
before any regeneration; the pinned postfiatd commit is cloned
shallow by SHA (or taken from `$POSTFIATD_SOURCE`), the inventory
is regenerated from the pinned git objects and must diff empty
against the committed file, and tampered outputs are proven to
fail verification.

## Boundary

The harness models rules extracted from the pinned source; it does
not run postfiatd and measures no live network or disk. See
`persistence-report.md`, "Model vs measurement".
