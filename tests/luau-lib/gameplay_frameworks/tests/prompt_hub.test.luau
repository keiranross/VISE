--!strict
local T = require("vise_test")
local PromptHub = require("prompt_hub")

T.test("prompt_hub registers, prioritizes, updates, and unregisters prompts", function()
    PromptHub.clear()
    T.equal(PromptHub.count(), 0)
    PromptHub.set_group_limit("interact", 1)
    local shown_text = ""
    PromptHub.hooks.prompt_at = function(_x, _y, _z, text)
        shown_text = text
        return 1, nil
    end
    PromptHub.hooks.prompt_exists = function() return true end
    PromptHub.hooks.prompt_pressed = function() return false end
    PromptHub.hooks.prompt_remove = function() return true, nil end

    local p1 = PromptHub.register({
        id = "low",
        group = "interact",
        text = "Low",
        priority = 1,
        pos = { 0, 0, 0 },
    })
    local p2 = PromptHub.register({
        id = "high",
        group = "interact",
        text = "High",
        priority = 10,
        pos = { 1, 0, 0 },
    })
    T.equal(PromptHub.count(), 2)
    p1:set_text("Low Updated")
    p2:set_priority(20)
    p2:set_enabled(true)
    PromptHub.tick(0.05)

    local active = PromptHub.active_ids("interact")
    T.equal(#active, 1)
    T.equal(active[1], "high")
    T.equal(shown_text, "High")

    p2:set_enabled(false)
    PromptHub.tick(0.05)
    active = PromptHub.active_ids("interact")
    T.equal(#active, 1)
    T.equal(active[1], "low")
    T.equal(shown_text, "Low Updated")

    p1:remove()
    PromptHub.unregister("high")
    T.equal(PromptHub.count(), 0)
    PromptHub.clear()
    PromptHub.hooks.prompt_at = nil
    PromptHub.hooks.prompt_exists = nil
    PromptHub.hooks.prompt_pressed = nil
    PromptHub.hooks.prompt_remove = nil
end)
