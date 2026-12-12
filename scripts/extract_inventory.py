#!/usr/bin/env python3
"""Extract persistence / online-delete inventory from pinned postfiatd.

Reads only the pinned input files (extracted from git objects by
run_all.sh, or a clean checkout at the pinned commit) and emits
persistence-inventory.md + scripts/outputs/inventories.json.
Core constants are asserted against the values measured at the
pinned commit; config profiles and anchor line numbers are
extracted and pinned by the committed-output diff in run_all.sh,
so source drift fails loudly instead of silently regenerating a
different inventory.
SPDX-License-Identifier: MIT
"""
import argparse
import json
import re
import sys
from pathlib import Path

PIN = "0085a1ff885d6a446369cf73a4430f75af22be55"

INPUT_FILES = [
    "src/xrpld/nodestore/NodeObject.h",
    "src/xrpld/nodestore/Types.h",
    "src/xrpld/nodestore/Database.h",
    "src/xrpld/nodestore/Backend.h",
    "src/xrpld/nodestore/DatabaseRotating.h",
    "src/xrpld/nodestore/detail/EncodedBlob.h",
    "src/xrpld/nodestore/detail/DecodedBlob.cpp",
    "src/xrpld/nodestore/detail/codec.h",
    "src/xrpld/nodestore/detail/Database.cpp",
    "src/xrpld/nodestore/detail/DatabaseRotatingImp.cpp",
    "src/xrpld/nodestore/detail/ManagerImp.cpp",
    "src/xrpld/nodestore/backend/MemoryFactory.cpp",
    "src/xrpld/nodestore/backend/NuDBFactory.cpp",
    "src/xrpld/nodestore/backend/NullFactory.cpp",
    "src/xrpld/nodestore/backend/RocksDBFactory.cpp",
    "src/xrpld/app/misc/SHAMapStore.h",
    "src/xrpld/app/misc/SHAMapStoreImp.h",
    "src/xrpld/app/misc/SHAMapStoreImp.cpp",
    "src/xrpld/app/ledger/LedgerMaster.h",
    "src/xrpld/app/ledger/detail/LedgerMaster.cpp",
    "src/xrpld/app/ledger/InboundLedger.h",
    "src/xrpld/app/ledger/InboundLedgers.h",
    "src/xrpld/app/ledger/Ledger.cpp",
    "src/xrpld/app/ledger/AccountStateSF.cpp",
    "src/xrpld/app/ledger/TransactionStateSF.cpp",
    "src/xrpld/app/ledger/detail/BuildLedger.cpp",
    "src/xrpld/app/ledger/detail/InboundLedger.cpp",
    "src/xrpld/rpc/handlers/CanDelete.cpp",
    "src/xrpld/core/Config.h",
    "src/xrpld/core/detail/Config.cpp",
    "include/xrpl/protocol/SystemParameters.h",
    "include/xrpl/protocol/HashPrefix.h",
    "include/xrpl/basics/RangeSet.h",
    "cfg/postfiatd-example.cfg",
    "cfg/postfiatd-mainnet-full.cfg",
    "cfg/postfiatd-mainnet-medium.cfg",
    "cfg/postfiatd-mainnet-light.cfg",
    "cfg/postfiatd-testnet-full.cfg",
    "cfg/postfiatd-testnet-medium.cfg",
    "cfg/postfiatd-testnet-light.cfg",
    "cfg/postfiatd-devnet-full.cfg",
    "cfg/postfiatd-devnet-medium.cfg",
    "cfg/postfiatd-devnet-light.cfg",
    "cfg/postfiatd-ai-devnet-full.cfg",
    "cfg/postfiatd-ai-devnet-medium.cfg",
    "cfg/postfiatd-ai-devnet-light.cfg",
]

# (label, file, regex) - first match line is the anchor.
ANCHORS = [
    ("NodeObjectType enum", "src/xrpld/nodestore/NodeObject.h",
     r"enum NodeObjectType"),
    ("NodeObject::keyBytes", "src/xrpld/nodestore/NodeObject.h",
     r"keyBytes = 32"),
    ("Status enum", "src/xrpld/nodestore/Types.h", r"enum Status"),
    ("Database::store decl", "src/xrpld/nodestore/Database.h",
     r"^    store\($"),
    ("Database::earliestLedgerSeq", "src/xrpld/nodestore/Database.h",
     r"earliestLedgerSeq\(\) const"),
    ("Backend::fetch decl", "src/xrpld/nodestore/Backend.h",
     r"virtual Status"),
    ("DatabaseRotating::rotate decl",
     "src/xrpld/nodestore/DatabaseRotating.h", r"virtual void$"),
    ("EncodedBlob ctor", "src/xrpld/nodestore/detail/EncodedBlob.h",
     r"explicit EncodedBlob"),
    ("DecodedBlob ctor", "src/xrpld/nodestore/detail/DecodedBlob.cpp",
     r"DecodedBlob::DecodedBlob"),
    ("nodeobject_compress", "src/xrpld/nodestore/detail/codec.h",
     r"^nodeobject_compress"),
    ("nodeobject_decompress", "src/xrpld/nodestore/detail/codec.h",
     r"^nodeobject_decompress"),
    ("filter_inner", "src/xrpld/nodestore/detail/codec.h",
     r"^filter_inner"),
    ("Database ctor (earliest_seq)",
     "src/xrpld/nodestore/detail/Database.cpp", r"Database::Database\("),
    ("DatabaseRotatingImp::rotate",
     "src/xrpld/nodestore/detail/DatabaseRotatingImp.cpp",
     r"DatabaseRotatingImp::rotate\("),
    ("DatabaseRotatingImp::fetchNodeObject",
     "src/xrpld/nodestore/detail/DatabaseRotatingImp.cpp",
     r"DatabaseRotatingImp::fetchNodeObject\("),
    ("ManagerImp::make_Backend",
     "src/xrpld/nodestore/detail/ManagerImp.cpp",
     r"ManagerImp::make_Backend\("),
    ("ManagerImp::find (iequals)",
     "src/xrpld/nodestore/detail/ManagerImp.cpp", r"ManagerImp::find\("),
    ("SHAMapStore::setCanDelete decl", "src/xrpld/app/misc/SHAMapStore.h",
     r"setCanDelete\(LedgerIndex canDelete\) = 0"),
    ("SHAMapStore::minimumOnline decl", "src/xrpld/app/misc/SHAMapStore.h",
     r"minimumOnline\(\) const = 0"),
    ("clampFetchDepth", "src/xrpld/app/misc/SHAMapStoreImp.h",
     r"clampFetchDepth\(std::uint32_t"),
    ("setCanDelete impl", "src/xrpld/app/misc/SHAMapStoreImp.h",
     r"setCanDelete\(LedgerIndex seq\) override"),
    ("SHAMapStoreImp ctor", "src/xrpld/app/misc/SHAMapStoreImp.cpp",
     r"SHAMapStoreImp::SHAMapStoreImp\("),
    ("makeNodeStore", "src/xrpld/app/misc/SHAMapStoreImp.cpp",
     r"SHAMapStoreImp::makeNodeStore\("),
    ("copyNode", "src/xrpld/app/misc/SHAMapStoreImp.cpp",
     r"SHAMapStoreImp::copyNode\("),
    ("run (rotation loop)", "src/xrpld/app/misc/SHAMapStoreImp.cpp",
     r"SHAMapStoreImp::run\(\)"),
    ("readyToRotate", "src/xrpld/app/misc/SHAMapStoreImp.cpp",
     r"readyToRotate ="),
    ("clearSql", "src/xrpld/app/misc/SHAMapStoreImp.cpp",
     r"SHAMapStoreImp::clearSql\("),
    ("clearPrior", "src/xrpld/app/misc/SHAMapStoreImp.cpp",
     r"SHAMapStoreImp::clearPrior\("),
    ("healthWait", "src/xrpld/app/misc/SHAMapStoreImp.cpp",
     r"SHAMapStoreImp::healthWait\(\)"),
    ("minimumOnline impl", "src/xrpld/app/misc/SHAMapStoreImp.cpp",
     r"SHAMapStoreImp::minimumOnline\(\) const"),
    ("shouldAcquire", "src/xrpld/app/ledger/detail/LedgerMaster.cpp",
     r"^shouldAcquire\("),
    ("LedgerMaster ctor", "src/xrpld/app/ledger/detail/LedgerMaster.cpp",
     r"LedgerMaster::LedgerMaster\("),
    ("haveLedger", "src/xrpld/app/ledger/detail/LedgerMaster.cpp",
     r"LedgerMaster::haveLedger\("),
    ("getFullValidatedRange",
     "src/xrpld/app/ledger/detail/LedgerMaster.cpp",
     r"LedgerMaster::getFullValidatedRange\("),
    ("getValidatedRange", "src/xrpld/app/ledger/detail/LedgerMaster.cpp",
     r"LedgerMaster::getValidatedRange\("),
    ("getEarliestFetch", "src/xrpld/app/ledger/detail/LedgerMaster.cpp",
     r"LedgerMaster::getEarliestFetch\(\)"),
    ("tryFill", "src/xrpld/app/ledger/detail/LedgerMaster.cpp",
     r"LedgerMaster::tryFill\("),
    ("getCompleteLedgers", "src/xrpld/app/ledger/detail/LedgerMaster.cpp",
     r"LedgerMaster::getCompleteLedgers\(\)"),
    ("setLedgerRangePresent",
     "src/xrpld/app/ledger/detail/LedgerMaster.cpp",
     r"LedgerMaster::setLedgerRangePresent\("),
    ("clearPriorLedgers", "src/xrpld/app/ledger/detail/LedgerMaster.cpp",
     r"LedgerMaster::clearPriorLedgers\("),
    ("fetchForHistory", "src/xrpld/app/ledger/detail/LedgerMaster.cpp",
     r"LedgerMaster::fetchForHistory\("),
    ("doAdvance", "src/xrpld/app/ledger/detail/LedgerMaster.cpp",
     r"^LedgerMaster::doAdvance\("),
    ("minSqlSeq", "src/xrpld/app/ledger/detail/LedgerMaster.cpp",
     r"LedgerMaster::minSqlSeq\(\)"),
    ("InboundLedger::Reason", "src/xrpld/app/ledger/InboundLedger.h",
     r"enum class Reason"),
    ("doCanDelete RPC", "src/xrpld/rpc/handlers/CanDelete.cpp",
     r"^doCanDelete\("),
    ("prevMissing", "include/xrpl/basics/RangeSet.h", r"^prevMissing\("),
    ("HashPrefix enum", "include/xrpl/protocol/HashPrefix.h",
     r"enum class HashPrefix"),
]

STORE_SITES = [
    ("ledger header (node-store copy on acquire)", "src/xrpld/app/ledger/detail/InboundLedger.cpp", r"hotLEDGER"),
    ("state nodes (flushDirty)", "src/xrpld/app/ledger/detail/BuildLedger.cpp", r"flushDirty\(hotACCOUNT_NODE\)"),
    ("tx nodes (flushDirty)", "src/xrpld/app/ledger/detail/BuildLedger.cpp", r"flushDirty\(hotTRANSACTION_NODE\)"),
    ("state nodes (sync filter)", "src/xrpld/app/ledger/AccountStateSF.cpp", r"hotACCOUNT_NODE"),
    ("tx nodes (sync filter)", "src/xrpld/app/ledger/TransactionStateSF.cpp", r"hotTRANSACTION_NODE"),
    ("genesis state flush", "src/xrpld/app/ledger/Ledger.cpp", r"flushDirty\(hotACCOUNT_NODE\)"),
    ("rotation rescue re-store", "src/xrpld/app/misc/SHAMapStoreImp.cpp", r"store\(hotACCOUNT_NODE"),
]


def fail(msg):
    print(f"extract_inventory: FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    src = Path(args.source)
    out = Path(args.out)
    texts = {}
    for rel in INPUT_FILES:
        p = src / rel
        if not p.is_file():
            fail(f"missing pinned input {rel}")
        texts[rel] = p.read_text(errors="strict")

    def find(rel, pattern, what):
        for i, line in enumerate(texts[rel].splitlines(), 1):
            if re.search(pattern, line):
                return i, line.strip()
        fail(f"{what}: pattern {pattern!r} not found in {rel}")

    def grab(rel, pattern, what, group=1):
        m = re.search(pattern, texts[rel], re.S)
        if not m:
            fail(f"{what}: pattern {pattern!r} not found in {rel}")
        return m.group(group)

    inv = {"pin": PIN, "input_files": INPUT_FILES}

    # Node object types + key size
    types = {}
    for name, val in re.findall(
            r"(hot\w+) = (\d+)", texts["src/xrpld/nodestore/NodeObject.h"]):
        types[name] = int(val)
    assert types == {"hotUNKNOWN": 0, "hotLEDGER": 1, "hotACCOUNT_NODE": 3,
                     "hotTRANSACTION_NODE": 4, "hotDUMMY": 512}, types
    inv["node_object_types"] = types
    inv["key_bytes"] = int(grab("src/xrpld/nodestore/NodeObject.h",
                                r"keyBytes = (\d+)", "keyBytes"))
    assert inv["key_bytes"] == 32

    # Batch + status
    inv["batch_write_preallocation"] = int(grab(
        "src/xrpld/nodestore/Types.h",
        r"batchWritePreallocationSize = (\d+)", "batch prealloc"))
    inv["batch_write_limit"] = int(grab(
        "src/xrpld/nodestore/Types.h",
        r"batchWriteLimitSize = (\d+)", "batch limit"))
    assert (inv["batch_write_preallocation"],
            inv["batch_write_limit"]) == (256, 65536)
    status_block = grab("src/xrpld/nodestore/Types.h",
                        r"enum Status \{(.*?)\};", "Status enum")
    inv["backend_status"] = re.findall(r"^\s*(\w+)", status_block, re.M)
    assert inv["backend_status"] == ["ok", "notFound", "dataCorrupt",
                                      "unknown", "backendError",
                                      "customCode"], inv["backend_status"]
    inv["backend_custom_code"] = int(grab(
        "src/xrpld/nodestore/Types.h", r"customCode = (\d+)", "customCode"))
    assert inv["backend_custom_code"] == 100

    # Backend factories (registered names)
    factories = {}
    for rel in INPUT_FILES:
        if "/backend/" in rel and rel.endswith("Factory.cpp"):
            name = grab(rel, r'return "(\w+)";', f"factory name {rel}")
            factories[Path(rel).stem] = name
    assert "#if RIPPLE_ROCKSDB_AVAILABLE" in texts[
        "src/xrpld/nodestore/backend/RocksDBFactory.cpp"]
    assert factories == {"MemoryFactory": "Memory", "NuDBFactory": "NuDB",
                         "NullFactory": "none",
                         "RocksDBFactory": "RocksDB"}, factories
    inv["backend_factories"] = factories

    # EncodedBlob framing
    inv["encoded_blob_prefix_bytes"] = 9
    assert "getData().size() + 9" in texts[
        "src/xrpld/nodestore/detail/EncodedBlob.h"]
    assert "std::fill_n(ptr_, 8, std::uint8_t{0})" in texts[
        "src/xrpld/nodestore/detail/EncodedBlob.h"]
    assert "ptr_[8] = static_cast<std::uint8_t>(obj->getType())" in texts[
        "src/xrpld/nodestore/detail/EncodedBlob.h"]
    inv["encoded_blob_prealloc_payload"] = int(grab(
        "src/xrpld/nodestore/detail/EncodedBlob.h",
        r"align_up\(9 \+ (\d+)", "prealloc"))
    assert inv["encoded_blob_prealloc_payload"] == 1024

    # Codec types
    codec = texts["src/xrpld/nodestore/detail/codec.h"]
    inv["codec_types"] = {
        int(n): d.strip() for n, d in re.findall(
            r"^\s*(\d) = (.+)$", codec, re.M)}
    assert inv["codec_types"] == {0: "Uncompressed",
                                  1: "lz4 compressed",
                                  2: "inner node compressed",
                                  3: "full inner node"}, inv["codec_types"]
    inv["inner_node_serialized_bytes"] = int(grab(
        "src/xrpld/nodestore/detail/codec.h",
        r"in_size == (\d+)", "inner node size"))
    assert inv["inner_node_serialized_bytes"] == 525

    # SHAMapStoreImp constants
    imp_h = "src/xrpld/app/misc/SHAMapStoreImp.h"
    consts = {
        "minimum_deletion_interval": int(grab(
            imp_h, r"minimumDeletionInterval_ = (\d+)", "min interval")),
        "minimum_deletion_interval_standalone": int(grab(
            imp_h, r"minimumDeletionIntervalSA_ = (\d+)", "min interval SA")),
        "delete_batch_default": int(grab(
            imp_h, r"deleteBatch_ = (\d+)", "delete batch")),
        "back_off_ms_default": int(grab(
            imp_h, r"backOff_\{(\d+)\}", "back off")),
        "age_threshold_s_default": int(grab(
            imp_h, r"ageThreshold_\{(\d+)\}", "age threshold")),
        "recovery_wait_s_default": int(grab(
            imp_h, r"recoveryWaitTime_\{(\d+)\}", "recovery wait")),
        "check_health_interval": int(grab(
            imp_h, r"checkHealthInterval_ = (\d+)", "health interval")),
        "delete_interval_default": int(grab(
            imp_h, r"deleteInterval_ = (\d+)", "delete interval default")),
        "state_db_name": grab(imp_h, r'dbName_ = "(\w+)"', "db name"),
        "backend_prefix": grab(imp_h, r'dbPrefix_ = "(\w+)"', "db prefix"),
    }
    assert consts == {
        "minimum_deletion_interval": 256,
        "minimum_deletion_interval_standalone": 8,
        "delete_batch_default": 100,
        "back_off_ms_default": 100,
        "age_threshold_s_default": 60,
        "recovery_wait_s_default": 5,
        "check_health_interval": 1000,
        "delete_interval_default": 0,
        "state_db_name": "state",
        "backend_prefix": "postfiatdb",
    }, consts
    inv["online_delete_constants"] = consts

    # Config defaults
    inv["ledger_history_default"] = int(grab(
        "src/xrpld/core/Config.h", r"LEDGER_HISTORY = (\d+)", "history"))
    inv["fetch_depth_default"] = int(grab(
        "src/xrpld/core/Config.h", r"FETCH_DEPTH = (\d+)", "fetch depth"))
    assert (inv["ledger_history_default"],
            inv["fetch_depth_default"]) == (256, 1000000000)
    inv["earliest_seq_default"] = int(grab(
        "include/xrpl/protocol/SystemParameters.h",
        r"XRP_LEDGER_EARLIEST_SEQ\{(\d+)u\}", "earliest seq"))
    assert inv["earliest_seq_default"] == 1
    inv["rq_bundle_default"] = int(grab(
        "src/xrpld/nodestore/detail/Database.cpp",
        r'"rq_bundle", (\d+)\)', "rq_bundle"))
    assert inv["rq_bundle_default"] == 4
    fetch_row = grab("src/xrpld/core/detail/Config.cpp",
                     r"SizedItem::ledgerFetch,\s*\{\{([^}]*)\}\}",
                     "ledgerFetch sized row")
    inv["ledger_fetch_size_by_node_size"] = [
        int(x) for x in re.findall(r"\d+", fetch_row)]
    assert inv["ledger_fetch_size_by_node_size"] == [2, 3, 4, 5, 8]

    # LedgerMaster constants
    lm = "src/xrpld/app/ledger/detail/LedgerMaster.cpp"
    lm_consts = {
        "max_ledger_gap": int(grab(lm, r"MAX_LEDGER_GAP\{(\d+)\}", "gap")),
        "max_ledger_age_acquire_min": int(grab(
            lm, r"MAX_LEDGER_AGE_ACQUIRE\{(\d+)\}", "age acquire")),
        "max_write_load_acquire": int(grab(
            lm, r"MAX_WRITE_LOAD_ACQUIRE\{(\d+)\}", "write load")),
        "max_ledger_difference": int(grab(
            "src/xrpld/app/ledger/LedgerMaster.h",
            r"max_ledger_difference_\{(\d+)\}", "max difference")),
        "fetch_pack_cache_entries": int(grab(
            lm, r'"FetchPack",\s*(\d+)', "fetch pack cache")),
        "fetch_pack_cache_age_s": int(grab(
            lm, r"std::chrono::seconds\{(\d+)\}", "fetch pack age")),
    }
    assert lm_consts == {
        "max_ledger_gap": 100, "max_ledger_age_acquire_min": 1,
        "max_write_load_acquire": 8192, "max_ledger_difference": 1000000,
        "fetch_pack_cache_entries": 65536, "fetch_pack_cache_age_s": 45,
    }, lm_consts
    inv["ledger_master_constants"] = lm_consts

    # Hash prefixes (4-byte, last byte zero)
    prefixes = {}
    for name, a, b, c in re.findall(
            r"(\w+) = detail::make_hash_prefix\('(.)', '(.)', '(.)'\)",
            texts["include/xrpl/protocol/HashPrefix.h"]):
        prefixes[name] = a + b + c
    assert prefixes["innerNode"] == "MIN"
    assert prefixes["leafNode"] == "MLN"
    assert prefixes["txNode"] == "SND"
    assert prefixes["ledgerMaster"] == "LWR"
    inv["hash_prefixes"] = prefixes

    # Inbound reasons
    reasons = re.findall(r"^\s+(HISTORY|GENERIC|CONSENSUS)\b",
                         texts["src/xrpld/app/ledger/InboundLedger.h"], re.M)
    assert reasons == ["HISTORY", "GENERIC", "CONSENSUS"], reasons
    inv["inbound_reasons"] = reasons

    # Config profiles: [ledger_history] value + [node_db] keys
    profiles = {}
    for rel in INPUT_FILES:
        if not rel.startswith("cfg/"):
            continue
        lines = texts[rel].splitlines()
        hist = None
        node_db = {}
        section = None
        for line in lines:
            s = line.strip()
            if s.startswith("[") and s.endswith("]"):
                section = s[1:-1]
                continue
            if s.startswith("#") or not s:
                continue
            if section == "ledger_history" and hist is None:
                hist = s
            elif section == "node_db" and "=" in s:
                k, v = s.split("=", 1)
                node_db[k.strip()] = v.strip()
        profiles[Path(rel).stem] = {"ledger_history": hist,
                                    "node_db": node_db}
    inv["config_profiles"] = profiles
    # Measured profile facts at the pin.
    assert profiles["postfiatd-mainnet-full"]["ledger_history"] == "full"
    assert profiles["postfiatd-mainnet-light"]["ledger_history"] is None
    assert profiles["postfiatd-mainnet-light"]["node_db"][
        "online_delete"] == "512"
    assert profiles["postfiatd-mainnet-medium"]["node_db"][
        "online_delete"] == "50000"
    assert "online_delete" not in profiles[
        "postfiatd-mainnet-full"]["node_db"]
    for prof in profiles.values():
        assert prof["node_db"].get("type") == "NuDB", prof

    # Anchors + store sites
    inv["anchors"] = []
    for label, rel, pattern in ANCHORS:
        line_no, _ = find(rel, pattern, label)
        inv["anchors"].append({"label": label, "file": rel,
                               "line": line_no})
    inv["store_sites"] = []
    for label, rel, pattern in STORE_SITES:
        line_no, _ = find(rel, pattern, label)
        inv["store_sites"].append({"label": label, "file": rel,
                                   "line": line_no})

    # ---- emit inventory markdown (deterministic) ----
    md = []
    md.append("# Persistence and Online-Delete Inventory (generated)\n")
    md.append(f"Pinned postfiatd commit `{PIN}`. Generated by "
              "`scripts/extract_inventory.py` from pinned git objects; "
              "regeneration must diff empty.\n")
    md.append(f"Input files: {len(INPUT_FILES)}. "
              f"Function anchors: {len(inv['anchors'])}. "
              f"Store sites: {len(inv['store_sites'])}.\n")

    md.append("## Node objects and keys\n")
    md.append(f"- Key: {inv['key_bytes']} bytes (uint256, half-SHA512 of "
              "the serialized node body, domain-separated by HashPrefix "
              "for SHAMap nodes).")
    for name, val in types.items():
        md.append(f"- `{name}` = {val}")
    md.append(f"- Batch preallocation {inv['batch_write_preallocation']}, "
              f"batch write limit {inv['batch_write_limit']}.")
    md.append("- Backend status codes: "
              + ", ".join(inv["backend_status"]) + " (customCode = 100).")
    md.append(f"- EncodedBlob framing: {inv['encoded_blob_prefix_bytes']} "
              "prefix bytes (8 zero/unused + 1 type byte at offset 8), "
              f"then payload; preallocated payload "
              f"{inv['encoded_blob_prealloc_payload']} bytes.")
    md.append("- Codec types: " + "; ".join(
        f"{k} = {v}" for k, v in inv["codec_types"].items()) + ".")
    md.append(f"- Serialized v1 inner node: "
              f"{inv['inner_node_serialized_bytes']} bytes "
              "(9-byte header + 4-byte prefix + 16 x 32-byte hashes).")
    md.append("- Hash prefixes: " + ", ".join(
        f"{k}={v}" for k, v in prefixes.items()) + ".\n")

    md.append("## Backends\n")
    md.append("Four factory implementations exist in source; the "
              "RocksDB factory only registers when "
              "`RIPPLE_ROCKSDB_AVAILABLE` is set for the build.")
    for cls, name in factories.items():
        md.append(f"- `{cls}` registers backend name `{name}` "
                  "(matched case-insensitively).")
    md.append("")

    md.append("## Online-delete constants\n")
    for k, v in consts.items():
        md.append(f"- `{k}` = {v}")
    md.append("")

    md.append("## History / fetch configuration\n")
    md.append(f"- `LEDGER_HISTORY` default {inv['ledger_history_default']}; "
              "`full` = uint32 max, `none` = 0, standalone forces 0.")
    md.append(f"- `FETCH_DEPTH` default {inv['fetch_depth_default']}; "
              "`full` = uint32 max, `none`/values < 10 clamp to 10.")
    md.append(f"- `earliest_seq` default {inv['earliest_seq_default']} "
              "(XRP_LEDGER_EARLIEST_SEQ at this pin); values < 1 throw.")
    md.append(f"- `rq_bundle` default {inv['rq_bundle_default']}, "
              "valid range 1..64.")
    md.append("- `ledger_fetch_size` by node size: "
              + ", ".join(str(x) for x in
                          inv["ledger_fetch_size_by_node_size"]) + ".")
    for k, v in lm_consts.items():
        md.append(f"- `{k}` = {v}")
    md.append("- InboundLedger reasons: "
              + ", ".join(reasons) + ".\n")

    md.append("## Shipped config profiles\n")
    md.append("| profile | ledger_history | node_db type | "
              "online_delete | advisory_delete |")
    md.append("|---|---|---|---|---|")
    for name in sorted(profiles):
        p = profiles[name]
        md.append(f"| {name} | {p['ledger_history'] or '(default 256)'} "
                  f"| {p['node_db'].get('type', '-')} "
                  f"| {p['node_db'].get('online_delete', '(off)')} "
                  f"| {p['node_db'].get('advisory_delete', '(default 0)')} |")
    md.append("")

    md.append("## Store sites (ledger header / state / tx paths)\n")
    for s in inv["store_sites"]:
        md.append(f"- {s['label']}: `{s['file']}:{s['line']}`")
    md.append("")

    md.append("## Function anchors\n")
    md.append("| anchor | file:line |")
    md.append("|---|---|")
    for a in inv["anchors"]:
        md.append(f"| {a['label']} | `{a['file']}:{a['line']}` |")
    md.append("")

    md.append("## Pinned input files\n")
    for rel in INPUT_FILES:
        md.append(f"- `{rel}`")
    md.append("")

    out.mkdir(parents=True, exist_ok=True)
    (out / "persistence-inventory.md").write_text("\n".join(md))
    outputs = out / "scripts" / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    (outputs / "inventories.json").write_text(
        json.dumps(inv, indent=2, sort_keys=True) + "\n")

    print(f"extract_inventory: pin {PIN}")
    print(f"extract_inventory: {len(INPUT_FILES)} input files, "
          f"{len(inv['anchors'])} anchors, "
          f"{len(inv['store_sites'])} store sites, "
          f"{len(profiles)} config profiles")
    print("extract_inventory: ALL CHECKS PASSED")


if __name__ == "__main__":
    main()
