// SPDX-FileCopyrightText: Copyright 2026 bbport contributors
// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

// bbport: present pacing with low latency (NVIDIA Reflex, AMD Anti-Lag 2, VRR pacing).
//
// Low latency keeps the frame limit where a frame starts (LowLatency::FrameSubmitted), so frames
// start a period apart, but each one was shown as soon as it was done. The time a frame takes
// (game thread, then GPU thread) varies by a millisecond or two, and so did the time between
// presents: 6.7 to 9.5 ms at a cap of 120 (stddev 0.4 ms), the uneven frame-time graph players
// measured, while without low latency (frames queued, 25 ms of latency) it was 0.06 ms.
//
// A done frame is now held until its start plus a lead that follows the slow end of the recent
// frames: the 98th percentile of the last Window frames plus Margin. Frames done before that are
// shown a period apart; the few later ones are shown at once. The lead rises at once to a slower
// percentile and falls slowly, a period/400 per frame, so its changes do not show. A frame is
// also not shown sooner than a period minus period/32 after the one before: after a late frame
// the next ones are not early (a short interval right after the long one), they come back to the
// grid in steps of period/32. Neither rule holds a frame past its start plus the period minus
// Headroom, so a hitch does not hold the frames after it. The cost is the spread itself, about a
// millisecond of latency. With the 95th percentile and no spacing rule the presents still spread
// 0.18 ms (stddev) at 120 FPS: the 5% late frames and the early ones after them.
//
// Plain arithmetic in milliseconds, no clock: tests/test_present_pacing.cpp.

#include <algorithm>
#include <array>
#include <cstddef>

namespace BbPresentPacing {

class Pacer {
public:
    static constexpr std::size_t Window = 120;
    static constexpr double Margin = 0.15;    ///< ms above the 95th percentile
    static constexpr double Headroom = 0.5;   ///< ms the lead stays under the period
    static constexpr double FallDivisor = 400; ///< the lead falls by period/400 per frame
    static constexpr double SpacingDivisor = 32; ///< shown at least period - period/32 apart
    static constexpr std::size_t Percentile = 98;

    /// `start_ms`, `now_ms`: this frame's start and now, the frame being done (milliseconds from
    /// any fixed time). Returns the time to show it no earlier than.
    double Show(double start_ms, double now_ms, double period_ms) {
        const double lead = Lead(now_ms - start_ms, period_ms);
        double show = start_ms + lead;
        if (shown_ && period_ms > Headroom) {
            const double spaced = last_shown_ + period_ms - period_ms / SpacingDivisor;
            const double latest = start_ms + period_ms - Headroom;
            show = std::max(show, std::min(spaced, latest));
        }
        last_shown_ = std::max(show, now_ms);
        shown_ = true;
        return show;
    }

    /// After the wait: the frame was shown at `now_ms`. A wait that woke late (the thread was
    /// not scheduled in time) moves the spacing on from the real time, so the next frame is not
    /// early by the lateness.
    void Shown(double now_ms) {
        last_shown_ = std::max(last_shown_, now_ms);
    }

    /// `done_ms`: from this frame's start to it being ready to show. Returns the lead: show the
    /// frame no earlier than start + lead.
    double Lead(double done_ms, double period_ms) {
        if (period_ms <= Headroom) {
            return 0.0;
        }
        samples_[next_] = std::max(0.0, done_ms);
        next_ = (next_ + 1) % Window;
        count_ = std::min(count_ + 1, Window);

        std::array<double, Window> sorted{};
        std::copy_n(samples_.begin(), count_, sorted.begin());
        const std::size_t rank = count_ * Percentile / 100;
        std::nth_element(sorted.begin(), sorted.begin() + rank, sorted.begin() + count_);
        const double target = std::clamp(sorted[rank] + Margin, 0.0, period_ms - Headroom);

        if (target > lead_) {
            lead_ = target;
        } else {
            lead_ = std::max(target, lead_ - period_ms / FallDivisor);
        }
        return lead_;
    }

    double lead() const {
        return lead_;
    }

private:
    std::array<double, Window> samples_{};
    std::size_t next_ = 0;
    std::size_t count_ = 0;
    double lead_ = 0.0;
    double last_shown_ = 0.0;
    bool shown_ = false;
};

} // namespace BbPresentPacing
