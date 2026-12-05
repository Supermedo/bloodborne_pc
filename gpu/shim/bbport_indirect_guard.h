// bbport: the limits of the check before indirect dispatches (vk_indirect_guard.cpp and
// host_shaders/indirect_dispatch_guard.comp, which applies the same rule on the GPU).
#pragma once
#include <algorithm>
#include <bit>
#include <cstdint>
#include <cstdlib>

namespace BbIndirectGuard {

/// Groups in all that an indirect dispatch may have. The game's own stay far below (a particle
/// pass runs a few hundred to a few thousand); the nonsense counts that hung the GPU were 1.2
/// and 3.8 billion. A million groups of 64 threads still finish in milliseconds.
inline constexpr std::uint32_t DefaultTotal = 1u << 20;

struct Limits {
    std::uint32_t x, y, z; ///< groups per dimension: more is not allowed in Vulkan
    std::uint32_t total;   ///< groups in all; 0: the check is off
};

/// The limits for a device's maximum group counts. BB_INDIRECT_GROUP_LIMIT sets the total
/// (0 turns the check off).
inline Limits MakeLimits(const std::uint32_t device_max[3], const char* env) {
    std::uint32_t total = DefaultTotal;
    if (env && *env) {
        char* end = nullptr;
        const unsigned long long value = std::strtoull(env, &end, 10);
        if (end != env) {
            total = static_cast<std::uint32_t>(std::min<unsigned long long>(value, 0xFFFFFFFFu));
        }
    }
    return {device_max[0], device_max[1], device_max[2], total};
}

/// Whether a dispatch of x * y * z groups runs as it is (the shader's rule, for the tests).
constexpr bool Fits(std::uint32_t x, std::uint32_t y, std::uint32_t z, const Limits& limits) {
    if (x > limits.x || y > limits.y || z > limits.z) {
        return false;
    }
    if (x == 0 || y == 0 || z == 0) {
        return true;
    }
    return std::uint64_t{x} * y * z <= limits.total;
}

/// Whether the report numbered `count` (from 1) goes to the log: the first eight, then at powers
/// of two, so a run where it keeps happening writes a few dozen lines at most.
constexpr bool ShouldReport(std::uint64_t count) {
    return count <= 8 || std::has_single_bit(count);
}

} // namespace BbIndirectGuard
