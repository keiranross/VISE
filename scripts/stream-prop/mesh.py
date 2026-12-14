"""Small triangle meshes built from shapes, for props.

A Mesh holds vertices (position, normal, uv) and triangles. Every triangle
faces outward: its normal cross(b - a, c - a) points the way its vertices'
normals do, as in the game's own models. Units are metres; +y is the front.
"""
import math


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(u, v):
    return (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])


def _dot(u, v):
    return u[0] * v[0] + u[1] * v[1] + u[2] * v[2]


def _norm(u):
    l = math.sqrt(_dot(u, u)) or 1.0
    return (u[0] / l, u[1] / l, u[2] / l)


class Mesh:
    def __init__(self):
        self.pos = []
        self.nrm = []
        self.uv = []
        self.tris = []

    def vert(self, p, n, uv):
        self.pos.append(tuple(p))
        self.nrm.append(_norm(n))
        self.uv.append(tuple(uv))
        return len(self.pos) - 1

    def tri(self, a, b, c, facing=None):
        """Adds a triangle, turned so it faces `facing` (default: its vertices' normals)."""
        f = _cross(_sub(self.pos[b], self.pos[a]), _sub(self.pos[c], self.pos[a]))
        want = facing if facing is not None else tuple(sum(self.nrm[i][k] for i in (a, b, c)) for k in range(3))
        if _dot(f, want) < 0:
            b, c = c, b
        self.tris.append((a, b, c))

    def quad(self, a, b, c, d, facing=None):
        self.tri(a, b, c, facing)
        self.tri(a, c, d, facing)

    def extend(self, other):
        base = len(self.pos)
        self.pos += other.pos
        self.nrm += other.nrm
        self.uv += other.uv
        self.tris += [(a + base, b + base, c + base) for a, b, c in other.tris]
        return self

    def moved(self, dx, dy, dz):
        self.pos = [(x + dx, y + dy, z + dz) for x, y, z in self.pos]
        return self

    def bounds(self):
        lo = tuple(min(p[k] for p in self.pos) for k in range(3))
        hi = tuple(max(p[k] for p in self.pos) for k in range(3))
        return lo, hi


def rounded_rect(w, h, r, segs):
    """A rounded rectangle in the x-z plane, centred: points and their outward normals, going round once."""
    pts = []
    corners = [(w / 2 - r, h / 2 - r, 0), (-w / 2 + r, h / 2 - r, 90), (-w / 2 + r, -h / 2 + r, 180), (w / 2 - r, -h / 2 + r, 270)]
    for cx, cz, a0 in corners:
        for s in range(segs + 1):
            a = math.radians(a0 + 90 * s / segs)
            pts.append(((cx + r * math.cos(a), cz + r * math.sin(a)), (math.cos(a), math.sin(a))))
    return pts


def circle(cx, cz, r, segs):
    out = []
    for s in range(segs):
        a = 2 * math.pi * s / segs
        out.append(((cx + r * math.cos(a), cz + r * math.sin(a)), (math.cos(a), math.sin(a))))
    return out


def extrude(profile, y0, y1, uv, bevel=0.0, bevel_steps=0, cap_back=True, cap_front=True):
    """A smooth-sided solid: `profile` (x-z points with outward normals) from y0 to y1,
    with rounded edges `bevel` wide at both caps; flat caps facing -y and +y."""
    m = Mesh()
    rings = []  # (inset, y, sin part, side) from back to front
    steps = bevel_steps if bevel > 0 else 0
    for s in range(steps, -1, -1):
        t = math.radians(90 * s / steps) if steps else 0.0
        rings.append((bevel * (1 - math.cos(t)), y0 + bevel - bevel * math.sin(t), -math.sin(t), math.cos(t)))
    for s in range(0, steps + 1):
        t = math.radians(90 * s / steps) if steps else 0.0
        rings.append((bevel * (1 - math.cos(t)), y1 - bevel + bevel * math.sin(t), math.sin(t), math.cos(t)))
    idx = []
    for inset, y, sy, side in rings:
        row = []
        for (px, pz), (nx, nz) in profile:
            row.append(m.vert((px - nx * inset, y, pz - nz * inset), (nx * side, sy, nz * side), uv))
        idx.append(row)
    n = len(profile)
    for a, b in zip(idx, idx[1:]):
        for i in range(n):
            j = (i + 1) % n
            m.quad(a[i], a[j], b[j], b[i])
    for cap, row, facing in ((cap_back, rings[0], (0, -1, 0)), (cap_front, rings[-1], (0, 1, 0))):
        if not cap:
            continue
        inset, y = row[0], row[1]
        ring = [m.vert((px - nx * inset, y, pz - nz * inset), facing, uv) for (px, pz), (nx, nz) in profile]
        cx = sum(p[0][0] for p in profile) / n
        cz = sum(p[0][1] for p in profile) / n
        c = m.vert((cx, y, cz), facing, uv)
        for i in range(n):
            m.tri(c, ring[i], ring[(i + 1) % n], facing)
    return m


def cylinder(cx, cz, r, y0, y1, segs, uv, bevel=0.0, bevel_steps=0, cap_back=False, cap_front=True):
    """A round part standing out of a front face along +y."""
    return extrude(circle(cx, cz, r, segs), y0, y1, uv, bevel, bevel_steps, cap_back, cap_front)


def ring(cx, cz, r_in, r_out, y, segs, uv, facing=(0, 1, 0)):
    """A flat ring in the plane y."""
    m = Mesh()
    inner = [m.vert((cx + r_in * math.cos(2 * math.pi * s / segs), y, cz + r_in * math.sin(2 * math.pi * s / segs)), facing, uv) for s in range(segs)]
    outer = [m.vert((cx + r_out * math.cos(2 * math.pi * s / segs), y, cz + r_out * math.sin(2 * math.pi * s / segs)), facing, uv) for s in range(segs)]
    for i in range(segs):
        j = (i + 1) % segs
        m.quad(inner[i], inner[j], outer[j], outer[i], facing)
    return m


def prism(poly, y0, y1, uv, cap_back=False):
    """A flat-sided solid: a convex polygon (x, z points) from y0 to y1, sharp edges."""
    m = Mesh()
    n = len(poly)
    cx = sum(p[0] for p in poly) / n
    cz = sum(p[1] for p in poly) / n
    for i in range(n):
        (ax, az), (bx, bz) = poly[i], poly[(i + 1) % n]
        out = _norm((bz - az, 0, -(bx - ax)))
        if _dot(out, (ax - cx, 0, az - cz)) < 0:
            out = (-out[0], 0, -out[2])
        q = [m.vert(p, out, uv) for p in ((ax, y0, az), (bx, y0, bz), (bx, y1, bz), (ax, y1, az))]
        m.quad(*q, facing=out)
    for y, facing, on in ((y1, (0, 1, 0), True), (y0, (0, -1, 0), cap_back)):
        if not on:
            continue
        ring_ = [m.vert((x, y, z), facing, uv) for x, z in poly]
        c = m.vert((cx, y, cz), facing, uv)
        for i in range(n):
            m.tri(c, ring_[i], ring_[(i + 1) % n], facing)
    return m


def box(lo, hi, uv):
    """A box with sharp edges."""
    m = Mesh()
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    faces = [
        ((1, 0, 0), [(x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)]),
        ((-1, 0, 0), [(x0, y0, z0), (x0, y0, z1), (x0, y1, z1), (x0, y1, z0)]),
        ((0, 1, 0), [(x0, y1, z0), (x0, y1, z1), (x1, y1, z1), (x1, y1, z0)]),
        ((0, -1, 0), [(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)]),
        ((0, 0, 1), [(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]),
        ((0, 0, -1), [(x0, y0, z0), (x0, y1, z0), (x1, y1, z0), (x1, y0, z0)]),
    ]
    for n, ps in faces:
        q = [m.vert(p, n, uv) for p in ps]
        m.quad(*q, facing=n)
    return m


def obj_materials(path):
    """The usemtl names of an OBJ in their order; None stands for faces before the first."""
    names, current = [], None
    for line in open(path, encoding='utf-8', errors='replace'):
        p = line.split()
        if p and p[0] == 'usemtl' and len(p) > 1:
            current = p[1]
        elif p and p[0] == 'f' and current not in names:
            names.append(current)
    return names


def _index(token, count):
    """A list index from an OBJ reference: 1-based, or counted back from the
    end of the list read so far when negative."""
    i = int(token)
    if i == 0 or not -count <= (i - 1 if i > 0 else i) < count:
        raise SystemExit(f'an OBJ face refers to element {i} of {count}')
    return i - 1 if i > 0 else count + i


def read_obj(path, uv_of_material=None, only=None):
    """A Wavefront OBJ (v, vn, vt, f; polygons fanned): one Mesh. `uv_of_material`
    maps a usemtl name to a fixed uv (for palette colours); else the file's vt.
    `only`: the usemtl names whose faces are read (None in it: faces without one)."""
    vs, vns, vts = [], [], []
    m = Mesh()
    fixed = None
    current = None
    seen = {}
    for line in open(path, encoding='utf-8', errors='replace'):
        p = line.split()
        if not p:
            continue
        if p[0] == 'v':
            vs.append(tuple(float(x) for x in p[1:4]))
        elif p[0] == 'vn':
            vns.append(tuple(float(x) for x in p[1:4]))
        elif p[0] == 'vt':
            vts.append((float(p[1]), 1.0 - float(p[2]) if len(p) > 2 else 0.0))
        elif p[0] == 'usemtl':
            current = p[1] if len(p) > 1 else None
            fixed = (uv_of_material or {}).get(current)
        elif p[0] == 'f':
            if only is not None and current not in only:
                continue
            # each corner as (position, uv, normal) indices into the lists read so far
            corner = []
            for c in p[1:]:
                parts = (c.split('/') + ['', ''])[:3]
                corner.append((_index(parts[0], len(vs)),
                               _index(parts[1], len(vts)) if parts[1] and fixed is None else None,
                               _index(parts[2], len(vns)) if parts[2] else None))
            uv_of = lambda t: fixed if fixed is not None else (vts[t] if t is not None else (0.0, 0.0))
            if any(n is None for _, _, n in corner):
                # no normal given: the face's own, on vertices of this face only
                f = _norm(_cross(_sub(vs[corner[1][0]], vs[corner[0][0]]), _sub(vs[corner[2][0]], vs[corner[0][0]])))
                ids = [m.vert(vs[v], f, uv_of(t)) for v, t, _ in corner]
            else:
                ids = []
                for k in corner:
                    key = (k, fixed)
                    if key not in seen:
                        seen[key] = m.vert(vs[k[0]], vns[k[2]], uv_of(k[1]))
                    ids.append(seen[key])
            for i in range(1, len(ids) - 1):
                f = _cross(_sub(m.pos[ids[i]], m.pos[ids[0]]), _sub(m.pos[ids[i + 1]], m.pos[ids[0]]))
                m.tri(ids[0], ids[i], ids[i + 1], f)
    return m
