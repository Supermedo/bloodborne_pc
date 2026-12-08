// SPDX-FileCopyrightText: Copyright 2026 bbport contributors
// SPDX-License-Identifier: GPL-2.0-or-later

#include <array>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <algorithm>
#include <condition_variable>
#include <deque>
#include <thread>
#include <mutex>
#include <string_view>
#include <cmath>
#include <vector>
#include "bbport_present_pacing.h"
#include "bbport_settings.h"
#include "common/logging/log.h"
#include "common/thread.h"
#include "core/emulator_settings.h"
#include "video_core/renderer_vulkan/vk_instance.h"
#include "video_core/renderer_vulkan/vk_low_latency.h"

namespace Vulkan::LowLatency {

namespace {

enum class Mode { Off, Reflex, AntiLag, Pacing }; // Pacing: no driver support, the limit only

struct State {
    Mode mode = Mode::Off;
    bool boost = false;
    /// The frame limit, kept here before each frame starts (FrameSubmitted). A frame held for
    /// its slot after it was made waited there a frame or two: the latency doubled.
    std::chrono::nanoseconds period{};
    std::chrono::steady_clock::time_point next_start{};
    VkDevice device = VK_NULL_HANDLE;

    std::mutex mutex; ///< the swapchain against the markers and the sleep (other threads)
    VkSwapchainKHR swapchain = VK_NULL_HANDLE;
    VkSemaphore sleep_semaphore = VK_NULL_HANDLE; ///< Reflex: timeline the driver signals
    u64 sleep_value = 0;
    /// bbport: the Reflex sleep is bounded by the usual frame time (ReflexSleep): its running
    /// estimate (frame start to frame start, outliers clipped) and the last frame start.
    double frame_ms = 0.0;
    std::chrono::steady_clock::time_point last_frame_start{};
    /// bbport: each submitted frame's GPU work (FrameGpuWork): its timeline semaphore and value.
    struct GpuWork {
        u64 id;
        VkSemaphore semaphore;
        u64 value;
    };
    std::mutex gpu_work_mutex;
    std::array<GpuWork, 64> gpu_work{};
    VkSwapchainLatencyCreateInfoNV swapchain_info{
        .sType = VK_STRUCTURE_TYPE_SWAPCHAIN_LATENCY_CREATE_INFO_NV,
        .latencyModeEnable = VK_TRUE,
    };

    /// The time from the game starting a frame to its present, always measured (also with low
    /// latency off, to compare): shown by the FPS counter (BbSettings::latency_ms), and with
    /// BB_FRAME_STATS=1 or BB_LATENCY_LOG=1 logged every 5 seconds.
    bool measure = true;
    bool log = false;
    double smoothed_ms = 0.0;
    std::mutex measure_mutex;
    /// One frame's way: the game starts it, submits it, the GPU thread reaches its flip, the
    /// presenter starts presenting it.
    struct Times {
        u64 id;
        std::chrono::steady_clock::time_point start, submit, flip, present;
    };
    std::array<Times, 64> times{};
    std::chrono::steady_clock::time_point window{};
    double latency_ms = 0.0, latency_max_ms = 0.0;
    std::array<double, 4> parts_ms{}; ///< game, GPU thread, waiting to present, present
    double gpu_done_ms = 0.0; ///< from the game starting a frame to the GPU finishing it
    u32 gpu_done_frames = 0;
    // The GPU watcher: waits for each game frame's GPU work (WatchGpu).
    struct GpuWatch {
        u64 id;
        VkSemaphore semaphore;
        u64 value;
    };
    std::mutex watch_mutex;
    std::condition_variable watch_cv;
    std::deque<GpuWatch> watches;
    std::thread watcher;
    u32 latency_frames = 0;

    u64 frame = 1; ///< the frame the game works on (game render thread)
    std::mutex queue_mutex;
    std::deque<u64> submitted; ///< submitted, not flipped yet (game thread to GPU thread)

    /// bbport: present pacing (bbport_present_pacing.h); BB_PRESENT_PACING=0 turns it off.
    /// Only the VideoOut present thread uses the pacer.
    bool present_pacing = true;
    BbPresentPacing::Pacer pacer;
    const std::chrono::steady_clock::time_point pacing_epoch = std::chrono::steady_clock::now();
    double lead_sum_ms = 0.0, held_sum_ms = 0.0, late_wake_max_ms = 0.0;
    u32 lead_frames = 0, held_frames = 0, late_wakes = 0;
    /// The time between presents of game frames, what frame-time graphs (RTSS, PresentMon)
    /// show: logged with the latency (measure_mutex).
    std::chrono::steady_clock::time_point last_present{};
    std::vector<double> present_intervals;

    /// bbport: low latency in the presets that flip on vblanks (30, 60, 90 FPS): their rate is
    /// kept before the game starts a frame, as with a frame limit, and VideoOut flips a finished
    /// frame at once. `period` is then one vblank; a frame takes `preset_vblanks` of them (2 in
    /// the 30 FPS preset, where the game waits for two vblanks itself) or the game's flip rate,
    /// which VideoOut tells. BB_VBLANK_LIMIT=0: flips on the vblanks, as before.
    bool vblank_limit = false;
    u32 preset_vblanks = 1;
    std::atomic<u32> vblanks_per_flip{1};
    std::atomic<bool> initialized{false};
};

State state;

// What "auto" became for this GPU (Wanted), else empty.
std::string_view resolved;

std::string_view Setting() {
    if (!resolved.empty()) {
        return resolved;
    }
    const char* env = std::getenv("BB_LOW_LATENCY");
    return env ? std::string_view{env} : std::string_view{};
}

void Marker(VkLatencyMarkerNV marker, u64 id) {
    std::scoped_lock lock{state.mutex};
    if (!state.swapchain) {
        return;
    }
    const VkSetLatencyMarkerInfoNV info{
        .sType = VK_STRUCTURE_TYPE_SET_LATENCY_MARKER_INFO_NV,
        .presentID = id,
        .marker = marker,
    };
    VULKAN_HPP_DEFAULT_DISPATCHER.vkSetLatencyMarkerNV(state.device, state.swapchain, &info);
}

void AntiLag(VkAntiLagStageAMD stage, u64 id) {
    const VkAntiLagPresentationInfoAMD presentation{
        .sType = VK_STRUCTURE_TYPE_ANTI_LAG_PRESENTATION_INFO_AMD,
        .stage = stage,
        .frameIndex = id,
    };
    const VkAntiLagDataAMD data{
        .sType = VK_STRUCTURE_TYPE_ANTI_LAG_DATA_AMD,
        .mode = VK_ANTI_LAG_MODE_ON_AMD,
        .maxFPS = 0, // the limit is kept in FrameSubmitted
        .pPresentationInfo = &presentation,
    };
    VULKAN_HPP_DEFAULT_DISPATCHER.vkAntiLagUpdateAMD(state.device, &data);
}

// Reflex: the driver signals the semaphore when the next frame should begin.
void ReflexSleep(u64 submitted) {
    u64 value = 0;
    {
        std::scoped_lock lock{state.mutex};
        if (!state.swapchain) {
            return;
        }
        value = ++state.sleep_value;
        const VkLatencySleepInfoNV info{
            .sType = VK_STRUCTURE_TYPE_LATENCY_SLEEP_INFO_NV,
            .signalSemaphore = state.sleep_semaphore,
            .value = value,
        };
        if (VULKAN_HPP_DEFAULT_DISPATCHER.vkLatencySleepNV(state.device, state.swapchain, &info) !=
            VK_SUCCESS) {
            return;
        }
    }
    // Bounded: nothing is presented while the window is minimized.
    const VkSemaphoreWaitInfo wait{
        .sType = VK_STRUCTURE_TYPE_SEMAPHORE_WAIT_INFO,
        .semaphoreCount = 1,
        .pSemaphores = &state.sleep_semaphore,
        .pValues = &value,
    };
    // bbport: also bounded by twice the usual frame time (at least 4 ms). After a hitch the
    // driver slept 9-35 ms with the game, our GPU thread and the GPU idle (owner logs
    // 2026-12-07, ~6 slow frames a minute). A frame started early only waits for the GPU later,
    // as it would without Reflex. BB_REFLEX_CAP=<factor> (0: the driver's sleep only).
    static const double cap_factor = [] {
        const char* env = std::getenv("BB_REFLEX_CAP");
        return env ? std::strtod(env, nullptr) : 2.0;
    }();
    u64 timeout_ns = 100'000'000;
    if (cap_factor > 0.0 && state.frame_ms > 0.0) {
        timeout_ns = static_cast<u64>(std::clamp(cap_factor * state.frame_ms, 4.0, 100.0) * 1e6);
    }
    const auto sleep_start = std::chrono::steady_clock::now();
    // bbport: the sleep also ends once the GPU has finished the frame the game just submitted:
    // the GPU then has nothing to run until the game makes the next one, and every further
    // millisecond of sleep is a millisecond the whole emulator stands still. On the owner's
    // route the driver went on sleeping 5-15 ms after that (rig 2026-12-07, 10-37 ms sleeps
    // at a usual 4-5 ms frame). The frame's GPU work is known once our GPU thread has flipped
    // it (FrameGpuWork); until then the driver's sleep is checked every millisecond.
    // BB_REFLEX_GPU_WAKE=0: the driver's sleep only (with the bound above).
    static const bool gpu_wake = [] {
        const char* env = std::getenv("BB_REFLEX_GPU_WAKE");
        return !(env && env[0] == '0');
    }();
    const auto deadline = sleep_start + std::chrono::nanoseconds(timeout_ns);
    VkResult result = VK_TIMEOUT;
    bool gpu_idle = false;
    while (true) {
        const auto now = std::chrono::steady_clock::now();
        if (now >= deadline) {
            result = VK_TIMEOUT;
            break;
        }
        const u64 left_ns = u64(
            std::chrono::duration_cast<std::chrono::nanoseconds>(deadline - now).count());
        if (!gpu_wake) {
            result = VULKAN_HPP_DEFAULT_DISPATCHER.vkWaitSemaphores(state.device, &wait, left_ns);
            break;
        }
        State::GpuWork work{};
        {
            std::scoped_lock lock{state.gpu_work_mutex};
            const auto& entry = state.gpu_work[submitted % state.gpu_work.size()];
            if (entry.id == submitted) {
                work = entry;
            }
        }
        if (!work.semaphore) {
            const u64 slice_ns = std::min<u64>(left_ns, 1'000'000);
            result = VULKAN_HPP_DEFAULT_DISPATCHER.vkWaitSemaphores(state.device, &wait, slice_ns);
            if (result == VK_TIMEOUT && slice_ns < left_ns) {
                continue;
            }
            break;
        }
        const std::array<VkSemaphore, 2> semaphores{state.sleep_semaphore, work.semaphore};
        const std::array<u64, 2> values{value, work.value};
        const VkSemaphoreWaitInfo any{
            .sType = VK_STRUCTURE_TYPE_SEMAPHORE_WAIT_INFO,
            .flags = VK_SEMAPHORE_WAIT_ANY_BIT,
            .semaphoreCount = 2,
            .pSemaphores = semaphores.data(),
            .pValues = values.data(),
        };
        result = VULKAN_HPP_DEFAULT_DISPATCHER.vkWaitSemaphores(state.device, &any, left_ns);
        if (result == VK_SUCCESS) {
            u64 reached = 0;
            VULKAN_HPP_DEFAULT_DISPATCHER.vkGetSemaphoreCounterValue(
                state.device, state.sleep_semaphore, &reached);
            gpu_idle = reached < value;
        }
        break;
    }
    const auto sleep_end = std::chrono::steady_clock::now();
    if (state.last_frame_start != std::chrono::steady_clock::time_point{}) {
        // Down fast, up slowly and clipped: a hitch hardly moves it.
        const double interval =
            std::chrono::duration<double, std::milli>(sleep_end - state.last_frame_start).count();
        if (state.frame_ms <= 0.0) {
            state.frame_ms = std::min(interval, 50.0);
        } else if (interval < state.frame_ms) {
            state.frame_ms += 0.2 * (interval - state.frame_ms);
        } else {
            state.frame_ms += 0.02 * (std::min(interval, 2.0 * state.frame_ms) - state.frame_ms);
        }
    }
    state.last_frame_start = sleep_end;
    const double slept_ms =
        std::chrono::duration<double, std::milli>(sleep_end - sleep_start).count();
    if (state.log && (slept_ms > 4.0 || result == VK_TIMEOUT)) {
        std::printf("Reflex sleep: %.1f ms%s (usual frame %.1f ms)\n", slept_ms,
                    gpu_idle                 ? ", ended: the GPU had finished the frame"
                    : result == VK_TIMEOUT ? ", cut at the bound"
                                           : "",
                    state.frame_ms);
    }
}

bool Active() {
    return state.mode != Mode::Off || state.measure;
}

const char* ModeName() {
    switch (state.mode) {
    case Mode::Reflex:
        return state.boost ? "NVIDIA Reflex + Boost" : "NVIDIA Reflex";
    case Mode::AntiLag:
        return "AMD Anti-Lag 2";
    case Mode::Pacing:
        return "low latency pacing";
    default:
        return "low latency off";
    }
}

bool Flag(const char* name) {
    const char* env = std::getenv(name);
    return env && env[0] == '1';
}

// The time between game frames the limit keeps: the frame limit's, or the vblank preset's.
std::chrono::nanoseconds FramePeriod() {
    if (!state.vblank_limit) {
        return state.period;
    }
    return state.period *
           std::max(state.preset_vblanks, state.vblanks_per_flip.load(std::memory_order_relaxed));
}

} // namespace


void WatchLoop() {
    while (true) {
        State::GpuWatch watch;
        {
            std::unique_lock lock{state.watch_mutex};
            state.watch_cv.wait(lock, [] { return !state.watches.empty(); });
            watch = state.watches.front();
            state.watches.pop_front();
        }
        const VkSemaphoreWaitInfo wait{
            .sType = VK_STRUCTURE_TYPE_SEMAPHORE_WAIT_INFO,
            .semaphoreCount = 1,
            .pSemaphores = &watch.semaphore,
            .pValues = &watch.value,
        };
        if (VULKAN_HPP_DEFAULT_DISPATCHER.vkWaitSemaphores(state.device, &wait, 1'000'000'000) !=
            VK_SUCCESS) {
            continue;
        }
        const auto now = std::chrono::steady_clock::now();
        std::scoped_lock lock{state.measure_mutex};
        const auto& times = state.times[watch.id % state.times.size()];
        if (times.id == watch.id) {
            state.gpu_done_ms +=
                std::chrono::duration<double, std::milli>(now - times.start).count();
            ++state.gpu_done_frames;
        }
    }
}

bool Wanted(u32 vendor_id) {
    // bbport: auto is Reflex + Boost on NVIDIA. Without it the driver lowers the GPU clocks while
    // the game's threads wait on the card, and a CPU-bound frame then waits longer still
    // (another Bloodborne port measured an RTX 3070 at 50 FPS without Boost, 106 with it).
    if (Setting() == "auto") {
        resolved = vendor_id == 0x10DE ? "boost" : "off";
        std::printf("Low latency: auto, %s\n",
                    resolved == "boost" ? "NVIDIA: Reflex + Boost" : "off on this GPU");
    }
    const auto setting = Setting();
    return setting == "on" || setting == "boost";
}

void Init(const Instance& instance) {
    // VideoOut waits for this before it asks LimitsVblankPresets (every return below).
    struct Initialized {
        ~Initialized() {
            state.initialized.store(true, std::memory_order_release);
        }
    } initialized;
    state.log = Flag("BB_FRAME_STATS") || Flag("BB_LATENCY_LOG");
    if (const char* pacing = std::getenv("BB_PRESENT_PACING")) {
        state.present_pacing = pacing[0] != '0';
    }
    state.device = instance.GetDevice();
    if (state.log) {
        state.watcher = std::thread{WatchLoop};
        state.watcher.detach();
    }
    if (const u32 limit = EmulatorSettings.GetFrameLimit()) {
        state.period = std::chrono::nanoseconds(1'000'000'000 / limit);
    }
    if (!Wanted(instance.GetVendorID())) {
        // VRR with V-Sync: the frame is paced before it starts, or V-Sync and the limiter
        // would each hold it (a frame or two of latency).
        if (EmulatorSettings.IsVrr() && state.period.count()) {
            state.mode = Mode::Pacing;
            BbSettings::Get().latency_mode.store(4);
        }
        return;
    }
    state.device = instance.GetDevice();
    state.boost = Setting() == "boost";
    if (instance.IsNvLowLatencyEnabled()) {
        const VkSemaphoreTypeCreateInfo type{
            .sType = VK_STRUCTURE_TYPE_SEMAPHORE_TYPE_CREATE_INFO,
            .semaphoreType = VK_SEMAPHORE_TYPE_TIMELINE,
        };
        const VkSemaphoreCreateInfo info{
            .sType = VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO,
            .pNext = &type,
        };
        if (VULKAN_HPP_DEFAULT_DISPATCHER.vkCreateSemaphore(state.device, &info, nullptr,
                                                            &state.sleep_semaphore) ==
            VK_SUCCESS) {
            state.mode = Mode::Reflex;
        }
    } else if (instance.IsAmdAntiLagEnabled()) {
        state.mode = Mode::AntiLag;
    } else {
        state.mode = Mode::Pacing;
    }
    BbSettings::Get().latency_mode.store(state.mode == Mode::Reflex    ? (state.boost ? 2 : 1)
                                         : state.mode == Mode::AntiLag ? 3
                                         : state.mode == Mode::Pacing  ? 4
                                                                       : 0);
    switch (state.mode) {
    case Mode::Reflex:
        std::printf("Low latency: NVIDIA Reflex%s\n", state.boost ? " + Boost" : "");
        break;
    case Mode::AntiLag:
        std::printf("Low latency: AMD Anti-Lag 2\n");
        break;
    case Mode::Pacing:
        std::printf("Low latency: frame pacing only (this GPU or driver has neither NVIDIA Reflex, "
                    "VK_NV_low_latency2, nor AMD Anti-Lag 2, VK_AMD_anti_lag)\n");
        break;
    case Mode::Off:
        break;
    }
    // bbport: the presets that flip on vblanks. There the game makes a frame only once the frame
    // two before it was flipped, and VideoOut held each one for its tick: a finished frame
    // waited behind the one before it, 50 ms from the game starting a frame to its present at
    // 60 FPS (measured, 2026-12-06). Kept before the game starts a frame instead, the rate is
    // the same and the frame is shown when done: 7.5 ms at 60 FPS, 6 ms at 30.
    const char* vblank_limit = std::getenv("BB_VBLANK_LIMIT");
    const u32 vblank_hz = EmulatorSettings.GetVblankFrequency();
    if (!state.period.count() && vblank_hz <= 120 && !(vblank_limit && vblank_limit[0] == '0')) {
        state.vblank_limit = true;
        state.period = std::chrono::nanoseconds(1'000'000'000 / vblank_hz);
        // The preset (BB_FPS): 30 on a 60 Hz vblank is the game's own 30 FPS, at flip rate 0.
        if (const char* fps = std::getenv("BB_FPS")) {
            const long rate = std::strtol(fps, nullptr, 10);
            if (rate > 0 && rate < long(vblank_hz)) {
                state.preset_vblanks = std::max(1u, u32((vblank_hz + rate / 2) / rate));
            }
        }
        std::printf("Low latency: the %u FPS preset (%u Hz vblank) keeps its rate before each "
                    "frame, a finished frame is flipped at once\n",
                    vblank_hz / state.preset_vblanks, vblank_hz);
    }
}

const void* SwapchainCreateNext() {
    return state.mode == Mode::Reflex ? &state.swapchain_info : nullptr;
}

void OnSwapchain(vk::SwapchainKHR swapchain) {
    if (state.mode != Mode::Reflex) {
        return;
    }
    std::scoped_lock lock{state.mutex};
    state.swapchain = swapchain;
    if (!swapchain) {
        // A game thread waiting for the old swapchain's signal goes on.
        const VkSemaphoreSignalInfo signal{
            .sType = VK_STRUCTURE_TYPE_SEMAPHORE_SIGNAL_INFO,
            .semaphore = state.sleep_semaphore,
            .value = ++state.sleep_value,
        };
        VULKAN_HPP_DEFAULT_DISPATCHER.vkSignalSemaphore(state.device, &signal);
        return;
    }
    const VkLatencySleepModeInfoNV mode{
        .sType = VK_STRUCTURE_TYPE_LATENCY_SLEEP_MODE_INFO_NV,
        .lowLatencyMode = VK_TRUE,
        .lowLatencyBoost = state.boost ? VK_TRUE : VK_FALSE,
        .minimumIntervalUs = 0, // the limit is kept in FrameSubmitted
    };
    const auto result =
        VULKAN_HPP_DEFAULT_DISPATCHER.vkSetLatencySleepModeNV(state.device, swapchain, &mode);
    if (result != VK_SUCCESS) {
        LOG_WARNING(Render_Vulkan, "Reflex: the driver did not take the sleep mode ({})",
                    static_cast<int>(result));
    }
}

void FrameSubmitting() {
    if (!Active()) {
        return;
    }
    std::scoped_lock lock{state.queue_mutex};
    // Flips that never came (a frame the game dropped) must not hold the ids back.
    while (state.submitted.size() >= 8) {
        state.submitted.pop_front();
    }
    state.submitted.push_back(state.frame);
}

void FrameNotSubmitted() {
    if (!Active()) {
        return;
    }
    std::scoped_lock lock{state.queue_mutex};
    if (!state.submitted.empty() && state.submitted.back() == state.frame) {
        state.submitted.pop_back();
    }
}

void FrameSubmitted() {
    if (!Active()) {
        return;
    }
    const u64 frame = state.frame;
    if (state.measure) {
        std::scoped_lock lock{state.measure_mutex};
        auto& times = state.times[frame % state.times.size()];
        if (times.id == frame) {
            times.submit = std::chrono::steady_clock::now();
        }
    }
    if (state.mode == Mode::Reflex) {
        Marker(VK_LATENCY_MARKER_SIMULATION_END_NV, frame);
        Marker(VK_LATENCY_MARKER_RENDERSUBMIT_START_NV, frame);
    }
    const u64 next = state.frame = frame + 1;
    if (state.mode == Mode::Reflex) {
        ReflexSleep(frame);
        Marker(VK_LATENCY_MARKER_SIMULATION_START_NV, next);
        Marker(VK_LATENCY_MARKER_INPUT_SAMPLE_NV, next);
    } else if (state.mode == Mode::AntiLag) {
        AntiLag(VK_ANTI_LAG_STAGE_INPUT_AMD, next); // waits in the driver
    }
    if (PacesFrames()) {
        // As VideoOut's limiter did: the next start a period after the slot, but no earlier
        // than a period minus a little after this one (a late frame does not make the next
        // one early).
        const auto period = FramePeriod();
        const auto now = std::chrono::steady_clock::now();
        if (state.next_start > now) {
            Common::PreciseSleepUntil(state.next_start);
        }
        const auto started = std::chrono::steady_clock::now();
        state.next_start = std::max(state.next_start + period, started + period - period / 16);
    }
    if (state.measure) {
        std::scoped_lock lock{state.measure_mutex};
        const auto now = std::chrono::steady_clock::now();
        state.times[next % state.times.size()] = {next, now, now, now, now};
    }
}

bool PacesFrames() {
    return state.mode != Mode::Off && state.period.count() != 0;
}

bool LimitsVblankPresets() {
    return state.initialized.load(std::memory_order_acquire) && state.vblank_limit;
}

bool Initialized() {
    return state.initialized.load(std::memory_order_acquire);
}

void VblanksPerFlip(u32 vblanks) {
    state.vblanks_per_flip.store(std::max(vblanks, 1u), std::memory_order_relaxed);
}

std::chrono::steady_clock::time_point PresentTarget(u64 id) {
    using namespace std::chrono;
    if (!id || !state.present_pacing || !PacesFrames()) {
        return {};
    }
    steady_clock::time_point start;
    {
        std::scoped_lock lock{state.measure_mutex};
        const auto& times = state.times[id % state.times.size()];
        if (times.id != id) {
            return {};
        }
        start = times.start;
    }
    const auto period = FramePeriod();
    const auto now = steady_clock::now();
    const auto ms = [](steady_clock::time_point t) {
        return duration<double, std::milli>(t - state.pacing_epoch).count();
    };
    const double show_ms =
        state.pacer.Show(ms(start), ms(now), duration<double, std::milli>(period).count());
    {
        std::scoped_lock lock{state.measure_mutex};
        state.lead_sum_ms += show_ms - ms(start);
        ++state.lead_frames;
        if (show_ms > ms(now)) {
            state.held_sum_ms += show_ms - ms(now);
            ++state.held_frames;
        }
    }
    return state.pacing_epoch + duration_cast<nanoseconds>(duration<double, std::milli>(show_ms));
}

void PresentShown(std::chrono::steady_clock::time_point target) {
    using namespace std::chrono;
    const auto now = steady_clock::now();
    state.pacer.Shown(duration<double, std::milli>(now - state.pacing_epoch).count());
    if (target == steady_clock::time_point{} || now <= target) {
        return;
    }
    const double late_ms = duration<double, std::milli>(now - target).count();
    std::scoped_lock lock{state.measure_mutex};
    state.late_wake_max_ms = std::max(state.late_wake_max_ms, late_ms);
    state.late_wakes += late_ms > 0.25;
}

void FrameGpuWork(u64 id, vk::Semaphore semaphore, u64 value) {
    if (!id || !semaphore || state.mode != Mode::Reflex) {
        return;
    }
    std::scoped_lock lock{state.gpu_work_mutex};
    state.gpu_work[id % state.gpu_work.size()] = {id, static_cast<VkSemaphore>(semaphore), value};
}

u64 RenderSubmitEnd() {
    if (!Active()) {
        return 0;
    }
    u64 id = 0;
    {
        std::scoped_lock lock{state.queue_mutex};
        if (!state.submitted.empty()) {
            id = state.submitted.front();
            state.submitted.pop_front();
        }
    }
    if (id && state.mode == Mode::Reflex) {
        Marker(VK_LATENCY_MARKER_RENDERSUBMIT_END_NV, id);
    }
    const auto now = std::chrono::steady_clock::now();
    if (id && state.measure) {
        std::scoped_lock lock{state.measure_mutex};
        auto& times = state.times[id % state.times.size()];
        if (times.id == id) {
            times.flip = now;
        }
    }
    return id;
}

void PresentStart(u64 id) {
    if (!id) {
        return;
    }
    if (state.measure) {
        std::scoped_lock lock{state.measure_mutex};
        const auto now = std::chrono::steady_clock::now();
        auto& times = state.times[id % state.times.size()];
        if (times.id == id) {
            times.present = now;
        }
        if (state.log) {
            if (state.last_present != std::chrono::steady_clock::time_point{}) {
                state.present_intervals.push_back(
                    std::chrono::duration<double, std::milli>(now - state.last_present).count());
            }
            state.last_present = now;
        }
    }
    if (state.mode == Mode::Reflex) {
        Marker(VK_LATENCY_MARKER_PRESENT_START_NV, id);
    } else if (state.mode == Mode::AntiLag) {
        AntiLag(VK_ANTI_LAG_STAGE_PRESENT_AMD, id);
    }
}

void PresentEnd(u64 id) {
    if (id && state.mode == Mode::Reflex) {
        Marker(VK_LATENCY_MARKER_PRESENT_END_NV, id);
    }
    if (!id || !state.measure) {
        return;
    }
    const auto now = std::chrono::steady_clock::now();
    std::scoped_lock lock{state.measure_mutex};
    const auto& times = state.times[id % state.times.size()];
    if (times.id == id) {
        const auto span = [](auto from, auto to) {
            return std::chrono::duration<double, std::milli>(to - from).count();
        };
        const double ms = span(times.start, now);
        state.parts_ms[0] += span(times.start, times.submit);
        state.parts_ms[1] += span(times.submit, times.flip);
        state.parts_ms[2] += span(times.flip, times.present);
        state.parts_ms[3] += span(times.present, now);
        state.latency_ms += ms;
        state.latency_max_ms = std::max(state.latency_max_ms, ms);
        ++state.latency_frames;
        // Smoothed over about a second for the counter; loading hitches do not stick.
        const double sample = std::min(ms, 250.0);
        state.smoothed_ms = state.smoothed_ms == 0.0
                                ? sample
                                : state.smoothed_ms + (sample - state.smoothed_ms) * 0.02;
        BbSettings::Get().latency_ms.store(float(state.smoothed_ms), std::memory_order_relaxed);
    }
    if (state.window == std::chrono::steady_clock::time_point{}) {
        state.window = now;
    }
    if (now - state.window >= std::chrono::seconds(5)) {
        if (state.latency_frames && state.log) {
            const double n = state.latency_frames;
            std::printf("Latency: %.1f ms from the game starting a frame to its present (worst "
                        "%.1f ms, %u frames, %s): game %.1f, GPU thread %.1f, waiting to present "
                        "%.1f, present %.1f ms; GPU finished it at %.1f ms\n",
                        state.latency_ms / n, state.latency_max_ms, state.latency_frames,
                        ModeName(), state.parts_ms[0] / n, state.parts_ms[1] / n,
                        state.parts_ms[2] / n, state.parts_ms[3] / n,
                        state.gpu_done_frames ? state.gpu_done_ms / state.gpu_done_frames : 0.0);
        }
        // bbport: the time between presents of game frames (what RTSS and PresentMon graph).
        if (state.log && state.present_intervals.size() > 2) {
            auto& v = state.present_intervals;
            std::vector<double> sorted = v;
            std::sort(sorted.begin(), sorted.end());
            const double median = sorted[sorted.size() / 2];
            double sum = 0, sq = 0;
            u32 spikes = 0;
            for (const double ms : v) {
                sum += ms;
                sq += ms * ms;
                spikes += ms > 1.5 * median;
            }
            const double mean = sum / v.size();
            std::printf("Present pacing: median %.2f ms, stddev %.2f ms, min %.2f ms, p1 %.2f ms, "
                        "p99 %.2f ms, %u over 1.5x median; ",
                        median, std::sqrt(std::max(0.0, sq / v.size() - mean * mean)),
                        sorted.front(), sorted[sorted.size() / 100],
                        sorted[std::min(sorted.size() - 1, sorted.size() * 99 / 100)], spikes);
            if (state.lead_frames) {
                std::printf("pacing lead %.2f ms, %u of %u frames held %.2f ms on average; "
                            "%u waits woke over 0.25 ms late (worst %.2f ms)\n",
                            state.lead_sum_ms / state.lead_frames, state.held_frames,
                            state.lead_frames,
                            state.held_frames ? state.held_sum_ms / state.held_frames : 0.0,
                            state.late_wakes, state.late_wake_max_ms);
            } else {
                std::printf("%s\n", !PacesFrames()         ? "no low latency limit"
                                    : state.present_pacing ? "pacing on, no frames yet"
                                                           : "present pacing off");
            }
        }
        state.present_intervals.clear();
        state.lead_sum_ms = state.held_sum_ms = state.late_wake_max_ms = 0.0;
        state.lead_frames = state.held_frames = state.late_wakes = 0;
        state.window = now;
        state.latency_ms = state.latency_max_ms = 0.0;
        state.parts_ms = {};
        state.gpu_done_ms = 0.0;
        state.gpu_done_frames = 0;
        state.latency_frames = 0;
    }
}


void WatchGpu(u64 id, vk::Semaphore semaphore, u64 value) {
    if (!id || !state.log || !semaphore) {
        return;
    }
    {
        std::scoped_lock lock{state.watch_mutex};
        if (state.watches.size() < 16) {
            state.watches.push_back({id, semaphore, value});
        }
    }
    state.watch_cv.notify_one();
}

} // namespace Vulkan::LowLatency
