-- VISE Example: Custom Gun-Shop Weapon Injection (`scripts/examples/custom_gunshop_demo.luau`)
-- Registers a weapon into live gun-shop ITEMDATABASE collections with automatic
-- owner-scoped cleanup when the script is hot-reloaded or unloaded.

local Shop = require("shop")

local WEAPON_NAME = "WEAPON_PISTOL"

local ok, result = Shop.add_item(WEAPON_NAME, {
    filter_mask_match = 0, -- 0 = inject into any gun-shop collection
    price_override = -1,   -- -1 = keep stock ItemDatabase price
    force_unlock = true,   -- override _ITEMDATABASE_IS_ITEM_BLOCKED
})

if ok then
    vise.log(string.format("custom_gunshop_demo: registered %s (0x%08X) in shop catalog", WEAPON_NAME, result :: number))
else
    vise.log("custom_gunshop_demo: catalog hook inactive (" .. tostring(result) .. "); running native queries only")
end

-- Automatic cleanup on hot-reload, removal, or shutdown.
vise.on_unload(function(reason)
    local removed = Shop.clear()
    vise.log(string.format("custom_gunshop_demo: cleaned %d item(s) on %s", removed, reason))
end)

local logged_probe = false
vise.on_tick(function(_dt)
    if logged_probe or not vise.native.available() then
        return
    end
    logged_probe = true
    local blocked = Shop.is_item_blocked(WEAPON_NAME)
    local overrides = Shop.shop_overrides_count(WEAPON_NAME)
    vise.log(string.format(
        "custom_gunshop_demo: %s blocked=%s overrides=%s observed_collections=%d",
        WEAPON_NAME,
        tostring(blocked),
        tostring(overrides),
        Shop.observed_count()
    ))
end)
