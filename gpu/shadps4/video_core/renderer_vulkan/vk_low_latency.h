// SPDX-FileCopyrightText: Copyright 2026 bbport contributors
// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include <chrono>
#include "common/types.h"
#include "video_core/renderer_vulkan/vk_common.h"

namespace Vulkan {
class Instance;
}

/// bbport: lower input latency: NVIDIA Reflex (VK_NV_low_latency2) or AMD Anti-Lag 2
/// (VK_AMD_anti_lag), chosen with BB_LOW_LATENCY=on|boost. The game's render thread waits after
/// it hands a frame to the GPU (FrameSubmitted) until the driver says the next one should begin,
/// so frames do not queue up between the game and the display: the game reads the pad later
/// relative to when its picture is shown.
///
/// A frame keeps one id from the game thread to the display: FrameSubmitted queues it,
/// the GPU thread takes it at the frame's flip (RenderSubmitEnd), and the presenter shows the
/// frame with it as its Vulkan present id (PresentStart/PresentEnd).
namespace Vulkan::LowLatency {

/// Whether BB_LOW_LATENCY asks for it (the extensions are enabled only then). "auto" (the
/// launcher's default) is On + Boost on NVIDIA (vendor 0x10DE) and off on other GPUs.
bool Wanted(u32 vendor_id);

/// After the device was made: picks Reflex or Anti-Lag 2 from what the Instance enabled.
void Init(const Instance& instance);

/// Reflex: the swapchain the markers and the sleep go to (null while it is recreated).
void OnSwapchain(vk::SwapchainKHR swapchain);
/// Reflex: chained into the swapchain's create info while Reflex is on.
const void* SwapchainCreateNext();

/// Game render thread, just before it submits a frame with its flip: the frame's id goes in
/// line for the GPU thread first. Pushed after the submit, a frame whose flip the GPU thread
/// reached before the game thread got there went without an id, and every later flip took the
/// id of the frame before it, for good (seen after a 100 ms stall: present pacing aimed at the
/// frame before and held none, the latency read 21.5 ms for 7.5).
void FrameSubmitting();
/// The submit after FrameSubmitting failed: its id leaves the line.
void FrameNotSubmitted();
/// Game render thread, after it submitted a frame with its flip.
void FrameSubmitted();
/// True when the frame limit is kept before the game starts a frame (low latency on with a
/// limit): VideoOut then shows a finished frame at once instead of holding it for its slot.
bool PacesFrames();
/// VideoOut, when the flip of game frame `id` arrives while PacesFrames(): the time to show it
/// no earlier than, its start plus the present-pacing lead (bbport_present_pacing.h); an empty
/// time point when there is nothing to wait for (no id, BB_PRESENT_PACING=0).
std::chrono::steady_clock::time_point PresentTarget(u64 id);
/// VideoOut, after waiting for a PresentTarget: the frame is shown now (spacing and wake-up
/// measurement).
void PresentShown(std::chrono::steady_clock::time_point target);
/// Low latency in the presets that flip on vblanks (30, 60, 90 FPS; BB_VBLANK_LIMIT=0 turns it
/// off): their rate is kept before the game starts a frame (PacesFrames is true), and VideoOut
/// flips a finished frame at once instead of on its tick. False until Initialized().
bool LimitsVblankPresets();
/// Init has run: LimitsVblankPresets is known (before the game's first frame).
bool Initialized();
/// VideoOut, while LimitsVblankPresets: the vblanks per flip the game asks for (its flip rate
/// plus one: 2 at 30 FPS on a 60 Hz vblank).
void VblanksPerFlip(u32 vblanks);
/// GPU thread, at the flip of a submitted frame: the frame's id (0 for other flips).
u64 RenderSubmitEnd();
/// GPU thread, after the flip's submission: the timeline value the frame's GPU work signals.
/// A Reflex sleep ends once the GPU has finished the frame before it (nothing left to run).
void FrameGpuWork(u64 id, vk::Semaphore semaphore, u64 value);
/// Presenter, around the present of a game frame (id 0: not a game frame, nothing is done).
void PresentStart(u64 id);
void PresentEnd(u64 id);
/// Presenter: the GPU work of game frame `id` is done when `semaphore` (timeline) reaches
/// `value`; logged as when the GPU finished it (measurement only).
void WatchGpu(u64 id, vk::Semaphore semaphore, u64 value);

} // namespace Vulkan::LowLatency
