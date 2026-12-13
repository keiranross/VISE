--!strict
local T = require("vise_test")

T.test("counts once", function()
    vise.events.emit("counter:add")
    T.logged("count 1")
end)

T.test("counts twice", function()
    vise.events.emit("counter:add")
    T.logged("count 2")
end)

T.test("fakes only known natives", function()
    T.fake("NOT_A::REAL_NATIVE", "b", true)
end)

T.test("a script error fails the file", function()
    vise.events.emit("counter:boom")
end)

T.test("a NaN is not near anything", function()
    T.near(0 / 0, 1)
end)

T.test("tables that differ", function()
    T.equal({ 1, 2, { x = 3 } }, { 1, 2, { x = 4 } })
end)

T.test("raises a table", function()
    error({ code = 7 })
end)

T.test("same name", function() end)
T.test("same name", function() end)
