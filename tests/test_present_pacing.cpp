// SPDX-License-Identifier: GPL-2.0-or-later
// Present pacing (bbport_present_pacing.h): frames that start a period apart and take a varying
// time are shown a period apart; the lead follows the slow end, falls slowly, and stays under the
// period; after a late frame the next ones are not early. Plain arithmetic: no game, no GPU.
#include "bbport_present_pacing.h"
#include <cassert>
#include <cmath>
#include <cstdio>
#include <vector>

using BbPresentPacing::Pacer;

// The intervals between shown frames when frame n starts at n * period and is done after done[n].
static std::vector<double> Shown(const std::vector<double>& done, double period, Pacer& pacer) {
    std::vector<double> at;
    for (std::size_t n = 0; n < done.size(); ++n) {
        const double start = n * period;
        const double ready = start + done[n];
        at.push_back(std::max(ready, pacer.Show(start, ready, period)));
    }
    std::vector<double> intervals;
    for (std::size_t n = 1; n < at.size(); ++n) {
        intervals.push_back(at[n] - at[n - 1]);
    }
    return intervals;
}

static double Spread(const std::vector<double>& v, std::size_t from) {
    double lo = 1e9, hi = -1e9;
    for (std::size_t i = from; i < v.size(); ++i) {
        lo = std::min(lo, v[i]);
        hi = std::max(hi, v[i]);
    }
    return hi - lo;
}

static void TestSteadyOutput() {
    // 120 FPS, frames done after 4 to 6 ms in a repeating pattern (the measured 4.9 ms, worst 6).
    const double period = 1000.0 / 120;
    std::vector<double> done;
    for (int n = 0; n < 1200; ++n) {
        done.push_back(4.0 + 2.0 * ((n * 37) % 100) / 100.0);
    }
    Pacer pacer;
    const auto intervals = Shown(done, period, pacer);
    // Unpaced, the spread is the spread of the done times: 2 ms. Paced, after the first window:
    // at most the 5% above the 95th percentile (0.1 ms here) plus the slow fall.
    assert(Spread(intervals, Pacer::Window) < 0.25);
    assert(pacer.lead() > 5.8 && pacer.lead() < 6.3);
    std::printf("steady: lead %.2f ms, spread %.3f ms\n", pacer.lead(),
                Spread(intervals, Pacer::Window));
}

static void TestHitchDoesNotHold() {
    const double period = 1000.0 / 120;
    Pacer pacer;
    for (int n = 0; n < 200; ++n) {
        pacer.Lead(5.0, period);
    }
    const double before = pacer.lead();
    assert(std::fabs(before - 5.15) < 1e-9);
    // A 50 ms hitch: the lead never reaches the period, so the next frames are not held a frame.
    const double hitch = pacer.Lead(50.0, period);
    assert(hitch <= period - Pacer::Headroom + 1e-9);
    // One slow frame is not the 95th percentile of the window: the lead stays where it was.
    assert(std::fabs(hitch - before) < 1e-9);
}

static void TestRisesAtOnceFallsSlowly() {
    const double period = 1000.0 / 120;
    Pacer pacer;
    for (int n = 0; n < 200; ++n) {
        pacer.Lead(4.0, period);
    }
    // The frames become slower (a heavier scene): the lead follows within the window.
    for (int n = 0; n < 20; ++n) {
        pacer.Lead(6.0, period);
    }
    assert(pacer.lead() > 6.1);
    // Faster again: once the slow frames leave the window, the lead falls by period/400 per
    // frame, not at once.
    double last = pacer.lead();
    for (int n = 0; n < 400; ++n) {
        const double lead = pacer.Lead(4.0, period);
        assert(last - lead <= period / Pacer::FallDivisor + 1e-9);
        last = lead;
    }
    assert(std::fabs(pacer.lead() - 4.15) < 1e-9);
}

static void TestLateFrameThenEarly() {
    // 120 FPS, frames done after 5 ms, every 50th after 7 ms (late for the lead).
    const double period = 1000.0 / 120;
    std::vector<double> done;
    for (int n = 0; n < 1200; ++n) {
        done.push_back(n % 50 == 49 ? 7.0 : 5.0);
    }
    Pacer pacer;
    const auto intervals = Shown(done, period, pacer);
    double shortest = 1e9;
    for (std::size_t i = Pacer::Window; i < intervals.size(); ++i) {
        shortest = std::min(shortest, intervals[i]);
    }
    // Without the spacing rule the frame after a late one came 1.85 ms early (6.48 ms).
    assert(shortest >= period - period / Pacer::SpacingDivisor - 1e-9);
    std::printf("late frames: shortest interval %.3f ms (period %.3f)\n", shortest, period);
}

static void TestHitchDoesNotHoldNext() {
    // A frame done 40 ms late: the spacing rule does not hold the next one past its start plus
    // the period minus the headroom.
    const double period = 1000.0 / 120;
    Pacer pacer;
    for (int n = 0; n < 200; ++n) {
        const double start = n * period;
        pacer.Show(start, start + 5.0, period);
    }
    double start = 200 * period;
    pacer.Show(start, start + 40.0, period); // the hitch
    start = 201 * period;
    const double show = pacer.Show(start, start + 5.0, period);
    assert(show <= start + period - Pacer::Headroom + 1e-9);
}

static void TestLateWakeMovesSpacing() {
    // The wait for a frame woke 1.4 ms late: the next frame is spaced from the real time.
    const double period = 1000.0 / 120;
    Pacer pacer;
    double shown = 0;
    for (int n = 0; n < 200; ++n) {
        const double start = n * period;
        const double show = pacer.Show(start, start + 5.0, period);
        shown = n == 199 ? show + 1.4 : show; // the last one woke late
        pacer.Shown(shown);
    }
    const double start = 200 * period;
    const double next = pacer.Show(start, start + 5.0, period);
    assert(next - shown >= period - period / Pacer::SpacingDivisor - 1e-9);
}

static void TestNoPeriod() {
    Pacer pacer;
    assert(pacer.Lead(5.0, 0.0) == 0.0);
    assert(pacer.Lead(5.0, 0.4) == 0.0);
}

int main() {
    TestSteadyOutput();
    TestHitchDoesNotHold();
    TestRisesAtOnceFallsSlowly();
    TestLateFrameThenEarly();
    TestHitchDoesNotHoldNext();
    TestLateWakeMovesSpacing();
    TestNoPeriod();
    std::printf("present pacing: all tests passed\n");
    return 0;
}
