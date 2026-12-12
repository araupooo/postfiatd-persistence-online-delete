# Claim-Evidence Index

Pinned commit `0085a1ff885d6a446369cf73a4430f75af22be55`.
Harness cases are in `scripts/outputs/persistence_harness.log`
(unedited; each line carries its full SHA-256). Source anchors are
in `persistence-inventory.md`; permalinks in `PERMALINKS.md`.

| Claim | Evidence |
|---|---|
| C1 node object + 32-byte key | inventory node objects; `NodeObject.h:32/52` |
| C2 types + hash prefixes | harness `key-*`; `NodeObject.h:32`, `HashPrefix.h:55` |
| C3 EncodedBlob framing, hotDUMMY truncation | harness `blob-roundtrip`; `EncodedBlob.h:83` |
| C4 DecodedBlob success rules | harness `blob-decode-edge`; `DecodedBlob.cpp:30` |
| C5 codec types + inner-node sizes | harness `codec-inner-size`, `varint-len`; `codec.h:111/222/318` |
| C6 header/state/tx store paths | inventory store sites (7); `BuildLedger.cpp:71` |
| C7 store API, single vs rotating DB | `Database.h:105`, `DatabaseRotatingImp.cpp:149` |
| C8 backend registration/selection | harness `backend-lookup`; `ManagerImp.cpp:45/101` |
| C9 shipped config profiles | inventory config profiles (13) |
| C10 earliest_seq=1, rq_bundle, batches | harness `validate-db-config`; `SystemParameters.h`, `Database.cpp:33` |
| C11 online_delete config validation | harness `validate-online-delete`; `SHAMapStoreImp.cpp:87` |
| C12 rotation eligibility gates | harness `ready-to-rotate`; `SHAMapStoreImp.cpp:330/675` |
| C13 deletion scope + retained window | harness `clear-sql-batches`, `clear-prior-ledgers`, `rotate-sim-*`; `SHAMapStoreImp.cpp:550/619`, `DatabaseRotatingImp.cpp:46` |
| C14 copy-forward window | harness `copy-forward`; `DatabaseRotatingImp.cpp:149` |
| C15 advisory vs hard limits, can_delete RPC | harness `can-delete-rpc*`, `set-can-delete`; `CanDelete.cpp:35`, `SHAMapStoreImp.h:137` |
| C16 history/fetch_depth retention + clamps | harness `parse-*`, `clamp-fetch-depth`, `earliest-fetch`; `SHAMapStoreImp.h:127`, `LedgerMaster.cpp:637` |
| C17 complete-range + validated-range | harness `prev-missing`, `full-validated-range`, `validated-range-pending`; `RangeSet.h:183`, `LedgerMaster.cpp:569/596/651` |
| C18 shouldAcquire backfill gate | harness `should-acquire`, `backfill-*`; `LedgerMaster.cpp:75/1940` |
| C19 fetchForHistory / fetch packs / prefetch | harness `fetch-plan`, `fetch-pack-wanted`; `LedgerMaster.cpp:1825`, `InboundLedger.h:45` |
