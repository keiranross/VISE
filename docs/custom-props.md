# Custom props: your own model in the game, worn on a body

Two parts that work together or alone:

- **`scripts/stream-prop/stream_prop.py`** turns a Wavefront OBJ into a prop
  model the game can stream: `<name>.zdr` (the drawable) and `<name>.ztyp` (an
  archetype file that makes `<name>` a model). Drop both into
  `<runner>/mods/stream/addon/` and `vise-vfs` registers them before the game
  reads its archetype files; scripts then spawn the prop by name.
- **`scripts/lib/body_prop.luau`** wears an object on a ped: pinned to a bone so
  it moves with the body, at a place given in the ped's own frame.

## 1. Get a donor from your own game

The tool builds on a stock prop (the *donor*): its shaders and textures stay,
the mesh, bounds and level-of-detail distances are yours. Nothing of the game
is shipped with VISE; extract the donor from your own copy with
[OpenRAGE](https://github.com/Two-Play/openrage):

```text
openrage --game <GTA VI folder> extract "levels.rpf/levels/americas/props/electronics/am_electronics.rpf/Prop_Am_Camera_Action_01a.#dr" -o donor
openrage --game <GTA VI folder> extract "levels.rpf/levels/americas/props/electronics/am_electronics_metadata.rpf/am_electronics.#typ" -o donor
```

That is the default donor: a small action camera (6 x 8 x 8 cm) whose shader 3
draws a 5 x 5 colour palette, so a model coloured from the palette needs no
textures of its own. Its resource flags are built in; for another donor pass
the two numbers `openrage info <path>` prints on its `Flags` line
(`--dr-flags`, `--typ-flags`) and its model name (`--donor-model`).

## 2. Make the model

Model in metres with +z up and +y as the prop's front; the origin is where the
prop stands (where it is attached). Name a material per colour and pick a
palette swatch for each (column, row from 0 to 4):

| row \ column | 0 | 1 | 2 | 3 | 4 |
| :-- | :-- | :-- | :-- | :-- | :-- |
| 0 | light grey | grey-green | dark brown | rust | teal |
| 1 | near white | mid grey | green | slate | near black |
| 2 | dark slate | blue grey | bright green | blue | dusty pink |
| 3 | charcoal | dark green | gold | plum | dark red |
| 4 | yellow | amber | white | sky blue | red |

```text
py -I scripts/stream-prop/stream_prop.py --obj my_cam.obj --name my_cam \
    --out <runner>/mods/stream \
    --donor-dr donor/Prop_Am_Camera_Action_01a.#dr --donor-typ donor/am_electronics.#typ \
    --palette body=4,1 rubber=0,3 lens=0,2 logo=1,4 light=4,4
```

That writes `mods/stream/addon/my_cam.zdr` and `mods/stream/addon/my_cam.ztyp`.
Without `--palette`, the OBJ's own texture coordinates are used on the shader
given by `--shader`.

Flat palette colours look like painted plastic. For real surfaces, borrow the
donor's own: each material can take one spot of a donor shader's textures
(its colour, gloss and metal there) or use its own texture coordinates on a
donor shader, such as the stock camera's lens glass. The default donor's body
shader 0 has plain spots of matte plastic, satin plastic, glossy black glass
and bare metal:

```text
    --palette black=4,1 yellow=1,4 red=4,3 \
    --spot matte=0.1426,0.1426@0 satin=0.3613,0.3535@0 gloss=0.8379,0.7207@0 metal=0.5332,0.3301@0 \
    --textured glass@1
```

Materials on different shaders become different geometries of the donor, so a
model can use as many shaders as the donor has geometries (three for the
default donor). A shader with no geometry of its own (the palette, shader 3)
takes a free geometry built like one of a shader of the same name. Give the
glass part texture coordinates across the middle of the picture (0.27 to 0.73),
as the stock lens has.

`--lod-obj far1.obj far2.obj` gives lighter models for the farther levels of
detail (the last one serves the rest); the same material options apply.

The game streams textures in after the model: for the first seconds a new
prop may show flat grey before its colours load.

- `--stock-typ` puts the new archetype into a copy of the donor's archetype
  file instead (`mods/stream/am_electronics.ztyp`, standing in for the stock
  file, which the game always loads). Two mods that do this to the same file
  replace each other, so use it only if the file of its own is not taken.
- `--replace` writes `mods/stream/<donor model>.zdr` only: every object of that
  stock model then shows your mesh, no new name needed.

Keep the model about the donor's size: its archetype's bounds and level of
detail distance (100 m) are copied as they are.

## 3. Spawn it and wear it

```luau
local BodyProp = require("body_prop")

local cam = BodyProp.new({
    models = { "my_cam", "prop_am_camera_action_01a" }, -- the first one the game knows
    side = 0.08, forward = 0.136, height = 0.40,        -- metres: right, ahead, up (the ped's frame)
    pitch = -14, roll = 0,                              -- degrees: the top leans into the chest
    lift = 0.038,                                       -- the model's origin below its middle
    log = function(m) vise.log("my_mod: " .. m) end,
})

vise.on_tick(function(dt)
    cam:update(dt, true) -- false takes it off; a third argument wears it on another ped
end)
vise.on_unload(function(reason)
    cam:remove(reason)
end)
```

The bone is picked for you (the bone on the body's middle line nearest the
place) or given as `bone = <index>`. Bone axes differ from bone to bone, so the
module pins the object at the bone once, reads where it went, and pins it again
with the offset and turn that put it where you asked. How the game reads the
turn of `ENTITY::ATTACH_ENTITY_TO_ENTITY` is measured once (one test pin) and
kept in the script's storage.

A chest slopes back toward the collar: an upright prop touches the shirt only
at its bottom edge and looks stuck on. Lean its top in (a negative `pitch`,
about -14 for a body camera on a uniform shirt) and bring `forward` in until
its back rests on the clothes.

`VISE::_CREATE_OBJECT` gives no handle, and the game can make the object long
after it was asked for, while its model loads. The module keeps every request
that was not answered: a late object is worn if none is yet, and deleted if
one is already worn or none is wanted any more (up to five minutes after the
request), so no spare copies are left lying in the world. Two `BodyProp`s in
one script never take each other's object.

## Checking

- `vise.log` shows `[vise-vfs] [stream:registered_addon] ...my_cam.zdr` and
  `...my_cam.ztyp` at start-up.
- `STREAMING::IS_MODEL_VALID` (`u64->b`) with `vise.mm3_64("my_cam")` is true
  once the game knows the model.
- `py -I scripts/test-stream-prop.py` runs the tool's tests (no game files).
