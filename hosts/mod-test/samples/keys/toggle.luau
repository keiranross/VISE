--!strict
-- A small mod for the vise-mod-test samples: F9 turns it on and off, and holding E is counted.

local on = false
local held_ticks = 0

vise.on_tick(function()
    if vise.input.just_pressed("F9") then
        on = not on
        vise.log("toggle " .. (if on then "on" else "off"))
    end
    if vise.input.is_down("E") then
        held_ticks += 1
    elseif held_ticks > 0 then
        vise.log(string.format("held E for %d ticks", held_ticks))
        held_ticks = 0
    end
end)
