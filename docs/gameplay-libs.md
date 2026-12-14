# VISE Gameplay Framework Libraries

`--!strict` MIT Luau modules in [`scripts/lib/`](../scripts/lib/) designed for missions, contracts, deliveries, street jobs, police/duty systems, and races on GTA VI `1.0.2.1`:

| Module | Require | Purpose |
| :--- | :--- | :--- |
| [`scripts/lib/world_nav.luau`](../scripts/lib/world_nav.luau) | `require("world_nav")` | 2D/3D math, radian headings, hysteresis zones, ground-Z probing, and leak-free blips/waypoints/GPS routes |
| [`scripts/lib/mission_flow.luau`](../scripts/lib/mission_flow.luau) | `require("mission_flow")` | Fault-isolated multi-stage state machine with scoped resource cleanup, stage timers, and player/abandon guards |
| [`scripts/lib/debug_draw.luau`](../scripts/lib/debug_draw.luau) | `require("debug_draw")` | One-line world lines, boxes, spheres, points and labels, plus a panel of live values, for seeing what a mod is doing while you build it (see the [cookbook](luau-cookbook.md#seeing-what-your-mod-is-doing-debug_draw)) |
| [`scripts/lib/body_prop.luau`](../scripts/lib/body_prop.luau) | `require("body_prop")` | Wears an object on a ped (a body camera, a badge, a radio): spawned, pinned to a spine bone at a place given in the ped's frame, measured over several still looks and kept, so it stays on the body however the ped moves (see [Custom Props](custom-props.md)) |
| [`scripts/lib/npc_director.luau`](../scripts/lib/npc_director.luau) | `require("npc_director")` | Model streaming hygiene, living NPC spawning (`VISE::_CREATE_PED`), guarded behavior presets, and group lifecycle cleanup |

Full working example: [`scripts/examples/delivery_flow_demo.luau`](../scripts/examples/delivery_flow_demo.luau).

> **Threading contract:** Call native-backed functions (ground probes, blips, spawning, tasking, `tick()`, `cleanup()`) only inside `vise.on_tick`. Pure math helpers, `ZoneWatch`, and read-only status getters are safe anywhere, including `vise.ui.*` HUD callbacks.

---

## 1. `world_nav` — Navigation, Hysteresis Zones & Blips

### Math & Heading Helpers (Pure Luau)

GTA VI `1.0.2.1` headings are in **radians** (`0 = North (+Y)`, `+pi/2 = West (-X)`).

```luau
local WorldNav = require("world_nav")

local d2 = WorldNav.dist2d(ax, ay, bx, by)
local d3 = WorldNav.dist3d(ax, ay, az, bx, by, bz)
local h  = WorldNav.heading_between(ax, ay, bx, by) -- radians in [0, 2*pi)

-- 50m ahead, 3m right, same Z along heading `h`
local tx, ty, tz = WorldNav.offset_from_heading(ax, ay, az, h, 50.0, 3.0, 0.0)

-- Distance check (3D by default; pass true for 2D horizontal)
local near = WorldNav.is_within(ax, ay, az, bx, by, bz, 15.0, true)
```

### Hysteresis Zone Watcher (`ZoneWatch`)

Prevents arrival/departure flicker when a player hovers on a checkpoint edge by using separate `enter_radius` and `exit_radius` thresholds.

```luau
local zone = WorldNav.ZoneWatch.new(tx, ty, tz, 8.0, 12.5, {
    use_2d = true,
    max_dz = 8.0, -- optional vertical cap (prevents overpass triggers)
})

vise.on_tick(function()
    local ok, px, py, pz = WorldNav.player_coords()
    if not ok then return end
    local state = zone:update(px, py, pz) -- "entered" | "inside" | "exited" | "outside"
    if state == "entered" then
        vise.log("Entered checkpoint")
    elseif state == "exited" then
        vise.log("Left checkpoint")
    end
end)
```

### Safe Ground-Z Resolver

Probes terrain height via `MISC::GET_GROUND_Z_AND_NORMAL_FOR_3D_COORD` across stepped heights, falling back to `PATH::GET_APPROX_HEIGHT_FOR_POINT` and finally `fallback_z`.

```luau
local gz, exact = WorldNav.resolve_ground_z(tx, ty, approx_z, player_z)
```

### Tracked Blips, Waypoints & GPS Routes (`BlipTracker`)

All tracked blips, waypoints, and GPS route slots are cleaned up automatically on `cleanup()` and on `vise.on_unload` (reload/remove). Call `WorldNav.tick()` (or `blips:tick()`) inside `vise.on_tick` so cross-script blip removals retry cleanly.

```luau
local blips = WorldNav.BlipTracker.new()

local blip_id = blips:add_coord_blip(tx, ty, gz, {
    color = WorldNav.COLORS.YELLOW,
    scale = 1.1,
    gps_slot = 3,                        -- story-style GPS route (slot 1..255; leaves waypoint slot 0 alone)
    gps_color = WorldNav.COLORS.OBJECTIVE,
})

-- Or attach to an entity / set player waypoint directly:
-- local ent_blip = blips:add_entity_blip(ped, { color = WorldNav.COLORS.RED })
-- blips:set_waypoint(tx, ty, gz)

-- Dispose all tracked blips, GPS routes, and owned waypoint:
blips:cleanup()
```

---

## 2. `mission_flow` — Multi-Stage Job State Machine

Fault-isolated state machine that catches exceptions inside stage hooks, prevents infinite transition loops, and guarantees automatic resource disposal on `complete()`, `fail()`, `abort()`, or `vise.on_unload`.

```luau
local MissionFlow = require("mission_flow")

local job = MissionFlow.new("street_pickup", {
    on_complete = function(summary)
        vise.log("Completed! payout=" .. tostring(summary.payout))
    end,
    on_fail = function(reason)
        vise.log("Failed: " .. reason)
    end,
    on_abort = function(reason)
        vise.log("Aborted: " .. reason)
    end,
})

job:state("approach", {
    on_enter = function(ctx)
        ctx:timeout(120000, "Delivery timer expired")
        ctx:guard_player_death(true, "Player incapacitated", 1000)
        ctx:guard_abandon(tx, ty, tz, 350.0, {
            reason = "Left job area",
            use_2d = true,
            grace_ms = 2000,
            require_entered = false, -- set true to arm only after player first enters the radius
        })
        ctx:track_cleanup(function()
            blips:cleanup()
            cast:cleanup("delete")
        end)
    end,
    on_tick = function(ctx, dt_ms)
        if ctx.data.arrived then
            ctx:transition("handoff")
        end
    end,
    on_exit = function(ctx)
        -- Stage timers reset automatically on every transition.
    end,
})

job:state("handoff", {
    on_tick = function(ctx, dt_ms)
        if ctx:elapsed_ms() >= 1500 then
            ctx:complete({ payout = 250 })
        end
    end,
})

vise.on_tick(function(dt)
    job:tick(dt)
end)
```

### Context (`ctx`) Reference

| Method | Behavior |
| :--- | :--- |
| `ctx:transition(next_state)` | Runs `on_exit`, resets stage timer/timeout, enters `next_state` |
| `ctx:complete(summary?)` / `ctx:fail(reason)` / `ctx:abort(reason?)` | Ends flow, runs `on_exit`, disposes all tracked resources, fires terminal callback |
| `ctx:track_entity(handle, { delete = true })` | Deletes (default) or releases (`delete = false`) the 16-byte entity handle on end/unload |
| `ctx:track_blip(blip_id)` | Removes blip via `MAP::REMOVE_BLIP` on end/unload (with cross-script retry) |
| `ctx:track_cleanup(fn)` | Registers a custom LIFO cleanup callback (returns unsubscribe function) |
| `ctx:elapsed_ms()` / `ctx:total_elapsed_ms()` | Milliseconds elapsed in current stage / entire run |
| `ctx:timeout(ms, reason?)` / `ctx:remaining_ms()` | Arms or reads the current stage timeout (auto-cleared on transition) |
| `ctx:guard_player_death(enabled, reason?, grace_ms?)` | Opt-in failure when player dies (grace period prevents false start triggers) |
| `ctx:guard_abandon(x, y, z, max_dist, opts?)` | Opt-in failure when player leaves an anchor radius (`require_entered`, `grace_ms`, `use_2d`) |

---

## 3. `npc_director` — Living NPC Spawning & Behaviors

Manages GTA VI `1.0.2.1` 64-bit model streaming (`STREAMING::REQUEST_MODEL` / `HAS_MODEL_LOADED` / `SET_MODEL_AS_NO_LONGER_NEEDED`), safe ped creation via `VISE::_CREATE_PED`, visibility restoration (`SET_ENTITY_VISIBLE` + `SET_ENTITY_ALPHA`), ground snapping, and reactive defaults (`block_non_temp_events = false`, so spawned peds behave as living actors instead of frozen statues).

### Non-Blocking Group Spawning (`Director`)

Recommended for `vise.on_tick(dt)` loops (no `WAIT()` stalls):

```luau
local NpcDirector = require("npc_director")
local cast = NpcDirector.Director.new({ default_cleanup_mode = "delete" })

cast:spawn_async({
    model = "a_m_y_skater_01", -- or any 64-bit "0x..." model hash
    x = tx, y = ty, z = tz,
    heading = h,               -- radians
    snap_ground = true,        -- resolves ground Z + places ped on ground
    block_non_temp_events = false, -- reactive living ped (default)
    behavior = "wander",       -- "wander" | "scenario" | "combat_player" | "flee_player" | "none"
    wander_radius = 6.0,
    tag = "contact",
}, function(ped, err)
    if ped then
        vise.log("NPC ready")
    else
        vise.log("Spawn failed: " .. tostring(err))
    end
end)

vise.on_tick(function(dt)
    cast:tick(dt)
end)

-- Later (or automatically on script reload/remove):
cast:cleanup("delete") -- or cast:release_all() to hand peds back to ambient traffic
```

`spawn_async` finds the ped it created with `PED::GET_CLOSEST_PED`, which answers with one ped: the request times
out when someone else stands nearer to the spawn point. A caller that can list the peds nearby (a native plugin's
world enumeration, for example) can pass `async_candidates = function(x, y, z, radius) return handles end`. The
director then remembers the handles that were there before it created the ped, and adopts the first new one with
the requested model. `timeout_ms` counts from the create, not from the model request.

### Coroutine Spawning (`spawn_ped`)

Inside a tick coroutine where `WAIT()` is permitted:

```luau
local ped, err = NpcDirector.spawn_ped({
    model = "a_m_y_skater_01",
    x = tx, y = ty, z = tz,
    heading = h,
    behavior = "wander",
})
```

### Behavior Presets (All Guarded)

Every preset validates entity handles and wraps native calls in `pcall`, returning `false` cleanly if a native or target is unavailable:

```luau
NpcDirector.set_ambient_wander(ped, { x = tx, y = ty, z = tz, radius = 8.0 })
NpcDirector.set_scenario(ped, "WORLD_HUMAN_STAND_MOBILE") -- uses TASK_START_SCENARIO_IN_PLACE_HASH
NpcDirector.set_combat_target(ped, target_ped)
NpcDirector.set_flee_from_player(ped)
NpcDirector.give_loadout(ped, NpcDirector.LOADOUTS.POLICE_OFFICER)
NpcDirector.clear_tasks(ped, false)
```

---

## Offline Testing Hooks

All three libraries expose a `.hooks` table (`WorldNav.hooks`, `MissionFlow.hooks`, `NpcDirector.hooks`) so state machines, zone hysteresis, timers, guards, and cleanup lifecycles can be tested deterministically offline without live game natives. See [`docs/luau-cookbook.md`](luau-cookbook.md) for VISE's broader Luau SDK patterns.
