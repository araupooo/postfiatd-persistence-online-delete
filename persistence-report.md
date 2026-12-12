# Postfiatd Persistence and Online-Delete Assessment

Source-referenced assessment of node-object storage and key
derivation, ledger header/state/transaction persistence paths,
history retention and complete-range tracking, online-delete and
advisory-delete rules, historical fetch/backfill planning, and
database backend configuration in postfiatd, pinned to commit
`0085a1ff885d6a446369cf73a4430f75af22be55`.

Measured totals (script-extracted, see `persistence-inventory.md`):
46 pinned input files, 47 function anchors, 7 store sites, 5 node
object types, 4 backend factory implementations (RocksDB
registration is build-conditional), 13 shipped config profiles.
The deterministic harness (`scripts/persistence_harness.py`) runs
208 cases with 0 failures; every case prints a full SHA-256 over
case-id + case-name + inputs + result, and all 208 digests are
distinct (asserted in the harness).

## Model vs measurement

The harness models rules extracted from the pinned source. It does
not run postfiatd, open a real NuDB/RocksDB database, or measure a
live network. Boundary values below are the extracted constants and
the exact comparison operators in the source; timings, disk usage,
and peer behaviour are not measured.

## 1. Node-object storage and key derivation

- **C1.** A node object is a (type, hash, blob) triple. The key is
  32 bytes (`NodeObject::keyBytes`, `NodeObject.h:52`): the uint256
  hash of the body, documented as a half-SHA512 of the blob
  (`NodeObject.h:32`). No check is performed that the hash matches
  the data on construction.
- **C2.** Object types: `hotUNKNOWN`=0, `hotLEDGER`=1,
  `hotACCOUNT_NODE`=3, `hotTRANSACTION_NODE`=4, `hotDUMMY`=512.
  There is no type 2. SHAMap node hashes are domain-separated by
  4-byte `HashPrefix` values (three ASCII chars + zero byte,
  `HashPrefix.h:55`): inner node `MIN`, account-state leaf `MLN`,
  transaction-plus-metadata leaf `SND` (transaction leaves
  without metadata use `TXN`), ledger header `LWR`. The harness verifies
  that the same body under four prefixes yields four distinct
  32-byte keys, deterministically.
- **C3.** On-disk framing (`EncodedBlob.h:83`): 9 prefix bytes —
  8 zero/unused bytes, then a single type byte at offset 8 — then
  the payload. The buffer preallocates 1024 payload bytes. Because
  the type is stored in one byte, `hotDUMMY` (512) truncates to 0
  and decodes as `hotUNKNOWN`; the harness pins this round-trip.
- **C4.** Decoding (`DecodedBlob.cpp:30`) succeeds only when the
  value is longer than 9 bytes and the type byte is one of
  {0, 1, 3, 4}. A 9-byte value, an empty value, or an unknown type
  byte (e.g. 2 or 5) fails. Payload length is `valueBytes - 9`,
  clamped at 0.
- **C5.** The NuDB codec (`codec.h:111`, `codec.h:222`) tags values
  with a varint type: 0 uncompressed, 1 lz4, 2 compressed v1 inner
  node (2-byte child mask + only the non-zero 32-byte hashes),
  3 full v1 inner node (16 hashes). A serialized v1 inner node is
  525 bytes; compressed size is `3 + 32n` for n < 16 non-zero
  children and 513 bytes for n = 16 (harness `codec-inner-size`).
  Writes always compress (type 1, or 2/3 for inner nodes);
  `filter_inner` (`codec.h:318`) zeroes the ledger-seq/type header
  of inner nodes so codec verification passes after rotation
  rescue re-stores.

## 2. Ledger header / state / transaction persistence paths

- **C6.** Three object families share one node store, separated by
  type tag, not by database: ledger headers are stored as
  `hotLEDGER` keyed by ledger hash (e.g.
  `InboundLedger.cpp:278`); account-state SHAMap nodes as
  `hotACCOUNT_NODE` and transaction SHAMap nodes as
  `hotTRANSACTION_NODE`, written by `flushDirty` when a ledger is
  built (`BuildLedger.cpp:71-72`), by the sync filters during
  acquisition (`AccountStateSF.cpp:33`,
  `TransactionStateSF.cpp:37`), and for the genesis state map
  (`Ledger.cpp:247`). Relational (SQLite) tables — Ledgers,
  Transactions, AccountTransactions — index headers and
  transactions by sequence; they are pruned separately from the
  node store (section 4).
- **C7.** `Database::store` (`Database.h:105`) takes type, blob,
  hash, and ledger sequence. With online delete off, a single
  backend serves reads and writes (`DatabaseNodeImp`, with an
  optional canonicalizing cache). With online delete on, two
  backends rotate (section 4): writes always go to the writable
  backend; reads try writable, then archive
  (`DatabaseRotatingImp.cpp:149`).

## 3. Backends and database configuration

- **C8.** Four backend factories exist in source: `NuDB`,
  `RocksDB`, `Memory`, and `none` (null); the RocksDB factory
  only registers when `RIPPLE_ROCKSDB_AVAILABLE` is set for the
  build, so a build without it rejects `type=RocksDB`. The `[node_db] type` value is
  matched case-insensitively (`ManagerImp.cpp:101`); an empty or
  unknown type is a fatal configuration error
  (`ManagerImp.cpp:45`). The key size passed to every factory is
  `NodeObject::keyBytes` = 32.
- **C9.** All 13 shipped config profiles use `type=NuDB`. Full
  profiles set `ledger_history=full` and leave online delete off;
  light profiles set `online_delete=512`; medium profiles set
  `online_delete=50000`; light/medium leave `ledger_history` at
  the default 256 and set `advisory_delete=0`. One inconsistency:
  `postfiatd-ai-devnet-full.cfg` leaves `ledger_history` at the
  default 256 (commented out) while the other full profiles set
  it to `full`, and sets `advisory_delete=0` with online delete
  commented out (inert, since advisory is only read when
  `online_delete` is non-zero).
- **C10.** `earliest_seq` defaults to `XRP_LEDGER_EARLIEST_SEQ`,
  which is **1** at this pin (`SystemParameters.h`), not the 32570
  the shipped config comments still describe. Values < 1 throw at
  startup (`Database.cpp:33`). `rq_bundle` defaults to 4, valid
  range 1..64. Batch writes preallocate 256 objects with a batch
  limit of 65536 (`Types.h:44` region); backend status codes are
  ok / notFound / dataCorrupt / unknown / backendError /
  customCode=100.

## 4. Online delete and advisory delete

- **C11.** Configuration is validated in the `SHAMapStoreImp`
  constructor (`SHAMapStoreImp.cpp:87`): `online_delete` must be
  at least 256 (8 in standalone mode) and must not be less than
  `ledger_history`. Consequently `ledger_history=full`
  (uint32 max) throws at startup with any ordinary
  `online_delete` value below uint32 max (equality at uint32 max
  passes the check; `online_delete=0` bypasses validation
  entirely). Advisory/delete tuning keys
  (`advisory_delete`, `delete_batch` default 100,
  `back_off_milliseconds` default 100, `age_threshold_seconds`
  default 60, `recovery_wait_seconds` default 5) are only read
  when `online_delete` is non-zero.
- **C12.** Rotation eligibility (`SHAMapStoreImp.cpp:330`): a
  rotation runs when `validatedSeq >= lastRotated + deleteInterval`
  **and** `canDelete >= lastRotated - 1` **and** the node is
  healthy (operating mode FULL and validated-ledger age at most
  `age_threshold_seconds`, `healthWait` at
  `SHAMapStoreImp.cpp:675`). All three are hard gates; the
  harness pins each boundary, including `canDelete` exactly at
  `lastRotated - 1` (eligible) vs one below (blocked).
- **C13.** What rotation deletes: before rotating, SQL rows with
  `LedgerSeq < lastRotated` are deleted from Ledgers (and, when
  tx tables are enabled, Transactions and AccountTransactions) in
  threshold steps of `delete_batch` sequence numbers with
  `back_off_milliseconds` sleeps between steps — the DELETE has
  no row LIMIT, so a step can remove far more than `delete_batch`
  transaction rows (`clearSql`, `SHAMapStoreImp.cpp:550`;
  `clearPrior`, `SHAMapStoreImp.cpp:619`). The complete-ledger
  range set drops everything below `lastRotated`
  (`clearPriorLedgers`, `LedgerMaster.cpp:1799`), and
  `minimumOnline` advances to `lastRotated + 1` so the node stops
  acquiring ledgers that are about to be deleted. The validated
  ledger's state map is then copied forward node by node
  (`copyNode`, `SHAMapStoreImp.cpp:251`) — including a rescue
  re-store for clean nodes found in neither backend — caches are
  freshened, and the backends rotate: archive is marked for
  deletion, writable becomes archive, a fresh backend
  (`postfiatdb.%%%%` under the node-db path) becomes writable
  (`DatabaseRotatingImp.cpp:46`). Generation boundaries,
  modelled in the harness: with interval 512 starting at seq
  1000, rotations occur at 1512, 2024, 2536, 3048, 3560, so two
  backend generations span from 3048 and the SQL cutoff after
  the 3560 rotation is also 3048. Generation span is not an
  object-age guarantee: objects are content-addressed and are
  copied/rescued forward, so a young backend can hold much older
  objects, and complete historical ledgers are not guaranteed
  for the full two-interval span.
- **C14.** During the rotation window, archive-served reads are
  copied forward into the writable backend even for ordinary
  fetches (`setRotationInFlight`); outside the window, copy-forward
  happens only for duplicate fetches. The truth table is pinned in
  harness `copy-forward`.
- **C15.** Advisory vs hard limits: without `advisory_delete`,
  `canDelete` stays at uint32 max and rotation is purely
  interval+health driven. With `advisory_delete=1`, `canDelete`
  is loaded from the persisted state DB at startup and only moves
  via the admin `can_delete` RPC (`CanDelete.cpp:35`), which is
  rejected with `rpcNOT_ENABLED` when advisory delete is off.
  Accepted values: a sequence number, `never` (=0; blocks
  rotation except at the `lastRotated=1` boundary, where
  `0 >= lastRotated - 1` still holds), `always` (=uint32 max),
  `now` (=lastRotated, or
  `rpcNOT_READY` before the first rotation), or a ledger hash.
  `setCanDelete` (`SHAMapStoreImp.h:137`) persists the value to
  the state DB unconditionally but only updates the live atomic
  when advisory delete is enabled — so a value set while advisory
  is off takes effect if advisory is later enabled and the node
  restarts. Note the gate is `canDelete >= lastRotated - 1`, so
  `can_delete=now` authorizes exactly the next rotation and no
  more.

## 5. History retention and range tracking

- **C16.** `ledger_history` (default 256; `full`=uint32 max,
  `none`=0, forced to 0 in standalone) is the retention target
  for backfill, not a deletion rule: deletion is governed solely
  by online delete (section 4). `fetch_depth` (default
  1,000,000,000; `full`=uint32 max; `none` and values < 10 clamp
  to 10) bounds how far back peers may fetch, and is further
  clamped to `deleteInterval` when online delete is on
  (`clampFetchDepth`, `SHAMapStoreImp.h:127`).
  `getEarliestFetch` (`LedgerMaster.cpp:637`) returns
  `closedSeq - fetchDepth`, floored at 0.
- **C17.** Complete ledgers are tracked as a range set
  (`mCompleteLedgers`). `prevMissing` (`RangeSet.h:183`) finds
  the largest missing sequence below a bound; an empty set
  returns none. `getFullValidatedRange`
  (`LedgerMaster.cpp:569`) reports from just above the highest
  gap below the published seq; `getValidatedRange`
  (`LedgerMaster.cpp:596`) additionally shrinks the range around
  pending SQL saves (tips first, then best-effort by midpoint).
  `tryFill` (`LedgerMaster.cpp:651`) extends the complete range
  backwards by walking parent hashes in batches of 500 SQL rows,
  verifying the oldest header exists in the node store.

## 6. Fetch and backfill planning

- **C18.** History acquisition (`doAdvance`,
  `LedgerMaster.cpp:1940`) only runs when the node is in sync:
  no ledgers awaiting publication, not standalone, no local fee
  overload, fewer than 10 publish-old-ledger jobs queued,
  validated seq == published seq, validated age < 1 minute,
  node-store write load < 8192, and no fill already in progress
  above the gap. It finds the highest missing ledger at or above
  `earliestLedgerSeq` and applies `shouldAcquire`
  (`LedgerMaster.cpp:75`) against the validated seq
  (`mValidLedgerSeq`): acquire if the candidate is at/after it,
  or within `ledger_history` of it, or at/above `minimumOnline`
  (when known). A gap older than `ledger_history` with no
  `minimumOnline` floor is **not** backfilled — the harness pins
  the exact boundary (`current - candidate == ledger_history`
  acquires, one more does not).
- **C19.** `fetchForHistory` (`LedgerMaster.cpp:1825`) acquires
  the missing ledger by hash via `InboundLedgers` (reasons
  HISTORY / GENERIC / CONSENSUS, `InboundLedger.h:45`); for a
  known failed acquisition (`isFailure`) the initial
  acquire/fetch-pack block is skipped, though the prefetch loop
  below remains reachable and can still call acquire for the
  missing sequence. On failure it requests a fetch pack only if the
  missing seq is not
  the last fetch-pack seq and is above `earliestLedgerSeq`, and
  prefetches up to `ledger_fetch_size` ledgers (2/3/4/5/8 by node
  size) descending from the missing seq, clamped at
  `earliestLedgerSeq`. Fetch packs are cached (65536 entries,
  45 s). If the hash following the gap cannot be found, the
  ledger above the gap is cleared from the complete set and
  progress is forced — a self-healing reset rather than a stall.

## 7. Implemented vs assumed

Implemented in the pinned source and modelled here: node-object
framing and codec sizing, backend registration/selection, config
parsing and validation, rotation eligibility, SQL batch deletion
counts, advisory `can_delete` semantics, complete-range/gap
arithmetic, validated-range shrinking, `shouldAcquire`, fetch-pack
and prefetch planning, copy-forward truth table, and two-backend
rotation retention.

Assumed / not modelled: actual NuDB/RocksDB on-disk behaviour,
lz4 compressed sizes (only framing and inner-node codec sizes are
modelled), peer fetch success rates, health-wait timing, cache
eviction, and the rescue re-store path's frequency. The key
derivation cases verify domain separation and determinism of
half-SHA512 with the extracted prefixes; they are not network
test vectors.

## 8. Open questions

- The shipped config comments still state `earliest_seq` defaults
  to 32570 while the code default is 1 (C10). Which value do
  production nodes actually run with, and is the comment or the
  constant the intended behaviour for a young chain?
- `postfiatd-ai-devnet-full.cfg` diverges from the other full
  profiles on `ledger_history` (C9) — intentional or drift?
- `setCanDelete` persists even when advisory delete is off (C15);
  is the latent-value-on-restart behaviour intended?
- Near a rotation boundary, how do complete-range, SQL-range,
  and node-store generation span (C13) skew against each other
  as seen by `ledger` RPC consumers?
