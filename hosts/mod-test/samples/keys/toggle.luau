--!strict
-- A small mod for the vise-mod-test samples: F9 (or Cross on a controller) turns it on and off,
-- holding E is counted, and the left stick steers.

local on = false
local held_ticks = 0

vise.on_tick(function()
    if vise.input.just_pressed("F9") or vise.input.pad_just_pressed("CROSS") then
        on = not on
        vise.log("toggle " .. (if on then "on" else "off"))
    end
    if vise.input.is_down("E") then
        held_ticks += 1
    elseif held_ticks > 0 then
        vise.log(string.format("held E for %d ticks", held_ticks))
        held_ticks = 0
    end
    if vise.input.pad_axis("LX") > 0.5 then
        vise.log("steer right")
    end
end)
