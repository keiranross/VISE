--!strict
-- A mod with a bug for the vise-mod-test samples: it counts one too few, and breaks on "boom".

local count = 0

vise.events.on("counter:add", function()
    if count < 1 then
        count += 1
    end
    vise.log("count " .. count)
end)

vise.events.on("counter:boom", function()
    local missing: any = nil
    vise.log(missing.field)
end)
