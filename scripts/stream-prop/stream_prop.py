"""Makes a prop model for GTA VI 1.0.2.1 from a Wavefront OBJ, for vise-vfs.

    py -I stream_prop.py --obj my_cam.obj --name my_cam --out <runner>/mods/stream/addon \\
        --donor-dr Prop_Am_Camera_Action_01a.#dr --donor-typ am_electronics.#typ \\
        --palette body=4,1 lens=0,3 ...

writes my_cam.zdr (the drawable) and my_cam.ztyp (an archetype file naming
my_cam a model), so scripts can spawn it by name (VISE::_CREATE_OBJECT with
vise.mm3_64("my_cam")). Files in mods/stream/addon/ are registered by vise-vfs
before the game reads its archetype files.

    --replace   writes <donor model>.zdr only: every object of that stock model
                shows the new mesh instead (no new name, no archetype file).

The model is built on a stock prop (the donor) that you extract from your own
game with OpenRAGE; nothing of the game is shipped with this tool. The donor's
shaders and textures stay: OBJ materials are coloured from a palette texture
(--palette material=column,row picks one of the 5 x 5 swatches of the default
donor's palette, shader 3), or the OBJ's own texture coordinates are used on
the shader given by --shader. See docs/custom-props.md.

OBJ axes: metres, +z up, +y the prop's front, origin where the model stands.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import drawable_write  # noqa: E402
import map_types  # noqa: E402
from mesh import read_obj  # noqa: E402
from rhash import mm3_64  # noqa: E402

# The default donor: a small action camera (6 x 8 x 8 cm) in
# levels.rpf/levels/americas/props/electronics/am_electronics.rpf, with the
# archetype file am_electronics_metadata.rpf/am_electronics.#typ.
DEFAULT_MODEL = 'prop_am_camera_action_01a'
DEFAULT_DR_FLAGS = (0x00005DAB, 0x00011D71)
DEFAULT_TYP_FLAGS = (0x000B0000, 0x00000003)
PALETTE_SHADER = 3
PALETTE_SIDE = 5


def flags(text):
    a, b = (int(x, 0) for x in text.split(','))
    return a, b


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--obj', required=True, help='the model (Wavefront OBJ: v, vt, vn, f, usemtl)')
    ap.add_argument('--name', help='the new model name (not with --replace)')
    ap.add_argument('--out', required=True, help='the folder the files go to, e.g. <runner>/mods/stream/addon')
    ap.add_argument('--donor-dr', required=True, help='the donor drawable as `openrage extract` writes it')
    ap.add_argument('--dr-flags', type=flags, default=DEFAULT_DR_FLAGS,
                    help='its resource flags from `openrage info` (system,graphics); default: the default donor\'s')
    ap.add_argument('--donor-typ', help='the archetype file the donor is in, as `openrage extract` writes it')
    ap.add_argument('--typ-flags', type=flags, default=DEFAULT_TYP_FLAGS, help='its resource flags (system,graphics)')
    ap.add_argument('--donor-model', default=DEFAULT_MODEL, help=f'the donor model name (default {DEFAULT_MODEL})')
    ap.add_argument('--palette', nargs='*', default=[], metavar='MATERIAL=COL,ROW',
                    help='colour an OBJ material with a palette swatch (columns and rows 0-4)')
    ap.add_argument('--shader', type=int, default=None,
                    help=f'the donor shader the mesh is drawn with (default {PALETTE_SHADER} with --palette, else 0)')
    ap.add_argument('--lod-dist', default='8,16,32,9998', help='level-of-detail distances in metres')
    ap.add_argument('--replace', action='store_true', help='stand in for the donor model instead of a new name')
    a = ap.parse_args()

    if a.replace == bool(a.name):
        raise SystemExit('give --name for a new model, or --replace to stand in for the donor')
    if a.name and not a.donor_typ:
        raise SystemExit('a new model name needs --donor-typ (the archetype file the donor is in)')
    pal = {}
    for item in a.palette:
        name, cr = item.split('=')
        c, r = (int(x) for x in cr.split(','))
        if not (0 <= c < PALETTE_SIDE and 0 <= r < PALETTE_SIDE):
            raise SystemExit(f'palette swatch {cr} is outside 0-{PALETTE_SIDE - 1}')
        pal[name] = ((c + 0.5) / PALETTE_SIDE, (r + 0.5) / PALETTE_SIDE)
    shader = a.shader if a.shader is not None else (PALETTE_SHADER if pal else 0)
    mesh = read_obj(a.obj, pal)
    if not mesh.tris:
        raise SystemExit(f'{a.obj} has no faces')
    dist = [float(x) for x in a.lod_dist.split(',')] if a.lod_dist else None

    os.makedirs(a.out, exist_ok=True)
    data = open(a.donor_dr, 'rb').read()
    zdr = drawable_write.transplant(data, a.dr_flags[0], a.dr_flags[1], [mesh], shader, dist)
    stem = a.donor_model if a.replace else a.name
    with open(os.path.join(a.out, stem + '.zdr'), 'wb') as f:
        f.write(zdr)
    print(f'{stem}.zdr: {len(zdr)} bytes, {len(mesh.pos)} vertices, {len(mesh.tris)} triangles')
    if a.name:
        typ = map_types.make(open(a.donor_typ, 'rb').read(), a.donor_model, a.name)
        out = map_types.resource(typ, a.typ_flags[0], a.typ_flags[1])
        with open(os.path.join(a.out, a.name + '.ztyp'), 'wb') as f:
            f.write(out)
        print(f'{a.name}.ztyp: model {a.name} (vise.mm3_64 = 0x{mm3_64(a.name):016X}), from {a.donor_model}')


if __name__ == '__main__':
    main()
