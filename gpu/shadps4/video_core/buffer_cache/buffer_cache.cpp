// SPDX-FileCopyrightText: Copyright 2024 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#include <chrono>
#include <array>
#include <map>
#include <unordered_map>
#include <algorithm>
#include <bit>
#include <cstdlib>
#include <functional>
#include <magic_enum/magic_enum.hpp>
#include "bbport_copy.h"
#include "bbport_toggles.h"
#include "common/alignment.h"
#include "core/memory.h"
#include "video_core/amdgpu/liverpool.h"
#include "video_core/buffer_cache/buffer.h"
#include "video_core/buffer_cache/buffer_cache.h"
#include "video_core/buffer_cache/memory_tracker.h"
#include "video_core/renderer_vulkan/vk_graphics_pipeline.h"
#include "video_core/renderer_vulkan/vk_instance.h"
#include "video_core/renderer_vulkan/vk_runtime.h"
#include "video_core/renderer_vulkan/vk_scheduler.h"
#include "video_core/texture_cache/texture_cache.h"

#include <vk_mem_alloc.h>

namespace VideoCore {

static constexpr size_t GDS_BUFFER_SIZE = 64_KB;
static constexpr size_t NULL_INDEX_BUFFER_SIZE = 16;
static constexpr size_t STREAM_BUFFER_SIZE = 128_MB;
// bbport: game memory backing comes from slabs of this size; its use is tracked per 2 MiB chunk.
static constexpr u64 SLAB_SIZE = 32_MB;
static constexpr u64 CHUNK_BITS = 21;
static constexpr u64 CHUNK_SIZE = u64{1} << CHUNK_BITS;
// BB_ARENA_DEBUG=1: every release, unbind and freed slab in the log.
static const bool arena_debug = [] {
    const char* env = std::getenv("BB_ARENA_DEBUG");
    return env && env[0] == '1';
}();

static constexpr auto ARENA_USAGE =
    vk::BufferUsageFlagBits::eTransferSrc | vk::BufferUsageFlagBits::eTransferDst |
    vk::BufferUsageFlagBits::eUniformBuffer | vk::BufferUsageFlagBits::eStorageBuffer |
    vk::BufferUsageFlagBits::eIndexBuffer | vk::BufferUsageFlagBits::eVertexBuffer |
    vk::BufferUsageFlagBits::eIndirectBuffer | vk::BufferUsageFlagBits::eShaderDeviceAddress;

std::optional<u32> FindMemoryType(const vk::PhysicalDeviceMemoryProperties& properties,
                                  vk::MemoryPropertyFlags wanted, u32 memory_type_bits) {
    for (u32 i = 0; i < properties.memoryTypeCount; ++i) {
        if (((memory_type_bits >> i) & 1) == 0) {
            continue;
        }
        const auto flags = properties.memoryTypes[i].propertyFlags;
        if ((flags & wanted) == wanted) {
            return i;
        }
    }
    return std::nullopt;
}

BufferCache::BufferCache(const Vulkan::Instance& instance_, Vulkan::Scheduler& scheduler_,
                         Vulkan::Runtime& runtime_, AmdGpu::Liverpool* liverpool_,
                         TextureCache& texture_cache_, PageManager& tracker)
    : instance{instance_}, scheduler{scheduler_}, runtime{runtime_},
      staging_pool{runtime_.GetStagingPool()}, liverpool{liverpool_},
      memory{Core::Memory::Instance()}, texture_cache{texture_cache_},
      memory_tracker{std::make_unique<MemoryTracker>(tracker)},
      stream_buffer{instance, scheduler, MemoryType::Stream, STREAM_BUFFER_SIZE},
      gds_buffer{instance, 0, GDS_BUFFER_SIZE, MemoryType::Stream, "GDS Buffer"},
      memory_semaphore{instance} {
    while (arena_page_bits > MIN_ARENA_PAGE_BITS &&
           (u64{2} << arena_page_bits) > instance.GetMaxBufferSize()) {
        --arena_page_bits;
    }
    arena_page_size = u64{1} << arena_page_bits;
    num_arena_pages = u64{1} << (ADDRESS_SPACE_BITS - arena_page_bits);
    if (arena_page_bits != MAX_ARENA_PAGE_BITS) {
        LOG_INFO(Render_Vulkan, "Buffer arenas of {} MiB (driver buffer limit {} MiB)",
                 arena_page_size >> 20, instance.GetMaxBufferSize() >> 20);
    }
    const vk::BufferCreateInfo probe_ci = {
        .flags =
            vk::BufferCreateFlagBits::eSparseBinding | vk::BufferCreateFlagBits::eSparseResidency,
        .size = arena_page_size,
        .usage = ARENA_USAGE,
        .sharingMode = vk::SharingMode::eExclusive,
    };
    const vk::DeviceBufferMemoryRequirements req_info = {
        .pCreateInfo = &probe_ci,
    };
    const auto device = instance.GetDevice();
    const auto reqs = device.getBufferMemoryRequirements(req_info).memoryRequirements;
    block_size = Common::AlignUp(std::max<u64>(reqs.alignment, MIN_BLOCK_SIZE), reqs.alignment);
    ASSERT_MSG(std::popcount(block_size) == 1, "Sparse block size {} is not a power of 2",
               block_size);
    block_shift = std::bit_width(block_size) - 1;
    blocks_per_arena_page = arena_page_size / block_size;
    blocks_per_arena_page_shift = arena_page_bits - block_shift;
    arena_memory_type_index =
        FindMemoryType(instance.GetMemoryProperties(), vk::MemoryPropertyFlagBits::eDeviceLocal,
                       reqs.memoryTypeBits)
            .value();
    arena_memory_type_bits = reqs.memoryTypeBits;
    // bbport: discrete GPUs keep a reserve of VRAM for the guest memory backing (EnsureResident).
    // It only grows as areas load and, on NVIDIA, cannot be outside VRAM (sparse buffers accept
    // VRAM types only): on 4 GB cards textures filled VRAM and the next area stopped the game
    // with ErrorOutOfDeviceMemory. Textures keep their own placement (a reserve made by moving
    // them to system memory cost FPS after every area load in 1.9).
    // bbport: only where the arena has no memory type outside VRAM. AMD and Intel accept system
    // memory for it (EnsureResident falls back to that first): there the reserve held ~480 MiB
    // of a 4 GB card for good and was never used (RX 6500 XT: "reserve 0 of 478 MiB used").
    const auto& arena_props = instance.GetMemoryProperties();
    const u32 arena_heap = arena_props.memoryTypes[arena_memory_type_index].heapIndex;
    bool system_fallback = false;
    for (u32 i = 0; i < arena_props.memoryTypeCount; ++i) {
        system_fallback |= ((arena_memory_type_bits >> i) & 1) != 0 &&
                           arena_props.memoryTypes[i].heapIndex != arena_heap;
    }
    if (!instance.IsIntegrated() && !system_fallback) {
        const auto& props = instance.GetMemoryProperties();
        const u64 heap = props.memoryHeaps[props.memoryTypes[arena_memory_type_index].heapIndex].size;
        const u64 size = Common::AlignDown(std::min<u64>(512_MB, heap / 8), block_size);
        const vk::MemoryAllocateFlagsInfo reserve_flags = {
            .flags = vk::MemoryAllocateFlagBits::eDeviceAddress,
        };
        const auto [result, memory] = device.allocateMemory({
            .pNext = &reserve_flags,
            .allocationSize = size,
            .memoryTypeIndex = arena_memory_type_index,
        });
        if (result == vk::Result::eSuccess) {
            reserve_memory = memory;
            reserve_size = size;
            Slab slab{.memory = memory, .vram = true, .reserve = true,
                      .pieces = static_cast<u32>(size >> block_shift)};
            for (u32 piece = slab.pieces; piece-- > 0;) {
                slab.free.push_back(piece);
            }
            slab_of[static_cast<VkDeviceMemory>(memory)] = static_cast<u32>(slabs.size());
            slabs.push_back(std::move(slab));
        }
    }
    ASSERT_MSG(block_shift <= CHUNK_BITS, "Sparse block size {} is over 2 MiB", block_size);
    chunk_used.assign(u64{1} << (ADDRESS_SPACE_BITS - CHUNK_BITS), 0);
    chunk_flags.assign(chunk_used.size(), 0);
    arena_start_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
                         std::chrono::steady_clock::now().time_since_epoch())
                         .count();

    const u64 bda_pagetable_size =
        (blocks_per_arena_page * num_arena_pages) * sizeof(vk::DeviceAddress);
    fault_manager = std::make_unique<FaultManager>(instance, scheduler, *this, block_shift,
                                                   blocks_per_arena_page * num_arena_pages);
    bda_pagetable_buffer = std::make_unique<Buffer>(
        instance, 0, bda_pagetable_size, MemoryType::DeviceLocal, "BDA Page Table Buffer");
    runtime.FillBuffer(bda_pagetable_buffer.get(), 0u, bda_pagetable_size, 0u);
    // bbport: bound for draws without index memory when VK_KHR_maintenance6 cannot bind none
    // (from Jgamrot/yharnam-pc f62b114e).
    if (!instance.IsMaintenance6Supported()) {
        null_index_buffer = std::make_unique<Buffer>(instance, 0, NULL_INDEX_BUFFER_SIZE,
                                                     MemoryType::DeviceLocal, "Null Index Buffer");
        runtime.FillBuffer(null_index_buffer.get(), 0u, NULL_INDEX_BUFFER_SIZE, 0u);
    }
}

BufferCache::~BufferCache() {
    const auto device = instance.GetDevice();
    if (side_fence) {
        device.destroyFence(side_fence);
    }
    if (side_pool) {
        device.destroyCommandPool(side_pool);
    }
}

void BufferCache::CloseGpuWrites() {
    if (open_writes.empty()) {
        return;
    }
    const u64 tick = scheduler.CurrentTick();
    for (const auto& [address, size] : open_writes) {
        // Ticks only grow: the new stamp replaces what the range had.
        gpu_write_ticks.Subtract(address, size);
        gpu_write_ticks.Add(address, size, tick);
    }
    open_writes.clear();
}

bool BufferCache::SideDownload(const Buffer* arena, const Buffer* download,
                               std::span<const vk::BufferCopy> copies, u64 write_tick) {
    const vk::Queue queue = instance.GetReadbackQueue();
    if (!queue || side_failed) {
        return false;
    }
    std::scoped_lock lk{side_mutex};
    const auto device = instance.GetDevice();
    if (!side_pool) {
        const auto [pool_result, pool] = device.createCommandPool({
            .flags = vk::CommandPoolCreateFlagBits::eResetCommandBuffer,
            .queueFamilyIndex = instance.GetGraphicsQueueFamilyIndex(),
        });
        if (pool_result != vk::Result::eSuccess) {
            side_failed = true;
            return false;
        }
        side_pool = pool;
        const auto [cmd_result, cmdbufs] = device.allocateCommandBuffers({
            .commandPool = side_pool,
            .level = vk::CommandBufferLevel::ePrimary,
            .commandBufferCount = 1,
        });
        const auto [fence_result, fence] = device.createFence({});
        if (cmd_result != vk::Result::eSuccess || fence_result != vk::Result::eSuccess) {
            side_failed = true;
            return false;
        }
        side_cmdbuf = cmdbufs[0];
        side_fence = fence;
    }
    if (side_cmdbuf.begin({.flags = vk::CommandBufferUsageFlagBits::eOneTimeSubmit}) !=
        vk::Result::eSuccess) {
        return false;
    }
    side_cmdbuf.copyBuffer(arena->Handle(), download->Handle(), copies.size(), copies.data());
    const vk::MemoryBarrier2 to_host = {
        .srcStageMask = vk::PipelineStageFlagBits2::eCopy,
        .srcAccessMask = vk::AccessFlagBits2::eTransferWrite,
        .dstStageMask = vk::PipelineStageFlagBits2::eHost,
        .dstAccessMask = vk::AccessFlagBits2::eHostRead,
    };
    side_cmdbuf.pipelineBarrier2(vk::DependencyInfo{
        .memoryBarrierCount = 1,
        .pMemoryBarriers = &to_host,
    });
    if (side_cmdbuf.end() != vk::Result::eSuccess) {
        return false;
    }
    // The submission that wrote the memory signals write_tick on the work timeline (it is
    // submitted, or being submitted by another thread: a timeline wait may come first).
    const vk::Semaphore timeline = scheduler.GetWorkSemaphore()->Handle();
    const vk::PipelineStageFlags wait_stage = vk::PipelineStageFlagBits::eTransfer;
    const vk::TimelineSemaphoreSubmitInfo timeline_si = {
        .waitSemaphoreValueCount = 1,
        .pWaitSemaphoreValues = &write_tick,
    };
    const vk::SubmitInfo submit_info = {
        .pNext = &timeline_si,
        .waitSemaphoreCount = 1,
        .pWaitSemaphores = &timeline,
        .pWaitDstStageMask = &wait_stage,
        .commandBufferCount = 1,
        .pCommandBuffers = &side_cmdbuf,
    };
    const auto submit_result = queue.submit(submit_info, side_fence);
    if (submit_result == vk::Result::eErrorDeviceLost) {
        instance.ReportDeviceLost("readback submit");
    }
    ASSERT_MSG(submit_result != vk::Result::eErrorDeviceLost, "Device lost during readback");
    if (submit_result != vk::Result::eSuccess) {
        side_failed = true;
        return false;
    }
    const auto wait_result = device.waitForFences(side_fence, VK_TRUE, ~0ULL);
    if (wait_result == vk::Result::eErrorDeviceLost) {
        instance.ReportDeviceLost("readback");
    }
    ASSERT_MSG(wait_result == vk::Result::eSuccess, "Readback wait failed: {}",
               vk::to_string(wait_result));
    (void)device.resetFences(side_fence);
    return true;
}

void BufferCache::InvalidateMemory(VAddr device_addr, u64 size, bool assume_locks) {
    memory_tracker->InvalidateRegion(device_addr, size, [this, device_addr, size, assume_locks] {
        ReadMemory(device_addr, size, true, assume_locks);
    });
}

// bbport: the game fills its per-frame buffers (constants, skinning output) sequentially and
// every 4 KiB page cost a protection fault (~110k/s in Hunter's Nightmare, a fifth of each
// render worker's time in the kernel). A fault unprotects the aligned window around it instead;
// pages marked CPU-modified without being written only cost an upload when bound.
// Item: context = BufferCache, source = guest address, destination = host pointer, size,
// extra = the Buffer whose mapping holds the destination (flushed after the copy).
void BufferCache::RunGuestCopy(const BbCopy::Item& item) {
    auto* cache = static_cast<BufferCache*>(item.context);
    auto* dst = reinterpret_cast<u8*>(item.destination);
    cache->memory->CopySparseMemory(item.source, dst, item.size);
    auto* buffer = reinterpret_cast<Buffer*>(item.extra);
    buffer->Flush(dst - buffer->mapped_data.data(), item.size);
}

// Small guest copies run on the recording thread (it spins for work: no wakeup, and it is
// idle most of the time); PoolSmallCopies (toggle 524288) batches them for the copy threads.
void BufferCache::SmallGuestCopy(const BbCopy::Item& item) {
    if (scheduler.IsRecordingDeferred() && !BbToggle::Disabled(BbToggle::PoolSmallCopies)) {
        scheduler.RecordHostCopy(item);
        return;
    }
    BbCopy::QueueCopy(item);
}

u64 BufferCache::FaultWindow() {
    static const u64 window = [] {
        const char* env = std::getenv("BB_FAULT_WINDOW");
        const u64 kib = env ? std::strtoull(env, nullptr, 10) : 256;
        return std::bit_ceil(std::clamp<u64>(kib, 4, 1024)) * 1024;
    }();
    if (window <= TRACKER_BYTES_PER_PAGE || BbToggle::Disabled(BbToggle::FaultWindow)) {
        return 0;
    }
    return window;
}

void BufferCache::ExtendWriteFault(VAddr device_addr) {
    if (const u64 window = FaultWindow()) {
        memory_tracker->ExtendWriteFault(Common::AlignDown(device_addr, window), window);
    }
}

void BufferCache::InvalidateWriteFault(VAddr device_addr, u64 size, bool assume_locks) {
    memory_tracker->InvalidateWriteFault(device_addr, size, FaultWindow(),
                                         [this, device_addr, size, assume_locks] {
                                             ReadMemory(device_addr, size, true, assume_locks);
                                         });
}

void BufferCache::ReadMemory(VAddr device_addr, u64 size, bool is_write, bool assume_locks) {
    const auto flush_request = [this, device_addr, size, is_write] {
        const u32 first_block = device_addr >> block_shift;
        const u32 last_block = (device_addr + size - 1) >> block_shift;
        const auto* arena = GetArena(first_block, last_block);

        // GPU-modified ranges come as many small scattered islands,
        // so the download is widened to a window around the request
        constexpr u64 WindowSize = 512_KB;
        const VAddr arena_end = arena->cpu_addr + arena->size_bytes;
        const VAddr window_start =
            std::max<VAddr>(Common::AlignDown(device_addr, WindowSize), arena->cpu_addr);
        const VAddr window_end = std::min<VAddr>(
            std::max<VAddr>(window_start + WindowSize, device_addr + size), arena_end);
        DownloadMemory(arena, window_start, window_end - window_start);
        if (is_write) {
            memory_tracker->MarkRegionAsCpuModified(device_addr, size);
        }
    };
    if (assume_locks) {
        flush_request();
    } else {
        liverpool->SendCommand<true>(std::move(flush_request));
    }
}

void BufferCache::DownloadMemory(const Buffer* arena, VAddr device_addr, u64 size) {
    boost::container::small_vector<vk::BufferCopy, 1> copies;
    u64 total_size_bytes = 0;
    const VAddr arena_base = arena->cpu_addr;
    // bbport: the submission of the newest GPU write to the downloaded ranges; unknown (0) for a
    // write whose command is not recorded yet.
    u64 write_tick = 0;
    bool open_write = false;
    for (const auto& [address, bytes] : open_writes) {
        open_write |= address < device_addr + size && device_addr < address + bytes;
    }
    memory_tracker->ForEachDownloadRange<false>(device_addr, size, [&](u64 address, u64 size) {
        const auto add_download = [&](VAddr start, VAddr end) {
            const u64 new_offset = start - arena_base;
            const u64 new_size = end - start;
            copies.push_back(vk::BufferCopy{
                .srcOffset = new_offset,
                .dstOffset = total_size_bytes,
                .size = new_size,
            });
            // Align up to avoid cache conflicts
            constexpr u64 align = 64ULL;
            constexpr u64 mask = ~(align - 1ULL);
            total_size_bytes += (new_size + align - 1) & mask;
        };
        gpu_modified_ranges.ForEachInRange(address, size, add_download);
        gpu_modified_ranges.Subtract(address, size);
        gpu_write_ticks.ForEachInRange(address, size, [&](VAddr, VAddr, u64 tick) {
            write_tick = std::max(write_tick, tick);
        });
        gpu_write_ticks.Subtract(address, size);
    });
    if (total_size_bytes == 0) {
        return;
    }
    const auto download = staging_pool.Request(total_size_bytes, VideoCore::MemoryType::HostCached);
    for (auto& copy : copies) {
        copy.dstOffset += download.offset;
    }
    // bbport: a write in an earlier submission is copied on the readback queue, which waits for
    // that submission only; scheduler.Finish waited for all GPU work queued since (~4 ms per
    // readback in Central Yharnam, several per second).
    if (open_write || write_tick == 0 || write_tick >= scheduler.CurrentTick() ||
        !SideDownload(arena, download.buffer, copies, write_tick)) {
        runtime.CopyBuffer(arena, download.buffer, copies);
        scheduler.Finish();
    }

    download.buffer->Invalidate(download.offset, download.size);
    for (const auto& copy : copies) {
        auto* dst_addr = std::bit_cast<u8*>(arena_base + copy.srcOffset);
        memory->TryWriteBacking(dst_addr, download.mapped + (copy.dstOffset - download.offset),
                                copy.size);
    }
    memory_tracker->UnmarkRegionAsGpuModified(device_addr, size);
}

namespace {
// bbport: BB_BUFFER_STATS=1 — how buffer bindings reach the GPU, by guest region (256 MiB),
// printed every 5 s: small read-only copies into the stream buffer, arena bindings, and the
// bytes those re-upload after CPU writes. Input for engine-level short paths.
struct BufferStats {
    struct Region {
        u64 stream_count{}, stream_bytes{}, arena_count{}, arena_bytes{}, upload_bytes{};
    };
    std::map<u64, Region> regions;
    /// Hot window: frame of the last binding per 64 KiB block, and the distribution of the
    /// frames between uses (1, 2, 3, 4, 5-8, 9-16, 17+): the ring's reuse distance.
    std::unordered_map<u64, u64> last_use;
    std::array<u64, 7> reuse{};
    std::chrono::steady_clock::time_point window = std::chrono::steady_clock::now();
    u64 calls = 0;
};
/// 256 MiB regions; 1 MiB inside the hot 0x104xxxxxxx window (the engine's frame data).
BufferStats& Stats();
void NoteHotUse(VAddr address, u32 size) {
    if ((address >> 28) != 0x104) {
        return;
    }
    auto& st = Stats();
    const u64 frame = BbStats::gpu_frames.load(std::memory_order_relaxed);
    for (u64 block = address >> 16; block <= (address + size - 1) >> 16; ++block) {
        auto [it, inserted] = st.last_use.try_emplace(block, frame);
        if (!inserted && it->second != frame) {
            const u64 d = frame - it->second;
            ++st.reuse[d <= 4 ? d - 1 : d <= 8 ? 4 : d <= 16 ? 5 : 6];
            it->second = frame;
        }
    }
}
u64 RegionKey(VAddr address) {
    return (address >> 28) == 0x104 ? (address >> 20) | (1ull << 40) : address >> 28;
}
bool BufferStatsEnabled() {
    static const bool enabled = [] {
        const char* value = std::getenv("BB_BUFFER_STATS");
        return value && value[0] == '1';
    }();
    return enabled;
}
BufferStats& Stats() {
    static BufferStats stats;
    return stats;
}
void PrintBufferStats() {
    auto& st = Stats();
    if ((++st.calls & 4095) != 0) {
        return;
    }
    const auto now = std::chrono::steady_clock::now();
    const double seconds = std::chrono::duration<double>(now - st.window).count();
    if (seconds < 5.0) {
        return;
    }
    std::printf("Buffer stats (%.1f s, per second): region, stream copies/bytes, arena bindings, "
                "re-uploaded bytes\n", seconds);
    std::printf("  hot window reuse distance in frames (1,2,3,4,5-8,9-16,17+): %llu %llu %llu %llu "
                "%llu %llu %llu\n",
                (unsigned long long)st.reuse[0], (unsigned long long)st.reuse[1],
                (unsigned long long)st.reuse[2], (unsigned long long)st.reuse[3],
                (unsigned long long)st.reuse[4], (unsigned long long)st.reuse[5],
                (unsigned long long)st.reuse[6]);
    st.reuse = {};
    for (const auto& [region, r] : st.regions) {
        const u64 base = (region >> 40) ? (region & ((1ull << 40) - 1)) << 20 : region << 28;
        if ((region >> 40) && r.stream_bytes + r.upload_bytes < 1e6 * seconds) {
            continue; // quiet MiB of the hot window
        }
        std::printf("  %#012llx: %8.0f copies %8.2f MB, %8.0f arena %8.2f MB bound, %8.2f MB uploads\n",
                    static_cast<unsigned long long>(base), r.stream_count / seconds,
                    r.stream_bytes / seconds / 1e6, r.arena_count / seconds,
                    r.arena_bytes / seconds / 1e6,
                    r.upload_bytes / seconds / 1e6);
    }
    st.regions.clear();
    st.window = now;
}
} // namespace

std::pair<const Buffer*, u64> BufferCache::ObtainBuffer(VAddr device_addr, u32 size,
                                                        bool is_written, bool is_texel_buffer) {
    const bool stats = BufferStatsEnabled();
    if (stats) {
        PrintBufferStats();
        NoteHotUse(device_addr, size);
    }
    // For read-only buffers use device local stream buffer to reduce renderpass breaks.
    if (!is_written && size <= STREAM_THRESHOLD && !IsRegionGpuModified(device_addr, size)) {
        if (stats) {
            auto& region = Stats().regions[RegionKey(device_addr)];
            ++region.stream_count;
            region.stream_bytes += size;
        }
        // bbport: the guest data is copied on a copy thread, started now; submission and
        // guest-visible fences wait for it (Scheduler::WaitHostCopies).
        if (!stream_buffer.mapped_data.empty() &&
            !BbToggle::Disabled(BbToggle::DeferredStreamCopies)) {
            if (const auto offset = stream_buffer.Reserve(size, instance.UniformMinAlignment())) {
                SmallGuestCopy({
                    .run = &RunGuestCopy,
                    .context = this,
                    .source = device_addr,
                    .destination = reinterpret_cast<u64>(stream_buffer.mapped_data.data() + *offset),
                    .size = size,
                    .extra = reinterpret_cast<u64>(static_cast<Buffer*>(&stream_buffer)),
                });
                return {&stream_buffer, *offset};
            }
        }
        const auto [data, offset] = stream_buffer.Map(size, instance.UniformMinAlignment());
        memory->CopySparseMemory(device_addr, data, size);
        stream_buffer.Commit();
        return {&stream_buffer, offset};
    }
    const u64 first_block = device_addr >> block_shift;
    const u64 last_block = (device_addr + size - 1) >> block_shift;
    const auto* arena = GetArena(first_block, last_block);
    NoteChunkUse(device_addr, size); // first: a release making room for it leaves it alone
    EnsureResident(arena, first_block, last_block);
    const u64 uploaded_before = BbStats::buffer_upload_bytes.load(std::memory_order_relaxed);
    SynchronizeMemory(arena, device_addr, size, is_written, is_texel_buffer);
    if (stats) {
        auto& region = Stats().regions[RegionKey(device_addr)];
        ++region.arena_count;
        region.arena_bytes += size;
        region.upload_bytes +=
            BbStats::buffer_upload_bytes.load(std::memory_order_relaxed) - uploaded_before;
    }
    if (is_written) {
        gpu_modified_ranges.Add(device_addr, size);
        // Draws write the same ranges over and over: one open entry per range.
        if (open_writes.empty() || open_writes.back() != std::pair<VAddr, u64>{device_addr, size}) {
            open_writes.emplace_back(device_addr, size);
        }
    }
    return {arena, arena->Offset(device_addr)};
}

std::pair<const Buffer*, u64> BufferCache::ObtainBufferForImage(VAddr device_addr, u32 size) {
    if (IsRegionGpuModified(device_addr, size)) {
        return ObtainBuffer(device_addr, size, false);
    }
    const auto staging = staging_pool.Request(size, VideoCore::MemoryType::HostUncached,
                                              instance.StorageMinAlignment());
    if (!BbToggle::Disabled(BbToggle::DeferredUploads)) {
        // bbport: texture data is copied on the copy threads (streaming: 100+ MB per frame);
        // the upload reads the staging only after submission, which waits for the copies.
        constexpr u64 Chunk = 1_MB;
        for (u64 offset = 0; offset < staging.size; offset += Chunk) {
            const BbCopy::Item item{
                .run = &RunGuestCopy,
                .context = this,
                .source = device_addr + offset,
                .destination = reinterpret_cast<u64>(staging.mapped + offset),
                .size = std::min(Chunk, staging.size - offset),
                .extra = reinterpret_cast<u64>(staging.buffer),
            };
            if (staging.size < Chunk) {
                SmallGuestCopy(item);
            } else {
                BbCopy::Async([item] { item.run(item); });
            }
        }
        return {staging.buffer, staging.offset};
    }
    memory->CopySparseMemory(device_addr, staging.mapped, staging.size);
    staging.Flush();
    return {staging.buffer, staging.offset};
}

bool BufferCache::IsRegionCpuModified(VAddr addr, size_t size) {
    return memory_tracker->IsRegionCpuModified(addr, size);
}

bool BufferCache::IsRegionGpuModified(VAddr addr, size_t size) {
    return memory_tracker->IsRegionGpuModified(addr, size);
}

void BufferCache::ProcessFaultBuffer() {
    fault_manager->ProcessFaultBuffer();
}

void BufferCache::SynchronizeDmaBuffers() {
    for (const auto& range : resident_ranges) {
        const u64 page = range.start >> (arena_page_bits - block_shift);
        const VAddr device_addr = range.start << block_shift;
        const u64 size = (range.end - range.start) << block_shift;
        SynchronizeMemory(address_space[page], device_addr, size, false, false);
    }
}

const Buffer* BufferCache::GetArena(u64 first_block, u64 last_block) {
    const u64 first_page = first_block >> blocks_per_arena_page_shift;
    const u64 last_page = last_block >> blocks_per_arena_page_shift;
    ASSERT_MSG(last_page - first_page <= 1,
               "Buffer request cannot span more than two VA arena pages");

    const auto* first_arena = address_space[first_page];
    const auto* last_arena = address_space[last_page];
    if (first_arena == last_arena) {
        if (!first_arena) {
            const u64 base_block = Common::AlignDownPow2<u64>(first_block, blocks_per_arena_page);
            const u64 num_pages = last_page - first_page + 1;
            const auto* new_arena =
                &arenas.emplace_back(instance, base_block << block_shift,
                                     num_pages << arena_page_bits, MemoryType::Sparse);
            address_space[first_page] = new_arena;
            address_space[last_page] = new_arena;
        }
        return address_space[first_page];
    }

    LOG_WARNING(Render, "Migrating arena");
    const std::size_t binds_before = pending_binds.size();

    const u64 first_addr = first_arena ? first_arena->cpu_addr : (first_page << arena_page_bits);
    const u64 first_size = first_arena ? first_arena->size_bytes : arena_page_size;
    const u64 last_size = last_arena ? last_arena->size_bytes : arena_page_size;

    const u64 base_block = first_addr >> block_shift;
    const u64 total_size = first_size + last_size;
    const u64 end_block = (first_addr + total_size) >> block_shift;
    auto* new_arena = &arenas.emplace_back(instance, first_addr, total_size, MemoryType::Sparse);
    auto* bind = BindsForArena(new_arena);
    resident_ranges.ForEachInRange(base_block, end_block, [&](const Backing& backing) {
        const u64 start = std::max(base_block, backing.start);
        const u64 end = std::min(end_block, backing.end);
        bind->binds.push_back(vk::SparseMemoryBind{
            .resourceOffset = (start - base_block) << block_shift,
            .size = (end - start) << block_shift,
            .memory = backing.memory,
            .memoryOffset = (backing.offset + (start - backing.start)) << block_shift,
        });
    });

    // bbport: the old arena keeps its binds (the shaders' page table still points into it): the
    // slabs behind them are never freed, a released piece is only taken again.
    for (auto& slab : slabs) {
        if (slab.memory) {
            slab.pinned = true;
        }
    }
    std::printf("Game memory: arena at %#llx migrated (%llu MiB): %zu ranges bound again; %zu releases "
                "not unbound yet, %zu pending bind lists before\n",
                static_cast<unsigned long long>(first_addr), static_cast<unsigned long long>(total_size >> 20),
                bind->binds.size(), unbinds.size(), binds_before);
    std::fflush(stdout);
    u64 base_page = first_addr >> arena_page_bits;
    for (u32 page = 0; page < (first_size >> arena_page_bits); ++page) {
        address_space[base_page + page] = new_arena;
    }
    base_page = last_page;
    for (u32 page = 0; page < (last_size >> arena_page_bits); ++page) {
        address_space[base_page + page] = new_arena;
    }
    return new_arena;
}

void BufferCache::EnsureResident(const Buffer* arena, u64 first_block, u64 last_block) {
    u32 resident_blocks{};
    IntervalList bind_ranges;
    resident_ranges.ForEachGap(first_block, last_block + 1, [&](u64 start, u64 end) {
        resident_blocks += end - start;
        bind_ranges.Add({start, end});
    });

    if (bind_ranges.Empty()) {
        return;
    }
    BbStats::Timer timer{BbStats::t_resident};

    boost::container::small_vector<vk::BufferCopy, 8> copies;
    const auto staging =
        staging_pool.Request(resident_blocks * sizeof(vk::DeviceAddress), MemoryType::HostUncached);

    ArenaBinds* binds = BindsForArena(arena);
    auto* bda_addrs = reinterpret_cast<vk::DeviceAddress*>(staging.mapped);
    u64 offset = staging.offset;
    for (const auto& range : bind_ranges) {
        // bbport: pieces of the slabs, in runs as long as they lie next to each other
        for (u64 block = range.start; block < range.end;) {
            const auto run = TakeRun(range.end - block);
            if (!run) {
                std::printf("GPU: video memory full: no room for %llu MiB of game memory (only VRAM "
                            "can hold it on this GPU). A lower output resolution or upscaler preset "
                            "needs less.\n",
                            static_cast<unsigned long long>((range.end - block) << block_shift >> 20));
                std::fflush(stdout);
                Vulkan::Check(vk::Result::eErrorOutOfDeviceMemory);
                return;
            }
            const Slab& slab = slabs[run->slab];
            Backing backing;
            backing.start = block;
            backing.end = block + run->count;
            backing.memory = slab.memory;
            backing.offset = run->index;
            resident_ranges.Add(backing);
            CancelUnbinds(arena, block, block + run->count);
            binds->binds.emplace_back(vk::SparseMemoryBind{
                .resourceOffset = (block << block_shift) - arena->cpu_addr,
                .size = u64{run->count} << block_shift,
                .memory = slab.memory,
                .memoryOffset = backing.offset << block_shift,
            });
            arena_backed += u64{run->count} << block_shift;
            block += run->count;
        }
        LOG_INFO(Render, "Making range start={}, end={} resident", range.start, range.end);

        for (u64 block = range.start; block < range.end; ++block) {
            *(bda_addrs++) = arena->BufferDeviceAddress() + (block << block_shift) - arena->cpu_addr;
        }
        const u64 copy_size = (range.end - range.start) * sizeof(vk::DeviceAddress);
        copies.emplace_back(offset, range.start * sizeof(vk::DeviceAddress), copy_size);
        offset += copy_size;
    }

    staging.Flush();
    runtime.CopyBuffer(staging.buffer, bda_pagetable_buffer.get(), copies);
}

bool BufferCache::SynchronizeMemory(const Buffer* arena, VAddr device_addr, u32 size,
                                    bool is_written, bool is_texel_buffer) {
    boost::container::small_vector<vk::BufferCopy, 4> copies;
    size_t total_size_bytes{};
    const Buffer* src_buffer{};
    memory_tracker->ForEachUploadRange(
        device_addr, size, is_written,
        [&](u64 addr, u64 size) {
            copies.emplace_back(total_size_bytes, addr, size);
            total_size_bytes += size;
        },
        [&] { src_buffer = UploadCopies(arena, copies, total_size_bytes); });

    if (src_buffer) {
        runtime.CopyBuffer(src_buffer, arena, copies);
    }
    if (is_texel_buffer && !is_written) {
        return SynchronizeMemoryFromImage(arena, device_addr, size);
    }
    return false;
}

const Buffer* BufferCache::UploadCopies(const Buffer* arena, std::span<vk::BufferCopy> copies,
                                        size_t total_size_bytes) {
    if (copies.empty()) {
        return nullptr;
    }
    BbStats::buffer_upload_bytes.fetch_add(total_size_bytes, std::memory_order_relaxed);
    const auto staging = staging_pool.Request(total_size_bytes, MemoryType::HostUncached);
    // bbport: the guest memory is copied into staging on the copy threads, started now in
    // groups of about 1 MiB; submission and guest-visible fences wait for them
    // (Scheduler::WaitHostCopies).
    if (!BbToggle::Disabled(BbToggle::DeferredUploads) && total_size_bytes < 1_MB) {
        // Small uploads join the calling thread's batch.
        for (auto& copy : copies) {
            SmallGuestCopy({
                .run = &RunGuestCopy,
                .context = this,
                .source = copy.dstOffset,
                .destination = reinterpret_cast<u64>(staging.mapped + copy.srcOffset),
                .size = copy.size,
                .extra = reinterpret_cast<u64>(staging.buffer),
            });
            copy.srcOffset += staging.offset;
            copy.dstOffset -= arena->cpu_addr;
        }
        return staging.buffer;
    }
    if (!BbToggle::Disabled(BbToggle::DeferredUploads)) {
        struct HostCopy {
            VAddr source;
            u8* destination;
            u64 size;
        };
        using Group = boost::container::small_vector<HostCopy, 8>;
        auto group = std::make_shared<Group>();
        u64 group_bytes = 0;
        const auto launch = [&] {
            BbCopy::Async([group, memory = memory, staging] {
                for (const auto& copy : *group) {
                    memory->CopySparseMemory(copy.source, copy.destination, copy.size);
                }
                staging.Flush();
            });
        };
        for (auto& copy : copies) {
            group->push_back({copy.dstOffset, staging.mapped + copy.srcOffset, copy.size});
            group_bytes += copy.size;
            copy.srcOffset += staging.offset;
            copy.dstOffset -= arena->cpu_addr;
            if (group_bytes >= 1_MB) {
                launch();
                group = std::make_shared<Group>();
                group_bytes = 0;
            }
        }
        if (!group->empty()) {
            launch();
        }
        return staging.buffer;
    }
    const auto copy = [&](std::size_t i) {
        memory->CopySparseMemory(copies[i].dstOffset, staging.mapped + copies[i].srcOffset,
                                 copies[i].size);
    };
    if (total_size_bytes >= 2_MB && copies.size() > 1) {
        BbCopy::ParallelFor(copies.size(), copy);
    } else {
        for (std::size_t i = 0; i < copies.size(); ++i) {
            copy(i);
        }
    }
    for (auto& copy : copies) {
        copy.srcOffset += staging.offset;
        copy.dstOffset -= arena->cpu_addr;
    }
    staging.Flush();
    return staging.buffer;
}

bool BufferCache::SynchronizeMemoryFromImage(const Buffer* arena, VAddr device_addr, u32 size) {
    if (auto type = texture_cache.IsMeta(device_addr)) {
        if (*type == TextureCache::MetaType::HTile) {
            static constexpr u32 ZmaskUncompressed = 0xf;
            runtime.FillBuffer(arena, arena->Offset(device_addr), size, ZmaskUncompressed);
            return true;
        } else {
            LOG_WARNING(Render_Vulkan, "Unhandled metadata type {}", magic_enum::enum_name(*type));
        }
    }
    // bbport: most texel buffers alias no image; remember misses until images change.
    const u64 generation = texture_cache.RegistryGeneration();
    auto& miss = image_miss_cache[((device_addr >> 6) ^ size * 0x9E3779B1u) % image_miss_cache.size()];
    if (miss.address == device_addr && miss.size == size && miss.generation == generation &&
        !BbToggle::Disabled(BbToggle::TextureBindingMemo)) {
        return false;
    }
    const ImageId image_id = texture_cache.FindImageFromRange(device_addr, size);
    if (!image_id) {
        miss = {device_addr, size, generation};
        return false;
    }
    // bbport: the lookups above only read what the texture binding helper leaves alone; the
    // copy below changes image state, so the helper finishes first.
    runtime.BeforeImageAccess();
    Image& image = texture_cache.GetImage(image_id);
    ASSERT_MSG(device_addr == image.info.guest_address,
               "Texel buffer aliases image subresources {:x} : {:x}", device_addr,
               image.info.guest_address);
    const u64 arena_offset = arena->Offset(device_addr);
    boost::container::small_vector<vk::BufferImageCopy, 8> buffer_copies;
    for (u32 mip = 0; mip < image.info.resources.levels; mip++) {
        const auto& mip_info = image.info.mips_layout[mip];
        const u32 width = std::max(image.info.size.width >> mip, 1u);
        const u32 height = std::max(image.info.size.height >> mip, 1u);
        const u32 depth = std::max(image.info.size.depth >> mip, 1u);
        if (arena_offset + mip_info.offset + mip_info.size > arena->size_bytes) {
            break;
        }
        buffer_copies.push_back(vk::BufferImageCopy{
            .bufferOffset = mip_info.offset,
            .bufferRowLength = mip_info.pitch,
            .bufferImageHeight = mip_info.height,
            .imageSubresource{
                .aspectMask = image.aspect_mask & ~vk::ImageAspectFlagBits::eStencil,
                .mipLevel = mip,
                .baseArrayLayer = 0,
                .layerCount = image.info.resources.layers,
            },
            .imageOffset = {0, 0, 0},
            .imageExtent = {width, height, depth},
        });
    }
    if (buffer_copies.empty()) {
        return false;
    }
    auto& tile_manager = texture_cache.GetTileManager();
    tile_manager.TileImage(image, buffer_copies, arena, arena_offset);
    // bbport: the image data lands in GPU-modified memory: a readback must see this copy.
    if (gpu_modified_ranges.Intersects(device_addr, size)) {
        open_writes.emplace_back(device_addr, size);
    }
    return true;
}

void BufferCache::NoteChunkUse(VAddr device_addr, u64 size) {
    const u64 last = std::min<u64>((device_addr + size - 1) >> CHUNK_BITS, chunk_used.size() - 1);
    for (u64 chunk = device_addr >> CHUNK_BITS; chunk <= last; ++chunk) {
        chunk_used[chunk] = arena_now;
        if (chunk_flags[chunk] & CHUNK_RELEASED) {
            chunk_flags[chunk] &= ~CHUNK_RELEASED;
            ++refetched_chunks;
        }
    }
}

void BufferCache::KeepFaultedRange(VAddr device_addr, u64 size) {
    const u64 last = std::min<u64>((device_addr + size - 1) >> CHUNK_BITS, chunk_used.size() - 1);
    for (u64 chunk = device_addr >> CHUNK_BITS; chunk <= last; ++chunk) {
        if (!(chunk_flags[chunk] & CHUNK_FAULTED)) {
            chunk_flags[chunk] |= CHUNK_FAULTED;
            ++faulted_chunks;
        }
    }
}

std::optional<u32> BufferCache::NewSlab(u32 type_index, bool vram) {
    const auto [result, memory] = instance.GetDevice().allocateMemory(vk::MemoryAllocateInfo{
        .allocationSize = SLAB_SIZE,
        .memoryTypeIndex = type_index,
    });
    if (result != vk::Result::eSuccess) {
        return std::nullopt;
    }
    Slab slab{.memory = memory, .vram = vram, .pieces = static_cast<u32>(SLAB_SIZE >> block_shift)};
    for (u32 piece = slab.pieces; piece-- > 0;) {
        slab.free.push_back(piece);
    }
    u32 index = static_cast<u32>(slabs.size());
    for (u32 i = 0; i < slabs.size(); ++i) {
        if (!slabs[i].memory) {
            index = i;
            break;
        }
    }
    if (index == slabs.size()) {
        slabs.push_back(std::move(slab));
    } else {
        slabs[index] = std::move(slab);
    }
    slab_of[static_cast<VkDeviceMemory>(memory)] = index;
    (vram ? vram_slab_bytes : system_slab_bytes) += SLAB_SIZE;
    return index;
}

std::optional<BufferCache::Run> BufferCache::TakeRun(u64 count) {
    if (!released.empty()) {
        PutBackReleased();
    }
    const auto take = [&](u32 index) {
        Slab& slab = slabs[index];
        const u32 first = slab.free.back();
        slab.free.pop_back();
        u32 n = 1;
        while (n < count && !slab.free.empty() && slab.free.back() == first + n) {
            slab.free.pop_back();
            ++n;
        }
        slab.used += n;
        if (slab.reserve) {
            reserve_used += u64{n} << block_shift;
        }
        return Run{index, first, n};
    };
    const auto find = [&](bool vram, bool reserve) -> std::optional<u32> {
        for (u32 i = 0; i < slabs.size(); ++i) {
            const Slab& slab = slabs[i];
            if (slab.memory && slab.vram == vram && slab.reserve == reserve && !slab.free.empty()) {
                return i;
            }
        }
        return std::nullopt;
    };
    if (const auto slab = find(true, false)) {
        return take(*slab);
    }
    // BB_ARENA_LIMIT_MB=N: VRAM counts as full once N MiB of slabs are in it (tests the fallbacks).
    static const u64 arena_limit = [] {
        const char* env = std::getenv("BB_ARENA_LIMIT_MB");
        return env ? std::strtoull(env, nullptr, 10) << 20 : 0;
    }();
    if (arena_now >= vram_full_until && (!arena_limit || vram_slab_bytes + SLAB_SIZE <= arena_limit)) {
        if (const auto slab = NewSlab(arena_memory_type_index, true)) {
            return take(*slab);
        }
        // VRAM full: game memory no binding used for a while makes room for the next requests.
        vram_full_until = arena_now + 5;
        ReleaseIdleChunks(2 * SLAB_SIZE, 10);
    }
    // bbport: VRAM full. The guest memory the GPU uses is backed here; on 4-8 GB cards it ran
    // out ("ErrorOutOfDeviceMemory" stopped the game). Another memory type the arena accepts,
    // outside VRAM (system memory the GPU reaches), is slower but keeps the game going.
    if (const auto slab = find(false, false)) {
        return take(*slab);
    }
    const auto& props = instance.GetMemoryProperties();
    const u32 vram_heap = props.memoryTypes[arena_memory_type_index].heapIndex;
    for (u32 type = 0; type < props.memoryTypeCount; ++type) {
        if (((arena_memory_type_bits >> type) & 1) == 0 || props.memoryTypes[type].heapIndex == vram_heap) {
            continue;
        }
        if (const auto slab = NewSlab(type, false)) {
            Vulkan::NoteOverBudget("buffer");
            return take(*slab);
        }
    }
    // The reserve kept at start for this (no other memory type on NVIDIA).
    if (const auto slab = find(true, true)) {
        const u64 quarter_before = reserve_used * 4 / reserve_size;
        const bool first_use = reserve_used == 0;
        const Run run = take(*slab);
        if (first_use || reserve_used * 4 / reserve_size != quarter_before) {
            std::printf("GPU: video memory full: game memory from its reserve (%llu of %llu MiB used)\n",
                        static_cast<unsigned long long>(reserve_used >> 20),
                        static_cast<unsigned long long>(reserve_size >> 20));
            std::fflush(stdout);
        }
        return run;
    }
    return std::nullopt;
}

void BufferCache::PutBackReleased() {
    bool returned = false;
    while (!released.empty() && scheduler.IsFree(released.front().tick)) {
        const Released& item = released.front();
        Slab& slab = slabs[item.slab];
        for (u32 i = 0; i < item.count; ++i) {
            slab.free.push_back(item.piece + i);
        }
        slab.used -= item.count;
        if (slab.reserve) {
            reserve_used -= u64{item.count} << block_shift;
        }
        released.pop_front();
        returned = true;
    }
    if (!returned) {
        return;
    }
    // Slabs without pieces in use go back to the driver; one in VRAM stays for the next area.
    bool spare_vram_slab = false;
    for (Slab& slab : slabs) {
        if (!slab.memory) {
            continue;
        }
        std::ranges::sort(slab.free, std::greater<>{}); // the lowest is taken first
        if (slab.reserve || slab.pinned || slab.used != 0) {
            continue;
        }
        if (slab.vram && !spare_vram_slab) {
            spare_vram_slab = true;
            continue;
        }
        if (arena_debug) {
            std::printf("Game memory: slab %zu freed (%s)\n", static_cast<std::size_t>(&slab - slabs.data()),
                        slab.vram ? "VRAM" : "system memory");
            std::fflush(stdout);
        }
        instance.GetDevice().freeMemory(slab.memory);
        slab_of.erase(static_cast<VkDeviceMemory>(slab.memory));
        (slab.vram ? vram_slab_bytes : system_slab_bytes) -= SLAB_SIZE;
        slab.memory = vk::DeviceMemory{};
        slab.free.clear();
        slab.free.shrink_to_fit();
    }
}

u64 BufferCache::ReleaseChunk(u64 chunk) {
    const u64 chunk_blocks = CHUNK_SIZE >> block_shift;
    const u64 first = chunk * chunk_blocks;
    const u64 end = first + chunk_blocks;
    boost::container::small_vector<Backing, 8> parts;
    resident_ranges.ForEachInRange(first, end, [&](const Backing& backing) {
        const u64 start = std::max(first, backing.start);
        const u64 stop = std::min(end, backing.end);
        if (start < stop) {
            parts.push_back(backing.SubRange(start, stop));
        }
    });
    if (parts.empty()) {
        return 0;
    }
    const Buffer* arena = address_space[first >> blocks_per_arena_page_shift];
    const u64 tick = scheduler.CurrentTick();
    u64 bytes = 0;
    for (const auto& part : parts) {
        const u64 blocks = part.end - part.start;
        // The shaders' page table now, the memory once the GPU is past this (FlushUnbinds): a
        // shader reading it in between faults and binds it again.
        runtime.FillBuffer(bda_pagetable_buffer.get(), part.start * sizeof(vk::DeviceAddress),
                           blocks * sizeof(vk::DeviceAddress), 0u);
        unbinds.push_back({
            .arena = arena,
            .start = part.start,
            .end = part.end,
            .slab = slab_of.at(static_cast<VkDeviceMemory>(part.memory)),
            .piece = static_cast<u32>(part.offset),
            .clear_tick = tick,
        });
        // Uploaded again from the game's memory when it is bound again.
        memory_tracker->MarkRegionAsCpuModified(part.start << block_shift, blocks << block_shift);
        bytes += blocks << block_shift;
    }
    resident_ranges.Subtract(first, end);
    arena_backed -= bytes;
    released_bytes += bytes;
    ++released_chunks;
    chunk_flags[chunk] |= CHUNK_RELEASED;
    if (arena_debug) {
        std::printf("Game memory: released chunk %#llx (%zu parts, %llu KiB) of arena %p at tick %llu\n",
                    static_cast<unsigned long long>(chunk << CHUNK_BITS), parts.size(),
                    static_cast<unsigned long long>(bytes >> 10), static_cast<const void*>(arena),
                    static_cast<unsigned long long>(tick));
        std::fflush(stdout);
    }
    return bytes;
}

void BufferCache::FlushUnbinds() {
    if (unbinds.empty()) {
        return;
    }
    // Called while submitting: the submission signals the tick before the current one.
    const u64 tick = scheduler.CurrentTick() - 1;
    std::erase_if(unbinds, [&](const Unbind& unbind) {
        if (!scheduler.IsFree(unbind.clear_tick)) {
            return false;
        }
        BindsForArena(unbind.arena)->binds.push_back(vk::SparseMemoryBind{
            .resourceOffset = (unbind.start << block_shift) - unbind.arena->cpu_addr,
            .size = (unbind.end - unbind.start) << block_shift,
            .memory = vk::DeviceMemory{},
            .memoryOffset = 0,
        });
        released.push_back({tick, unbind.slab, unbind.piece, static_cast<u32>(unbind.end - unbind.start)});
        if (arena_debug) {
            std::printf("Game memory: unbind %#llx-%#llx of arena %p with submission %llu\n",
                        static_cast<unsigned long long>(unbind.start << block_shift),
                        static_cast<unsigned long long>(unbind.end << block_shift),
                        static_cast<const void*>(unbind.arena), static_cast<unsigned long long>(tick));
            std::fflush(stdout);
        }
        return true;
    });
}

void BufferCache::CancelUnbinds(const Buffer* arena, u64 start, u64 end) {
    if (unbinds.empty()) [[likely]] {
        return;
    }
    // The new bind replaces their pieces there: taken again once the GPU is past it.
    const u64 tick = scheduler.CurrentTick();
    for (std::size_t i = 0; i < unbinds.size();) {
        const Unbind unbind = unbinds[i];
        if (unbind.arena != arena || unbind.end <= start || end <= unbind.start) {
            ++i;
            continue;
        }
        const u64 a = std::max(start, unbind.start);
        const u64 b = std::min(end, unbind.end);
        released.push_back({tick, unbind.slab, unbind.piece + static_cast<u32>(a - unbind.start),
                            static_cast<u32>(b - a)});
        if (arena_debug) {
            std::printf("Game memory: bound again before its unbind: %#llx-%#llx of arena %p\n",
                        static_cast<unsigned long long>(a << block_shift),
                        static_cast<unsigned long long>(b << block_shift), static_cast<const void*>(arena));
            std::fflush(stdout);
        }
        Unbind head = unbind;
        head.end = a;
        Unbind tail = unbind;
        tail.start = b;
        tail.piece += static_cast<u32>(b - unbind.start);
        if (head.start < head.end) {
            unbinds[i++] = head;
            if (tail.start < tail.end) {
                unbinds.insert(unbinds.begin() + i++, tail);
            }
        } else if (tail.start < tail.end) {
            unbinds[i++] = tail;
        } else {
            unbinds.erase(unbinds.begin() + i);
        }
    }
}

u64 BufferCache::ReleaseIdleChunks(u64 wanted, u32 idle_seconds) {
    if (BbToggle::Disabled(BbToggle::ArenaRelease) || resident_ranges.Empty()) {
        return 0;
    }
    const u64 chunk_shift = CHUNK_BITS - block_shift;
    std::vector<std::pair<u32, u64>> idle; // last use, chunk
    u64 previous = ~u64{0};
    for (const auto& backing : resident_ranges) {
        for (u64 chunk = backing.start >> chunk_shift; chunk <= (backing.end - 1) >> chunk_shift;
             ++chunk) {
            if (chunk == previous) {
                continue;
            }
            previous = chunk;
            if (arena_now - chunk_used[chunk] < idle_seconds || (chunk_flags[chunk] & CHUNK_FAULTED)) {
                continue;
            }
            // GPU-written data lives only here: it stays.
            const VAddr address = chunk << CHUNK_BITS;
            if (gpu_modified_ranges.Intersects(address, CHUNK_SIZE) ||
                memory_tracker->IsRegionGpuModified(address, CHUNK_SIZE)) {
                continue;
            }
            idle.emplace_back(chunk_used[chunk], chunk);
        }
    }
    std::ranges::sort(idle);
    u64 bytes = 0;
    for (const auto& [used, chunk] : idle) {
        if (bytes >= wanted) {
            break;
        }
        bytes += ReleaseChunk(chunk);
    }
    return bytes;
}

void BufferCache::ReportArena(bool force) {
    if (!force && (arena_now - arena_last_report < 60 || (!released_chunks && !system_slab_bytes))) {
        return;
    }
    arena_last_report = arena_now;
    u32 live = 0;
    for (const auto& slab : slabs) {
        live += slab.memory ? 1 : 0;
    }
    std::printf("Game memory: %llu MiB bound (slabs: %llu MiB in VRAM, %llu MiB in system memory, "
                "reserve %llu of %llu MiB used), %u slabs; released %llu MiB in %llu chunks so far, "
                "%llu of them needed again; %llu MiB kept (read by shaders directly)\n",
                static_cast<unsigned long long>(arena_backed >> 20),
                static_cast<unsigned long long>(vram_slab_bytes >> 20),
                static_cast<unsigned long long>(system_slab_bytes >> 20),
                static_cast<unsigned long long>(reserve_used >> 20),
                static_cast<unsigned long long>(reserve_size >> 20), live,
                static_cast<unsigned long long>(released_bytes >> 20),
                static_cast<unsigned long long>(released_chunks),
                static_cast<unsigned long long>(refetched_chunks),
                static_cast<unsigned long long>((faulted_chunks * CHUNK_SIZE) >> 20));
    std::fflush(stdout);
}

void BufferCache::RunArenaCollector() {
    const u64 now_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
                           std::chrono::steady_clock::now().time_since_epoch())
                           .count();
    arena_now = static_cast<u32>((now_ns - arena_start_ns) / 1'000'000'000ull);
    if (!released.empty()) {
        PutBackReleased();
    }
    if (arena_now == arena_last_collect) {
        return;
    }
    arena_last_collect = arena_now;
    // BB_ARENA_TARGET_MB=N: released down to N MiB bound on any GPU (tests); else when VRAM in
    // use passes 85% of the driver's budget.
    static const u64 target = [] {
        const char* env = std::getenv("BB_ARENA_TARGET_MB");
        return env ? std::strtoull(env, nullptr, 10) << 20 : 0;
    }();
    static const u32 idle_seconds = [] {
        const char* env = std::getenv("BB_ARENA_IDLE_SECONDS");
        return env ? static_cast<u32>(std::strtoul(env, nullptr, 10)) : 60u;
    }();
    u64 wanted = 0;
    if (target) {
        wanted = arena_backed > target ? arena_backed - target : 0;
    } else if (instance.CanReportMemoryUsage()) {
        const u64 budget = instance.GetDeviceMemoryBudgetNow();
        const u64 used = instance.GetDeviceMemoryUsage();
        const u64 mark = budget / 100 * 85;
        if (budget && used > mark) {
            wanted = std::max<u64>(used - mark, SLAB_SIZE);
        }
    }
    if (wanted) {
        ReleaseIdleChunks(wanted, idle_seconds);
    }
    ReportArena(false);
}

void BufferCache::SubmitPendingArenaBinds(Vulkan::SubmitInfo& info) {
    FlushUnbinds();
    if (pending_binds.empty()) {
        return;
    }

    std::vector<vk::SparseBufferMemoryBindInfo> buffer_binds;
    buffer_binds.reserve(pending_binds.size());
    std::size_t total = 0;
    for (const auto& binds : pending_binds) {
        buffer_binds.emplace_back(vk::SparseBufferMemoryBindInfo{
            .buffer = binds.arena->Handle(),
            .bindCount = static_cast<u32>(binds.binds.size()),
            .pBinds = binds.binds.data(),
        });
        total += binds.binds.size();
    }

    const u64 signal_tick = memory_semaphore.NextTick();
    const auto signal_sema = memory_semaphore.Handle();

    const vk::TimelineSemaphoreSubmitInfo timeline_si = {
        .signalSemaphoreValueCount = 1u,
        .pSignalSemaphoreValues = &signal_tick,
    };

    const vk::BindSparseInfo sparse_info = {
        .pNext = &timeline_si,
        .bufferBindCount = static_cast<u32>(buffer_binds.size()),
        .pBufferBinds = buffer_binds.data(),
        .signalSemaphoreCount = 1u,
        .pSignalSemaphores = &signal_sema,
    };

    info.AddWait(signal_sema, signal_tick);
    auto submit_result = instance.GetGraphicsQueue().bindSparse(sparse_info);
    if (submit_result == vk::Result::eErrorDeviceLost) {
        instance.ReportDeviceLost("sparse binding");
    }
    ASSERT_MSG(submit_result != vk::Result::eErrorDeviceLost, "Device lost during submit");
    // bbport: a bind that failed never signals: the submission waiting for it (and the game) would
    // stop without a word.
    if (submit_result != vk::Result::eSuccess) {
        std::printf("GPU: game memory binding %s: %zu binds in %zu buffers\n",
                    vk::to_string(submit_result).c_str(), total, buffer_binds.size());
        std::fflush(stdout);
    }
    ASSERT_MSG(submit_result == vk::Result::eSuccess, "Game memory binding failed: {}",
               vk::to_string(submit_result));

    pending_binds.clear();
}

} // namespace VideoCore
