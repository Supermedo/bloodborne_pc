// SPDX-FileCopyrightText: Copyright 2025-2026 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#include <algorithm>
#include <cmath>
#include <vector>
#include <chrono>
#include <cstdio>
#include <time.h>
#ifndef _WIN32
#include <sys/resource.h>
#else
#include <windows.h>
#endif
#include "common/assert.h"
#include "bbport_hang.h"
#include "bbport_frame_rate.h"
#include "bbport_settings.h"
#include "bbport_toggles.h"
#include "video_core/renderer_vulkan/vk_frame_capture.h"
#include "common/debug.h"
#include "common/thread.h"
#include "core/debug_state.h"
#include "core/emulator_settings.h"
#include "core/libraries/kernel/time.h"
#include "core/libraries/videoout/driver.h"
#include "core/libraries/videoout/videoout_error.h"
#include "imgui/renderer/imgui_core.h"
#include "video_core/amdgpu/liverpool.h"
#include "video_core/renderer_vulkan/vk_low_latency.h"
#include "video_core/renderer_vulkan/vk_presenter.h"
#include "video_core/renderer_vulkan/vk_scheduler.h"

extern std::unique_ptr<Vulkan::Presenter> presenter;
extern std::unique_ptr<AmdGpu::Liverpool> liverpool;

namespace Vulkan {
extern std::atomic<u64> g_bb_compile_ns;
extern std::atomic<u32> g_bb_compiles;
} // namespace Vulkan

namespace Libraries::VideoOut {

constexpr static bool Is32BppPixelFormat(PixelFormat format) {
    switch (format) {
    case PixelFormat::A8R8G8B8Srgb:
    case PixelFormat::A8B8G8R8Srgb:
    case PixelFormat::A2R10G10B10:
    case PixelFormat::A2R10G10B10Srgb:
    case PixelFormat::A2R10G10B10Bt2020Pq:
        return true;
    default:
        return false;
    }
}

constexpr u32 PixelFormatBpp(PixelFormat pixel_format) {
    switch (pixel_format) {
    case PixelFormat::A16R16G16B16Float:
        return 8;
    default:
        return 4;
    }
}

VideoOutDriver::VideoOutDriver(u32 width, u32 height) {
    main_port.resolution.full_width = width;
    main_port.resolution.full_height = height;
    main_port.resolution.pane_width = width;
    main_port.resolution.pane_height = height;
    const char* separate = std::getenv("BB_PRESENT_THREAD");
    separate_swap = !(separate && separate[0] == '0');
    if (separate_swap) {
        swap_thread = std::jthread([&](std::stop_token token) { SwapThread(token); });
    }
    present_thread = std::jthread([&](std::stop_token token) { PresentThread(token); });
}

void VideoOutDriver::RunPresenter(std::function<void()> work, bool if_idle) {
    if (!separate_swap) {
        work();
        return;
    }
    {
        std::scoped_lock lock{swap_mutex};
        if (if_idle && (swap_busy || !swap_queue.empty())) {
            return; // a redraw of the last frame is pointless while frames are queued
        }
        swap_queue.push_back(std::move(work));
    }
    swap_cv.notify_one();
}

void VideoOutDriver::SwapThread(std::stop_token token) {
    Common::SetCurrentThreadName("bb:Present");
    while (true) {
        std::function<void()> work;
        {
            std::unique_lock lock{swap_mutex};
            swap_busy = false;
            if (!swap_cv.wait(lock, token, [this] { return !swap_queue.empty(); })) {
                return;
            }
            work = std::move(swap_queue.front());
            swap_queue.pop_front();
            swap_busy = true;
        }
        work();
    }
}

VideoOutDriver::~VideoOutDriver() = default;

int VideoOutDriver::Open(const ServiceThreadParams* params) {
    if (main_port.is_open) {
        return ORBIS_VIDEO_OUT_ERROR_RESOURCE_BUSY;
    }
    main_port.is_open = true;
    liverpool->SetVoPort(&main_port);
    return 1;
}

void VideoOutDriver::Close(s32 handle) {
    std::scoped_lock lock{mutex};

    // Mark as closed
    main_port.is_open = false;
    main_port.flip_rate = 0;
    main_port.prev_index = -1;

    // Clear port information
    std::memset(main_port.buffer_labels.data(), 0, sizeof(main_port.buffer_labels));
    std::memset(main_port.groups.data(), 0, sizeof(main_port.groups));
    std::memset(&main_port.vblank_status, 0, sizeof(main_port.vblank_status));
    main_port.flip_status = FlipStatus{};

    // Re-initialize buffers
    std::memset(main_port.buffer_slots.data(), 0, sizeof(main_port.buffer_slots));
    for (auto& buffer : main_port.buffer_slots) {
        buffer.group_index = -1;
    }

    // Clear events
    for (auto event : main_port.flip_events) {
        auto equeue = Kernel::GetEqueue(event);
        if (equeue != nullptr) {
            equeue->RemoveEvent(static_cast<u64>(OrbisVideoOutInternalEventId::Flip),
                                Kernel::OrbisKernelEvent::Filter::VideoOut);
        }
    }
    main_port.flip_events.clear();
    for (auto event : main_port.vblank_events) {
        auto equeue = Kernel::GetEqueue(event);
        if (equeue != nullptr) {
            equeue->RemoveEvent(static_cast<u64>(OrbisVideoOutInternalEventId::Vblank),
                                Kernel::OrbisKernelEvent::Filter::VideoOut);
        }
    }
    main_port.vblank_events.clear();
}

VideoOutPort* VideoOutDriver::GetPort(int handle) {
    if (handle != 1) [[unlikely]] {
        return nullptr;
    }
    return &main_port;
}

int VideoOutDriver::RegisterBuffers(VideoOutPort* port, s32 startIndex, void* const* addresses,
                                    s32 bufferNum, const BufferAttribute* attribute) {
    const s32 group_index = port->FindFreeGroup();
    if (group_index >= MaxDisplayBufferGroups) {
        return ORBIS_VIDEO_OUT_ERROR_NO_EMPTY_SLOT;
    }

    if (startIndex + bufferNum > MaxDisplayBuffers || startIndex > MaxDisplayBuffers ||
        bufferNum > MaxDisplayBuffers) {
        LOG_ERROR(Lib_VideoOut,
                  "Attempted to register too many buffers startIndex = {}, bufferNum = {}",
                  startIndex, bufferNum);
        return ORBIS_VIDEO_OUT_ERROR_INVALID_VALUE;
    }

    const s32 end_index = startIndex + bufferNum;
    if (bufferNum > 0 &&
        std::any_of(port->buffer_slots.begin() + startIndex, port->buffer_slots.begin() + end_index,
                    [](auto& buffer) { return buffer.group_index != -1; })) {
        return ORBIS_VIDEO_OUT_ERROR_SLOT_OCCUPIED;
    }

    if (attribute->reserved0 != 0 || attribute->reserved1 != 0) {
        LOG_ERROR(Lib_VideoOut, "Invalid reserved members");
        return ORBIS_VIDEO_OUT_ERROR_INVALID_VALUE;
    }
    if (attribute->aspect_ratio != 0) {
        LOG_ERROR(Lib_VideoOut, "Invalid aspect ratio = {}", attribute->aspect_ratio);
        return ORBIS_VIDEO_OUT_ERROR_INVALID_ASPECT_RATIO;
    }
    if (attribute->width > attribute->pitch_in_pixel) {
        LOG_ERROR(Lib_VideoOut, "Buffer width {} is larger than pitch {}", attribute->width,
                  attribute->pitch_in_pixel);
        return ORBIS_VIDEO_OUT_ERROR_INVALID_PITCH;
    }
    if (attribute->tiling_mode < TilingMode::Tile || attribute->tiling_mode > TilingMode::Linear) {
        LOG_ERROR(Lib_VideoOut, "Invalid tilingMode = {}",
                  static_cast<u32>(attribute->tiling_mode));
        return ORBIS_VIDEO_OUT_ERROR_INVALID_TILING_MODE;
    }

    LOG_INFO(Lib_VideoOut,
             "startIndex = {}, bufferNum = {}, pixelFormat = {}, aspectRatio = {}, "
             "tilingMode = {}, width = {}, height = {}, pitchInPixel = {}, option = {:#x}",
             startIndex, bufferNum, GetPixelFormatString(attribute->pixel_format),
             attribute->aspect_ratio, static_cast<u32>(attribute->tiling_mode), attribute->width,
             attribute->height, attribute->pitch_in_pixel, attribute->option);

    auto& group = port->groups[group_index];
    std::memcpy(&group.attrib, attribute, sizeof(BufferAttribute));
    group.is_occupied = true;

    for (u32 i = 0; i < bufferNum; i++) {
        const uintptr_t address = reinterpret_cast<uintptr_t>(addresses[i]);
        port->buffer_slots[startIndex + i] = VideoOutBuffer{
            .group_index = group_index,
            .address_left = address,
            .address_right = 0,
        };
        Vulkan::FrameCapture::AddDisplayBuffer(address);

        // Reset flip label also when registering buffer
        port->buffer_labels[startIndex + i] = 0;
        port->SignalVoLabel();

        presenter->RegisterVideoOutSurface(group, address);
        LOG_INFO(Lib_VideoOut, "buffers[{}] = {:#x}", i + startIndex, address);
    }

    return group_index;
}

int VideoOutDriver::UnregisterBuffers(VideoOutPort* port, s32 attributeIndex) {
    if (attributeIndex >= MaxDisplayBufferGroups || !port->groups[attributeIndex].is_occupied) {
        LOG_ERROR(Lib_VideoOut, "Invalid attribute index {}", attributeIndex);
        return ORBIS_VIDEO_OUT_ERROR_INVALID_VALUE;
    }

    auto& group = port->groups[attributeIndex];
    group.is_occupied = false;

    for (auto& buffer : port->buffer_slots) {
        if (buffer.group_index != attributeIndex) {
            continue;
        }
        buffer.group_index = -1;
    }

    return ORBIS_OK;
}

int VideoOutDriver::ChangeBufferAttribute(VideoOutPort* port, s32 attributeIndex,
                                          const BufferAttribute* attribute) {
    if (attributeIndex >= MaxDisplayBufferGroups || !port->groups[attributeIndex].is_occupied) {
        LOG_ERROR(Lib_VideoOut, "Invalid attribute index {}", attributeIndex);
        return ORBIS_VIDEO_OUT_ERROR_INVALID_VALUE;
    }

    if (attribute->reserved0 != 0 || attribute->reserved1 != 0) {
        LOG_ERROR(Lib_VideoOut, "Invalid reserved members");
        return ORBIS_VIDEO_OUT_ERROR_INVALID_VALUE;
    }
    if (attribute->aspect_ratio != 0) {
        LOG_ERROR(Lib_VideoOut, "Invalid aspect ratio = {}", attribute->aspect_ratio);
        return ORBIS_VIDEO_OUT_ERROR_INVALID_ASPECT_RATIO;
    }
    if (attribute->width > attribute->pitch_in_pixel) {
        LOG_ERROR(Lib_VideoOut, "Buffer width {} is larger than pitch {}", attribute->width,
                  attribute->pitch_in_pixel);
        return ORBIS_VIDEO_OUT_ERROR_INVALID_PITCH;
    }
    if (attribute->tiling_mode < TilingMode::Tile || attribute->tiling_mode > TilingMode::Linear) {
        LOG_ERROR(Lib_VideoOut, "Invalid tilingMode = {}",
                  static_cast<u32>(attribute->tiling_mode));
        return ORBIS_VIDEO_OUT_ERROR_INVALID_TILING_MODE;
    }

    LOG_INFO(Lib_VideoOut,
             "attributeIndex = {}, pixelFormat = {}, aspectRatio = {}, "
             "tilingMode = {}, width = {}, height = {}, pitchInPixel = {}, option = {:#x}",
             attributeIndex, GetPixelFormatString(attribute->pixel_format), attribute->aspect_ratio,
             static_cast<u32>(attribute->tiling_mode), attribute->width, attribute->height,
             attribute->pitch_in_pixel, attribute->option);

    std::unique_lock lock{port->port_mutex};
    std::memcpy(&port->groups[attributeIndex].attrib, attribute, sizeof(BufferAttribute));
    return 0;
}

void VideoOutDriver::Flip(const Request& req) {
    BbHang::OnFlip(); // bbport: thread snapshots while no frame is shown
    BbFrameRate::OnFlip(); // bbport: per-frame values for the frame the game measured
    // Update HDR status before presenting, then present the frame (bbport: on the swap thread).
    RunPresenter([this, frame = req.frame, hdr = req.port->is_hdr] {
        presenter->SetHDR(hdr);
        presenter->Present(frame);
    });
    Vulkan::FrameCapture::OnFlip(req.index >= 0 ? req.port->buffer_slots[req.index].address_left
                                                : 0);

    // bbport: BB_FRAME_STATS=1 prints flip rate and frame time spread every 5 seconds.
    static const bool frame_stats = EmulatorSettingsImpl::Flag("BB_FRAME_STATS", false);
    if (frame_stats) {
        using Clock = std::chrono::steady_clock;
        static Clock::time_point window_start = Clock::now(), last = window_start;
        static u32 frames;
        static double worst_ms;
        const auto now = Clock::now();
        const double frame_ms = std::chrono::duration<double, std::milli>(now - last).count();
        worst_ms = std::max(worst_ms, frame_ms);
        static std::vector<double> intervals;
        intervals.push_back(frame_ms);
        last = now;
        // Stall diagnostics: what happened during a long frame.
        static u64 last_gpu_ns, last_images, last_image_bytes, last_buffer_bytes;
        static u64 last_t[6], last_minflt, last_sigf, last_pc, last_pp, last_rc, last_rp;
        const u64 pc = BbStats::protect_calls.load(), pp = BbStats::protect_pages.load(),
                  rc = BbStats::protect_revoke_calls.load(), rp = BbStats::protect_revoke_pages.load();
        const u64 minflt = BbStats::gpu_minor_faults.load(), sigf = BbStats::gpu_signal_faults.load();
        static u64 last_copy_cpu, last_copy_sys, last_copy_flt;
        const u64 copy_cpu = BbStats::t_copy_cpu.load(), copy_sys = BbStats::copy_sys_us.load(),
                  copy_flt = BbStats::copy_minflt.load();
        static u64 last_proc_flt, last_copy_ns, last_copy_bytes, last_rf, last_trf, last_twf,
            last_wf;
        const u64 rf = BbStats::read_faults.load(), trf = BbStats::t_read_faults.load(),
                  twf = BbStats::t_write_faults.load(), wf = BbStats::write_faults.load();
        static u64 last_fb, last_ftw, last_ft, last_fs, last_frw, last_fcpu, last_held, last_gw;
        const u64 fb = BbStats::t_fault_buffer.load(), ftw = BbStats::t_fault_tex_wait.load(),
                  ft = BbStats::t_fault_tex.load(), fs = BbStats::fault_tex_skips.load(),
                  frw = BbStats::t_fault_region_wait.load(),
                  fcpu = BbStats::t_write_faults_cpu.load(),
                  held = BbStats::t_upload_lock_held.load(),
                  gw = BbStats::t_gpu_region_wait.load();
        const u64 d_frw = frw - last_frw, d_fcpu = fcpu - last_fcpu, d_held = held - last_held,
                  d_gw = gw - last_gw;
        if (frame_ms > 40.0 && last_gpu_ns != 0) {
            std::printf("       fault handlers: %llu read faults %.1f ms, %llu write faults %.1f ms "
                        "(invalidations: buffer side %.1f ms, texture lock wait %.1f ms, texture "
                        "side %.1f ms, %llu without images); region lock wait %.1f ms, faulting "
                        "threads on CPU %.1f ms; GPU thread held region locks %.1f ms, waited "
                        "%.1f ms\n",
                        static_cast<unsigned long long>(rf - last_rf), (trf - last_trf) / 1e6,
                        static_cast<unsigned long long>(wf - last_wf), (twf - last_twf) / 1e6,
                        (fb - last_fb) / 1e6, (ftw - last_ftw) / 1e6, (ft - last_ft) / 1e6,
                        static_cast<unsigned long long>(fs - last_fs), (frw - last_frw) / 1e6,
                        (fcpu - last_fcpu) / 1e6, d_held / 1e6, d_gw / 1e6);
        }
        last_frw = frw;
        last_fcpu = fcpu;
        last_held = held;
        last_gw = gw;
        last_fb = fb;
        last_ftw = ftw;
        last_ft = ft;
        last_fs = fs;
        last_wf = wf;
        last_rf = rf;
        last_trf = trf;
        last_twf = twf;
        const u64 copy_ns = BbStats::t_copy.load(), copy_bytes = BbStats::copy_bytes.load();
        u64 proc_flt = 0;
#ifndef _WIN32
        if (rusage usage{}; getrusage(RUSAGE_SELF, &usage) == 0) {
            proc_flt = usage.ru_minflt;
        }
#endif
        const u64 t_now[6] = {BbStats::t_resident.load(), BbStats::t_protect.load(),
                              BbStats::t_image_create.load(), BbStats::t_refresh.load(),
                              BbStats::t_staging.load(), BbStats::t_host_wait.load()};
        static u64 last_draws, last_dispatches, last_subs, last_sys, last_user, last_invol, last_vol;
        const u64 draws = BbStats::draws.load(), dispatches = BbStats::dispatches.load(),
                  subs = BbStats::submissions.load(), sys_us = BbStats::gpu_sys_us.load(),
                  user_us = BbStats::gpu_user_us.load(), invol = BbStats::gpu_invol_switches.load(),
                  vol = BbStats::gpu_vol_switches.load();
        u64 gpu_ns = 0;
        if (const int clock = BbStats::gpu_thread_clock.load(); clock != -1) {
            timespec ts{};
            clock_gettime(static_cast<clockid_t>(clock), &ts);
            gpu_ns = u64(ts.tv_sec) * 1000000000ull + u64(ts.tv_nsec);
        }
        const u64 images = BbStats::images_registered.load();
        const u64 image_bytes = BbStats::image_upload_bytes.load();
        const u64 buffer_bytes = BbStats::buffer_upload_bytes.load();
        static u64 last_packets, last_commands, last_wf_normal, last_twf_normal;
        static struct {
            u64 frames, draws, packets, commands, on_cpu_ns, user_us, sys_us, protect_ns,
                write_faults, t_write_faults, region_wait, fault_cpu, held, gpu_wait;
        } normal{};
        if (frame_ms > 40.0 && last_gpu_ns != 0) {
            // The flip's steady-clock time (CLOCK_MONOTONIC on Linux) lines a stall up with a
            // profile taken with perf record -k CLOCK_MONOTONIC.
            std::printf("Stall: %.1f ms frame; GPU thread on CPU %.1f ms; %llu images registered, "
                        "%.1f MB image uploads, %.1f MB buffer uploads; flip at %.6f s\n",
                        frame_ms, (gpu_ns - last_gpu_ns) / 1e6,
                        static_cast<unsigned long long>(images - last_images),
                        (image_bytes - last_image_bytes) / 1e6,
                        (buffer_bytes - last_buffer_bytes) / 1e6,
                        std::chrono::duration<double>(now.time_since_epoch()).count());
            std::printf("       %llu draws, %llu dispatches, %llu submissions, %llu packets, %llu "
                        "commands; GPU thread user %.1f ms, kernel %.1f ms, %llu preempted, %llu "
                        "waits\n",
                        static_cast<unsigned long long>(draws - last_draws),
                        static_cast<unsigned long long>(dispatches - last_dispatches),
                        static_cast<unsigned long long>(subs - last_subs),
                        static_cast<unsigned long long>(BbStats::pm4_packets.load() - last_packets),
                        static_cast<unsigned long long>(BbStats::gpu_commands.load() - last_commands),
                        (user_us - last_user) / 1e3,
                        (sys_us - last_sys) / 1e3, static_cast<unsigned long long>(invol - last_invol),
                        static_cast<unsigned long long>(vol - last_vol));
        }
        // The same figures for frames under 20 ms, averaged per 5 s window ("Normal frames").
        if (frame_ms < 20.0 && last_gpu_ns != 0) {
            normal.frames += 1;
            normal.draws += draws - last_draws;
            normal.packets += BbStats::pm4_packets.load() - last_packets;
            normal.commands += BbStats::gpu_commands.load() - last_commands;
            normal.on_cpu_ns += gpu_ns - last_gpu_ns;
            normal.user_us += user_us - last_user;
            normal.sys_us += sys_us - last_sys;
            normal.protect_ns += BbStats::t_protect.load() - last_t[1];
            normal.write_faults += BbStats::write_faults.load() - last_wf_normal;
            normal.t_write_faults += BbStats::t_write_faults.load() - last_twf_normal;
            normal.region_wait += d_frw;
            normal.fault_cpu += d_fcpu;
            normal.held += d_held;
            normal.gpu_wait += d_gw;
        }
        last_packets = BbStats::pm4_packets.load();
        last_commands = BbStats::gpu_commands.load();
        last_wf_normal = BbStats::write_faults.load();
        last_twf_normal = BbStats::t_write_faults.load();
        if (frame_ms > 40.0 && last_gpu_ns != 0) {
            std::printf("       ms in: resident %.1f, protect %.1f, image create %.1f, "
                        "image refresh %.1f, staging %.1f, waiting for host copies %.1f\n",
                        (t_now[0] - last_t[0]) / 1e6, (t_now[1] - last_t[1]) / 1e6,
                        (t_now[2] - last_t[2]) / 1e6, (t_now[3] - last_t[3]) / 1e6,
                        (t_now[4] - last_t[4]) / 1e6, (t_now[5] - last_t[5]) / 1e6);
            std::printf("       GPU thread page faults %llu (process %llu), protection faults %llu; "
                        "protect calls %llu (%llu pages), of which write-revoking %llu (%llu pages)\n",
                        static_cast<unsigned long long>(minflt - last_minflt),
                        static_cast<unsigned long long>(proc_flt - last_proc_flt),
                        static_cast<unsigned long long>(sigf - last_sigf),
                        static_cast<unsigned long long>(pc - last_pc),
                        static_cast<unsigned long long>(pp - last_pp),
                        static_cast<unsigned long long>(rc - last_rc),
                        static_cast<unsigned long long>(rp - last_rp));
        }
        last_pc = pc;
        last_pp = pp;
        last_rc = rc;
        last_rp = rp;
        last_minflt = minflt;
        if (frame_ms > 40.0 && last_gpu_ns != 0 && copy_ns > last_copy_ns) {
            std::printf("       guest copies %.1f MB in %.1f thread-ms, %.1f ms on CPU (kernel %.1f ms, "
                        "%llu page faults in large copies) (%.2f GB/s per thread)\n",
                        (copy_bytes - last_copy_bytes) / 1e6, (copy_ns - last_copy_ns) / 1e6,
                        (copy_cpu - last_copy_cpu) / 1e6, (copy_sys - last_copy_sys) / 1e3,
                        static_cast<unsigned long long>(copy_flt - last_copy_flt),
                        double(copy_bytes - last_copy_bytes) / double(copy_ns - last_copy_ns));
        }
        last_copy_ns = copy_ns;
        last_copy_cpu = copy_cpu;
        last_copy_sys = copy_sys;
        last_copy_flt = copy_flt;
        last_copy_bytes = copy_bytes;
        last_proc_flt = proc_flt;
        last_sigf = sigf;
        std::copy(std::begin(t_now), std::end(t_now), std::begin(last_t));
        last_draws = draws;
        last_dispatches = dispatches;
        last_subs = subs;
        last_sys = sys_us;
        last_user = user_us;
        last_invol = invol;
        last_vol = vol;
        last_gpu_ns = gpu_ns;
        last_images = images;
        last_image_bytes = image_bytes;
        last_buffer_bytes = buffer_bytes;
        ++frames;
        const double window = std::chrono::duration<double>(now - window_start).count();
        if (window >= 5.0) {
            const u32 compiles = Vulkan::g_bb_compiles.exchange(0);
            const u64 compile_ns = Vulkan::g_bb_compile_ns.exchange(0);
            const u64 direct = Vulkan::Scheduler::direct_recordings.exchange(0);
            const u64 faults = BbStats::tracker_faults.exchange(0);
            // GPU command thread CPU time per draw: comparable between builds even when the scene
            // (and so the frame rate) differs a little.
            static u64 window_draws = 0, window_gpu_us = 0;
            const u64 all_draws = BbStats::draws.load();
            const u64 gpu_us = BbStats::gpu_user_us.load() + BbStats::gpu_sys_us.load();
            const double us_per_draw = all_draws > window_draws
                                           ? double(gpu_us - window_gpu_us) / (all_draws - window_draws)
                                           : 0.0;
            const double draws_per_frame = frames ? double(all_draws - window_draws) / frames : 0.0;
            window_draws = all_draws;
            window_gpu_us = gpu_us;
            std::printf("Frame stats: %.1f FPS, worst frame %.1f ms (vblank %u Hz); "
                        "%u shader/pipeline compiles, %.1f ms; %llu recorder syncs; "
                        "%.0f write faults/s, %lld hot pages; GPU thread %.2f us/draw, "
                        "%.0f draws/frame, idle %.1f%%; blocked: recorder %.1f%%, host copies "
                        "%.1f%% (%.0f/frame, %.0f copies/frame run while waiting), copy threads "
                        "%.1f%%, GPU ticks %.1f%%; "
                        "reduced-size draws %.0f/frame of %.0f in the scene\n",
                        frames / window, worst_ms, EmulatorSettings.GetVblankFrequency(), compiles,
                        compile_ns / 1e6, static_cast<unsigned long long>(direct),
                        faults / window, static_cast<long long>(BbStats::hot_pages.load()),
                        us_per_draw, draws_per_frame,
                        BbStats::gpu_idle_ns.exchange(0) / (window * 1e7),
                        BbStats::sync_recording_ns.exchange(0) / (window * 1e7),
                        BbStats::host_copies_wait_ns.exchange(0) / (window * 1e7),
                        frames ? double(BbStats::host_copy_waits.exchange(0)) / frames : 0.0,
                        frames ? double(BbStats::host_copies_helped.exchange(0)) / frames : 0.0,
                        BbStats::copy_threads_wait_ns.exchange(0) / (window * 1e7),
                        BbStats::tick_wait_ns.exchange(0) / (window * 1e7),
                        frames ? double(BbStats::reduced_draws.exchange(0)) / frames : 0.0,
                        frames ? double(BbStats::scene_draws.exchange(0)) / frames : 0.0);
            // GPU tick waits by caller (Scheduler::Wait): those over 0.2% of the window.
            {
                struct Seen {
                    const BbStats::WaitSite* site;
                    u64 ns, calls;
                };
                std::vector<Seen> seen;
                for (auto& site : BbStats::wait_sites) {
                    const u64 key = site.key.load(std::memory_order_acquire);
                    if (key == 0 || key == ~0ull) {
                        continue;
                    }
                    const u64 ns = site.ns.exchange(0), calls = site.calls.exchange(0);
                    if (ns > window * 2e6) {
                        seen.push_back({&site, ns, calls});
                    }
                }
                std::sort(seen.begin(), seen.end(),
                          [](const Seen& a, const Seen& b) { return a.ns > b.ns; });
                if (!seen.empty()) {
                    std::printf("GPU tick waits by caller:");
                    for (std::size_t i = 0; i < seen.size() && i < 8; ++i) {
                        const char* file = seen[i].site->file;
                        for (const char* p = file; *p; ++p) {
                            if (*p == '/' || *p == '\\') {
                                file = p + 1;
                            }
                        }
                        const u32 tid = seen[i].site->thread.load();
                        char name[64] = "";
#ifdef _WIN32
                        if (HANDLE thread = OpenThread(THREAD_QUERY_LIMITED_INFORMATION, FALSE, tid)) {
                            PWSTR description = nullptr;
                            if (SUCCEEDED(GetThreadDescription(thread, &description)) && description) {
                                WideCharToMultiByte(CP_UTF8, 0, description, -1, name, sizeof(name),
                                                    nullptr, nullptr);
                                LocalFree(description);
                            }
                            CloseHandle(thread);
                        }
#endif
                        std::printf(" %s:%u (%s %u) %.1f%% %.0f/s;", file, seen[i].site->line,
                                    name[0] ? name : "thread", tid, seen[i].ns / (window * 1e7),
                                    seen[i].calls / window);
                    }
                    std::printf("\n");
                }
            }
            // Frame pacing: spread of the guest flip intervals (judder that the mean hides).
            if (intervals.size() > 2) {
                std::vector<double> sorted = intervals;
                std::sort(sorted.begin(), sorted.end());
                const double median = sorted[sorted.size() / 2];
                double sum = 0, sq = 0;
                u32 spikes = 0;
                for (const double ms : intervals) {
                    sum += ms;
                    sq += ms * ms;
                    spikes += ms > 1.5 * median;
                }
                const double mean = sum / intervals.size();
                std::printf("Frame pacing: median %.2f ms, stddev %.2f ms, min %.2f ms, p1 %.2f ms, "
                            "p99 %.2f ms, %u frames over 1.5x median\n",
                            median, std::sqrt(std::max(0.0, sq / intervals.size() - mean * mean)),
                            sorted.front(), sorted[sorted.size() / 100],
                            sorted[std::min(sorted.size() - 1, sorted.size() * 99 / 100)], spikes);
            }
            if (normal.frames != 0 && BbStats::gpu_thread_clock.load() != -1) {
                const double n = double(normal.frames);
                std::printf("Normal frames (%llu under 20 ms), per frame: %.0f draws, %.0f packets, "
                            "%.1f commands; GPU thread on CPU %.1f ms, user %.1f ms, kernel %.1f "
                            "ms, protect %.2f ms; %.1f write faults %.2f ms (region lock wait "
                            "%.2f ms, on CPU %.2f ms); GPU thread held region locks %.2f ms, "
                            "waited %.2f ms\n",
                            static_cast<unsigned long long>(normal.frames), normal.draws / n,
                            normal.packets / n, normal.commands / n, normal.on_cpu_ns / n / 1e6,
                            normal.user_us / n / 1e3, normal.sys_us / n / 1e3,
                            normal.protect_ns / n / 1e6, normal.write_faults / n,
                            normal.t_write_faults / n / 1e6, normal.region_wait / n / 1e6,
                            normal.fault_cpu / n / 1e6, normal.held / n / 1e6,
                            normal.gpu_wait / n / 1e6);
            }
            normal = {};
            intervals.clear();
            window_start = now;
            frames = 0;
            worst_ms = 0;
        }
    }

    // Update flip status.
    auto* port = req.port;
    {
        std::unique_lock lock{port->port_mutex};
        auto& flip_status = port->flip_status;
        flip_status.count++;
        flip_status.process_time = Libraries::Kernel::sceKernelGetProcessTime();
        flip_status.tsc = Libraries::Kernel::sceKernelReadTsc();
        flip_status.flip_arg = req.flip_arg;
        flip_status.current_buffer = req.index;
        if (req.eop) {
            --flip_status.gc_queue_num;
        }
        --flip_status.flip_pending_num;
    }

    // Trigger flip events for the port.
    for (auto event : port->flip_events) {
        auto equeue = Kernel::GetEqueue(event);
        if (equeue != nullptr) {
            equeue->TriggerEvent(
                static_cast<u64>(OrbisVideoOutInternalEventId::Flip),
                Kernel::OrbisKernelEvent::Filter::VideoOut,
                reinterpret_cast<void*>(static_cast<u64>(OrbisVideoOutInternalEventId::Flip) |
                                        (req.flip_arg << 16)));
        }
    }

    // Reset prev flip label
    if (port->prev_index != -1) {
        port->buffer_labels[port->prev_index] = 0;
        port->SignalVoLabel();
    }
    // save to prev buf index
    port->prev_index = req.index;
}

void VideoOutDriver::DrawBlankFrame() {
    RunPresenter([this] {
        const auto empty_frame = presenter->PrepareBlankFrame(true);
        presenter->Present(empty_frame, false, false);
    }, true);
}

void VideoOutDriver::DrawLastFrame() {
    RunPresenter([this] {
        const auto frame = presenter->PrepareLastFrame();
        if (frame != nullptr) {
            presenter->Present(frame, true);
        }
    }, true);
}

bool VideoOutDriver::SubmitFlip(VideoOutPort* port, s32 index, s64 flip_arg,
                                bool is_eop /*= false*/) {
    {
        std::unique_lock lock{port->port_mutex};
        if (index != -1 && port->flip_status.flip_pending_num > 16) {
            LOG_ERROR(Lib_VideoOut, "Flip queue is full");
            return false;
        }

        if (is_eop) {
            ++port->flip_status.gc_queue_num;
        }
        ++port->flip_status.flip_pending_num; // integral GPU and CPU pending flips counter
        port->flip_status.submit_tsc = Libraries::Kernel::sceKernelReadTsc();
    }

    if (!is_eop) {
        // Non EOP flips can arrive from any thread so ask GPU thread to perform them
        liverpool->SendCommand([=, this]() { SubmitFlipInternal(port, index, flip_arg, is_eop); });
    } else {
        SubmitFlipInternal(port, index, flip_arg, is_eop);
    }

    return true;
}

void VideoOutDriver::SubmitFlipInternal(VideoOutPort* port, s32 index, s64 flip_arg, bool is_eop) {
    Vulkan::Frame* frame;
    if (index == -1) {
        frame = presenter->PrepareBlankFrame(false);
    } else {
        const auto& buffer = port->buffer_slots[index];
        ASSERT_MSG(buffer.group_index >= 0, "Trying to flip an unregistered buffer!");
        const auto& group = port->groups[buffer.group_index];
        frame = presenter->PrepareFrame(group, buffer.address_left);
    }
    // bbport: the game frame this flip shows, for the latency markers (vk_low_latency.h).
    if (frame) {
        frame->latency_id = is_eop && index != -1 ? Vulkan::LowLatency::RenderSubmitEnd() : 0;
        Vulkan::LowLatency::FrameGpuWork(frame->latency_id, frame->ready_semaphore,
                                         frame->ready_tick);
    }

    {
        std::scoped_lock lock{mutex};
        requests.push({
            .frame = frame,
            .port = port,
            .flip_arg = flip_arg,
            .index = index,
            .eop = is_eop,
        });
    }
    request_cv.notify_one();
}

void VideoOutDriver::PresentThread(std::stop_token token) {
    const std::chrono::nanoseconds vblank_period(1000000000 /
                                                 EmulatorSettings.GetVblankFrequency());

    Common::SetCurrentThreadName("shadPS4:PresentThread");
    Common::SetCurrentThreadRealtime(vblank_period);
#ifdef _WIN32
    // bbport: SetCurrentThreadRealtime does nothing on Windows: the thread that times the flips
    // ran at normal priority beside the game's busy threads and woke up to 4.7 ms late for a
    // frame's time (present pacing counted 10 to 24 late wake-ups every 5 seconds at 120 FPS).
    // It sleeps nearly all the time; BB_PRESENT_PRIORITY=0: as before.
    if (EmulatorSettingsImpl::Flag("BB_PRESENT_PRIORITY", true)) {
        Common::SetCurrentThreadPriority(Common::ThreadPriority::Critical);
    }
#endif

    Common::AccurateTimer timer{vblank_period};

    // bbport: frame limit (see EmulatorSettings::GetFrameLimit). A request waits in the queue
    // until its slot. The flip times are the frame times the game sees (flip status). Slots
    // used to stay on a fixed grid that "never lags behind by more than a period": the frame
    // after a late one was flipped early, and the millisecond sleeps of Windows woke the
    // limiter up to ~1 ms late, so single intervals of 6 ms (165 FPS) passed at a cap of 120.
    // Slots are now waited for precisely (PreciseSleepUntil), and the next one is a period
    // after the slot, but no earlier than a period minus `slack` after the flip made. Counting
    // only from the flip (PR #28 as proposed) added the wake-up delay to every frame: 116 FPS
    // at a cap of 120.
    const u32 frame_limit = EmulatorSettings.GetFrameLimit();
    // bbport: frame generation with FIFO presentation lowers the limit while it runs
    // (BbSettings::frame_gen_flip_limit, set by the Presenter).
    const auto period_now = [frame_limit] {
        const int fg_limit = BbSettings::Get().frame_gen_flip_limit.load(std::memory_order_relaxed);
        // bbport: low latency keeps the limit before the game starts a frame; a finished one is
        // shown at once (vk_low_latency.h).
        if (fg_limit <= 0 && Vulkan::LowLatency::PacesFrames()) {
            return std::chrono::nanoseconds(0);
        }
        const u32 limit = fg_limit > 0 && frame_limit ? std::min(frame_limit, u32(fg_limit))
                                                      : frame_limit;
        return limit ? std::chrono::nanoseconds(1000000000 / limit) : std::chrono::nanoseconds(0);
    };
    const auto next_slot = [&](std::chrono::steady_clock::time_point slot) {
        const auto frame_period = period_now();
        const auto slack = frame_period / 16;
        return std::max(slot + frame_period,
                        std::chrono::steady_clock::now() + frame_period - slack);
    };
    auto next_flip = std::chrono::steady_clock::now();
    std::printf("VideoOut: vblank %u Hz, frame limit %u FPS\n",
                EmulatorSettings.GetVblankFrequency(), frame_limit);

    const auto receive_request = [this] -> Request {
        std::scoped_lock lk{mutex};
        if (!requests.empty()) {
            const auto request = requests.front();
            requests.pop();
            return request;
        }
        return {};
    };

    // bbport: with a frame limit (uncapped presets) a queued flip is presented as soon as it
    // arrives and its slot allows, between vblanks, instead of on the next vblank tick. Uncapped
    // without a limit (frame cap "none", vblank 480 Hz) too: waiting for the next 2 ms tick, which
    // the millisecond timer woke up to a millisecond late, added up to 3 ms to a frame's time.
    bool immediate_flips = frame_limit != 0 || EmulatorSettings.GetVblankFrequency() >= 480;
    // bbport: low latency in the presets that flip on vblanks (LowLatency::LimitsVblankPresets):
    // their rate is kept before the game starts a frame, and a finished frame is flipped at once,
    // as with a frame limit. Known once Vulkan is up, before the game's first frame.
    bool vblank_limited = false;
    bool limit_known = immediate_flips;

    // bbport: the presets that flip on vblanks (30, 60, 90 FPS) wait for each tick precisely on a
    // fixed grid. The accurate timer slept on the millisecond timer and made up the error at the
    // next sleep: ticks, and so the frames, came 14.6 to 18 ms apart at 60 FPS (stddev 0.55 ms).
    // Up to 120 Hz only (the wait spins its last half millisecond); BB_PRECISE_VBLANK=0: as before.
    bool precise_ticks = !immediate_flips && EmulatorSettings.GetVblankFrequency() <= 120 &&
                         EmulatorSettingsImpl::Flag("BB_PRECISE_VBLANK", true);
    auto next_tick = std::chrono::steady_clock::now();
    const auto wait_for_tick = [&] {
        const auto now = std::chrono::steady_clock::now();
        if (now < next_tick) {
            Common::PreciseSleepUntil(next_tick);
        } else if (now - next_tick > vblank_period) {
            next_tick = now; // after a stall (debugger, hitch): no burst of ticks to catch up
        }
        next_tick += vblank_period;
    };

    // bbport: present pacing with low latency (bbport_present_pacing.h): a done frame waits for
    // its start plus the lead, so frames that start a period apart are also shown a period apart.
    const auto pace = [](const Request& request) {
        if (BbSettings::Get().frame_gen_flip_limit.load(std::memory_order_relaxed) > 0 ||
            !Vulkan::LowLatency::PacesFrames()) {
            return;
        }
        const auto target = Vulkan::LowLatency::PresentTarget(request.frame->latency_id);
        if (target > std::chrono::steady_clock::now()) {
            Common::PreciseSleepUntil(target);
        }
        Vulkan::LowLatency::PresentShown(target);
    };

    while (!token.stop_requested()) {
        if (!limit_known && Vulkan::LowLatency::Initialized()) {
            limit_known = true;
            vblank_limited = Vulkan::LowLatency::LimitsVblankPresets();
            if (vblank_limited) {
                immediate_flips = true;
                precise_ticks = false; // the limiter keeps the frames' times, not the ticks
            }
        }
        if (vblank_limited) {
            Vulkan::LowLatency::VblanksPerFlip(main_port.flip_rate + 1);
        }
        if (precise_ticks) {
            wait_for_tick();
        } else {
            timer.Start();
        }
        const auto tick_deadline = std::chrono::steady_clock::now() + vblank_period;

        if (DebugState.IsGuestThreadsPaused()) {
            DrawLastFrame();
            if (!precise_ticks) {
                timer.End();
            }
            continue;
        }

        // Check if it's time to take a request.
        auto& vblank_status = main_port.vblank_status;
        const auto now = std::chrono::steady_clock::now();
        // bbport: immediate flips keep their slots here too; vblank flips go by the vblank count.
        const bool flip_slot = !immediate_flips || now >= next_flip;
        const u32 vblanks = main_port.flip_rate + 1;
        if (flip_slot && (vblank_limited || vblank_status.count % vblanks == 0)) {
            const auto request = receive_request();
            if (request && immediate_flips) {
                next_flip = next_slot(next_flip);
            }
            if (!request) {
                // Dont draw too fast (precise ticks: one tick is the pace).
                if (precise_ticks || timer.GetTotalWait().count() < 0) {
                    if (!main_port.is_open) {
                        DrawBlankFrame();
                    } else if (ImGui::Core::MustKeepDrawing()) {
                        DrawLastFrame();
                    }
                }
            } else {
                pace(request);
                Flip(request);
                FRAME_END;
            }
        }

        {
            // Needs lock here as can be concurrently read by `sceVideoOutGetVblankStatus`
            std::scoped_lock lock{main_port.vo_mutex};

            // Trigger flip events for the port
            for (auto event : main_port.vblank_events) {
                auto equeue = Kernel::GetEqueue(event);
                if (equeue != nullptr) {
                    equeue->TriggerEvent(
                        static_cast<u64>(OrbisVideoOutInternalEventId::Vblank),
                        Kernel::OrbisKernelEvent::Filter::VideoOut,
                        reinterpret_cast<void*>(
                            static_cast<u64>(OrbisVideoOutInternalEventId::Vblank) |
                            (vblank_status.count << 16)));
                }
            }

            // Update vblank status
            vblank_status.count++;
            vblank_status.process_time = Libraries::Kernel::sceKernelGetProcessTime();
            vblank_status.tsc = Libraries::Kernel::sceKernelReadTsc();
            main_port.vblank_cv.notify_all();
        }

        if (!immediate_flips || (main_port.flip_rate != 0 && !vblank_limited)) {
            if (!precise_ticks) {
                timer.End();
            }
            continue;
        }
        while (!token.stop_requested()) {
            {
                std::unique_lock lk{mutex};
                if (!request_cv.wait_until(lk, tick_deadline,
                                           [&] { return !requests.empty(); })) {
                    break; // next vblank
                }
            }
            if (std::chrono::steady_clock::now() < next_flip) {
                if (next_flip >= tick_deadline) {
                    break;
                }
                Common::PreciseSleepUntil(next_flip);
            }
            const auto request = receive_request();
            if (request) {
                pace(request);
                next_flip = next_slot(next_flip);
                Flip(request);
                FRAME_END;
            }
        }
        // bbport: a flip's slot soon after this tick: the wait for the tick is precise too. A plain
        // sleep woke up to ~1 ms past the slot, more than the slack next_slot forgives, and that time
        // was lost: 118.5 FPS at a cap of 120. Other ticks may sleep as they did.
        if (next_flip > tick_deadline && next_flip - tick_deadline < vblank_period) {
            Common::PreciseSleepUntil(tick_deadline);
        } else {
            std::this_thread::sleep_until(tick_deadline);
        }
    }
}

} // namespace Libraries::VideoOut
