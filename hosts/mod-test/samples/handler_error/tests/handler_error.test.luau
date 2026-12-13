local T = require("vise_test")

-- A handler in the test file that fails: the tests after it must still run.
vise.events.on("handler_error.boom", function()
    error("boom")
end)

T.test("sets off the failing handler", function()
    vise.events.emit("handler_error.boom", true)
end)

T.test("still runs afterwards", function()
    T.wait(10)
end)
