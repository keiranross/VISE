#!/usr/bin/env python3
"""GTA VI 1.0.2.1 MoVE v19 (.mrf) decompiler, verifier, and compiler.

Zero dependencies (Python 3.10+ stdlib). Node type names come from
node_registry.json beside this file when that slot was named. StateMachine
(type 1) and Container (type 0x16) are always named.

    py -I scripts/stream-anim/mrf_v19.py inspect graph.mrf
    py -I scripts/stream-anim/mrf_v19.py decompile graph.mrf -o graph.json
    py -I scripts/stream-anim/mrf_v19.py compile graph.json -o graph.mrf
    py -I scripts/stream-anim/mrf_v19.py --emit-smoke vise_animgraph_smoke.mrf
    py -I scripts/stream-anim/mrf_v19.py --verify-corpus corpus_dir
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
from pathlib import Path

MAGIC = b"MoVE"
VERSION = 19
HEADER = 0x20

# Signal byte on each definition. Counts in the 324-file corpus: 0, 1, 2, 4, 7.
# 7 is the edge trigger real graphs store in the state-machine header.
SIGNAL_KIND = {
    0: "bool",
    1: "float",
    2: "int",
    4: "hash",
    7: "request",
}

SIZED = {1, 3, 0x16}
HERE = Path(__file__).resolve().parent


def joaat(text: str) -> int:
    h = 0
    for ch in text.lower():
        h = (h + ord(ch)) & 0xFFFFFFFF
        h = (h + (h << 10)) & 0xFFFFFFFF
        h ^= h >> 6
    h = (h + (h << 3)) & 0xFFFFFFFF
    h ^= h >> 11
    h = (h + (h << 15)) & 0xFFFFFFFF
    return h


_NAME_WORDS = """
statemachine motiontree outro intro idle ragdoll additive aim input motion
transition loop retarget facial vise_anim_smoke static_pose wave_test wave
clip filter blend expression tail pose request flag event bool float default
base root upperbody lowerbody oneshot mirror identity proxy reference frame
operator merge subnetwork custom invalid parameter clipset animation locomotion
prerender viseme weapon object ped vehicle steering jump fall strafe burning
balance stumble recover relax grab look generic single align facing exit
""".split()
NAMES = {joaat(w): w for w in _NAME_WORDS}


def hx(value: int) -> str:
    return f"0x{value & 0xFFFFFFFF:08x}"


def ux(value) -> int:
    if isinstance(value, str):
        return int(value, 16)
    return int(value) & 0xFFFFFFFF


def u16(buf: bytes, off: int) -> int:
    return struct.unpack_from("<H", buf, off)[0]


def u32(buf: bytes, off: int) -> int:
    return struct.unpack_from("<I", buf, off)[0]


def i32(buf: bytes, off: int) -> int:
    return struct.unpack_from("<i", buf, off)[0]


def load_slot_names() -> dict:
    slots = {1: "StateMachine", 0x16: "Container"}
    path = HERE / "node_registry.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        return slots
    for slot in data.get("slots") or []:
        name = slot.get("name")
        if name:
            slots[int(slot["slot"])] = name
    return slots


SLOT_NAMES = load_slot_names()


def type_name(type_id: int) -> str:
    if type_id in SLOT_NAMES:
        return SLOT_NAMES[type_id]
    return f"slot_{type_id}"


def named(value: int):
    return NAMES.get(value & 0xFFFFFFFF)


class MRFError(Exception):
    pass


def _need(data: bytes, off: int, size: int, what: str) -> int:
    if off + size > len(data):
        raise MRFError(f"truncated {what} at 0x{off:X}")
    return off + size


def parse_mrf(data: bytes) -> dict:
    if len(data) < HEADER:
        raise MRFError(f"header truncated ({len(data)} bytes)")
    if data[:4] == b"RSC8":
        raise MRFError("file is RSC8; MoVE networks are raw")
    if data[:4] != MAGIC:
        raise MRFError(f"magic is {data[:4]!r}, expected MoVE")
    version = u32(data, 4)
    if version != VERSION:
        raise MRFError(f"version {version} is not {VERSION}")
    reserved = [u32(data, 8), u32(data, 0x0C), u32(data, 0x10)]
    name_hash = u32(data, 0x14)
    size_a = i32(data, 0x18)
    size_b = i32(data, 0x1C)
    off = HEADER
    count_a = u32(data, off)
    off = _need(data, off, 4 + 4 * count_a, "arrA")
    arr_a = [u32(data, HEADER + 4 + 4 * i) for i in range(count_a)]
    count_b = u32(data, off)
    off = _need(data, off, 4 + 4 * count_b, "arrB")
    base_b = off - 4 * count_b
    arr_b = [u32(data, base_b + 4 * i) for i in range(count_b)]
    off = _need(data, off, 4, "field34")
    field34 = u32(data, off - 4)
    off = _need(data, off, 4, "countC")
    count_c = u32(data, off - 4)
    definitions = []
    for _ in range(count_c):
        off = _need(data, off, 5, "definition")
        sig_hash = u32(data, off - 5)
        sig_type = data[off - 1]
        definitions.append({
            "hash": hx(sig_hash),
            "name": named(sig_hash),
            "type": sig_type,
            "kind": SIGNAL_KIND.get(sig_type, f"type_{sig_type}"),
        })
    off = _need(data, off, 1 + 1 + 4 + 4, "flags")
    flag41 = data[off - 10]
    flag40 = data[off - 9]
    word38 = u32(data, off - 8)
    word3c = u32(data, off - 4)
    node_bytes = size_a - 12 - (count_a + count_b) * 4
    if node_bytes < 0 or size_b < 0:
        raise MRFError(f"sizeA {size_a} / sizeB {size_b} do not cover the tables")
    off = _need(data, off, node_bytes + size_b, "node stream")
    node = data[off - node_bytes - size_b: off - size_b]
    tail_b = data[off - size_b: off]
    if off != len(data):
        raise MRFError(f"leftover {len(data) - off} bytes after the network")
    global _signal_hashes_seen
    _signal_hashes_seen = {item_hash for item_hash in arr_a}
    _signal_hashes_seen.update(arr_b)
    # definitions are parsed above; register them before the node walk.
    _signal_hashes_seen.update(ux(item["hash"]) for item in definitions)
    nodes = _parse_stream(node)
    _attach_states(nodes)
    return {
        "magic": "MoVE",
        "version": version,
        "reserved": reserved,
        "name_hash": hx(name_hash),
        "name": named(name_hash),
        "sizeA": size_a,
        "sizeB": size_b,
        "arr_a": [hx(v) for v in arr_a],
        "arr_b": [hx(v) for v in arr_b],
        "field34": field34,
        "definitions": definitions,
        "flag41": flag41,
        "flag40": flag40,
        "word38": word38,
        "word3c": word3c,
        "nodes": nodes,
        "tail_b": tail_b.hex(),
    }


def _is_statemachine(buf: bytes, off: int) -> bool:
    if off + 0x60 > len(buf) or u16(buf, off) != 1 or u16(buf, off + 2) > 32:
        return False
    count = u32(buf, off + 0x10) >> 16
    if count > 4096:
        return False
    if u32(buf, off + 0x24) != 0x34 + count * 8:
        return False
    if u32(buf, off + 0x54) != 4 + count * 8:
        return False
    if u32(buf, off + 0x44) != 0x3F800000:
        return False
    for pos in (0x0C, 0x14, 0x18, 0x1C, 0x20, 0x28, 0x2C, 0x30, 0x34, 0x38, 0x3C, 0x40, 0x48, 0x4C):
        if u32(buf, off + pos) != 0:
            return False
    size = u32(buf, off + 8)
    return 0x58 <= size and off + 8 + size <= len(buf)


def _is_container(buf: bytes, off: int) -> bool:
    if off + 0x30 > len(buf) or u16(buf, off) != 0x16 or u16(buf, off + 2) > 32:
        return False
    if u32(buf, off + 0x24) != 0x0C or u32(buf, off + 0x28) != 8:
        return False
    size = u32(buf, off + 8)
    end = off + 8 + size
    if size < 0x28 or end > len(buf):
        return False
    count = u32(buf, off + 0x2C)
    if count > 100000:
        return False
    cursor = off + 0x30
    for _ in range(count):
        if cursor + 4 > end:
            return False
        rec = u32(buf, cursor)
        if rec < 4 or cursor + rec > end:
            return False
        cursor += rec
    return True


def _is_sized_other(buf: bytes, off: int) -> bool:
    """Type 3 (and any future whitelist entry) stores its byte length at +8."""
    if off + 12 > len(buf):
        return False
    type_id = u16(buf, off)
    if type_id == 1 or type_id == 0x16 or type_id not in SIZED:
        return False
    if u16(buf, off + 2) > 32:
        return False
    size = u32(buf, off + 8)
    return 4 <= size and off + 8 + size <= len(buf)


def _next_anchor(buf: bytes, off: int) -> int:
    cursor = off + 4
    limit = len(buf)
    while cursor + 12 <= limit:
        if _is_statemachine(buf, cursor) or _is_container(buf, cursor):
            return cursor
        cursor += 4
    return limit


def _parse_stream(buf: bytes) -> list:
    nodes = []
    off = 0
    while off < len(buf):
        if _is_statemachine(buf, off):
            size = u32(buf, off + 8)
            nodes.append(_parse_sm(buf[off: off + 8 + size]))
            off += 8 + size
            continue
        if _is_container(buf, off):
            size = u32(buf, off + 8)
            nodes.append(_parse_container(buf[off: off + 8 + size]))
            off += 8 + size
            continue
        if _is_sized_other(buf, off):
            size = u32(buf, off + 8)
            nodes.append(_parse_sized(buf[off: off + 8 + size]))
            off += 8 + size
            continue
        nxt = _next_anchor(buf, off)
        if nxt <= off:
            nxt = len(buf)
        nodes.append(_parse_opaque(buf[off:nxt]))
        off = nxt
    return nodes


def _hash_field(value: int) -> dict:
    return {"hash": hx(value), "name": named(value)}


def _parse_sm(blob: bytes) -> dict:
    count = u32(blob, 0x10) >> 16
    extra = blob[0x60:]
    return {
        "kind": "statemachine",
        "type": 1,
        "type_name": type_name(1),
        "flags": u16(blob, 2),
        "name_hash": hx(u32(blob, 4)),
        "name": named(u32(blob, 4)),
        "child_count": count,
        "link": u32(blob, 0x10),
        "weight_bits": u32(blob, 0x44),
        "field50": u32(blob, 0x50),
        "initial": _hash_field(u32(blob, 0x58)),
        "field5c": u32(blob, 0x5C),
        "transitions": extra.hex(),
        "transition_hashes": _hashes_in(extra),
    }


def _parse_container(blob: bytes) -> dict:
    count = u32(blob, 0x2C)
    cursor = 0x30
    records = []
    for _ in range(count):
        rec_size = u32(blob, cursor)
        rec = blob[cursor: cursor + rec_size]
        words = [u32(rec, i) for i in range(0, len(rec) - (len(rec) % 4), 4)]
        item = {"size": rec_size, "words": [hx(w) for w in words]}
        if len(rec) >= 16:
            item["name_hash"] = hx(u32(rec, 0x0C))
            item["name"] = named(u32(rec, 0x0C))
        if len(rec) % 4:
            item["tail"] = rec[len(rec) - (len(rec) % 4):].hex()
        records.append(item)
        cursor += rec_size
    tail = blob[cursor:]
    return {
        "kind": "container",
        "type": 0x16,
        "type_name": type_name(0x16),
        "flags": u16(blob, 2),
        "name_hash": hx(u32(blob, 4)),
        "name": named(u32(blob, 4)),
        "flag32": u32(blob, 0x0C),
        "link": u32(blob, 0x10),
        "field14": u32(blob, 0x14),
        "field18": u32(blob, 0x18),
        "field1c": u32(blob, 0x1C),
        "field20": u32(blob, 0x20),
        "records": records,
        "tail": _parse_stream(tail) if tail else [],
    }


def _parse_sized(blob: bytes) -> dict:
    type_id = u16(blob, 0)
    return {
        "kind": "sized",
        "type": type_id,
        "type_name": type_name(type_id),
        "flags": u16(blob, 2),
        "name_hash": hx(u32(blob, 4)),
        "name": named(u32(blob, 4)),
        "body": blob[12:].hex(),
    }


def _parse_opaque(blob: bytes) -> dict:
    node = {
        "kind": "opaque",
        "type": u16(blob, 0) if len(blob) >= 2 else None,
        "type_name": type_name(u16(blob, 0)) if len(blob) >= 2 else None,
        "flags": u16(blob, 2) if len(blob) >= 4 else None,
        "raw": blob.hex(),
    }
    if len(blob) >= 8:
        node["name_hash"] = hx(u32(blob, 4))
        node["name"] = named(u32(blob, 4))
    if len(blob) >= 2:
        node["references"] = _hashes_in(blob[8:] if len(blob) >= 8 else b"")
    return node


def _hashes_in(blob: bytes) -> list:
    found = []
    for off in range(0, len(blob) - 3, 4):
        value = u32(blob, off)
        if value in NAMES or value in _signal_hashes_seen:
            found.append({"offset": off, "hash": hx(value), "name": named(value)})
    return found


# Filled during parse so condition scans can see the file's own signal hashes.
_signal_hashes_seen: set = set()


def _attach_states(nodes: list) -> None:
    containers = [n for n in _walk(nodes) if n.get("kind") == "container"]
    for node in _walk(nodes):
        if node.get("kind") != "statemachine":
            continue
        want = node["child_count"]
        # States are the container nodes that follow this machine in a flat walk.
        states = []
        seen = False
        for item in _walk(nodes):
            if item is node:
                seen = True
                continue
            if not seen or item.get("kind") != "container":
                continue
            states.append({
                "name_hash": item["name_hash"],
                "name": item.get("name"),
                "records": len(item.get("records") or []),
            })
            if len(states) >= want:
                break
        node["states"] = states
    # Touch containers so a lint does not flag the list as unused when a file
    # has containers that are not children of a state machine.
    _ = containers


def _walk(nodes: list):
    for node in nodes:
        yield node
        for child in node.get("tail") or []:
            if isinstance(child, dict):
                yield from _walk([child])


def _pack_hash_list(values) -> bytes:
    return b"".join(struct.pack("<I", ux(v)) for v in values)


def compile_mrf(ir: dict) -> bytes:
    if ir.get("version", VERSION) != VERSION:
        raise MRFError(f"version {ir.get('version')} is not {VERSION}")
    reserved = list(ir.get("reserved") or [0, 0, 0])
    if len(reserved) != 3:
        raise MRFError("reserved must be 3 words")
    arr_a = ir.get("arr_a") or []
    arr_b = ir.get("arr_b") or []
    definitions = ir.get("definitions") or []
    nodes = _compile_stream(ir.get("nodes") or [])
    tail_b = bytes.fromhex(ir.get("tail_b") or "")
    size_a = 12 + (len(arr_a) + len(arr_b)) * 4 + len(nodes)
    out = bytearray()
    out += MAGIC
    out += struct.pack("<I", VERSION)
    out += struct.pack("<III", *(ux(v) for v in reserved))
    out += struct.pack("<I", ux(ir.get("name_hash") or 0))
    out += struct.pack("<i", size_a)
    out += struct.pack("<i", int(ir.get("sizeB") or len(tail_b) or 0))
    # sizeB is authoritative when the IR preserved it; the tail supplies the bytes.
    if "sizeB" in ir and int(ir["sizeB"]) != len(tail_b):
        raise MRFError(f"sizeB {ir['sizeB']} does not match tail_b ({len(tail_b)} bytes)")
    out += struct.pack("<I", len(arr_a))
    out += _pack_hash_list(arr_a)
    out += struct.pack("<I", len(arr_b))
    out += _pack_hash_list(arr_b)
    out += struct.pack("<I", int(ir.get("field34") or 0))
    out += struct.pack("<I", len(definitions))
    for item in definitions:
        out += struct.pack("<I", ux(item["hash"]))
        out += bytes([int(item["type"]) & 0xFF])
    out += bytes([int(ir.get("flag41") or 0) & 0xFF, int(ir.get("flag40") or 0) & 0xFF])
    out += struct.pack("<II", int(ir.get("word38") or 0), int(ir.get("word3c") or 0))
    out += nodes
    out += tail_b
    return bytes(out)


def _compile_stream(nodes: list) -> bytes:
    return b"".join(_compile_node(node) for node in nodes)


def _compile_node(node: dict) -> bytes:
    kind = node.get("kind")
    if kind == "statemachine":
        return _compile_sm(node)
    if kind == "container":
        return _compile_container(node)
    if kind == "sized":
        return _compile_sized(node)
    if kind == "opaque":
        raw = bytes.fromhex(node.get("raw") or "")
        return raw
    raise MRFError(f"unknown node kind {kind!r}")


def _compile_sm(node: dict) -> bytes:
    count = int(node["child_count"])
    extra = bytes.fromhex(node.get("transitions") or "")
    payload = bytearray()
    payload += struct.pack("<I", 0)  # +0x08 size, filled in once the block length is known
    payload += struct.pack("<I", 0)  # +0x0C
    link = node.get("link")
    payload += struct.pack("<I", int(count << 16 if link is None else link))
    payload += b"\x00" * 16  # +0x14 .. +0x20
    payload += struct.pack("<I", 0x34 + count * 8)
    payload += b"\x00" * 28
    payload += struct.pack("<I", int(node.get("weight_bits", 0x3F800000)))
    payload += b"\x00" * 8
    payload += struct.pack("<I", int(node.get("field50") or 0))
    payload += struct.pack("<I", 4 + count * 8)
    payload += struct.pack("<I", ux(node.get("initial", {}).get("hash", node.get("initial_hash", 0))))
    payload += struct.pack("<I", int(node.get("field5c") or 0))
    payload += extra
    size = len(payload)
    struct.pack_into("<I", payload, 0, size)
    head = struct.pack("<HHI", 1, int(node.get("flags") or 0), ux(node.get("name_hash") or 0))
    return head + bytes(payload)


def _compile_container(node: dict) -> bytes:
    records = node.get("records") or []
    body = bytearray()
    body += struct.pack("<I", int(node.get("flag32") or 0))
    body += struct.pack("<I", int(node.get("link") or 0))
    body += struct.pack("<I", int(node.get("field14") or 0))
    body += struct.pack("<I", int(node.get("field18") or 0))
    body += struct.pack("<I", int(node.get("field1c") or 0))
    body += struct.pack("<I", int(node.get("field20") or 0))
    body += struct.pack("<II", 0x0C, 8)
    body += struct.pack("<I", len(records))
    for rec in records:
        words = [ux(w) for w in rec.get("words") or []]
        raw_tail = bytes.fromhex(rec.get("tail") or "")
        rec_bytes = b"".join(struct.pack("<I", w) for w in words) + raw_tail
        if words:
            rec_bytes = struct.pack("<I", len(rec_bytes)) + rec_bytes[4:]
        body += rec_bytes
    body += _compile_stream(node.get("tail") or [])
    # body currently starts at file offset +12 (after type/flags/name/size).
    # Size field lives at +8 and counts every byte after the 8-byte prefix,
    # including itself: size = 4 + len(body).
    size = 4 + len(body)
    head = struct.pack("<HHI", 0x16, int(node.get("flags") or 0), ux(node.get("name_hash") or 0))
    return head + struct.pack("<I", size) + bytes(body)


def _compile_sized(node: dict) -> bytes:
    body = bytes.fromhex(node.get("body") or "")
    # body is everything after the 12-byte prefix (type, flags, name, size),
    # so the size dword equals 4 + len(body).
    size = 4 + len(body)
    head = struct.pack(
        "<HHI",
        int(node["type"]),
        int(node.get("flags") or 0),
        ux(node.get("name_hash") or 0),
    )
    return head + struct.pack("<I", size) + body


def _parse_for_file(data: bytes) -> dict:
    global _signal_hashes_seen
    # Pre-scan definitions so condition notes inside nodes can name them.
    _signal_hashes_seen = set()
    try:
        preview = parse_mrf(data)
    except MRFError:
        preview = None
    if preview:
        _signal_hashes_seen = {ux(item["hash"]) for item in preview["definitions"]}
        _signal_hashes_seen.update(ux(v) for v in preview["arr_a"])
        _signal_hashes_seen.update(ux(v) for v in preview["arr_b"])
    return parse_mrf(data)


def verify_corpus(directory: Path) -> tuple:
    files = sorted(directory.rglob("*.mrf"))
    ok = 0
    mismatches = []
    opaque_types = {}
    decoded = {1: 0, 3: 0, 0x16: 0}
    for path in files:
        data = path.read_bytes()
        try:
            ir = _parse_for_file(data)
            built = compile_mrf(ir)
        except (MRFError, struct.error, ValueError) as exc:
            mismatches.append((str(path), f"error: {exc}"))
            continue
        if built == data:
            ok += 1
        else:
            limit = min(len(built), len(data))
            offset = next((i for i in range(limit) if built[i] != data[i]), limit)
            mismatches.append((str(path), f"mismatch at 0x{offset:X} (file {len(data)}, built {len(built)})"))
        for node in _walk(ir.get("nodes") or []):
            kind = node.get("kind")
            if kind == "opaque" and node.get("type") is not None:
                opaque_types[node["type"]] = opaque_types.get(node["type"], 0) + 1
            elif kind == "statemachine":
                decoded[1] += 1
            elif kind == "container":
                decoded[0x16] += 1
            elif kind == "sized":
                decoded[node["type"]] = decoded.get(node["type"], 0) + 1
    return ok, files, mismatches, opaque_types, decoded


def emit_smoke(path: Path) -> None:
    """Minimal 2-state machine: static_pose -> wave_test on the `wave` request."""
    request = joaat("wave")
    static_pose = joaat("static_pose")
    wave_test = joaat("wave_test")
    # 24-byte transition block. The constants 0x8c / 0x00100001 / 0x84 / 3 are
    # the shape of the smallest real 2-state machines; the last word is the
    # request that fires static_pose -> wave_test.
    transition = b"".join(struct.pack("<I", w) for w in (
        wave_test, 0x8C, 0x00100001, 0x84, 3, request,
    ))
    ir = {
        "version": 19,
        "reserved": [0, 0, 0],
        "name_hash": hx(joaat("vise_anim_smoke")),
        "name": "vise_anim_smoke",
        "sizeB": 0,
        "arr_a": [hx(request)],
        "arr_b": [],
        "field34": 0,
        "definitions": [{
            "hash": hx(request),
            "name": "wave",
            "type": 7,
            "kind": "request",
        }],
        "flag41": 0,
        "flag40": 0,
        "word38": 0,
        "word3c": 0,
        "tail_b": "",
        "nodes": [
            {
                "kind": "statemachine",
                "type": 1,
                "flags": 0,
                "name_hash": hx(joaat("StateMachine")),
                "child_count": 2,
                "link": 2 << 16,
                "weight_bits": 0x3F800000,
                "field50": 1,
                "initial": {"hash": hx(static_pose), "name": "static_pose"},
                "field5c": 0x1C,
                "transitions": transition.hex(),
            },
            _smoke_state(static_pose),
            _smoke_state(wave_test),
        ],
    }
    path.write_bytes(compile_mrf(ir))


def _smoke_state(name_hash: int) -> dict:
    # Modal container record in the corpus is 28 bytes: size, flags, pad, name.
    words = [0x1C, 0x01000001, 0, name_hash, 0, 0, 0]
    return {
        "kind": "container",
        "type": 0x16,
        "flags": 0,
        "name_hash": hx(name_hash),
        "flag32": 0,
        "link": 1 << 16,
        "field14": 0,
        "field18": 0,
        "field1c": 0,
        "field20": 0,
        "records": [{
            "size": 28,
            "words": [hx(w) for w in words],
            "name_hash": hx(name_hash),
            "name": named(name_hash),
        }],
        "tail": [],
    }


def _print_verify(directory: Path) -> int:
    ok, files, mismatches, opaque_types, decoded = verify_corpus(directory)
    total = len(files)
    print(f"pass {ok}/{total}")
    for name, reason in mismatches:
        print(f"mismatch {name}: {reason}")
    if opaque_types:
        ranked = ", ".join(
            f"0x{typ:x} x{opaque_types[typ]}"
            for typ in sorted(opaque_types, key=lambda t: -opaque_types[t])
        )
        print(f"opaque {ranked}")
    print(
        "decoded "
        + " ".join(f"{type_name(t)}={decoded.get(t, 0)}" for t in (1, 0x16, 3))
    )
    return 0 if ok == total and total else 1


_COMMANDS = {"inspect", "decompile", "compile"}


def _dump_json(ir: dict, output: str | None) -> None:
    text = json.dumps(ir, indent=2)
    if output:
        Path(output).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


def _read_graph(path: Path) -> dict:
    try:
        return _parse_for_file(path.read_bytes())
    except OSError as exc:
        raise MRFError(str(exc)) from exc


def _command_inspect(path: str, output: str | None) -> int:
    try:
        ir = _read_graph(Path(path))
    except MRFError as exc:
        print(f"invalid: {exc}", file=sys.stderr)
        return 1
    _dump_json(ir, output)
    return 0


def _command_compile(path: str, output: str | None) -> int:
    if not output:
        print("compile needs -o OUT.mrf", file=sys.stderr)
        return 2
    try:
        ir = json.loads(Path(path).read_text(encoding="utf-8"))
        data = compile_mrf(ir)
    except (OSError, json.JSONDecodeError, MRFError, struct.error, ValueError, TypeError, AttributeError) as exc:
        print(f"invalid: {exc}", file=sys.stderr)
        return 1
    Path(output).write_bytes(data)
    print(f"wrote {output} ({len(data)} bytes)")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--verify-corpus", metavar="DIR", help="byte-for-byte round-trip every .mrf under DIR")
    parser.add_argument(
        "--emit-smoke",
        metavar="OUT",
        help="write the 2-state static_pose -> wave_test graph for vise_anim_smoke (request wave)",
    )
    sub = parser.add_subparsers(dest="command")

    for name, help_text in (
        ("inspect", "decompile a .mrf to JSON"),
        ("decompile", "decompile a .mrf to JSON"),
    ):
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("path", help=".mrf file")
        cmd.add_argument("-o", "--output", help="write JSON here instead of stdout")
        cmd.add_argument("--json", action="store_true", help="JSON is the decompile format")

    compile_cmd = sub.add_parser("compile", help="compile a JSON spec back to .mrf")
    compile_cmd.add_argument("path", help="JSON spec")
    compile_cmd.add_argument("-o", "--output", required=True, help="output .mrf")
    return parser


def main(argv=None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    argv = list(argv)
    if argv and not argv[0].startswith("-") and argv[0] not in _COMMANDS:
        argv = ["inspect", *argv]
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.verify_corpus:
        return _print_verify(Path(args.verify_corpus))
    if args.emit_smoke:
        out = Path(args.emit_smoke)
        try:
            emit_smoke(out)
            data = out.read_bytes()
            ir = _parse_for_file(data)
            if compile_mrf(ir) != data:
                print("smoke round-trip failed", file=sys.stderr)
                return 1
        except (OSError, MRFError, struct.error, ValueError) as exc:
            print(f"invalid: {exc}", file=sys.stderr)
            return 1
        print(f"wrote {out} ({len(data)} bytes)")
        return 0
    if args.command in ("inspect", "decompile"):
        return _command_inspect(args.path, args.output)
    if args.command == "compile":
        return _command_compile(args.path, args.output)
    parser.error("give a .mrf path, inspect/decompile/compile, --verify-corpus, or --emit-smoke")


if __name__ == "__main__":
    sys.exit(main())
