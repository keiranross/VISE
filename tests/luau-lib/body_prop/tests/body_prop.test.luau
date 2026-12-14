-- scripts/lib/body_prop.luau against a fake game (BodyProp.hooks): a ped whose chest bone sways
-- against the ped's own frame, as the game's idle animation does, a spine, a neck and a helper
-- bone on the middle line that is not part of the spine. ENTITY::ATTACH_ENTITY_TO_ENTITY reads
-- its turn in radians, axes 2-1-3 for rotation order 2, and its offset in the bone's frame.
local T = require("vise_test")
local BodyProp = require("body_prop")

-- maths, written again here
local function rot(axis: number, a: number): { { number } }
    local c, s = math.cos(a), math.sin(a)
    if axis == 1 then
        return { { 1, 0, 0 }, { 0, c, -s }, { 0, s, c } }
    elseif axis == 2 then
        return { { c, 0, s }, { 0, 1, 0 }, { -s, 0, c } }
    end
    return { { c, -s, 0 }, { s, c, 0 }, { 0, 0, 1 } }
end
local function mul(a, b)
    local o = {}
    for r = 1, 3 do
        o[r] = {}
        for c = 1, 3 do
            o[r][c] = a[r][1] * b[1][c] + a[r][2] * b[2][c] + a[r][3] * b[3][c]
        end
    end
    return o
end
local function app(m, v)
    return { m[1][1] * v[1] + m[1][2] * v[2] + m[1][3] * v[3], m[2][1] * v[1] + m[2][2] * v[2] + m[2][3] * v[3],
        m[3][1] * v[1] + m[3][2] * v[2] + m[3][3] * v[3] }
end
local function tr(a)
    return { { a[1][1], a[2][1], a[3][1] }, { a[1][2], a[2][2], a[3][2] }, { a[1][3], a[2][3], a[3][3] } }
end
local function plus(a, b, k: number?)
    local s = k or 1
    return { a[1] + b[1] * s, a[2] + b[2] * s, a[3] + b[3] * s }
end
local function dist(a, b): number
    return math.sqrt((a[1] - b[1]) ^ 2 + (a[2] - b[2]) ^ 2 + (a[3] - b[3]) ^ 2)
end
local function apart(a, b): number
    local worst = 0
    for r = 1, 3 do
        for c = 1, 3 do
            worst = math.max(worst, math.abs(a[r][c] - b[r][c]))
        end
    end
    return worst
end

local function handle(word: string): string
    return word .. string.rep("\0", 16 - #word)
end
local NONE = string.rep("\0", 16)
local PED = handle("ped")
local PED_MODEL = "PEDMODEL"

-- The fake game
local G = {
    ped_at = { 100, 200, 30 },
    ped_m = rot(3, 0.7),
    moving = false,
    twisted = true, -- the chest turned and shifted against the ped (mid-sway)
    untwist_after_pin = true, -- the chest stands straight once the object is first pinned at a place
    objects = {} :: { [string]: any },
    made = 0,
    queue = {} :: { any },
    loaded = {} :: { [string]: boolean },
    creates = {} :: { number }, -- the tick of each object asked for
    test_pins = 0,
    pinned_bones = {} :: { number },
    tick = 0,
}
local CHEST = 22
local NECK = 0.114
local HELPER = 45
local BONE_IN_CHEST = { { 0, 0, -1 }, { 0, 1, 0 }, { 1, 0, 0 } } -- the chest bone's axes: x up the neck, y out, z left
local GAME_ORDER = { [2] = { 2, 1, 3 } }

local function chest_axes()
    return if G.twisted then mul(rot(3, 0.17), rot(1, -0.25)) else rot(1, -0.29)
end
local function chest_at()
    return if G.twisted then { 0.03, -0.03, 0.425 } else { 0, -0.035, 0.42 }
end
-- a bone's world place and axes
local function bone(i: number): (any, any)
    local pm = G.ped_m
    if i == CHEST then
        return plus(G.ped_at, app(pm, chest_at())), mul(pm, mul(chest_axes(), BONE_IN_CHEST))
    elseif i == CHEST + 1 then
        return plus(G.ped_at, app(pm, plus(chest_at(), app(chest_axes(), { 0, 0, NECK })))), mul(pm, mul(chest_axes(), BONE_IN_CHEST))
    elseif i >= CHEST - 4 and i < CHEST then
        local heights = { [18] = 0.11, [19] = 0.17, [20] = 0.24, [21] = 0.32 }
        return plus(G.ped_at, app(pm, { 0, -0.04, heights[i] })), pm
    elseif i == HELPER then
        -- on the middle line, nearer the place than the spine, not part of it
        return plus(G.ped_at, app(pm, { 0, 0.03, 0.45 })), pm
    elseif i < 60 then
        return plus(G.ped_at, app(pm, { 0.2 + (i % 5) * 0.03, (i % 3) * 0.05, -0.8 + i * 0.02 })), pm
    end
    return nil, nil
end
local function frame_of(h: string): (any, any)
    if h == PED then
        return G.ped_at, G.ped_m
    end
    local o = G.objects[h]
    if o == nil or not o.exists then
        return nil, nil
    end
    if not o.pinned then
        return o.at, { { 1, 0, 0 }, { 0, 1, 0 }, { 0, 0, 1 } }
    end
    local bo, bm = bone(o.bone)
    local p = GAME_ORDER[o.order] or { 3, 2, 1 }
    local t = o.turn
    local m = mul(rot(p[3], t[p[3]]), mul(rot(p[2], t[p[2]]), rot(p[1], t[p[1]])))
    return plus(bo, app(bm, o.off)), mul(bm, m)
end

local function fake(name: string, sig: string, ...: any): ...any
    local a = { ... }
    if name == "PLAYER::PLAYER_PED_ID" then
        return PED
    elseif name == "PED::IS_PED_IN_ANY_VEHICLE" then
        return false
    elseif name == "ENTITY::GET_ENTITY_SPEED" then
        return if G.moving then 1.4 else 0.0
    elseif name == "ENTITY::GET_ENTITY_MODEL" then
        if a[1] == PED then
            return PED_MODEL
        end
        local o = G.objects[a[1]]
        return if o ~= nil then o.model else 0
    elseif name == "STREAMING::IS_MODEL_VALID" then
        return true
    elseif name == "STREAMING::HAS_MODEL_LOADED" then
        return G.loaded[a[1]] == true
    elseif name == "VISE::_CREATE_OBJECT" then
        table.insert(G.creates, G.tick)
        table.insert(G.queue, { model = a[1], at = { a[2], a[3], a[4] }, due = G.tick + 2 })
        return 1
    elseif name == "OBJECT::GET_CLOSEST_OBJECT_OF_TYPE" then
        for h, o in G.objects do
            if o.exists and o.model == a[5] and dist(frame_of(h), { a[1], a[2], a[3] }) <= a[4] then
                return h
            end
        end
        return NONE
    elseif name == "ENTITY::DOES_ENTITY_EXIST" then
        return a[1] == PED or (G.objects[a[1]] ~= nil and G.objects[a[1]].exists)
    elseif name == "ENTITY::SET_ENTITY_COLLISION" then
        return nil
    elseif name == "ENTITY::GET_OFFSET_FROM_ENTITY_IN_WORLD_COORDS" then
        local o, m = frame_of(a[1])
        if o == nil then
            return 0, 0, 0
        end
        local w = plus(o, app(m, { a[2], a[3], a[4] }))
        return w[1], w[2], w[3]
    elseif name == "ENTITY::GET_WORLD_POSITION_OF_ENTITY_BONE" then
        local w = bone(a[2])
        if w == nil then
            return 0, 0, 0
        end
        return w[1], w[2], w[3]
    elseif name == "ENTITY::ATTACH_ENTITY_TO_ENTITY" then
        local o = G.objects[a[1]]
        o.pinned, o.bone, o.off, o.turn, o.order = true, a[3], { a[4], a[5], a[6] }, { a[7], a[8], a[9] }, a[14]
        table.insert(G.pinned_bones, a[3])
        if a[7] == 25 then
            G.test_pins += 1
        elseif (a[4] ~= 0 or a[5] ~= 0 or a[6] ~= 0) and G.untwist_after_pin then
            G.twisted = false
        end
        return nil
    elseif name == "ENTITY::DETACH_ENTITY" then
        G.objects[a[1]].pinned = false
        return nil
    elseif name == "OBJECT::DELETE_OBJECT" then
        G.objects[buffer.tostring(a[1])].exists = false
        return nil
    end
    error("native not faked: " .. name)
end
BodyProp.hooks.native = fake
BodyProp.hooks.handle_valid = function(h: any): boolean
    return h == PED or (G.objects[h] ~= nil and G.objects[h].exists)
end

local said: { string } = {}
local function said_count(part: string): number
    local n = 0
    for _, line in said do
        if string.find(line, part, 1, true) then
            n += 1
        end
    end
    return n
end

local OPTS = { side = 0.08, forward = 0.15, height = 0.40, pitch = -10, lift = 0.038 }
local function say(m: string)
    table.insert(said, m)
    vise.log("body_prop: " .. m)
end

local function new_prop(extra: { [string]: any }?)
    local o: { [string]: any } = { models = { "test_cam" }, log = say, storage_key = "body_prop_test_fit",
        place_key = "body_prop_test_place" }
    for k, v in OPTS do
        o[k] = v
    end
    for k, v in extra or {} do
        o[k] = v
    end
    return BodyProp.new(o :: any)
end

-- one game tick of a quarter second
local function run(prop, ticks: number)
    for _ = 1, ticks do
        G.tick += 1
        local waiting = {}
        for _, q in G.queue do
            if G.tick >= q.due then
                G.made += 1
                G.objects[handle("obj" .. G.made)] = { exists = true, model = q.model, at = q.at, pinned = false }
                G.loaded[q.model] = true
            else
                table.insert(waiting, q)
            end
        end
        G.queue = waiting
        prop:update(0.25, true)
    end
end

-- Where the object should be with the chest standing straight: its origin and axes.
local function wanted()
    local m = mul(G.ped_m, rot(1, math.rad(10)))
    local middle = plus(G.ped_at, app(G.ped_m, { OPTS.side, OPTS.forward, OPTS.height }))
    return plus(middle, { m[1][3], m[2][3], m[3][3] }, -OPTS.lift), m
end
local function worn(): string?
    for h, o in G.objects do
        if o.exists and o.pinned then
            return h
        end
    end
    return nil
end

local first: any = nil

T.test("wears it on the spine, then at the middle of the still looks, and keeps that place", function()
    G.loaded[vise.mm3_64("test_cam")] = true -- no start wait
    local prop = new_prop()
    run(prop, 80)
    T.truthy(prop:is_worn(), "worn")
    T.equal(G.pinned_bones[1], CHEST, "pinned to the top of the spine, not the helper bone nearer the place")
    T.equal(G.test_pins, 1, "one test pin reads the attach")
    T.equal(said_count("place kept: the middle of 6 still looks"), 1, "place kept line")
    local h = worn() :: string
    local o, m = frame_of(h)
    local wo, wm = wanted()
    T.truthy(dist(o, wo) < 0.002, string.format("at its place with the chest straight: %.4f m off", dist(o, wo)))
    T.truthy(apart(m, wm) < 0.01, string.format("turned right: %.4f off", apart(m, wm)))
    T.truthy(type(vise.storage.get("body_prop_test_place")) == "string", "place kept in storage")
    -- the first look, taken mid-sway, was off: the looks moved it
    T.truthy(said_count("cm from the first") == 1, "moved after the looks")
    first = { o = o, m = m }
    prop:remove("reload")
    T.equal(worn(), nil, "taken off and deleted")
end)

T.test("a later load pins it at the kept place at once, while the ped walks with its chest turned", function()
    G.twisted, G.untwist_after_pin, G.moving = true, false, true
    G.test_pins = 0
    table.clear(said)
    local prop = new_prop()
    run(prop, 12)
    T.truthy(prop:is_worn(), "worn without standing still")
    T.equal(G.test_pins, 0, "no test pin: the attach reading is kept")
    T.equal(said_count("(kept from before)"), 1, "kept place line")
    -- where the kept place puts it with the chest turned: the place it had with the chest straight,
    -- carried along by the bone
    G.twisted = false
    local b0o, b0m = bone(CHEST)
    G.twisted = true
    local b1o, b1m = bone(CHEST)
    local loc_o = app(tr(b0m), plus(first.o, b0o, -1))
    local loc_m = mul(tr(b0m), first.m)
    local eo, em = plus(b1o, app(b1m, loc_o)), mul(b1m, loc_m)
    local o, m = frame_of(worn() :: string)
    T.truthy(dist(o, eo) < 0.002, string.format("at the kept place: %.4f m off", dist(o, eo)))
    T.truthy(apart(m, em) < 0.01, string.format("turned as kept: %.4f off", apart(m, em)))
    prop:remove("reload")
end)

T.test("other options measure again instead of taking the kept place", function()
    G.twisted, G.untwist_after_pin, G.moving = false, false, false
    table.clear(said)
    local prop = new_prop({ side = 0.10 })
    run(prop, 6)
    T.equal(said_count("kept from before"), 0, "the kept place is for other options")
    run(prop, 40)
    T.equal(said_count("place kept: the middle of 6 still looks"), 1, "measured again")
    prop:remove("reload")
end)

T.test("at game start the first object waits until start_wait while its model is not loaded", function()
    table.clear(said)
    table.clear(G.creates)
    local start = G.tick
    local prop = BodyProp.new({ models = { "late_model" }, start_wait = 2, side = 0.08, forward = 0.15, height = 0.4,
        storage_key = "body_prop_test_fit", place_key = "body_prop_test_place_late",
        log = say })
    run(prop, 12)
    T.equal(said_count("the game has just started"), 1, "wait line")
    T.truthy(#G.creates >= 1, "asked for after the wait")
    T.truthy(G.creates[1] - start >= 8, "not before 2 s: tick " .. tostring(G.creates[1] - start))
    prop:remove("reload")
end)

T.test("middle_of takes each number's median and gives a rotation back", function()
    local r = rot(3, 0.3)
    local looks = {
        { off = { 1, 2, 3 }, loc = r }, { off = { 1, 2, 3 }, loc = r }, { off = { 9, 9, 9 }, loc = rot(1, 1.2) },
        { off = { 1, 2, 3 }, loc = r }, { off = { 1.2, 2, 3 }, loc = r },
    }
    local off, loc = BodyProp._math.middle_of(looks)
    T.near(off[1], 1)
    T.near(off[2], 2)
    T.near(off[3], 3)
    T.truthy(apart(loc, r) < 1e-9, "the turn most looks read")
end)
