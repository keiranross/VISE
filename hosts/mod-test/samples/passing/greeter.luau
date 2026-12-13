--!strict
-- A small mod for the vise-mod-test samples: greets on an event and moves the player.

local greeted = 0

vise.events.on("greeter:hello", function(payload: any)
    greeted += 1
    vise.log("hello " .. tostring(payload and payload.name or "stranger"))
end)

vise.events.on("greeter:warp", function()
    local ped = vise.native.call("PLAYER::PLAYER_PED_ID", "->h")
    vise.native.call("ENTITY::SET_ENTITY_COORDS", "h,v3,b,b,b,b->", ped, 10, 20, 30, false, false, false, true)
end)

-- VISE's own natives (VISE::_...) are there offline too, so a mod using them can be tested.
vise.events.on("greeter:sign", function()
    local ok, shown = pcall(vise.native.call, "VISE::_SET_TEXT_LABEL", "u32,str->b", vise.joaat("GREETER_SIGN"), "Welcome")
    vise.log(if not ok then "sign failed: " .. tostring(shown) elseif shown then "sign shown" else "sign refused")
end)

local last_report = 0
local clock = 0
vise.on_tick(function(dt: number)
    clock += dt
    if clock - last_report >= 1 then
        last_report = clock
        local ped = vise.native.call("PLAYER::PLAYER_PED_ID", "->h")
        local alive = vise.native.call("ENTITY::DOES_ENTITY_EXIST", "h->b", ped)
        if alive then
            local x, y, z = vise.native.call("ENTITY::GET_ENTITY_COORDS", "h,b->v3", ped, true)
            vise.log(string.format("player at %.1f %.1f %.1f (greeted %d)", x, y, z, greeted))
        end
    end
end)
