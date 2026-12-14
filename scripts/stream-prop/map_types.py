"""Archetype files (.ztyp) that make a new model name known to the game.

Used by stream_prop.py. The donor is a stock archetype file as OpenRAGE
extracts it (system part only). The new model's archetype is the donor
model's, copied whole (bounds, flags, LOD distance, texture and physics
dictionaries, extensions) but named after the new model, so the game finds
its drawable as <new model>.zdr.

make(): a file of its own that lists only the new archetype (the donor's other
archetypes stay in the data, unreferenced), for mods/stream/addon/.
add(): the stock file with the new archetype added to its list, to stand in
for the stock file in mods/stream/.

GTA VI meta resources (laid out like Red Dead Redemption 2's): the root at
the start of the system part holds the root block number (0x20), the lists of
structure infos (0x28), enum infos (0x30) and data blocks (0x38), and their
counts (0x48, 0x4A, 0x4C). Pointers inside block data are packed: bits 0-11
the 1-based block, from bit 20 the offset in it.
"""
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rhash import joaat, mm3_64  # noqa: E402

BASE = 0x50000000
RSC8 = 0x38435352
GTA6_TAG = b'0DRP\x7a\0\0\0'


def meta_hash(t: str) -> int:
    """Names in meta files are hashed as written (no lower-casing)."""
    h = 0
    for c in t.encode():
        h = (h + c) & 0xFFFFFFFF
        h = (h + (h << 10)) & 0xFFFFFFFF
        h ^= h >> 6
    h = (h + (h << 3)) & 0xFFFFFFFF
    h ^= h >> 11
    return (h + (h << 15)) & 0xFFFFFFFF


class Meta:
    def __init__(self, data: bytes):
        if data[0x10:0x18] != GTA6_TAG:
            raise SystemExit('not a GTA VI meta resource (no 0DRP tag at 0x10)')
        self.s = bytearray(data)
        self.root_block = self.u32(0x20)
        n_structs, n_blocks = self.u16(0x48), self.u16(0x4C)
        self.structs = {}
        sp = self.u64(0x28) - BASE
        for i in range(n_structs):
            a = sp + i * 32
            ep, count = self.u64(a + 0x10) - BASE, self.u16(a + 0x1E)
            fields = {}
            for e in range(count):
                q = ep + e * 16
                name = self.u32(q)
                if name != 0x100:  # array item infos
                    fields[name] = (struct.unpack_from('<i', self.s, q + 4)[0], self.s[q + 8])
            self.structs[self.u32(a)] = (self.u32(a + 0x18), fields)
        bp = self.u64(0x38) - BASE
        self.blocks = []  # (structure name, length, offset in the system part)
        for i in range(n_blocks):
            a = bp + i * 16
            self.blocks.append((self.u32(a), self.u32(a + 4), self.u64(a + 8) - BASE))

    def u16(self, o):
        return struct.unpack_from('<H', self.s, o)[0]

    def u32(self, o):
        return struct.unpack_from('<I', self.s, o)[0]

    def u64(self, o):
        return struct.unpack_from('<Q', self.s, o)[0]

    def field(self, struct_name: str, field_name: str) -> int:
        size, fields = self.structs[meta_hash(struct_name)]
        return fields[meta_hash(field_name)][0]

    def where(self, packed: int) -> int:
        """System-part offset of a packed pointer."""
        block, offset = packed & 0xFFF, (packed >> 20) & 0xFFFFF
        if not 1 <= block <= len(self.blocks):
            raise ValueError(f'pointer {packed:#x} names block {block}')
        name, length, at = self.blocks[block - 1]
        if offset >= length:
            raise ValueError(f'pointer {packed:#x} past block {block} ({length} bytes)')
        return at + offset


def _archetypes(m: Meta):
    """(offset of the CMapTypes archetypes array field, item pointers)."""
    name, length, root = m.blocks[m.root_block - 1]
    if name != meta_hash('CMapTypes'):
        raise SystemExit(f'root block is {name:08X}, not CMapTypes')
    arr = root + m.field('CMapTypes', 'archetypes')
    items_ptr, count = m.u64(arr), m.u16(arr + 8)
    items = m.where(items_ptr) if count else 0
    return arr, [m.u64(items + k * 8) for k in range(count)]


def _find(m: Meta, ptrs, model: str):
    f_name = m.field('CBaseArchetypeDef', 'name')
    for p in ptrs:
        if m.u32(m.where(p) + f_name) == joaat(model):
            return p
    return None


def _rename(m: Meta, at: int, donor_model: str, new_model: str):
    want = joaat(donor_model)
    f_name = m.field('CBaseArchetypeDef', 'name')
    h64, h32 = mm3_64(new_model), joaat(new_model)
    old64 = mm3_64(donor_model)
    for off in (8, 32):  # the two 64-bit name fields (model and asset)
        if m.u64(at + off) != old64:
            raise SystemExit(f'field at +{off} is {m.u64(at + off):016X}, not the donor model hash')
        struct.pack_into('<Q', m.s, at + off, h64)
    struct.pack_into('<I', m.s, at + f_name, h32)
    f_asset = m.field('CBaseArchetypeDef', 'assetName')
    if m.u32(at + f_asset) != want:
        raise SystemExit('assetName is not the donor name')
    struct.pack_into('<I', m.s, at + f_asset, h32)
    guid = mm3_64('vise-addon:' + new_model)
    struct.pack_into('<Q', m.s, at + m.field('CBaseArchetypeDef', 'guid'), guid)
    struct.pack_into('<Q', m.s, at + m.field('CBaseArchetypeDef', 'id'), guid)


def make(donor: bytes, donor_model: str, new_model: str) -> bytes:
    m = Meta(donor)
    arr, ptrs = _archetypes(m)
    p = _find(m, ptrs, donor_model)
    if p is None:
        raise SystemExit(f'{donor_model} ({joaat(donor_model):08X}) is not among the {len(ptrs)} archetypes')
    struct.pack_into('<Q', m.s, m.where(m.u64(arr)), p)  # the list: just this archetype
    struct.pack_into('<HH', m.s, arr + 8, 1, 1)
    _rename(m, m.where(p), donor_model, new_model)
    return bytes(m.s)


def _grow_block(m: Meta, block: int, extra: bytes) -> int:
    """Moves a block to the end of the data with `extra` after its own bytes;
    returns where `extra` starts in the block. Packed pointers into the block
    name the block and an offset in it, so they stay right."""
    name, length, at = m.blocks[block - 1]
    m.s += bytes(-len(m.s) % 16)
    new_at = len(m.s)
    m.s += m.s[at:at + length]
    m.s += bytes(-len(m.s) % 16)
    start = len(m.s) - new_at
    m.s += extra
    new_len = len(m.s) - new_at
    m.s += bytes(-len(m.s) % 16)
    entry = m.u64(0x38) - BASE + (block - 1) * 16
    struct.pack_into('<IIQ', m.s, entry, name, new_len, BASE + new_at)
    m.blocks[block - 1] = (name, new_len, new_at)
    return start


def add(donor: bytes, donor_model: str, new_model: str) -> bytes:
    m = Meta(donor)
    arr, ptrs = _archetypes(m)
    if _find(m, ptrs, new_model) is not None:
        raise SystemExit(f'{new_model} is already among the archetypes')
    p = _find(m, ptrs, donor_model)
    if p is None:
        raise SystemExit(f'{donor_model} ({joaat(donor_model):08X}) is not among the {len(ptrs)} archetypes')
    item_block, list_block = p & 0xFFF, m.u64(arr) & 0xFFF
    if item_block == list_block:
        raise SystemExit('archetypes and their pointer list share a block')
    size = m.structs[m.blocks[item_block - 1][0]][0]
    item = bytes(m.s[m.where(p):m.where(p) + size])
    item_off = _grow_block(m, item_block, item)
    new_p = item_block | item_off << 20
    _rename(m, m.where(new_p), donor_model, new_model)
    list_off = _grow_block(m, list_block, b''.join(struct.pack('<Q', q) for q in ptrs + [new_p]))
    struct.pack_into('<Q', m.s, arr, list_block | list_off << 20)
    struct.pack_into('<HH', m.s, arr + 8, len(ptrs) + 1, len(ptrs) + 1)
    return bytes(m.s)


def resource(system: bytes, sys_flags: int, gfx_flags: int) -> bytes:
    if len(system) % 16:
        raise SystemExit('system part is not a multiple of 16 bytes')
    version = 0x1F00 | (sys_flags & 0xF) << 4 | (gfx_flags & 0xF)
    new_sys = (sys_flags & 0x8000000F) | len(system)
    new_gfx = gfx_flags & 0xF
    return struct.pack('<4I', RSC8, version, new_sys, new_gfx) + system
