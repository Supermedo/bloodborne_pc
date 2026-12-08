// bbport: optimizations that can be switched off while the game runs (BB_TOGGLE_FILE,
// see runtime_memory.c), to find which one changes rendering without restarting.
#pragma once
#include <atomic>
#include <csetjmp>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#ifdef _WIN32
// bbport (Windows): no signals. The loader's exception handler resumes the faulting thread
// in bb_longjmp (src/compat_win.c: no unwinding through the faulting frames).
typedef unsigned long long sigjmp_buf[32];
extern "C" __attribute__((returns_twice)) int bb_setjmp(sigjmp_buf buffer);
#define sigsetjmp(buffer, save) bb_setjmp(buffer)
#endif

extern "C" std::uint64_t runtime_disabled_optimizations;
/// Recovery point for speculative guest memory reads on this thread (runtime_memory.c).
extern "C" __thread sigjmp_buf* runtime_fault_recover;

namespace BbToggle {
enum : std::uint64_t {
    RegionCache = 1,
    FetchShaderCache = 2,
    PageTrackingEarlyExit = 4,
    PendingPollLimit = 8,
    ThreadedRecording = 16,
    ImageDescCache = 32,
    LockFreeUploadCheck = 64,
    FindImageCache = 128,
    DeferredUploads = 256,
    AccessMemo = 512,
    TextureBindingMemo = 1024,
    CoarseReadTracking = 2048,
    PreparedResources = 4096,
    DrawPreparation = 8192,
    DeferredStreamCopies = 16384,
    HotPages = 32768,
    FaultWindow = 65536,
    ParallelCopies = 131072,
    AsyncFences = 262144,
    PoolSmallCopies = 524288,
    RecordPrefetch = 1ull << 32,
    TextureViewMemo = 1ull << 33,
    TextureBindHelper = 1ull << 34,
    EarlyDrawInputs = 1ull << 35,
    ConstantRing = 1ull << 36,
    DrawPipeline = 1ull << 37,
    PipelinedTasks = 1ull << 38,
    PendingFenceWaits = 1ull << 39,
    PipelinedDispatch = 1ull << 40,
    RecorderFences = 1ull << 41,
    PipelinedMemoryWrites = 1ull << 42,
    MultiCopyShader = 1ull << 43,
    RenderStateMemo = 1ull << 44,
    TextureSetMemo = 1ull << 45,
    PipelinedIndirectDraws = 1ull << 46,
    SceneAttachmentsOnly = 1ull << 47,
    SampleSceneProxies = 1ull << 48,
    OrderedGuestWrites = 1ull << 49,
    GcRelievable = 1ull << 59, ///< eviction marks count only where evicting textures can relieve them
    SceneHalfRes = 1ull << 50, ///< live scaling also reduces the 960x540 post targets
    UpdateImageFastPath = 1u << 30,
    // TAA A/B in one run: optional techniques, off by default (no measured gain, 2026-10-02).
    TaaTonemapBlend = 1ull << 51,
    TaaClip = 1ull << 52,
    TaaVariance = 1ull << 53,
    TaaFilter = 1ull << 54,
    // On by default (bit set: off): history of a thin feature this jitter phase missed is kept
    // when nothing moves. Static-camera flicker of railings/window bars p99.9 -45% (2026-10-03).
    TaaKeepNearerHistory = 1ull << 55,
    SceneMipBias = 1ull << 57, ///< negative LOD bias of G-buffer samplers at reduced scene sizes
    ZpassInOrder = 1ull << 58, ///< occlusion counter dumps in order with the guest's own writes
    // Game memory backing the GPU has not used for a while is released when VRAM runs short
    // (BufferCache::RunArenaCollector); set: it is kept for good, as before.
    ArenaRelease = 1ull << 60,
    // Indirect dispatches read their group counts through the check that skips nonsense counts
    // (vk_indirect_guard.h); set: they read them from the game's memory unchecked, as before.
    IndirectDispatchCheck = 1ull << 61,
    // Bits 20-29 are used as raw debug toggles by the camera/object motion and the upscaler.
};
inline bool Disabled(std::uint64_t bit) {
    return (__atomic_load_n(&runtime_disabled_optimizations, __ATOMIC_RELAXED) & bit) != 0;
}
} // namespace BbToggle

namespace BbStats {
/// Guest writes caught by page protection, and pages currently left unprotected as hot.
inline std::atomic<std::uint64_t> tracker_faults{0};
inline std::atomic<std::int64_t> hot_pages{0};
/// Stall diagnostics (BB_FRAME_STATS): per-frame deltas printed for frames over 40 ms.
inline std::atomic<std::uint64_t> images_registered{0};
inline std::atomic<std::uint64_t> image_upload_bytes{0};
inline std::atomic<std::uint64_t> buffer_upload_bytes{0};
inline std::atomic<int> gpu_thread_clock{-1}; ///< clockid_t of the GPU command thread
inline std::atomic<std::uint64_t> draws{0}, dispatches{0}, submissions{0};
/// Frames the GPU command thread has started (display pass), for per-frame diagnostics.
inline std::atomic<std::uint64_t> gpu_frames{0};
/// Wall time spent in operations suspected of stalls (ns, all threads).
inline std::atomic<std::uint64_t> t_resident{0}, t_protect{0}, t_image_create{0}, t_refresh{0},
    t_staging{0}, t_host_wait{0}, t_copy{0}, copy_bytes{0}, t_read_faults{0}, read_faults{0},
    t_write_faults{0}, write_faults{0}, t_copy_cpu{0}, copy_sys_us{0}, copy_minflt{0};
/// Guest write faults, by part (ns): the buffer side (tracker state and unprotect), waiting
/// for the texture cache's lock, the texture side with it held; faults with no image on the
/// page skip the texture side (count).
inline std::atomic<std::uint64_t> t_fault_buffer{0}, t_fault_tex_wait{0}, t_fault_tex{0},
    fault_tex_skips{0};
/// PM4 packets of the draw engine and commands from guest threads the GPU thread processed.
inline std::atomic<std::uint64_t> pm4_packets{0}, gpu_commands{0};
/// Write faults (ns): waiting for a tracker region's lock, and the faulting threads' CPU time
/// (the rest of t_write_faults is off the CPU: preempted or asleep). Time the GPU thread held
/// tracker region locks to upload (re-protecting the pages), and waited for them.
inline std::atomic<std::uint64_t> t_fault_region_wait{0}, t_write_faults_cpu{0},
    t_upload_lock_held{0}, t_gpu_region_wait{0};
/// Diagnostics are collected only with BB_FRAME_STATS=1.
inline const bool enabled = [] {
    const char* env = std::getenv("BB_FRAME_STATS");
    return env && env[0] == '1';
}();
/// Takes `lock`, adding the time it waited for it to `total` (with BB_FRAME_STATS=1).
template <typename Lock>
inline void LockTimed(Lock& lock, std::atomic<std::uint64_t>& total) {
    if (!enabled) {
        lock.lock();
        return;
    }
    if (lock.try_lock()) {
        return;
    }
    const auto start = std::chrono::steady_clock::now();
    lock.lock();
    total.fetch_add(std::chrono::duration_cast<std::chrono::nanoseconds>(
                        std::chrono::steady_clock::now() - start)
                        .count(),
                    std::memory_order_relaxed);
}
struct Timer {
    std::atomic<std::uint64_t>& total;
    std::chrono::steady_clock::time_point start =
        enabled ? std::chrono::steady_clock::now() : std::chrono::steady_clock::time_point{};
    ~Timer() {
        if (!enabled) {
            return;
        }
        total.fetch_add(std::chrono::duration_cast<std::chrono::nanoseconds>(
                            std::chrono::steady_clock::now() - start)
                            .count(),
                        std::memory_order_relaxed);
    }
};
/// Wall time the GPU command thread waited for guest submissions (ns).
inline std::atomic<std::uint64_t> gpu_idle_ns{0};
/// Draws recorded into the reduced scene targets, and draws after the scene started.
inline std::atomic<std::uint64_t> reduced_draws{0}, scene_draws{0};
/// Wall time spent blocked in the scheduler (ns): waiting for the recording thread to drain,
/// for host copies before a submission or fence, and for GPU ticks.
inline std::atomic<std::uint64_t> sync_recording_ns{0}, host_copies_wait_ns{0}, tick_wait_ns{0},
    copy_threads_wait_ns{0}, host_copy_waits{0};
/// Small guest copies the waiting thread ran itself instead of waiting for the recording
/// thread to reach them (Scheduler::WaitHostCopies).
inline std::atomic<std::uint64_t> host_copies_helped{0};
struct WaitTimer {
    std::atomic<std::uint64_t>& total;
    std::chrono::steady_clock::time_point start = std::chrono::steady_clock::now();
    ~WaitTimer() {
        total.fetch_add(std::chrono::duration_cast<std::chrono::nanoseconds>(
                            std::chrono::steady_clock::now() - start).count(),
                        std::memory_order_relaxed);
    }
};
/// GPU thread rusage, refreshed after each graphics submission.
inline std::atomic<std::uint64_t> gpu_sys_us{0}, gpu_user_us{0}, gpu_invol_switches{0},
    gpu_vol_switches{0}, gpu_minor_faults{0};
/// Protection faults (signals) taken by the GPU thread itself.
inline std::atomic<std::uint64_t> gpu_signal_faults{0};
/// Protection changes: calls and pages, those removing write access (TLB shootdowns) apart.
inline std::atomic<std::uint64_t> protect_calls{0}, protect_pages{0}, protect_revoke_calls{0},
    protect_revoke_pages{0};
/// GPU tick waits by caller (BB_FRAME_STATS): the file and line that waited, its function, the
/// waiting thread, time and calls since the last report.
struct WaitSite {
    std::atomic<std::uint64_t> key{0};
    const char* file = nullptr;
    const char* function = nullptr;
    std::uint32_t line = 0;
    std::atomic<std::uint32_t> thread{0};
    std::atomic<std::uint64_t> ns{0}, calls{0};
};
inline WaitSite wait_sites[64];
inline void NoteWaitSite(const char* file, const char* function, std::uint32_t line,
                         std::uint32_t thread, std::uint64_t ns) {
    const std::uint64_t key = (reinterpret_cast<std::uintptr_t>(file) << 16) ^ line ^ 1;
    const std::uint32_t first = static_cast<std::uint32_t>((key * 0x9E3779B97F4A7C15ull) >> 58);
    for (std::uint32_t probe = 0; probe < 64; ++probe) {
        WaitSite& site = wait_sites[(first + probe) & 63];
        std::uint64_t seen = site.key.load(std::memory_order_acquire);
        if (seen == 0) {
            // Claimed with a placeholder first, so readers never see a key without its names.
            if (!site.key.compare_exchange_strong(seen, ~0ull, std::memory_order_acq_rel)) {
                if (seen != key) {
                    continue;
                }
            } else {
                site.file = file;
                site.function = function;
                site.line = line;
                site.key.store(key, std::memory_order_release);
                seen = key;
            }
        }
        if (seen == key) {
            site.thread.store(thread, std::memory_order_relaxed);
            site.ns.fetch_add(ns, std::memory_order_relaxed);
            site.calls.fetch_add(1, std::memory_order_relaxed);
            return;
        }
    }
}
} // namespace BbStats
