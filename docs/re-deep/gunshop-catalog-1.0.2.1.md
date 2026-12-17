# GTA VI Xbox Series `1.0.2.1` - Gun-Shop & ItemDatabase Catalog Architecture

Static reverse engineering of the GTA VI `1.0.2.1` (`game_scarlett_master.exe`, image base `0x140000000`) gun-shop and `ITEMDATABASE` catalog pipeline. All RVAs below are title-image RVAs (`VA = 0x140000000 + RVA`), verified by disassembly of the on-disk executable. No `SHOP::` namespace exists in [natives.1.0.2.1.json](../../profiles/natives.1.0.2.1.json); catalog listing, pricing, unlock checks, and UI collection filtering all route through `ITEMDATABASE`.

This reference underpins VISE's gun-shop catalog injection module (`core/include/vise/shop_catalog.hpp` / `core/src/shop_catalog.cpp`) and complements [inventory-weapons-combat-1.0.2.1.md](inventory-weapons-combat-1.0.2.1.md).

---

## 1. Runtime Singletons (Verified)

Both singleton globals reside in `.bss` (zero in the on-disk image and populated at runtime):

| Global RVA | Loaded By | Role |
| :--- | :--- | :--- |
| `0x0ABB8E50` | `0x03E9BF1B` (item sets), `0x03E9B905` (source lists) | Item-set and source-list database (shop inventory membership). |
| `0x0ABB9AA8` | `0x0190732B` (variants/prices), `0x03E9B970` / `0x03E9BA15` (shop overrides) | Per-item definition map: variants at `+0x30`, shop overrides at `+0x60`. |

These are two distinct `.bss` qwords (`0x168` bytes apart). Whether they point to the same runtime heap object has not been verified from static analysis alone.

### 1.1 Item-Set Map (`*0x0ABB8E50`)

`_ITEMDATABASE_GET_ITEM_SET_ENTRIES` (`0x03E8DA00` -> impl `0x03E9BF10`):

- `qword [obj + 0x10]`: sorted record array
- `word [obj + 0x18]`: record count
- Binary search via `0x045EBBD30` keyed by the 32-bit set hash (`edx`).
- On miss, writes a 16-byte return `{ ptr = 0, count = 0, stride = 0x18 }`.

Matched set record offsets (verified):

| Offset | Type | Meaning |
| :--- | :--- | :--- |
| `+0x08` | `qword` | Child pointer array (stride `8`) |
| `+0x10` | `u16` | Child count |
| `+0x18` | `qword` | Default entry blob (used when subset index is `0`) |
| `+0x20` | `u16` | Default entry count |

When subset index `!= 0`, each child pointer is passed to `0x0333A7E0`; on hit, the entry blob is `[child + 0x28]` and count is `u16 [child + 0x30]`. The script-facing 16-byte return is `{ qword ptr, u32 count, u32 stride = 0x18 }`.

Source lists (`_ITEMDATABASE_GET_ITEM_SOURCE_LIST`, impl `0x03E9B900`) read a second sorted map on the same singleton at `qword [obj + 0x20]` / `word [obj + 0x28]`, returning stride `8`.

### 1.2 Per-Item Map (`*0x0ABB9AA8`)

Both sub-tables use sorted `u32` item-hash keys with record stride `40` (`0x28` bytes):

- **Variant table** (helper `0x01907320`): `qword [obj + 0x30]`, `word [obj + 0x38]`. Each 40-byte record holds `u32` hash at `+0x00`, child variant array `qword [rec + 0x18]`, and count `u16 [rec + 0x20]` with variant stride `48` (`0x30` bytes).
- **Shop-override table** (`0x03E9B950` / `0x03E9B9E0`): `qword [obj + 0x60]`, `word [obj + 0x68]`. Same 40-byte record layout; override info indexes by variant and resolves shop context token `0xA931DDA3C66227DC` in a hash map (`count` at `+0x248`, buckets at `+0x250`).

### 1.3 Shop Cost & Unlock Gating

- `_ITEMDATABASE_GET_ITEM_SHOP_COST` (`0x03E8DA70` -> impl `0x01906B90`): resolves the 48-byte variant via `0x01907320`, resolves two context objects keyed by `0xA931DDA3C66227DC` and `0x15D4B7F7C0A91446`, and copies variant fields into the caller out-buffer via `0x01907000`.
- `_ITEMDATABASE_IS_ITEM_BLOCKED` (`0x03E8DFD0` -> impl `0x03E9B440`): takes a single `u32` item hash (`u32->b`) and gates item availability in shop menus.
- `MISC::_SET_ALL_SELL_SHOP_HASHES` (`0x04462030` -> impl `0x0447F080`): takes three `u32` hashes (`u32,u32,u32->`) setting the active sell-shop context triple used by price/override lookups.
- `_ITEMDATABASE_FILLOUT_UI_DATA` (`0x03E8CF70`) calls `0x01A87A70` and forces return `1`; it is not a catalog iterator.

---

## 2. Live Collection Pool (`0x093F7460`, Verified)

Shop menus filter catalog pages through `_ITEMDATABASE_CREATE_ITEM_COLLECTION` (handler `0x03E8C990` -> impl `0x03E9F360`):

1. Allocates a free slot index `0..4` via `0x03E9F430` (scanning `[slot + 0x78] == -1`).
2. Computes `slot = pool_base + slot_index * 0xA8` where `pool_base` is at RVA `0x093F7460`.
3. Writes `dword [slot + 0x78] = slot_index` and `byte [slot + 0x7C] = active_flag`.
4. Copies a 48-byte filter block (`vmovups ymm`) and a 9-byte flag tail, then invokes fill helper `0x03E9F480`, which packs the 9 flag bytes into a bitmask (`+1`, `+2`, `+4`, `+8`, `+0x10`, `+0x20`, `+0x40`, `+0x80`, `+0x100`).
5. Calls `0x03339C40` to populate the slot's `atArray<u32>` hash vector, then writes `u16 [slot + 0x08]` into the caller's `out_size` pointer (`mov dword ptr [rsi], eax` at `0x03E9F41B`).
6. Items are read back by index through slot reader `0x03E9BFE0` (`cmp ecx, 4` / `imul rcx, rax, 0xA8`).
7. `_ITEMDATABASE_RELEASE_ITEM_COLLECTION` (`0x03E8E280` -> impl `0x03E9AF30`) only writes `dword [slot + 0x78] = -1` and leaves the `atArray<u32>` buffer intact for reuse on the next create.

### Slot Layout (`stride = 0xA8`, 5 Slots `0..4`)

| Offset | Type | Field |
| :--- | :--- | :--- |
| `+0x00` | `uint32_t*` | Heap pointer to `atArray<u32>` item hash vector |
| `+0x08` | `uint16_t` | Current element count (`count`) |
| `+0x0A` | `uint16_t` | Allocated element capacity (`capacity`, checked by `0x03339C40` before RAGE realloc/free) |
| `+0x78` | `int32_t` | Slot ID (`0..4` when live, `-1` when released) |
| `+0x7C` | `uint8_t` | Active / filter flag byte |

### Safe Injection Contract

Because `0x03339C40` resets `[slot + 0x08] = 0` and may reallocate/free `[slot + 0x00]` on RAGE's heap allocator when a slot is reused:

- Never mutate or free the game's `[slot + 0x00]` pointer directly.
- On post-fill, copy stock hashes `[0..count)` plus deduplicated custom hashes into a dedicated per-slot VISE-owned `std::vector<uint32_t>` (one per slot `0..4`), save the original `(ptr, count)`, and point `[slot + 0x00]` / `[slot + 0x08]` at VISE's buffer (updating `*out_size` to match).
- Before a slot is refilled or released, and on VISE shutdown, restore `[slot + 0x00]` and `[slot + 0x08]` back to the saved game-owned pointer so RAGE's allocator never attempts to free VISE memory.
- Pair collection injection with a post-hook on `_ITEMDATABASE_IS_ITEM_BLOCKED` (`0x03E8DFD0`) returning `false` for force-unlocked custom items.
- Note: custom hashes must still resolve in the per-item map (`*0x0ABB9AA8`) for stock pricing, and in the weapon registry (`0x0A922FC0`) for equip/combat validity.

---

## 3. Verified 16-Byte Prologues (`1.0.2.1`)

Read directly from `game_scarlett_master.exe` for runtime hook integrity checks (`vise::core::shop_catalog_prologue_matches`):

| Function | RVA | Exact 16-Byte Prologue |
| :--- | :--- | :--- |
| `_ITEMDATABASE_CREATE_ITEM_COLLECTION` impl | `0x03E9F360` | `41 57 41 56 41 55 41 54 56 57 55 53 48 83 EC 78` |
| `_ITEMDATABASE_CREATE_ITEM_COLLECTION` handler | `0x03E8C990` | `56 57 48 83 EC 78 83 79 10 00 48 89 CE 78 6B 48` |
| Collection fill helper | `0x03E9F480` | `41 57 41 56 41 54 56 57 55 53 48 81 EC C0 00 00` |
| `_ITEMDATABASE_IS_ITEM_BLOCKED` handler | `0x03E8DFD0` | `56 57 48 83 EC 28 83 79 10 00 48 89 CE 78 31 48` |
| Collection slot reader | `0x03E9BFE0` | `83 F9 04 77 33 89 C8 48 69 C8 A8 00 00 00 48 8D` |

---

## 4. Verified Native Handler Index

| Native | Hash | Handler RVA | Impl RVA | Verified x64 ABI |
| :--- | :--- | :--- | :--- | :--- |
| `ITEMDATABASE::_ITEMDATABASE_CREATE_ITEM_COLLECTION` | `0x65186BF78E105866` | `0x03E8C990` | `0x03E9F360` (fill `0x03E9F480`) | `struct(48B),u64,u8,u64,i32,i32->i32` (AVX2 by-val) |
| `ITEMDATABASE::_ITEMDATABASE_RELEASE_ITEM_COLLECTION` | `0x056CC52134484912` | `0x03E8E280` | `0x03E9AF30` | `i32->b` |
| `ITEMDATABASE::_ITEMDATABASE_IS_ITEM_BLOCKED` | `0x5244C93E0454924A` | `0x03E8DFD0` | `0x03E9B440` | `u32->b` |
| `ITEMDATABASE::_ITEMDATABASE_IS_KEY_VALID` | `0x77CCC02E92A2AE4E` | `0x03E8E030` | `0x020A0480` | `u32,u32->b` |
| `ITEMDATABASE::_ITEMDATABASE_IS_AWARD_DISABLED` | `0x3E2BAA92DAD86190` | `0x03E8DDF0` | `0x020A04C0` | `u32,u32->b` |
| `ITEMDATABASE::_ITEMDATABASE_IS_INTRINSIC_ITEM` | `0x5F9C66A1CC80771C` | `0x03E8DF70` | `0x03E9B470` | `u32,u32->b` |
| `ITEMDATABASE::_ITEMDATABASE_GET_ITEM_SET_ENTRIES` | `0x5A40EA054C33F259` | `0x03E8DA00` | `0x03E9BF10` | `u32,u32,i32->h` (16B `{ptr,count,stride=0x18}`) |
| `ITEMDATABASE::_ITEMDATABASE_GET_ITEM_SHOP_COST` | `0xD69755B93B2427DE` | `0x03E8DA70` | `0x01906B90` | `u32,u32,u64,u32,u32,u32->b` |
| `ITEMDATABASE::_ITEMDATABASE_GET_ITEM_SHOP_OVERRIDES_COUNT` | `0x007D089A5F4A8CBA` | `0x03E8DBA0` | `0x03E9B950` | `u32,u32->i32` |
| `ITEMDATABASE::_ITEMDATABASE_GET_ITEM_SHOP_OVERRIDE_INFO` | `0xF1F90ECDD790EABF` | `0x03E8DB40` | `0x03E9B9E0` | `u32,u32,u64->b` |
| `ITEMDATABASE::_ITEMDATABASE_GET_ITEM_SOURCE_LIST` | `0x8BFBFDE2CEE11699` | `0x03E8DC00` | `0x03E9B900` | `u32,u32->h` |
| `ITEMDATABASE::_ITEMDATABASE_GET_ACQUIRE_COSTS_COUNT` | `0x6D2FBEBBFE02252C` | `0x03E8D040` | `0x020A0680` | `u32,u32->i32` |
| `ITEMDATABASE::_ITEMDATABASE_DOES_ITEM_HAVE_TAG` | `0xA52A97A900A04A9F` | `0x03E8CA90` | `0x03E9F290` | `u32,u32,u32->b` |
| `ITEMDATABASE::_ITEMDATABASE_GET_ITEM_PATHSET` | `0xCEE738C70BBAD317` | `0x03E8D6A0` | `0x0138C560` | `u32,u32,u32->i32` |
| `ITEMDATABASE::_GET_ITEM_CATEGORY` | `0x84DF289BC5755C43` | `0x04A83C50` | `0x05E8C010` | `u32->i32` |
| `MISC::_SET_ALL_SELL_SHOP_HASHES` | `0x68679A54F36E038F` | `0x04462030` | `0x0447F080` | `u32,u32,u32->` |
| `MISC::_ON_SHOP_MENU_TOGGLED` | `0x1AA4540B8F029320` | `0x03E8E790` | `0x03E9A4C0` | `b->` |

---

## 5. Open Questions / Unverified Hypotheses

- Exact field layout of each 24-byte (`0x18`) row returned by `_ITEMDATABASE_GET_ITEM_SET_ENTRIES`.
- Which field inside the 48-byte item variant struct carries the cash price amount (requires live memory capture when opening a gun shop).
- Whether `*0x0ABB8E50` and `*0x0ABB9AA8` alias the same heap instance at runtime.
- Exact content hashes for individual gun-shop item sets and filter bytes (captured live via `ShopCatalogManager::record_observed_collection` when any gun shop opens).
- Bit layout of award unlock flags returned by `_ITEMDATABASE_FILLOUT_AWARD_UNLOCK_FLAG`.
