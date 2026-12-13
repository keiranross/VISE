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
