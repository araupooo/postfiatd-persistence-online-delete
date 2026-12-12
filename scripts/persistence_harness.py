#!/usr/bin/env python3
"""Deterministic model of postfiatd persistence / online-delete rules.

Rules are extracted from the pinned source (see
persistence-inventory.md for anchors); this harness does not run
postfiatd and measures no live network or disk. Every case prints a
full SHA-256 over case-id + case-name + inputs + result; all digests
must be distinct (asserted).
SPDX-License-Identifier: MIT
"""
import hashlib
import json
import sys

U32MAX = 2**32 - 1
CASES = []
DIGESTS = set()


def case(cid, name, inputs, result, expected):
    payload = json.dumps([cid, name, inputs, result],
                         sort_keys=True, default=str)
    digest = hashlib.sha256(payload.encode()).hexdigest()
    assert digest not in DIGESTS, f"duplicate digest {cid}"
    DIGESTS.add(digest)
    ok = result == expected
    CASES.append((cid, ok))
    print(f"{cid} {name} inputs={json.dumps(inputs, sort_keys=True, default=str)} "
          f"result={json.dumps(result, sort_keys=True, default=str)} "
          f"sha256={digest} {'PASS' if ok else 'FAIL expected=' + repr(expected)}")
    return ok


# ---------------- models extracted from pinned source ----------------

def ready_to_rotate(validated, last_rotated, interval, can_delete, healthy):
    # SHAMapStoreImp::run readyToRotate; LedgerIndex is uint32, so
    # last_rotated - 1 wraps when last_rotated == 0 (run() first sets
    # last_rotated = validated when it is 0, so this is unreachable
    # there; modelled raw to pin the arithmetic).
    return (validated >= (last_rotated + interval) % 2**32
            and can_delete >= (last_rotated - 1) % 2**32
            and healthy)


def validate_online_delete(interval, history, standalone=False):
    # SHAMapStoreImp ctor throws.
    if not interval:
        return "off"
    minimum = 8 if standalone else 256
    if interval < minimum:
        return f"throw:online_delete must be at least {minimum}"
    if history > interval:
        return "throw:online_delete must not be less than ledger_history"
    return "ok"


def parse_u32_throw(value):
    # lexicalCastThrow<uint32_t>: optional leading '+' is stripped,
    # then full from_chars consumption of ASCII digits only;
    # rejects '-', underscores, whitespace, overflow.
    if value.startswith("+"):
        value = value[1:]
    if not value or not all("0" <= c <= "9" for c in value):
        return "throw"
    value = value.lstrip("0") or "0"
    if len(value) > 10:
        return "throw"
    number = int(value)
    return number if number <= U32MAX else "throw"


def parse_ledger_history(value, standalone=False):
    # Config.cpp; standalone forces 0 after parse.
    if value is None:
        hist = 256
    elif value.lower() == "full":
        hist = U32MAX
    elif value.lower() == "none":
        hist = 0
    else:
        hist = parse_u32_throw(value)
        if hist == "throw":
            return "throw"
    return 0 if standalone else hist


def parse_fetch_depth(value):
    # Config.cpp: none -> 0, full -> uint32 max, then clamp < 10 to 10.
    if value is None:
        depth = 1000000000
    elif value.lower() == "none":
        depth = 0
    elif value.lower() == "full":
        depth = U32MAX
    else:
        depth = parse_u32_throw(value)
        if depth == "throw":
            return "throw"
    return 10 if depth < 10 else depth


def clamp_fetch_depth(fetch_depth, interval):
    # SHAMapStoreImp::clampFetchDepth
    return min(fetch_depth, interval) if interval else fetch_depth


def earliest_fetch(closed_seq, fetch_depth):
    # LedgerMaster::getEarliestFetch
    return closed_seq - fetch_depth if closed_seq > fetch_depth else 0


def should_acquire(current, history, minimum_online, candidate):
    # LedgerMaster.cpp shouldAcquire
    if candidate >= current:
        return True
    if current - candidate <= history:
        return True
    return minimum_online is not None and candidate >= minimum_online


def prev_missing(complete, t, min_val=0):
    # RangeSet.h prevMissing: largest v, min_val <= v < t, v not complete.
    # Empty complete set returns None (early return in source).
    if not complete or t == min_val:
        return None
    have = set()
    for lo, hi in complete:
        have.update(range(lo, hi + 1))
    for v in range(t - 1, min_val - 1, -1):
        if v not in have:
            return v
    return None


def full_validated_range(complete, pub_seq):
    # LedgerMaster::getFullValidatedRange
    if not pub_seq:
        return None
    maybe_min = prev_missing(complete, pub_seq)
    return (pub_seq if maybe_min is None else maybe_min + 1, pub_seq)


def validated_range(complete, pub_seq, pending):
    # LedgerMaster::getValidatedRange pending-saves shrink.
    r = full_validated_range(complete, pub_seq)
    if r is None:
        return None
    min_v, max_v = r
    pending = set(pending)
    if pending and (min_v != 0 or max_v != 0):
        while max_v in pending:
            max_v -= 1
        while min_v in pending:
            min_v += 1
        for v in sorted(pending):
            if min_v <= v <= max_v:
                if v > (min_v + max_v) // 2:
                    max_v = v - 1
                else:
                    min_v = v + 1
        if min_v > max_v:
            min_v = max_v = 0
    return (min_v, max_v)


def clear_sql_batches(min_seq, last_rotated, batch=100):
    # SHAMapStoreImp::clearSql: delete LedgerSeq < step, in batches,
    # sleeping backOff between batches. Returns (batches, sleeps,
    # deleted_up_to_exclusive).
    if min_seq is None or min_seq >= last_rotated:
        return (0, 0, min_seq)
    batches = sleeps = 0
    cur = min_seq
    while cur < last_rotated:
        cur = min(last_rotated, cur + batch)
        batches += 1
        if cur < last_rotated:
            sleeps += 1
    return (batches, sleeps, cur)


def clear_prior_ledgers(complete, seq):
    # LedgerMaster::clearPriorLedgers erases [0, seq-1] when seq > 0.
    if seq == 0:
        return complete
    out = []
    for lo, hi in complete:
        if hi < seq:
            continue
        out.append((max(lo, seq), hi))
    return out


def minimum_online(interval, minimum_online_value, min_sql_seq):
    # SHAMapStoreImp::minimumOnline; 0 means unset.
    if interval and minimum_online_value:
        return minimum_online_value
    return min_sql_seq


def fetch_plan(missing, earliest_seq, fetch_size):
    # LedgerMaster::fetchForHistory prefetch branch.
    fetch_sz = (min(fetch_size, (missing - earliest_seq) + 1)
                if missing >= earliest_seq else 0)
    return [missing - i for i in range(fetch_sz)]


def fetch_pack_wanted(missing, fetch_seq, earliest_seq, acquire_failed,
                      known_failure=False):
    # fetchForHistory: the whole acquire/fetch-pack branch is skipped
    # for a known failed acquisition (isFailure); otherwise request a
    # fetch pack only when acquire returned nothing, missing !=
    # fetch_seq_, and missing > earliestLedgerSeq.
    return bool(not known_failure and acquire_failed
                and missing != fetch_seq and missing > earliest_seq)


def can_delete_rpc(advisory, param, last_rotated, hash_to_seq=None):
    # rpc/handlers/CanDelete.cpp doCanDelete.
    if not advisory:
        return "rpcNOT_ENABLED"
    if param is None:
        return "get"
    if isinstance(param, int):
        return param
    s = param.lower()
    if s == "" or all("0" <= c <= "9" for c in s):
        # CanDelete digits-only test passes vacuously for ""; the
        # non-throwing lexicalCast<uint32_t> then yields 0, as it
        # does on overflow.
        stripped = s.lstrip("0")
        if len(stripped) > 10:
            return 0
        value = int(stripped) if stripped else 0
        return value if value <= U32MAX else 0
    if s == "never":
        return 0
    if s == "always":
        return U32MAX
    if s == "now":
        return last_rotated if last_rotated else "rpcNOT_READY"
    if hash_to_seq and s in hash_to_seq:
        return hash_to_seq[s]
    if len(s) == 64 and all(c in "0123456789abcdef" for c in s):
        return "rpcLGR_NOT_FOUND"
    return "rpcINVALID_PARAMS"


def set_can_delete(advisory, seq, current_atomic):
    # SHAMapStoreImp::setCanDelete: atomic only moves under advisory;
    # the value is persisted to the state DB either way.
    return (seq if advisory else current_atomic, seq)


def copy_forward(archive_hit, duplicate, rotation_in_flight):
    # DatabaseRotatingImp::fetchNodeObject archive branch.
    return bool(archive_hit and (duplicate or rotation_in_flight))


def backend_lookup(name, rocksdb_available=True):
    # ManagerImp::find: case-insensitive match against factory names.
    # RocksDBFactory only registers when RIPPLE_ROCKSDB_AVAILABLE.
    names = ("Memory", "NuDB", "none") + (("RocksDB",) if rocksdb_available else ())
    for registered in names:
        if name.lower() == registered.lower():
            return registered
    return "missing_backend error"


def validate_db_config(earliest_seq, rq_bundle):
    # Database ctor throws.
    if earliest_seq < 1:
        return "throw:Invalid earliest_seq"
    if rq_bundle < 1 or rq_bundle > 64:
        return "throw:Invalid rq_bundle"
    return "ok"


def encode_blob(obj_type, data):
    # EncodedBlob: 8 zero bytes + 1 type byte (uint8 truncation) + data.
    return bytes(8) + bytes([obj_type % 256]) + data


def decode_blob(value):
    # DecodedBlob: success only when valueBytes > 9 and type byte in
    # {hotUNKNOWN, hotLEDGER, hotACCOUNT_NODE, hotTRANSACTION_NODE}.
    if len(value) <= 9:
        return (False, None, max(0, len(value) - 9))
    obj_type = value[8]
    return (obj_type in (0, 1, 3, 4), obj_type, len(value) - 9)


def sha512_half(prefix3, data):
    # Node key derivation: first 32 bytes of SHA-512 over the 4-byte
    # HashPrefix (three ASCII chars + zero byte) and the body.
    return hashlib.sha512(prefix3.encode() + b"\x00" + data).digest()[:32].hex()


def varint_len(n):
    # nudb varint (varint.h size_varint): base 127, not 128.
    length = 0
    while True:
        n //= 127
        length += 1
        if n == 0:
            return length


def codec_inner_size(nonzero_children):
    # codec.h: n < 16 -> type2 (varint + 2-byte mask + 32n);
    # n == 16 -> type3 (varint + 512). Decompressed size is 525.
    if nonzero_children < 16:
        return varint_len(2) + 2 + 32 * nonzero_children
    return varint_len(3) + 512


def rotate_simulation(validated_seqs, interval, can_delete=U32MAX):
    """Two-backend rotation over a validated-seq stream.

    Objects are stored in the writable backend at their seq; on
    rotation the archive is deleted, writable becomes archive, and a
    fresh writable starts. Returns (rotations, surviving_min_seq,
    last_rotated) where surviving_min_seq is the oldest seq whose
    objects can still be present (start of the archive generation).
    """
    last_rotated = 0
    archive_start = None
    writable_start = validated_seqs[0]
    rotations = []
    for seq in validated_seqs:
        if not last_rotated:
            last_rotated = seq
        if ready_to_rotate(seq, last_rotated, interval, can_delete, True):
            rotations.append(seq)
            archive_start = writable_start
            writable_start = seq
            last_rotated = seq
    surviving = archive_start if archive_start is not None else writable_start
    return (rotations, surviving, last_rotated)


def main():
    n = 0

    def C(name, inputs, result, expected):
        nonlocal n
        n += 1
        return case(f"P{n:03d}", name, inputs, result, expected)

    # --- rotation eligibility boundaries (interval 512) ---
    for validated, last_rot, can_del, healthy, exp in [
            (1511, 1000, U32MAX, True, False),   # one short of interval
            (1512, 1000, U32MAX, True, True),    # exactly interval
            (1513, 1000, U32MAX, True, True),
            (1512, 1000, 998, True, False),      # canDelete < lastRotated-1
            (1512, 1000, 999, True, True),       # canDelete == lastRotated-1
            (1512, 1000, 1000, True, True),
            (1512, 1000, 0, True, False),        # advisory never
            (1512, 1000, U32MAX, False, False),  # unhealthy blocks
            (256, 0, U32MAX, True, True),        # raw wrap: lastRotated-1 == uint32 max
            (256, 0, U32MAX - 1, True, False),   # one below the wrapped bound
            (9, 1, 0, True, True),               # standalone-scale interval
            (8, 1, 0, True, False),
            (U32MAX, U32MAX - 255, U32MAX, True, True),   # sum wraps to 0
            (U32MAX, U32MAX - 255, U32MAX - 257, True, False)]:
        interval = 8 if last_rot == 1 else 256 if last_rot in (0, U32MAX - 255) else 512
        C("ready-to-rotate",
          {"validated": validated, "lastRotated": last_rot,
           "interval": interval, "canDelete": can_del, "healthy": healthy},
          ready_to_rotate(validated, last_rot, interval, can_del, healthy),
          exp)

    # --- online_delete config validation ---
    for interval, history, standalone, exp in [
            (0, 256, False, "off"),
            (0, U32MAX, False, "off"),
            (255, 256, False, "throw:online_delete must be at least 256"),
            (256, 256, False, "ok"),
            (256, 257, False,
             "throw:online_delete must not be less than ledger_history"),
            (512, 256, False, "ok"),          # shipped light profile
            (50000, 256, False, "ok"),        # shipped medium profile
            (512, U32MAX, False,
             "throw:online_delete must not be less than ledger_history"),
            (7, 0, True, "throw:online_delete must be at least 8"),
            (8, 0, True, "ok"),
            (8, 256, True,
             "throw:online_delete must not be less than ledger_history")]:
        C("validate-online-delete",
          {"interval": interval, "history": history,
           "standalone": standalone},
          validate_online_delete(interval, history, standalone), exp)

    # --- config parsing ---
    for value, standalone, exp in [
            (None, False, 256), ("full", False, U32MAX),
            ("FULL", False, U32MAX), ("none", False, 0),
            ("1000", False, 1000), ("full", True, 0), (None, True, 0),
            ("-1", False, "throw"), ("4294967296", False, "throw"),
            ("1_0", False, "throw"), (" 10", False, "throw"),
            ("+10", False, 10), ("-10", False, "throw"),
            ("0" * 5000 + "10", False, 10),
            ("9" * 5000, False, "throw")]:
        C("parse-ledger-history", {"value": value, "standalone": standalone},
          parse_ledger_history(value, standalone), exp)
    for value, exp in [(None, 1000000000), ("full", U32MAX),
                       ("none", 10), ("0", 10), ("9", 10), ("10", 10),
                       ("128", 128), ("1000000000", 1000000000),
                       ("-5", "throw"), ("4294967296", "throw"),
                       ("1_0", "throw"), ("+10", 10)]:
        C("parse-fetch-depth", {"value": value},
          parse_fetch_depth(value), exp)
    for depth, interval, exp in [
            (1000000000, 512, 512), (100, 512, 100), (512, 512, 512),
            (U32MAX, 50000, 50000), (1000000000, 0, 1000000000),
            (10, 512, 10)]:
        C("clamp-fetch-depth", {"fetchDepth": depth, "interval": interval},
          clamp_fetch_depth(depth, interval), exp)
    for closed, depth, exp in [(10000, 512, 9488), (512, 512, 0),
                               (511, 512, 0), (513, 512, 1),
                               (10000, 10, 9990), (0, 10, 0)]:
        C("earliest-fetch", {"closed": closed, "fetchDepth": depth},
          earliest_fetch(closed, depth), exp)

    # --- shouldAcquire boundaries ---
    for current, history, minimum, candidate, exp in [
            (10000, 256, None, 10000, True),    # candidate == current
            (10000, 256, None, 10001, True),
            (10000, 256, None, 9744, True),     # diff == history
            (10000, 256, None, 9743, False),    # diff == history + 1
            (10000, 256, 9000, 9743, True),     # >= minimumOnline rescues
            (10000, 256, 9000, 9000, True),
            (10000, 256, 9000, 8999, False),
            (10000, 0, None, 9999, False),      # history none
            (10000, U32MAX, None, 1, True),     # history full
            (10000, 256, 10001, 9743, False)]:  # minimumOnline in future
        C("should-acquire",
          {"current": current, "history": history,
           "minimumOnline": minimum, "candidate": candidate},
          should_acquire(current, history, minimum, candidate), exp)

    # --- complete-range tracking / gaps ---
    for complete, t, min_val, exp in [
            ([(1, 100)], 100, 0, 0),
            ([(0, 100)], 100, 0, None),
            ([(50, 100)], 100, 0, 49),
            ([(50, 100)], 100, 50, None),
            ([(50, 100)], 100, 1, 49),
            ([], 100, 0, None),                 # empty set early return
            ([(1, 10), (20, 30)], 30, 0, 19),
            ([(1, 10), (20, 30)], 10, 0, 0),
            ([(1, 10)], 1, 1, None),            # t == minVal
            ([(1, 10)], 11, 1, None)]:
        C("prev-missing", {"complete": complete, "t": t, "minVal": min_val},
          prev_missing(complete, t, min_val), exp)
    for complete, pub, exp in [
            ([(1, 100)], 100, (1, 100)),
            ([(50, 100)], 100, (50, 100)),
            ([(1, 40), (50, 100)], 100, (50, 100)),
            ([(1, 100)], 0, None),
            ([], 100, (100, 100)),              # prevMissing None -> pub
            ([(90, 100)], 95, (90, 95))]:
        C("full-validated-range", {"complete": complete, "pub": pub},
          full_validated_range(complete, pub), exp)
    for complete, pub, pending, exp in [
            ([(1, 100)], 100, [], (1, 100)),
            ([(1, 100)], 100, [100], (1, 99)),
            ([(1, 100)], 100, [1], (2, 100)),
            ([(1, 100)], 100, [100, 99], (1, 98)),
            ([(1, 100)], 100, [90], (1, 89)),   # upper half shrinks max
            ([(1, 100)], 100, [10], (11, 100)),  # lower half raises min
            ([(1, 10)], 10, list(range(1, 11)), (0, 0))]:
        C("validated-range-pending",
          {"complete": complete, "pub": pub, "pending": pending},
          validated_range(complete, pub, pending), exp)
    for complete, seq, exp in [
            ([(1, 100)], 50, [(50, 100)]),
            ([(1, 100)], 1, [(1, 100)]),
            ([(1, 100)], 0, [(1, 100)]),
            ([(1, 40), (50, 100)], 50, [(50, 100)]),
            ([(1, 40), (50, 100)], 41, [(50, 100)]),
            ([(1, 40), (50, 100)], 30, [(30, 40), (50, 100)])]:
        C("clear-prior-ledgers", {"complete": complete, "seq": seq},
          clear_prior_ledgers(complete, seq), exp)

    # --- SQL deletion batches ---
    for min_seq, last_rot, batch, exp in [
            (None, 1000, 100, (0, 0, None)),
            (1000, 1000, 100, (0, 0, 1000)),    # min == lastRotated
            (1001, 1000, 100, (0, 0, 1001)),    # min > lastRotated
            (999, 1000, 100, (1, 0, 1000)),
            (900, 1000, 100, (1, 0, 1000)),
            (899, 1000, 100, (2, 1, 1000)),
            (1, 1000, 100, (10, 9, 1000)),
            (1, 512, 100, (6, 5, 512)),
            (1, 1000, 1, (999, 998, 1000))]:
        C("clear-sql-batches",
          {"min": min_seq, "lastRotated": last_rot, "batch": batch},
          clear_sql_batches(min_seq, last_rot, batch), exp)

    # --- minimumOnline ---
    for interval, value, min_sql, exp in [
            (512, 1001, 50, 1001), (512, 0, 50, 50),
            (0, 1001, 50, 50), (0, 0, None, None), (512, 0, None, None)]:
        C("minimum-online",
          {"interval": interval, "value": value, "minSqlSeq": min_sql},
          minimum_online(interval, value, min_sql), exp)

    # --- advisory delete / can_delete RPC ---
    for advisory, param, last_rot, exp in [
            (False, "always", 1000, "rpcNOT_ENABLED"),
            (False, None, 1000, "rpcNOT_ENABLED"),
            (True, None, 1000, "get"),
            (True, 12345, 1000, 12345),
            (True, "12345", 1000, 12345),
            (True, "never", 1000, 0),
            (True, "NEVER", 1000, 0),
            (True, "always", 1000, U32MAX),
            (True, "now", 1000, 1000),
            (True, "now", 0, "rpcNOT_READY"),
            (True, "bogus", 1000, "rpcINVALID_PARAMS"),
            (True, "ab" * 32, 1000, "rpcLGR_NOT_FOUND"),
            (True, "4294967296", 1000, 0),       # lexicalCast overflow -> 0
            (True, "4294967295", 1000, U32MAX),
            (True, "", 1000, 0),
            (True, "１０", 1000, "rpcINVALID_PARAMS"),
            (True, "9" * 5000, 1000, 0),
            (True, "0" * 5000 + "10", 1000, 10)]:
        C("can-delete-rpc",
          {"advisory": advisory, "param": param, "lastRotated": last_rot},
          can_delete_rpc(advisory, param, last_rot), exp)
    C("can-delete-rpc-hash", {"advisory": True, "param": "cd" * 32},
      can_delete_rpc(True, "cd" * 32, 1000, {"cd" * 32: 777}), 777)
    for advisory, seq, current, exp in [
            (True, 500, U32MAX, (500, 500)),
            (False, 500, U32MAX, (U32MAX, 500)),  # persisted, atomic unmoved
            (True, 0, 500, (0, 0))]:
        C("set-can-delete",
          {"advisory": advisory, "seq": seq, "current": current},
          set_can_delete(advisory, seq, current), exp)

    # --- fetch / backfill planning ---
    for missing, earliest, size, exp in [
            (1000, 1, 5, [1000, 999, 998, 997, 996]),
            (1000, 1, 2, [1000, 999]),
            (3, 1, 5, [3, 2, 1]),              # clamped at earliest
            (1, 1, 5, [1]),
            (0, 1, 5, []),                      # below earliest
            (1000, 1001, 5, []),
            (1000, 1000, 5, [1000])]:
        C("fetch-plan",
          {"missing": missing, "earliest": earliest, "fetchSize": size},
          fetch_plan(missing, earliest, size), exp)
    for missing, fetch_seq, earliest, failed, exp in [
            (1000, 0, 1, True, True),
            (1000, 1000, 1, True, False),       # already requested
            (1, 0, 1, True, False),             # not > earliest
            (2, 0, 1, True, True),
            (1000, 0, 1, False, False)]:
        C("fetch-pack-wanted",
          {"missing": missing, "fetchSeq": fetch_seq,
           "earliest": earliest, "acquireFailed": failed},
          fetch_pack_wanted(missing, fetch_seq, earliest, failed), exp)
    for missing, known_failure, exp in [(1000, True, False),
                                        (1000, False, True)]:
        C("fetch-pack-known-failure",
          {"missing": missing, "knownFailure": known_failure},
          fetch_pack_wanted(missing, 0, 1, True, known_failure), exp)
    if False:
        C("fetch-pack-wanted",
          {"missing": missing, "fetchSeq": fetch_seq,
           "earliest": earliest, "acquireFailed": failed},
          fetch_pack_wanted(missing, fetch_seq, earliest, failed), exp)

    # --- rotating backend copy-forward ---
    for hit, dup, inflight, exp in [
            (True, True, False, True), (True, False, True, True),
            (True, False, False, False), (False, True, True, False),
            (True, True, True, True)]:
        C("copy-forward",
          {"archiveHit": hit, "duplicate": dup, "rotationInFlight": inflight},
          copy_forward(hit, dup, inflight), exp)

    # --- backend selection + DB config validation ---
    for name, exp in [("NuDB", "NuDB"), ("nudb", "NuDB"),
                      ("RocksDB", "RocksDB"), ("rocksdb", "RocksDB"),
                      ("Memory", "Memory"), ("none", "none"),
                      ("leveldb", "missing_backend error"),
                      ("", "missing_backend error")]:
        C("backend-lookup", {"type": name}, backend_lookup(name), exp)
    C("backend-lookup-no-rocksdb", {"type": "RocksDB", "rocksdbAvailable": False},
      backend_lookup("RocksDB", rocksdb_available=False),
      "missing_backend error")
    for earliest, bundle, exp in [
            (1, 4, "ok"), (0, 4, "throw:Invalid earliest_seq"),
            (32570, 4, "ok"), (1, 0, "throw:Invalid rq_bundle"),
            (1, 65, "throw:Invalid rq_bundle"), (1, 64, "ok"),
            (1, 1, "ok")]:
        C("validate-db-config",
          {"earliestSeq": earliest, "rqBundle": bundle},
          validate_db_config(earliest, bundle), exp)

    # --- node-object framing / key derivation ---
    for obj_type, data, exp_type, exp_ok in [
            (1, b"header", 1, True), (3, b"state-node", 3, True),
            (4, b"tx-node", 4, True), (0, b"unknown", 0, True),
            (512, b"dummy", 0, True),   # hotDUMMY truncates to hotUNKNOWN
            (2, b"bad", 2, False), (5, b"bad", 5, False)]:
        encoded = encode_blob(obj_type, data)
        ok, decoded_type, payload_len = decode_blob(encoded)
        C("blob-roundtrip", {"type": obj_type, "dataLen": len(data)},
          (ok, decoded_type, payload_len, encoded[:8] == bytes(8)),
          (exp_ok, exp_type, len(data), True))
    for value, exp in [(b"", (False, None, 0)),
                       (bytes(9), (False, None, 0)),
                       (bytes(8) + b"\x01", (False, None, 0)),
                       (bytes(8) + b"\x01x", (True, 1, 1))]:
        C("blob-decode-edge", {"valueLen": len(value)},
          decode_blob(value), exp)
    body = b"serialized-node-body"
    keys = {p: sha512_half(p, body) for p in ("MIN", "MLN", "SND", "LWR")}
    C("key-domain-separation", {"body": body.decode()},
      (len(set(keys.values())), all(len(k) == 64 for k in keys.values())),
      (4, True))
    C("key-deterministic", {"prefix": "MIN", "body": body.decode()},
      sha512_half("MIN", body) == keys["MIN"], True)
    C("key-body-sensitive", {"prefix": "MIN"},
      sha512_half("MIN", body + b"!") != keys["MIN"], True)

    # --- codec inner-node sizes ---
    for children, exp in [(0, 3), (1, 35), (2, 67), (15, 483),
                          (16, 513)]:
        C("codec-inner-size", {"nonzeroChildren": children},
          codec_inner_size(children), exp)
    for value, exp in [(0, 1), (126, 1), (127, 2), (16128, 2),
                       (16129, 3), (16383, 3), (127**3 - 1, 3),
                       (127**3, 4)]:
        C("varint-len", {"value": value}, varint_len(value), exp)

    # --- rotation simulation: retained window ---
    seqs = list(range(1000, 4001))
    rotations, surviving, last_rot = rotate_simulation(seqs, 512)
    C("rotate-sim-512", {"from": 1000, "to": 4000, "interval": 512},
      (rotations, surviving, last_rot),
      ([1512, 2024, 2536, 3048, 3560], 3048, 3560))
    rotations, surviving, last_rot = rotate_simulation(seqs, 512,
                                                       can_delete=0)
    C("rotate-sim-advisory-never", {"interval": 512, "canDelete": 0},
      (rotations, surviving), ([], 1000))
    rotations, surviving, last_rot = rotate_simulation(
        list(range(1, 2001)), 256)
    C("rotate-sim-256", {"from": 1, "to": 2000, "interval": 256},
      (rotations, surviving, last_rot),
      ([257, 513, 769, 1025, 1281, 1537, 1793], 1537, 1793))

    # --- combined backfill plan: gap + history + minimumOnline ---
    complete = [(1, 900), (950, 10000)]
    missing = prev_missing(complete, 10000, 1)
    C("backfill-gap", {"complete": complete, "pub": 10000},
      missing, 949)
    C("backfill-should-acquire",
      {"current": 10000, "history": 256, "minimumOnline": None,
       "candidate": missing},
      should_acquire(10000, 256, None, missing), False)
    C("backfill-should-acquire-minimum-online",
      {"current": 10000, "history": 256, "minimumOnline": 900,
       "candidate": missing},
      should_acquire(10000, 256, 900, missing), True)
    C("backfill-plan", {"missing": missing, "earliest": 1, "fetchSize": 5},
      fetch_plan(missing, 1, 5), [949, 948, 947, 946, 945])

    failed = [cid for cid, ok in CASES if not ok]
    print(f"persistence_harness: {len(CASES)} cases, "
          f"{len(failed)} failures, {len(DIGESTS)} distinct sha256 digests")
    if failed:
        print(f"persistence_harness: FAILING {failed}")
        return 1
    print("persistence_harness: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
