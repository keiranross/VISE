#pragma once

// VISE Gun-Shop / ItemDatabase Catalog Injection subsystem (GTA VI 1.0.2.1).
//
// Manages thread-safe, owner-tagged custom shop item registrations that inject
// extra item hashes into live ITEMDATABASE collection slots (RVA 0x093F7460,
// 5 slots of stride 0xA8) without freeing or mutating the game's own heap
// buffers, overrides _ITEMDATABASE_IS_ITEM_BLOCKED for force-unlocked items,
// and records observed shop collection filters in a bounded ring buffer for
// live inspection.

#include <vise.h>

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define VISE_SHOP_CATALOG_API_VERSION 1u

typedef struct vise_shop_item_v1 {
    uint32_t size;              /* sizeof(vise_shop_item_v1) */
    uint32_t item_hash;         /* JOAAT32 item hash (must be non-zero) */
    uint32_t filter_mask_match; /* 0 = any weapon/shop collection; non-zero = required mask bits */
    int32_t  price_override;    /* -1 = keep stock price */
    uint32_t force_unlock;      /* non-zero = treat as unblocked in IS_ITEM_BLOCKED */
    uint32_t category_hash;     /* optional category JOAAT32 (0 = unspecified) */
} vise_shop_item_v1;

typedef struct vise_shop_catalog_api_v1 {
    uint32_t size;
    uint32_t version;
    void* ctx;

    vise_status_t (VISE_CALL* add_item)(
        void* ctx,
        uint64_t owner_tag,
        const vise_shop_item_v1* item);

    vise_status_t (VISE_CALL* remove_item)(
        void* ctx,
        uint64_t owner_tag,
        uint32_t item_hash);

    uint32_t (VISE_CALL* clear_owner)(
        void* ctx,
        uint64_t owner_tag);

    int32_t (VISE_CALL* is_available)(void* ctx);

    uint32_t (VISE_CALL* get_observed_count)(void* ctx);
} vise_shop_catalog_api_v1;

#ifdef __cplusplus
}
#endif

#ifdef __cplusplus

#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <mutex>
#include <vector>

namespace vise::core {

// Verified GTA VI Xbox Series 1.0.2.1 (game_scarlett_master.exe, image base 0x140000000) RVAs.
inline constexpr uint32_t kItemDbCreateCollectionImplRva    = 0x03E9F360u;
inline constexpr uint32_t kItemDbCreateCollectionHandlerRva = 0x03E8C990u;
inline constexpr uint32_t kItemDbCreateCollectionFillRva    = 0x03E9F480u;
inline constexpr uint32_t kItemDbReleaseCollectionImplRva   = 0x03E9AF30u;
inline constexpr uint32_t kItemDbCollectionSlotReaderRva    = 0x03E9BFE0u;
inline constexpr uint32_t kItemDbCollectionPoolRva          = 0x093F7460u;
inline constexpr uint32_t kItemDbIsItemBlockedHandlerRva    = 0x03E8DFD0u;
inline constexpr uint32_t kItemDbItemSetsSingletonRva       = 0x0ABB8E50u;
inline constexpr uint32_t kItemDbItemDefsSingletonRva       = 0x0ABB9AA8u;

// Verified runtime collection pool layout at kItemDbCollectionPoolRva.
inline constexpr std::size_t kItemDbCollectionSlotCount          = 5u;
inline constexpr std::size_t kItemDbCollectionSlotStride         = 0xA8u;
inline constexpr std::size_t kItemDbCollectionSlotHashesOffset   = 0x00u; // u32*
inline constexpr std::size_t kItemDbCollectionSlotCountOffset    = 0x08u; // u16
inline constexpr std::size_t kItemDbCollectionSlotCapacityOffset = 0x0Au; // u16
inline constexpr std::size_t kItemDbCollectionSlotIdOffset       = 0x78u; // i32
inline constexpr std::size_t kItemDbCollectionSlotActiveOffset   = 0x7Cu; // u8
inline constexpr std::size_t kItemDbFilterBytesSize              = 48u;

// Exact 16-byte prologues verified directly from game_scarlett_master.exe (1.0.2.1).
// RVA 0x03E9F360: push r15..rbx; sub rsp, 0x78
inline constexpr std::array<uint8_t, 16> kItemDbCreateCollectionImplPrologue = {
    0x41u, 0x57u, 0x41u, 0x56u, 0x41u, 0x55u, 0x41u, 0x54u,
    0x56u, 0x57u, 0x55u, 0x53u, 0x48u, 0x83u, 0xECu, 0x78u
};

// RVA 0x03E8C990: push rsi; push rdi; sub rsp, 0x78; cmp dword [rcx+0x10], 0; mov rsi, rcx; js +0x6B; ...
inline constexpr std::array<uint8_t, 16> kItemDbCreateCollectionHandlerPrologue = {
    0x56u, 0x57u, 0x48u, 0x83u, 0xECu, 0x78u, 0x83u, 0x79u,
    0x10u, 0x00u, 0x48u, 0x89u, 0xCEu, 0x78u, 0x6Bu, 0x48u
};

// RVA 0x03E9F480: push r15, r14, r12, rsi, rdi, rbp, rbx; sub rsp, 0xC0
inline constexpr std::array<uint8_t, 16> kItemDbCreateCollectionFillPrologue = {
    0x41u, 0x57u, 0x41u, 0x56u, 0x41u, 0x54u, 0x56u, 0x57u,
    0x55u, 0x53u, 0x48u, 0x81u, 0xECu, 0xC0u, 0x00u, 0x00u
};

// RVA 0x03E8DFD0: push rsi; push rdi; sub rsp, 0x28; cmp dword [rcx+0x10], 0; mov rsi, rcx; js +0x31; ...
inline constexpr std::array<uint8_t, 16> kItemDbIsItemBlockedHandlerPrologue = {
    0x56u, 0x57u, 0x48u, 0x83u, 0xECu, 0x28u, 0x83u, 0x79u,
    0x10u, 0x00u, 0x48u, 0x89u, 0xCEu, 0x78u, 0x31u, 0x48u
};

// RVA 0x03E9BFE0: cmp ecx, 4; ja +0x33; mov eax, ecx; imul rcx, rax, 0xA8; lea ...
inline constexpr std::array<uint8_t, 16> kItemDbCollectionSlotReaderPrologue = {
    0x83u, 0xF9u, 0x04u, 0x77u, 0x33u, 0x89u, 0xC8u, 0x48u,
    0x69u, 0xC8u, 0xA8u, 0x00u, 0x00u, 0x00u, 0x48u, 0x8Du
};

// Returns true iff `code` is non-null, `code_size >= 16`, and the leading 16 bytes
// match `expected` exactly.
bool shop_catalog_prologue_matches(const void* code,
                                   std::size_t code_size,
                                   const std::array<uint8_t, 16>& expected) noexcept;

// Convenience overload for a caller that has already verified at least 16 readable bytes.
bool shop_catalog_prologue_matches(const void* code,
                                   const std::array<uint8_t, 16>& expected) noexcept;

struct ShopItemRegistration {
    uint32_t item_hash = 0u;
    uint64_t owner_tag = 0u;
    uint32_t filter_mask_match = 0u; // 0 = any weapon/shop collection; non-zero = required bits
    int32_t price_override = -1;     // -1 = stock price
    bool force_unlock = true;
    uint32_t category_hash = 0u;
};

struct ShopSlotApplyResult {
    bool applied = false;
    uint16_t stock_count = 0u;
    uint16_t injected_count = 0u;
    uint16_t final_count = 0u;
};

struct ObservedShopCollection {
    uint64_t sequence = 0u;
    uint32_t slot_index = 0u;
    uint32_t filter_tag_mask = 0u;
    uint16_t stock_count = 0u;
    uint16_t sample_count = 0u;
    std::array<uint8_t, kItemDbFilterBytesSize> filter_bytes{};
    std::array<uint32_t, 16> sample_hashes{};
};

class ShopCatalogManager {
public:
    static constexpr std::size_t max_custom_items = 256u;
    static constexpr std::size_t max_observed_collections = 16u;
    static constexpr std::size_t max_sample_hashes = 16u;
    static constexpr std::size_t collection_slot_count = kItemDbCollectionSlotCount;

    ShopCatalogManager() noexcept;
    ~ShopCatalogManager() noexcept;

    ShopCatalogManager(const ShopCatalogManager&) = delete;
    ShopCatalogManager& operator=(const ShopCatalogManager&) = delete;

    // Registers or updates a custom shop item. Deduplicates by (owner_tag, item_hash).
    // Rejects item_hash == 0 with VISE_ERR_INVALID_ARG, and caps at max_custom_items
    // (VISE_ERR_OUT_OF_MEMORY).
    vise_status_t add_item(const ShopItemRegistration& registration) noexcept;

    // Removes a single (owner_tag, item_hash) registration.
    vise_status_t remove_item(uint64_t owner_tag, uint32_t item_hash) noexcept;

    // Removes every registration owned by `owner_tag` (used on hot-reload / unload).
    uint32_t clear_owner(uint64_t owner_tag) noexcept;

    // Clears all registrations, slot buffers, tracked slot bindings, and observations.
    // Call restore_pool() or restore_collection_slot() first if live game slots are
    // currently pointing at VISE-owned buffers.
    void clear_all() noexcept;

    // Reads [slot+0x00] (u32* hashes) and [slot+0x08] (u16 count) from `slot_base`
    // (must point to an 0xA8-byte collection slot for `slot_index` in 0..4).
    // Skips if invalid/empty or if no matching non-duplicate items exist.
    // Copies stock hashes + appends matching custom hashes into the dedicated VISE-owned
    // buffer for `slot_index` (never freeing or mutating the game's heap pointer) and
    // updates [slot+0x00] and [slot+0x08].
    ShopSlotApplyResult apply_to_collection_slot(void* slot_base,
                                                 std::size_t slot_index,
                                                 uint32_t filter_tag_mask) noexcept;

    // Restores [slot+0x00] and [slot+0x08] on `slot_base` to the original game-owned
    // pointer and stock count if `slot_base` is still pointing at VISE's slot buffer.
    // Should be called before the game refills or releases a slot, and on shutdown.
    bool restore_collection_slot(void* slot_base, std::size_t slot_index) noexcept;

    // Restores all 5 slots in a contiguous pool starting at `pool_base` (stride 0xA8).
    uint32_t restore_pool(void* pool_base) noexcept;

    // O(N) check used by _ITEMDATABASE_IS_ITEM_BLOCKED post-hook.
    bool is_force_unlocked(uint32_t item_hash) const noexcept;

    // Returns the latest non-negative price_override registered for `item_hash`, or -1.
    int32_t get_price_override(uint32_t item_hash) const noexcept;

    // Records an observed collection creation in the 16-entry ring buffer.
    void record_observed_collection(std::size_t slot_index,
                                    const uint8_t* filter_bytes_48,
                                    std::size_t filter_bytes_len,
                                    uint16_t stock_count,
                                    const uint32_t* sample_hashes,
                                    std::size_t sample_count,
                                    uint32_t filter_tag_mask = 0u) noexcept;

    // Convenience overload assuming `filter_bytes_48` points to 48 bytes when non-null.
    void record_observed_collection(std::size_t slot_index,
                                    const uint8_t* filter_bytes_48,
                                    uint16_t stock_count,
                                    const uint32_t* sample_hashes,
                                    std::size_t sample_count,
                                    uint32_t filter_tag_mask = 0u) noexcept;

    // Number of entries currently stored in the ring buffer (0..16).
    std::size_t observed_count() const noexcept;

    // Monotonic total count of recorded observations since startup / clear_all().
    uint64_t total_observed() const noexcept;

    // Reads entry `index` in chronological order (0 = oldest retained, observed_count()-1 = newest).
    bool get_observed(std::size_t index, ObservedShopCollection& out) const noexcept;

    // Reads the most recently recorded observation.
    bool get_latest_observed(ObservedShopCollection& out) const noexcept;

    std::size_t item_count() const noexcept;
    std::size_t owner_item_count(uint64_t owner_tag) const noexcept;

    void set_available(bool available) noexcept;
    bool is_available() const noexcept;

    // Returns a stable C ABI vtable bound to this ShopCatalogManager instance.
    const vise_shop_catalog_api_v1* api() noexcept;

private:
    struct SlotState {
        std::vector<uint32_t> buffer;
        void* last_slot_base = nullptr;
        uint32_t* original_ptr = nullptr;
        uint16_t original_count = 0u;
        bool patched = false;
    };

    static vise_status_t VISE_CALL api_add_item(void* ctx,
                                                uint64_t owner_tag,
                                                const vise_shop_item_v1* item) noexcept;
    static vise_status_t VISE_CALL api_remove_item(void* ctx,
                                                   uint64_t owner_tag,
                                                   uint32_t item_hash) noexcept;
    static uint32_t VISE_CALL api_clear_owner(void* ctx, uint64_t owner_tag) noexcept;
    static int32_t VISE_CALL api_is_available(void* ctx) noexcept;
    static uint32_t VISE_CALL api_get_observed_count(void* ctx) noexcept;

    mutable std::mutex mutex_;
    std::vector<ShopItemRegistration> items_;
    std::array<SlotState, collection_slot_count> slots_{};

    std::array<ObservedShopCollection, max_observed_collections> observed_{};
    std::size_t observed_head_ = 0u;
    std::size_t observed_count_ = 0u;
    uint64_t observed_sequence_ = 0u;

    std::atomic<bool> available_{false};
    vise_shop_catalog_api_v1 api_table_{};
};

} // namespace vise::core

#endif
