#include "hot_state.hpp"

#include <cstdio>
#include <cstring>

#include <lua.h>
#include <lualib.h>

namespace vise::luau {
namespace {

constexpr std::size_t entry_bytes = 32u;
constexpr std::size_t max_key_in_path = 48u;

bool is_identifier(const char* text, std::size_t len)
{
    if (len == 0)
        return false;
    for (std::size_t i = 0; i < len; ++i) {
        const char c = text[i];
        const bool alpha = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_';
        if (!alpha && !(i > 0 && c >= '0' && c <= '9'))
            return false;
    }
    return true;
}

// Appends how the key at `idx` reads in Luau: `.name`, `[3]`, `["two words"]`, `[true]`.
void append_key(lua_State* vm, int idx, std::string& path)
{
    switch (lua_type(vm, idx)) {
    case LUA_TSTRING: {
        std::size_t len = 0;
        const char* text = lua_tolstring(vm, idx, &len);
        if (is_identifier(text, len) && len <= max_key_in_path) {
            path += '.';
            path.append(text, len);
        } else {
            path += "[\"";
            path.append(text, len < max_key_in_path ? len : max_key_in_path);
            path += len > max_key_in_path ? "...\"]" : "\"]";
        }
        return;
    }
    case LUA_TNUMBER: {
        char buf[40];
        std::snprintf(buf, sizeof(buf), "[%.17g]", lua_tonumber(vm, idx));
        path += buf;
        return;
    }
    case LUA_TBOOLEAN:
        path += lua_toboolean(vm, idx) ? "[true]" : "[false]";
        return;
    default:
        path += '[';
        path += lua_typename(vm, lua_type(vm, idx));
        path += " key]";
        return;
    }
}

} // namespace

bool HotState::add_bytes(std::size_t count, const std::string& path, std::string& error)
{
    if (count > max_hot_state_bytes - bytes_) {
        error = "kept state is over " + std::to_string(max_hot_state_bytes / (1024u * 1024u)) +
                " MiB (at " + path + ")";
        return false;
    }
    bytes_ += count;
    return true;
}

bool HotState::capture(lua_State* vm, int idx, std::string& error)
{
    tables_.clear();
    blobs_.clear();
    seen_.clear();
    bytes_ = 0;
    values_ = 0;
    std::string path = "state";
    const bool ok = copy(vm, idx, root_, 0u, path, error);
    seen_.clear();
    if (!ok) {
        tables_.clear();
        blobs_.clear();
        root_ = Value{};
    }
    return ok;
}

bool HotState::copy(lua_State* vm, int idx, Value& out, std::size_t depth, std::string& path,
                    std::string& error)
{
    if (++values_ > max_hot_state_values) {
        error = "kept state has more than " + std::to_string(max_hot_state_values) +
                " values (at " + path + ")";
        return false;
    }
    idx = lua_absindex(vm, idx);
    const int type = lua_type(vm, idx);
    switch (type) {
    case LUA_TNIL:
        out.kind = Kind::nil;
        return true;
    case LUA_TBOOLEAN:
        out.kind = Kind::boolean;
        out.boolean = lua_toboolean(vm, idx) != 0;
        return true;
    case LUA_TNUMBER:
        out.kind = Kind::number;
        out.number = lua_tonumber(vm, idx);
        return true;
    case LUA_TSTRING:
    case LUA_TBUFFER: {
        std::size_t len = 0;
        const void* data = type == LUA_TSTRING ? static_cast<const void*>(lua_tolstring(vm, idx, &len))
                                               : lua_tobuffer(vm, idx, &len);
        if (!add_bytes(len, path, error))
            return false;
        out.kind = type == LUA_TSTRING ? Kind::string : Kind::buffer;
        out.index = static_cast<std::uint32_t>(blobs_.size());
        blobs_.emplace_back(static_cast<const char*>(data), len);
        return true;
    }
    case LUA_TTABLE: {
        out.kind = Kind::table;
        const auto [it, inserted] =
            seen_.try_emplace(lua_topointer(vm, idx), static_cast<std::uint32_t>(tables_.size()));
        out.index = it->second;
        if (!inserted)
            return true;
        if (depth >= max_hot_state_depth) {
            error = "kept state nests tables more than " + std::to_string(max_hot_state_depth) +
                    " deep (at " + path + ")";
            return false;
        }
        const std::uint32_t id = out.index;
        tables_.emplace_back();
        luaL_checkstack(vm, 3, "hot state");
        lua_pushnil(vm);
        while (lua_next(vm, idx) != 0) {
            const std::size_t path_length = path.size();
            append_key(vm, -2, path);
            Value key;
            Value value;
            const bool ok = add_bytes(entry_bytes, path, error) &&
                            copy(vm, -2, key, depth + 1u, path, error) &&
                            copy(vm, -1, value, depth + 1u, path, error);
            path.resize(path_length);
            lua_pop(vm, 1);
            if (!ok) {
                lua_pop(vm, 1);
                return false;
            }
            tables_[id].entries.emplace_back(key, value);
        }
        return true;
    }
    default:
        error = std::string("cannot keep a ") + lua_typename(vm, type) + " (at " + path +
                "); keep only nil, booleans, numbers, strings, buffers and tables of them";
        return false;
    }
}

void HotState::push_value(lua_State* vm, const Value& value, int all) const
{
    switch (value.kind) {
    case Kind::nil:
        lua_pushnil(vm);
        return;
    case Kind::boolean:
        lua_pushboolean(vm, value.boolean ? 1 : 0);
        return;
    case Kind::number:
        lua_pushnumber(vm, value.number);
        return;
    case Kind::string: {
        const auto& blob = blobs_[value.index];
        lua_pushlstring(vm, blob.data(), blob.size());
        return;
    }
    case Kind::buffer: {
        const auto& blob = blobs_[value.index];
        void* data = lua_newbuffer(vm, blob.size());
        if (!blob.empty())
            std::memcpy(data, blob.data(), blob.size());
        return;
    }
    case Kind::table:
        lua_rawgeti(vm, all, static_cast<int>(value.index) + 1);
        return;
    }
}

void HotState::push(lua_State* vm) const
{
    luaL_checkstack(vm, 4, "hot state");
    lua_createtable(vm, static_cast<int>(tables_.size()), 0);
    const int all = lua_gettop(vm);
    for (std::size_t i = 0; i < tables_.size(); ++i) {
        lua_createtable(vm, 0, static_cast<int>(tables_[i].entries.size()));
        lua_rawseti(vm, all, static_cast<int>(i) + 1);
    }
    for (std::size_t i = 0; i < tables_.size(); ++i) {
        lua_rawgeti(vm, all, static_cast<int>(i) + 1);
        for (const auto& [key, value] : tables_[i].entries) {
            push_value(vm, key, all);
            push_value(vm, value, all);
            lua_rawset(vm, -3);
        }
        lua_pop(vm, 1);
    }
    push_value(vm, root_, all);
    lua_remove(vm, all);
}

} // namespace vise::luau
