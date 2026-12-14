-- VISE Body Prop Module (`scripts/lib/body_prop.luau`)
-- Wears an object (a prop model) on a ped: pinned to a bone so it moves with
-- the body, at a place given in the PED'S OWN frame (metres to its right,
-- ahead of it and up from its origin, plus pitch and roll in degrees), not in
-- the bone's frame, whose axes differ from bone to bone and are not written
-- down anywhere. The module reads the bone's axes from the game itself: it
-- pins the object at the bone once, reads where it ended up, and then pins it
-- again with the offset and turn that put it where it was asked to be.
--
-- How ENTITY::ATTACH_ENTITY_TO_ENTITY reads its turn (radians or degrees,
-- the axis order of each rotation order) is measured once with a test pin and
-- kept in the script's storage (`vise.storage`, key `storage_key`), so a later
-- load places the object at once.
--
-- VISE::_CREATE_OBJECT gives no handle, and the game may make the object long
-- after it was asked for (its model has to load), at the place asked for then.
-- The module keeps every request that was not answered: an object that comes
-- for one while another is being waited for is worn, and one that comes after
-- another is worn already (or when none is wanted any more) is deleted, for
-- five minutes after the request. An object worn through another BodyProp of
-- the same script is never taken or deleted.
-- Loadable via `local BodyProp = require("body_prop")`.
--
--     local BodyProp = require("body_prop")
--     local cam = BodyProp.new({
--         models = { "my_cam", "prop_am_camera_action_01a" }, -- the first the game knows
--         side = 0.08, forward = 0.145, height = 0.40,        -- the middle of the object
--         lift = 0.038,                                       -- the object's origin below its middle
--     })
--     vise.on_tick(function(dt) cam:update(dt, true) end)     -- true: wear it now
--     vise.on_unload(function(reason) cam:remove(reason) end)
--
-- Threading Contract: every method calls natives: call them from
-- `vise.on_tick` only (`remove` also from `vise.on_unload`).
--
-- Natives used: PLAYER::PLAYER_PED_ID, STREAMING::IS_MODEL_VALID,
-- VISE::_CREATE_OBJECT (queues the spawn; the object is found by
-- OBJECT::GET_CLOSEST_OBJECT_OF_TYPE), ENTITY::GET_OFFSET_FROM_ENTITY_IN_WORLD_COORDS,
-- ENTITY::GET_WORLD_POSITION_OF_ENTITY_BONE, ENTITY::ATTACH_ENTITY_TO_ENTITY,
-- ENTITY::DETACH_ENTITY, ENTITY::SET_ENTITY_COLLISION, ENTITY::DOES_ENTITY_EXIST,
-- ENTITY::GET_ENTITY_MODEL, OBJECT::DELETE_OBJECT.

local BodyProp = {}

export type Options = {
    models: { string },     -- model names, the first one the game knows is used
    side: number?,          -- metres to the ped's right (default 0)
    forward: number?,       -- metres ahead of the ped's origin (default 0)
    height: number?,        -- metres up from the ped's origin (default 0)
    pitch: number?,         -- degrees: the object's top away from the ped (positive) or toward it
    roll: number?,          -- degrees: the object's top to the ped's right (positive) or left
    yaw: number?,           -- degrees: turned to the ped's left (positive) or right
    lift: number?,          -- metres from the object's origin up to its middle (along its own up)
    bone: number?,          -- a bone index; nil: the bone on the body's middle line nearest the place
    log: ((string) -> ())?, -- where the module's lines go (default: none)
    storage_key: string?,   -- where the measured attach reading is kept (default "body_prop_fit")
    on_worn: ((string) -> ())?, -- called with the model name once the object is in place
}

type V = { number }
type M = { { number } }
type Frame = { o: V, m: M }
type Fit = { order: number, unit: string, perm: number, frame: string }

local OFFSET = "ENTITY::GET_OFFSET_FROM_ENTITY_IN_WORLD_COORDS"
local ATTACH_SIG = "h,h,i32,v3,v3,b,b,b,b,i32->"
local BONES_MOST = 400
local FIND_RADIUS = 1.5
local SPAWN_WAIT_S = 6
local SPAWN_TRIES = 4
local MISSES_BEFORE_NEXT = 2
local SETTLE_TICKS = 2
local SETTLE_S = 0.12
local CHECK_S = 1
local SWEEP_S = 1
local ASKED_S = 300
local TEST_TURN: V = { 25, 40, 55 }
local TEST_OFFSET: V = { 0.05, 0.10, 0.15 }
local ORDERS = { 2, 0, 1, 3, 4, 5 }
local MATCH = 0.1

-- ---------------------------------------------------------------------------
-- Vectors and 3 x 3 matrices (columns are axes: m[row][column])
-- ---------------------------------------------------------------------------

local function sub(a: V, b: V): V
    return { a[1] - b[1], a[2] - b[2], a[3] - b[3] }
end
local function add(a: V, b: V, k: number?): V
    local s = k or 1
    return { a[1] + b[1] * s, a[2] + b[2] * s, a[3] + b[3] * s }
end
local function dot(a: V, b: V): number
    return a[1] * b[1] + a[2] * b[2] + a[3] * b[3]
end
local function len(a: V): number
    return math.sqrt(dot(a, a))
end
local function cols(x: V, y: V, z: V): M
    return { { x[1], y[1], z[1] }, { x[2], y[2], z[2] }, { x[3], y[3], z[3] } }
end
local function col(m: M, c: number): V
    return { m[1][c], m[2][c], m[3][c] }
end
local function mul(a: M, b: M): M
    local out = {}
    for r = 1, 3 do
        out[r] = {}
        for c = 1, 3 do
            out[r][c] = a[r][1] * b[1][c] + a[r][2] * b[2][c] + a[r][3] * b[3][c]
        end
    end
    return out
end
local function tr(a: M): M
    return { { a[1][1], a[2][1], a[3][1] }, { a[1][2], a[2][2], a[3][2] }, { a[1][3], a[2][3], a[3][3] } }
end
local function apply(a: M, v: V): V
    return { dot(a[1], v), dot(a[2], v), dot(a[3], v) }
end
local function apart(a: M, b: M): number
    local s = 0
    for r = 1, 3 do
        for c = 1, 3 do
            s += (a[r][c] - b[r][c]) ^ 2
        end
    end
    return math.sqrt(s)
end
local function turn_about(axis: number, a: number): M
    local c, s = math.cos(a), math.sin(a)
    if axis == 1 then
        return { { 1, 0, 0 }, { 0, c, -s }, { 0, s, c } }
    elseif axis == 2 then
        return { { c, 0, s }, { 0, 1, 0 }, { -s, 0, c } }
    end
    return { { c, -s, 0 }, { s, c, 0 }, { 0, 0, 1 } }
end
-- Axis orders: about p[1] first, then p[2], then p[3], each about the fixed
-- axes: m = R(p3) R(p2) R(p1). `ang` is by axis (x, y, z), in radians.
local PERMS = { { 1, 2, 3 }, { 1, 3, 2 }, { 2, 1, 3 }, { 2, 3, 1 }, { 3, 1, 2 }, { 3, 2, 1 } }
local function compose(p: { number }, ang: V): M
    return mul(turn_about(p[3], ang[p[3]]), mul(turn_about(p[2], ang[p[2]]), turn_about(p[1], ang[p[1]])))
end
local function decompose(p: { number }, m: M): V
    local i, j, k = p[1], p[2], p[3]
    local s = if (j - i) % 3 == 1 then 1 else -1
    local ang = { 0, 0, 0 }
    ang[j] = math.asin(math.clamp(-s * m[k][i], -1, 1))
    ang[i] = math.atan2(s * m[k][j], m[k][k])
    ang[k] = math.atan2(s * m[j][i], m[i][i])
    return ang
end
local function unit_of(u: string): number
    return if u == "deg" then 180 / math.pi else 1
end

BodyProp._math = { compose = compose, decompose = decompose, PERMS = PERMS } -- for tests

-- Optional test/host hooks for offline testing without the game: every native
-- call goes through `native` (same arguments and results as vise.native.call)
-- and every handle check through `handle_valid`.
BodyProp.hooks = {
    native = nil :: ((name: string, sig: string, ...any) -> ...any)?,
    handle_valid = nil :: ((h: any) -> boolean)?,
}

-- The objects worn through this module (handle -> its BodyProp), so that one
-- wearer never takes or deletes another's.
local held: { [string]: any } = setmetatable({}, { __mode = "v" }) :: any

local function handle_ok(h: any): boolean
    local hook = BodyProp.hooks.handle_valid
    if hook ~= nil then
        return hook(h)
    end
    return vise.native.handle_valid(h)
end

-- ---------------------------------------------------------------------------
-- The object
-- ---------------------------------------------------------------------------

local Prop = {}
Prop.__index = Prop

local function number_or(v: any, default: number): number
    return if type(v) == "number" and v == v then v else default
end

function BodyProp.new(opts: Options)
    assert(type(opts) == "table" and type(opts.models) == "table" and #opts.models > 0, "BodyProp.new needs models")
    local self = setmetatable({}, Prop)
    self.models = table.clone(opts.models)
    self.side = number_or(opts.side, 0)
    self.forward = number_or(opts.forward, 0)
    self.height = number_or(opts.height, 0)
    self.pitch = math.rad(number_or(opts.pitch, 0))
    self.roll = math.rad(number_or(opts.roll, 0))
    self.yaw = math.rad(number_or(opts.yaw, 0))
    self.lift = number_or(opts.lift, 0)
    self.want_bone = opts.bone
    self.say = opts.log or function(_: string) end
    self.key = opts.storage_key or "body_prop_fit"
    self.on_worn = opts.on_worn
    self.warned = {}
    self.model_i = 0
    self.model = ""
    self.stage = "none" -- none, spawning, zero, test, final, worn, given_up
    self.obj = nil :: string?
    self.ped = nil :: string?
    self.bone = nil :: number?
    self.tries = 0
    self.clock = 0
    self.next_spawn = 0
    self.asked = {} :: { { at: V, t: number, model: string } } -- spawn requests not answered yet
    self.since_sweep = 0
    self.spawned_s = 0
    self.pinned_ticks = 0
    self.pinned_s = 0
    self.order_try = 1
    self.since_check = 0
    self.bone_m = nil :: Frame?
    self.fit = nil :: Fit?
    local stored = vise.storage.get(self.key)
    if type(stored) == "string" then
        local o, u, p, f = string.match(stored, "^(%d)|(%a+)|(%d)|(%a+)$")
        if o ~= nil then
            self.fit = { order = tonumber(o) :: number, unit = u :: string, perm = tonumber(p) :: number, frame = f :: string }
        end
    end
    return self
end

function Prop:call(name: string, sig: string, ...: any): (boolean, any, any, any)
    local ok, a, b, c = pcall(BodyProp.hooks.native or vise.native.call, name, sig, ...)
    if not ok then
        if not self.warned[name] then
            self.warned[name] = true
            self.say(name .. " failed: " .. tostring(a))
        end
        return false, nil, nil, nil
    end
    return true, a, b, c
end

function Prop:exists(e: string): boolean
    local ok, yes = self:call("ENTITY::DOES_ENTITY_EXIST", "h->b", e)
    return ok and yes == true
end

-- An entity's place and axes in the world, read from points of it.
function Prop:frame(e: string): Frame?
    local pts = {}
    for i, at in { { 0, 0, 0 }, { 1, 0, 0 }, { 0, 1, 0 }, { 0, 0, 1 } } do
        local ok, x, y, z = self:call(OFFSET, "h,v3->v3", e, at[1], at[2], at[3])
        if not ok or type(x) ~= "number" or type(y) ~= "number" or type(z) ~= "number" then
            return nil
        end
        pts[i] = { x, y, z }
    end
    return { o = pts[1], m = cols(sub(pts[2], pts[1]), sub(pts[3], pts[1]), sub(pts[4], pts[1])) }
end

-- Where the object should be: its origin and axes in the world.
function Prop:target(body: Frame): (V, M)
    local m = mul(body.m, mul(turn_about(3, self.yaw), mul(turn_about(2, self.roll), turn_about(1, -self.pitch))))
    local middle = add(add(add(body.o, col(body.m, 1), self.side), col(body.m, 2), self.forward), col(body.m, 3), self.height)
    return add(middle, col(m, 3), -self.lift), m
end

-- The bone on the body's middle line nearest the place (or any bone, when
-- none is on the middle line).
function Prop:pick_bone(ped: string, body: Frame): number?
    local want = { self.side, self.forward, self.height }
    local best, best_d, any, any_d = nil, math.huge, nil, math.huge
    local missing = 0
    local inv = tr(body.m)
    for i = 0, BONES_MOST - 1 do
        local ok, x, y, z = self:call("ENTITY::GET_WORLD_POSITION_OF_ENTITY_BONE", "h,i32->v3", ped, i)
        if not ok or type(x) ~= "number" or (x == 0 and y == 0 and z == 0) then
            missing += 1
            if missing >= 8 then
                break
            end
        else
            missing = 0
            local l = apply(inv, sub({ x, y, z }, body.o))
            local d = len(sub(l, want))
            if d < any_d then
                any, any_d = i, d
            end
            if math.abs(l[1]) < 0.035 and math.abs(l[2]) < 0.14 and d < best_d then
                best, best_d = i, d
            end
        end
    end
    local pick = best or any
    self.say(string.format("bone %s (%.2f m from the place)", tostring(pick), if best ~= nil then best_d else any_d))
    return pick
end

function Prop:pin(off: V, rot: V, order: number)
    self.pinned_ticks, self.pinned_s = 0, 0
    self:call("ENTITY::ATTACH_ENTITY_TO_ENTITY", ATTACH_SIG, self.obj, self.ped, self.bone or -1,
        off[1], off[2], off[3], rot[1], rot[2], rot[3], false, false, false, false, order)
end

function Prop:settled(): boolean
    return self.pinned_ticks >= SETTLE_TICKS and self.pinned_s >= SETTLE_S
end

-- The nearest object of the model (default: the one in use) around a place
-- that no other BodyProp wears.
function Prop:find(at: V, model: string?): string?
    local want = model or self.model
    for _, mission in { true, false } do
        local ok, h = self:call("OBJECT::GET_CLOSEST_OBJECT_OF_TYPE", "v3,f32,u64,u64,b->h",
            at[1], at[2], at[3], FIND_RADIUS, want, 0, mission)
        if ok and type(h) == "string" and handle_ok(h) and self:exists(h) and (held[h] == nil or held[h] == self) then
            local got, is = self:call("ENTITY::GET_ENTITY_MODEL", "h->u64", h)
            if got and type(is) == "string" and string.upper(is) == string.upper(want) then
                return h
            end
        end
    end
    return nil
end

-- Makes `h` the object this wearer holds (nil: none).
function Prop:hold(h: string?)
    local old = self.obj
    if old ~= nil and held[old] == self then
        held[old] = nil
    end
    self.obj = h
    if h ~= nil then
        held[h] = self
    end
end

-- An object that came for one of the open requests, the newest request
-- first; its request is closed.
function Prop:find_asked(): string?
    for i = #self.asked, 1, -1 do
        local e = self.asked[i]
        if e.model == self.model then
            local h = self:find(e.at)
            if h ~= nil then
                table.remove(self.asked, i)
                return h
            end
        end
    end
    return nil
end

-- Deletes objects that came for an open request after another is worn (or
-- when none is wanted any more) and forgets requests older than ASKED_S.
function Prop:sweep()
    local keep = {}
    for _, e in self.asked do
        if self.clock - e.t < ASKED_S then
            local h = self:find(e.at, e.model)
            if h ~= nil and h ~= self.obj then
                self:call("ENTITY::DETACH_ENTITY", "h,b,b->", h, false, false)
                self:call("OBJECT::DELETE_OBJECT", "buf->", buffer.fromstring(h))
                self.say(string.format("an object asked for %.0f s ago came after another: deleted it", self.clock - e.t))
            else
                table.insert(keep, e)
            end
        end
    end
    self.asked = keep
end

-- Takes the object off and deletes it. `reason` "shutdown" (the game is
-- closing) leaves it to the game.
function Prop:remove(reason: any?)
    local obj = self.obj
    if obj ~= nil and reason ~= "shutdown" then
        if self:exists(obj) then
            self:call("ENTITY::DETACH_ENTITY", "h,b,b->", obj, false, false)
            self:call("OBJECT::DELETE_OBJECT", "buf->", buffer.fromstring(obj))
        end
        self.say("off (" .. tostring(reason or "asked") .. ")")
    end
    self:hold(nil)
    self.bone_m = nil
    if self.stage ~= "given_up" then
        self.stage = "none"
    end
end

function Prop:is_worn(): boolean
    return self.stage == "worn"
end

function Prop:choose_model()
    for i, name in self.models do
        local ok, valid = self:call("STREAMING::IS_MODEL_VALID", "u64->b", vise.mm3_64(name))
        if (ok and valid == true) or i == #self.models then
            self.model_i, self.model = i, vise.mm3_64(name)
            self.say("model " .. name .. (if ok and valid == true then "" else " (the game knows none of them)"))
            return
        end
    end
end

function Prop:place(body: Frame, fit: Fit)
    local b = self.bone_m :: Frame
    local where, axes = self:target(body)
    local inv = tr(b.m)
    local loc = mul(inv, axes)
    local off = if fit.frame == "self" then apply(tr(axes), sub(where, b.o)) else apply(inv, sub(where, b.o))
    local ang = decompose(PERMS[fit.perm], loc)
    local k = unit_of(fit.unit)
    self:pin(off, { ang[1] * k, ang[2] * k, ang[3] * k }, fit.order)
    self.stage = "final"
end

-- After a test pin: which unit, axis order and offset frame explain where the
-- object went.
function Prop:read_test()
    local b, now = self.bone_m :: Frame, self:frame(self.obj :: string)
    if now == nil then
        return
    end
    local inv = tr(b.m)
    local got = mul(inv, now.m)
    local best, best_d = nil, math.huge
    for _, unit in { "rad", "deg" } do
        local k = unit_of(unit)
        local ang = { TEST_TURN[1] / k, TEST_TURN[2] / k, TEST_TURN[3] / k }
        for pi, p in PERMS do
            local d = apart(compose(p, ang), got)
            if d < best_d then
                best, best_d = { unit = unit, perm = pi }, d
            end
        end
    end
    local order = ORDERS[self.order_try]
    if best ~= nil and best_d < MATCH then
        local off_b = apply(inv, sub(now.o, b.o))
        local f = if len(sub(off_b, TEST_OFFSET)) < 0.01 then "bone" else "self"
        self.fit = { order = order, unit = best.unit, perm = best.perm, frame = f }
        vise.storage.set(self.key, string.format("%d|%s|%d|%s", order, best.unit, best.perm, f))
        self.say(string.format("the game reads a pin's turn in %s, order %d = axes %d%d%d, its offset in the %s frame",
            best.unit, order, PERMS[best.perm][1], PERMS[best.perm][2], PERMS[best.perm][3], f))
    else
        self.say(string.format("rotation order %d read as nothing known (closest %.3f)", order, best_d))
        self.order_try += 1
    end
end

-- Call every tick. `want`: whether the object should be worn now; `ped`: whose
-- body (default: the player's).
function Prop:update(dt: number, want: boolean, ped: string?)
    self.clock += dt
    self.pinned_ticks += 1
    self.pinned_s += dt
    local who = ped
    if who == nil then
        local ok, p = self:call("PLAYER::PLAYER_PED_ID", "->h")
        who = if ok and type(p) == "string" and handle_ok(p) then p else nil
    end
    self.since_sweep += dt
    if #self.asked > 0 and self.since_sweep >= SWEEP_S and (self.obj ~= nil or who == nil or not want) then
        self.since_sweep = 0
        self:sweep()
    end
    if who == nil or not want then
        if self.obj ~= nil then
            self:remove(if who == nil then "no ped" else "not wanted")
        end
        return
    end
    if self.ped ~= nil and self.ped ~= who then
        self:remove("another ped")
        self.bone = nil
    end
    self.ped = who
    local obj = self.obj
    if obj ~= nil and self.stage == "worn" then
        self.since_check += dt
        if self.since_check >= CHECK_S then
            self.since_check = 0
            if not self:exists(obj) then
                self.say("the object is gone: making another")
                self:hold(nil)
                self.stage, self.bone_m = "none", nil
            end
        end
        return
    end

    if self.stage == "none" then
        if self.clock < self.next_spawn then
            return
        end
        if self.model_i == 0 then
            self:choose_model()
        end
        if self.tries >= SPAWN_TRIES then
            self.stage = "given_up"
            self.say(string.format("no object after %d tries: giving up", self.tries))
            return
        end
        local body = self:frame(who)
        if body == nil then
            return
        end
        if self.bone == nil then
            self.bone = self.want_bone or self:pick_bone(who, body)
        end
        local where = self:target(body)
        local old = self:find(where)
        if old ~= nil then
            self:hold(old)
            self.say("found one already here: taking it")
            self:call("ENTITY::SET_ENTITY_COLLISION", "h,b,b,b->", old, false, false, false)
            self:pin({ 0, 0, 0 }, { 0, 0, 0 }, 2)
            self.stage = "zero"
            return
        end
        self.tries += 1
        self.spawned_s = 0
        table.insert(self.asked, { at = where, t = self.clock, model = self.model })
        self:call("VISE::_CREATE_OBJECT", "u64,v3,b->i32", self.model, where[1], where[2], where[3], false)
        self.stage = "spawning"
        return
    end

    if self.stage == "spawning" then
        self.spawned_s += dt
        local h = self:find_asked()
        if h ~= nil then
            self:hold(h)
            self.tries = 0
            self:call("ENTITY::SET_ENTITY_COLLISION", "h,b,b,b->", h, false, false, false)
            self:pin({ 0, 0, 0 }, { 0, 0, 0 }, 2)
            self.stage = "zero"
        elseif self.spawned_s > SPAWN_WAIT_S then
            self.stage, self.next_spawn = "none", self.clock + 2
            if self.model_i < #self.models and self.tries >= MISSES_BEFORE_NEXT then
                self.model_i += 1
                self.model, self.tries = vise.mm3_64(self.models[self.model_i]), 0
                self.say("trying the model " .. self.models[self.model_i] .. " instead")
            end
        end
        return
    end

    local o = obj :: string
    if not self:exists(o) then
        self:hold(nil)
        self.stage, self.bone_m = "none", nil
        return
    end

    if self.stage == "zero" then
        if not self:settled() then
            return
        end
        local b, body = self:frame(o), self:frame(who)
        if b == nil or body == nil then
            return
        end
        self.bone_m = b
        local fit = self.fit
        if fit ~= nil then
            self:place(body, fit)
        elseif self.order_try <= #ORDERS then
            self:pin(TEST_OFFSET, TEST_TURN, ORDERS[self.order_try])
            self.stage = "test"
        else
            self.say("no rotation order read as known: the object stays at the bone")
            self.stage = "worn"
        end
        return
    end

    if self.stage == "test" then
        if not self:settled() then
            return
        end
        self:read_test()
        self:pin({ 0, 0, 0 }, { 0, 0, 0 }, 2)
        self.stage = "zero"
        return
    end

    if self.stage == "final" then
        if not self:settled() then
            return
        end
        local now, body = self:frame(o), self:frame(who)
        if now ~= nil and body ~= nil then
            local where, axes = self:target(body)
            local worst = 0
            for c = 1, 3 do
                worst = math.max(worst, math.deg(math.acos(math.clamp(dot(col(now.m, c), col(axes, c)), -1, 1))))
            end
            self.say(string.format("in place: %.1f cm and %.1f degrees off", len(sub(now.o, where)) * 100, worst))
        end
        self.stage = "worn"
        if self.on_worn then
            pcall(self.on_worn, self.models[self.model_i])
        end
    end
end

return BodyProp
