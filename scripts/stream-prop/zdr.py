"""Reading GTA VI 1.0.2.1 drawables (.#dr, .zdr) as OpenRAGE extracts them.

An extracted model is the decoded resource: the system part (structures,
pointers from 0x50000000) followed by the graphics part (vertex and index
data, pointers from 0x60000000). The layout follows OpenRAGE's
rage-formats/src/model/drawable6.rs; this file only reads, for the tools
that write.
"""
import struct

SYS = 0x50000000
GFX = 0x60000000
SLOTS = 52  # parts a vertex format can name (sizes from 0xD0, encodings from 0x104)


def u16(d, o):
    return struct.unpack_from('<H', d, o)[0]


def u32(d, o):
    return struct.unpack_from('<I', d, o)[0]


def u64(d, o):
    return struct.unpack_from('<Q', d, o)[0]


def f32(d, o):
    return struct.unpack_from('<f', d, o)[0]


def vec3(d, o):
    return struct.unpack_from('<3f', d, o)


class Resource:
    """A decoded resource: `sys` and `gfx` are bytearrays."""

    def __init__(self, data, sys_size):
        self.sys = bytearray(data[:sys_size])
        self.gfx = bytearray(data[sys_size:])

    def sp(self, at):
        """The system offset the pointer at system offset `at` leads to, or None."""
        p = u64(self.sys, at)
        return p - SYS if SYS <= p < SYS + len(self.sys) else None

    def gp(self, at):
        p = u64(self.sys, at)
        return p - GFX if GFX <= p < GFX + len(self.gfx) else None

    def name(self, at):
        o = self.sp(at)
        if o is None:
            return None
        e = self.sys.index(0, o)
        return self.sys[o:e].decode('latin-1')


class Buffer:
    """A vertex or index buffer structure in the system part."""

    def __init__(self, r, at):
        self.at = at
        self.count = u32(r.sys, at + 8)
        self.stride = u16(r.sys, at + 12)
        self.data = r.gp(at + 24)


class Geometry:
    def __init__(self, r, at):
        self.at = at
        self.vb_at = r.sp(at + 8)
        self.vb = Buffer(r, self.vb_at)
        self.format = r.sp(self.vb_at + 64)
        self.flags = u32(r.sys, self.format + 0x138)
        self.vertices = self.flags >> 10
        self.desc = r.sp(at + 64)
        self.ib_at = r.sp(self.desc)
        self.ib = Buffer(r, self.ib_at)
        self.slots = []
        for s in range(SLOTS):
            off = u32(r.sys, self.format + s * 4)
            size = r.sys[self.format + 0xD0 + s]
            enc = r.sys[self.format + 0x104 + s]
            if size:
                self.slots.append((s, off, size, enc))


class Model:
    def __init__(self, r, at):
        self.at = at
        n = u16(r.sys, at + 16)
        gl = r.sp(at + 8)
        self.geometries = [Geometry(r, r.sp(gl + i * 8)) for i in range(n)]
        sl = r.sp(at + 32)
        self.shaders = [u16(r.sys, sl + i * 2) for i in range(n)] if sl is not None else [0] * n
        self.bones = u16(r.sys, at + 20)


class Drawable:
    def __init__(self, r, at=0):
        self.r = r
        self.at = at
        self.name = r.name(at + 168)
        self.radius = f32(r.sys, at + 44)
        self.bmin = vec3(r.sys, at + 48)
        self.bmax = vec3(r.sys, at + 64)
        self.lods = []
        for lod in range(4):
            lp = r.sp(at + 80 + lod * 8)
            if lp is None:
                self.lods.append(None)
                continue
            n = u16(r.sys, lp + 8)
            ml = r.sp(lp)
            self.lods.append([Model(r, r.sp(ml + i * 8)) for i in range(n)])
        self.group = r.sp(at + 16)
        self.shader_count = u16(r.sys, self.group + 24)
        shaders = r.sp(self.group + 16)
        self.shader_names = [u32(r.sys, r.sp(shaders + i * 8)) for i in range(self.shader_count)] if shaders is not None else []


def clusters(r, g):
    """The cluster table of a geometry's index buffer: (counts, starts, extra8) per cluster, and the header."""
    ib = r.gfx[g.ib.data:g.ib.data + g.ib.count * g.ib.stride]
    flags, tris, refs = struct.unpack_from('<3I', ib, 0)
    n = flags & (0xFFFF if flags & 0x40000000 else 0x7FFFFFFF)
    out = []
    for c in range(n):
        counts, starts, a, b = struct.unpack_from('<4I', ib, 12 + c * 16)
        out.append((counts, starts, a, b))
    return (flags, n, tris, refs), out, ib
