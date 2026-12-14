"""Makes an archetype file (.ztyp) for a new model name from a stock one.

Used by stream_prop.py.

DONOR.#typ is the stock archetype file as OpenRAGE extracts it (system part
only; SYS_FLAGS and GFX_FLAGS from `openrage info`). The new file lists one
archetype: DONOR_MODEL's, copied whole (bounds, flags, LOD distance, texture
and physics dictionaries, extensions) but named NEW_MODEL, so the game knows
NEW_MODEL as a model and finds its drawable as NEW_MODEL.zdr. Every other
archetype of the donor file is left out of the list (its data stays in the
file, unreferenced).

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


def make(donor: bytes, donor_model: str, new_model: str) -> bytes:
    m = Meta(donor)
    name, length, root = m.blocks[m.root_block - 1]
    if name != meta_hash('CMapTypes'):
        raise SystemExit(f'root block is {name:08X}, not CMapTypes')
    arr = root + m.field('CMapTypes', 'archetypes')
    items_ptr, count = m.u64(arr), m.u16(arr + 8)
    items = m.where(items_ptr)
    f_name = m.field('CBaseArchetypeDef', 'name')
    want = joaat(donor_model)
    found = None
    for k in range(count):
        p = m.u64(items + k * 8)
        at = m.where(p)
        if m.u32(at + f_name) == want:
            found = (k, p, at)
            break
    if found is None:
        raise SystemExit(f'{donor_model} ({want:08X}) is not among the {count} archetypes')
    k, p, at = found
    # the list: just this archetype
    struct.pack_into('<Q', m.s, items, p)
    struct.pack_into('<HH', m.s, arr + 8, 1, 1)
    # its names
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
    return bytes(m.s)


def resource(system: bytes, sys_flags: int, gfx_flags: int) -> bytes:
    if len(system) % 16:
        raise SystemExit('system part is not a multiple of 16 bytes')
    version = 0x1F00 | (sys_flags & 0xF) << 4 | (gfx_flags & 0xF)
    new_sys = (sys_flags & 0x8000000F) | len(system)
    new_gfx = gfx_flags & 0xF
    return struct.pack('<4I', RSC8, version, new_sys, new_gfx) + system
