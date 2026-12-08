// SPDX-FileCopyrightText: Copyright 2026 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#include "bbport_toggles.h"
#include <algorithm>
#include <chrono>
#include <bit>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#include "common/alignment.h"
#include "common/assert.h"
#include "common/types.h"
#include "core/devtools/widget/gpu_memory.h"
#include "video_core/renderer_vulkan/vk_instance.h"
#include "video_core/renderer_vulkan/vk_scheduler.h"
#include "video_core/renderer_vulkan/vk_staging_buffer_pool.h"

#include <vk_mem_alloc.h>

namespace Vulkan {

using VideoCore::MemoryType;

namespace {

// bbport: staging memory is populated (allocated and cleared) by the kernel on first CPU access,
// ~2 ms per 16 MiB block. Streaming bursts a few seconds apart re-created the blocks trimmed
// in between and copies into them ran at 0.3 GB/s (stutter). Blocks now live 30 s idle, the
// upload ring keeps BB_STAGING_KEEP_MB (512) and is populated at startup.
constexpr u64 RING_IDLE_FRAMES = 3000;
constexpr u64 VRAM_RING_IDLE_FRAMES = 600; ///< bbport: a few seconds
constexpr u64 LARGE_IDLE_FRAMES = 3000;
constexpr u64 PREWARM_BLOCKS = 8;
constexpr u64 LARGE_MIN_GRANULARITY = 64_KB;
constexpr u64 BLOCK_SIZE = 16_MB;

// bbport: the largest device-local and host heaps and whether the card is a discrete one.
struct HeapSizes {
    u64 vram = 0;
    u64 host = 0;
    bool discrete = false;
};

HeapSizes FindHeapSizes(const Instance& instance) {
    HeapSizes sizes{};
    const VkPhysicalDeviceMemoryProperties* props = nullptr;
    vmaGetMemoryProperties(instance.GetAllocator(), &props);
    for (u32 i = 0; i < props->memoryHeapCount; ++i) {
        const VkMemoryHeap& heap = props->memoryHeaps[i];
        u64& size = heap.flags & VK_MEMORY_HEAP_DEVICE_LOCAL_BIT ? sizes.vram : sizes.host;
        size = std::max<u64>(size, heap.size);
    }
    const VkPhysicalDeviceProperties* device = nullptr;
    vmaGetPhysicalDeviceProperties(instance.GetAllocator(), &device);
    sizes.discrete = device->deviceType == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU;
    return sizes;
}

u64 RoundAllocationSize(u64 size) {
    const u64 step = std::max(std::bit_floor(size) / 4, LARGE_MIN_GRANULARITY);
    return Common::AlignUp(size, step);
}

} // Anonymous namespace

StagingBufferPool::StagingBufferPool(const Instance& instance_, Scheduler& scheduler_)
    : instance{instance_}, scheduler{scheduler_} {
    const char* env = std::getenv("BB_STAGING_KEEP_MB");
    keep_blocks = (env ? std::strtoull(env, nullptr, 10) : 512) * 1_MB / BLOCK_SIZE;
    // bbport: the VRAM ring (scratch for detiling and copies) keeps 512 MiB on discrete cards
    // with video memory to spare (256 MiB from 7 GiB), made at startup: blocks made while the
    // game runs wait for the driver, 5-12 ms per 16 MiB block on the owner's PC (RTX 5080,
    // 2026-12-07), 31-36 ms of single frames after an area load and of a frame mid-play after
    // the ring had shrunk while idle. Small GPUs (integrated, or under 7 GiB: Instance::IsSmallGpu)
    // keep the earlier rings: 32 MiB kept and made when needed, blocks freed after 600 frames
    // unused, 128 MiB of upload ring at startup.
    const HeapSizes heaps = FindHeapSizes(instance);
    const bool small_gpu = instance.IsSmallGpu();
    const u64 vram_default_mb = small_gpu ? 32 : heaps.vram >= 12_GB ? 512 : 256;
    const char* vram_env = std::getenv("BB_STAGING_KEEP_VRAM_MB");
    keep_vram_blocks =
        (vram_env ? std::strtoull(vram_env, nullptr, 10) : vram_default_mb) * 1_MB / BLOCK_SIZE;
    // bbport: and its other blocks stay until unused for 30 s (BB_STAGING_VRAM_IDLE_S), not 600
    // frames: at 200 FPS that was 3 s, and each texture burst while walking through an area
    // allocated its scratch again (owner save, Cathedral Ward: 176 MiB in 11 blocks, 5.5 ms on
    // the GPU thread; 448 MiB, 16 ms at an area load).
    if (small_gpu) {
        vram_idle = std::chrono::seconds{0};
    }
    if (const char* idle_env = std::getenv("BB_STAGING_VRAM_IDLE_S")) {
        vram_idle = std::chrono::seconds{std::strtoull(idle_env, nullptr, 10)};
    }
    // bbport: with 8 GiB of host heap or more (16 GB of RAM) the whole kept upload ring is made
    // and populated at startup (host blocks made mid-play cost the owner's PC 12 ms per 96 MiB).
    const u64 host_blocks =
        !small_gpu && heaps.host >= 8_GB ? std::max(keep_blocks, PREWARM_BLOCKS) : PREWARM_BLOCKS;
    Ring& ring = rings[u32(MemoryType::HostUncached)];
    for (u64 i = 0; i < host_blocks; ++i) {
        auto& block = ring.blocks.emplace_back(Block{
            .buffer = std::make_unique<VideoCore::StreamBuffer>(
                instance, scheduler, MemoryType::HostUncached, BLOCK_SIZE),
            .last_used_frame = frame,
        });
        if (!block.buffer->mapped_data.empty()) {
            std::memset(block.buffer->mapped_data.data(), 0, block.buffer->mapped_data.size());
        }
    }
    Ring& vram_ring = rings[u32(MemoryType::DeviceLocal)];
    const u64 vram_blocks = small_gpu ? 0 : keep_vram_blocks;
    for (u64 i = 0; i < vram_blocks; ++i) {
        vram_ring.blocks.emplace_back(Block{
            .buffer = std::make_unique<VideoCore::StreamBuffer>(
                instance, scheduler, MemoryType::DeviceLocal, BLOCK_SIZE),
            .last_used_frame = frame,
        });
    }
    std::printf("Staging: %llu MiB upload ring and %llu MiB VRAM ring made at startup "
                "(BB_STAGING_KEEP_MB, BB_STAGING_KEEP_VRAM_MB)\n",
                (unsigned long long)(host_blocks * BLOCK_SIZE >> 20),
                (unsigned long long)(vram_blocks * BLOCK_SIZE >> 20));
}

StagingBufferPool::~StagingBufferPool() = default;

StagingBufferRef StagingBufferPool::Request(u64 size, MemoryType type, u64 alignment,
                                            bool deferred) {
    Ring& ring = rings[u32(type)];
    if (deferred || size > BLOCK_SIZE) {
        return RequestLarge(size, type, deferred);
    }
    return RequestFromRing(ring, size, alignment, type);
}

StagingBufferRef StagingBufferPool::RequestFromRing(Ring& ring, u64 size, u64 alignment,
                                                    MemoryType type) {
    Block* best{};
    u64 best_offset{};
    // bbport: the VRAM ring fills its first blocks first, so the ones a burst of uploads added
    // fall idle and are trimmed; going round from the current block kept every block in use.
    const size_t start = type == MemoryType::DeviceLocal ? 0 : ring.current;
    for (size_t i = 0; i < ring.blocks.size(); ++i) {
        const size_t index = (start + i) % ring.blocks.size();
        Block* block = &ring.blocks[index];
        if (const auto offset = block->buffer->Reserve(size, alignment, false)) {
            ring.current = index;
            best = block;
            best_offset = *offset;
            break;
        }
    }

    if (!best) {
        best = &ring.blocks.emplace_back(Block{
            .buffer =
                std::make_unique<VideoCore::StreamBuffer>(instance, scheduler, type, BLOCK_SIZE),
            .last_used_frame = frame,
        });
        ring.current = ring.blocks.size() - 1;
        best_offset = *best->buffer->Reserve(size, alignment, false);
    }

    auto& buffer = *best->buffer;
    best->last_used_frame = frame;

    StagingBufferRef ref{
        .buffer = &buffer,
        .offset = best_offset,
        .size = size,
        .type = type,
    };
    if (!buffer.mapped_data.empty()) {
        ref.mapped = buffer.mapped_data.data() + best_offset;
    }
    return ref;
}

StagingBufferRef StagingBufferPool::RequestLarge(u64 size, MemoryType type, bool deferred) {
    auto& cache = large_caches[u32(type)];
    const u64 max_size = std::max(size + size / 4, RoundAllocationSize(size));

    LargeBuffer* best{};
    for (LargeBuffer& entry : cache) {
        const u64 entry_size = entry.buffer->SizeBytes();
        if (entry.held || entry_size < size || entry_size > max_size ||
            !scheduler.IsFree(entry.tick)) {
            continue;
        }
        if (!best || entry_size < best->buffer->SizeBytes()) {
            best = &entry;
        }
    }

    if (!best) {
        best = &cache.emplace_back(LargeBuffer{
            .buffer = std::make_unique<VideoCore::Buffer>(instance, 0, RoundAllocationSize(size),
                                                          type, "StagingBufferPool:Dedicated"),
            .tick = 0,
            .last_used_frame = frame,
            .held = false,
        });
    }

    best->tick = scheduler.CurrentTick();
    best->last_used_frame = frame;
    best->held = deferred;

    VideoCore::Buffer& buffer = *best->buffer;
    StagingBufferRef ref{
        .buffer = &buffer,
        .offset = 0,
        .size = size,
        .type = type,
    };
    if (!buffer.mapped_data.empty()) {
        ref.mapped = buffer.mapped_data.data();
    }
    return ref;
}

void StagingBufferPool::FreeDeferred(const StagingBufferRef& ref) {
    auto& cache = large_caches[u32(ref.type)];
    const auto it = std::ranges::find_if(
        cache, [&](const LargeBuffer& entry) { return entry.buffer.get() == ref.buffer; });
    ASSERT_MSG(it != cache.end() && it->held, "FreeDeferred on an allocation that is not held");
    it->held = false;
    it->tick = scheduler.CurrentTick();
    it->last_used_frame = frame;
}

void StagingBufferPool::TickFrame() {
    ++frame;
    const auto now = std::chrono::steady_clock::now();
    if (frame_marks.empty() || now - frame_marks.back().second >= std::chrono::seconds{1}) {
        frame_marks.emplace_back(frame, now);
    }
    while (frame_marks.size() > 1 && now - frame_marks[1].second >= vram_idle) {
        frame_marks.pop_front();
    }
    // The frames since the oldest mark that is vram_idle old; none yet: nothing is idle enough.
    const u64 vram_idle_frames =
        now - frame_marks.front().second >= vram_idle
            ? std::max<u64>(VRAM_RING_IDLE_FRAMES, frame - frame_marks.front().first)
            : ~u64{0};
    for (u32 type = 0; type < rings.size(); ++type) {
        const bool vram = type == u32(MemoryType::DeviceLocal);
        TrimRing(rings[type], vram ? keep_vram_blocks : keep_blocks,
                 vram ? vram_idle_frames : RING_IDLE_FRAMES);
    }
    for (auto& cache : large_caches) {
        TrimLarge(cache);
    }
    PublishStats();
}

void StagingBufferPool::TrimRing(Ring& ring, u64 keep, u64 idle_frames) {
    auto& blocks = ring.blocks;
    for (size_t i = blocks.size(); i-- > 0;) {
        const Block& block = blocks[i];
        if (blocks.size() <= keep || frame - block.last_used_frame < idle_frames ||
            !scheduler.IsFree(block.buffer->LastTick())) {
            continue;
        }
        blocks.erase(blocks.begin() + i);
        if (i < ring.current) {
            --ring.current;
        } else if (i == ring.current) {
            ring.current = 0;
        }
    }
    if (ring.current >= blocks.size()) {
        ring.current = 0;
    }
}

void StagingBufferPool::TrimLarge(std::vector<LargeBuffer>& cache) {
    std::erase_if(cache, [this](const LargeBuffer& entry) {
        return !entry.held && frame - entry.last_used_frame >= LARGE_IDLE_FRAMES &&
               scheduler.IsFree(entry.tick);
    });
}

void StagingBufferPool::PublishStats() const {
    using namespace Core::Devtools::Widget;
    // bbport: BB_FRAME_STATS=1 prints, every 300 frames, what the staging pool holds and each
    // memory heap's use: host staging lives in system memory (GTT on a discrete card), next to
    // the guest's own memory on PCs with 8 GB or less.
    if (BbStats::enabled && frame % 300 == 0) {
        u64 ring_bytes[NUM_TYPES]{}, large_bytes[NUM_TYPES]{};
        for (size_t i = 0; i < NUM_TYPES; ++i) {
            for (const Block& block : rings[i].blocks) {
                ring_bytes[i] += block.buffer->SizeBytes();
            }
            for (const LargeBuffer& entry : large_caches[i]) {
                large_bytes[i] += entry.buffer->SizeBytes();
            }
        }
        const VkPhysicalDeviceMemoryProperties* props = nullptr;
        vmaGetMemoryProperties(instance.GetAllocator(), &props);
        VmaBudget budgets[VK_MAX_MEMORY_HEAPS]{};
        vmaGetHeapBudgets(instance.GetAllocator(), budgets);
        char heaps[512]{};
        size_t used = 0;
        for (u32 i = 0; i < props->memoryHeapCount && used < sizeof(heaps); ++i) {
            const int n = std::snprintf(
                heaps + used, sizeof(heaps) - used,
                "; heap %u%s: used %llu MiB (%llu MiB in allocator blocks) of %llu MiB", i,
                props->memoryHeaps[i].flags & VK_MEMORY_HEAP_DEVICE_LOCAL_BIT ? " (device-local)"
                                                                               : "",
                (unsigned long long)(budgets[i].usage >> 20),
                (unsigned long long)(budgets[i].statistics.blockBytes >> 20),
                (unsigned long long)(props->memoryHeaps[i].size >> 20));
            used += n > 0 ? size_t(n) : 0;
        }
        const auto mib = [](u64 bytes) { return (unsigned long long)(bytes >> 20); };
        std::printf("Staging: host ring %llu MiB, host large %llu MiB, cached %llu MiB, VRAM ring "
                    "%llu MiB, VRAM large %llu MiB%s\n",
                    mib(ring_bytes[u32(MemoryType::HostUncached)]),
                    mib(large_bytes[u32(MemoryType::HostUncached)]),
                    mib(ring_bytes[u32(MemoryType::HostCached)] +
                        large_bytes[u32(MemoryType::HostCached)]),
                    mib(ring_bytes[u32(MemoryType::DeviceLocal)]),
                    mib(large_bytes[u32(MemoryType::DeviceLocal)]), heaps);
    }
    if (!GpuMemoryViewer::IsEnabled()) {
        return;
    }
    static constexpr std::array<const char*, NUM_TYPES> names = {"DeviceLocal", "HostUncached",
                                                                 "HostCached"};
    GpuMemoryGroup group{.name = "Staging"};
    for (size_t i = 0; i < NUM_TYPES; ++i) {
        u64 bytes = 0;
        for (const Block& block : rings[i].blocks) {
            bytes += block.buffer->SizeBytes();
        }
        for (const LargeBuffer& entry : large_caches[i]) {
            bytes += entry.buffer->SizeBytes();
        }
        if (bytes != 0) {
            group.rows.push_back({.name = names[i], .bytes = bytes});
        }
    }
    GpuMemoryViewer::Publish(std::move(group));
}

} // namespace Vulkan
