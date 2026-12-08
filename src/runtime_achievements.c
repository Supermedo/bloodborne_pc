/* Recomp Achievements (RecompLauncher): the game's own trophies, passed on as named events.
 *
 * sceNpTrophyUnlockTrophy (runtime_services.c) tells this file which trophy the game unlocked; the
 * name below is what the list (docs/bloodborne-achievements.json) maps to an achievement. The names
 * must be the same as in that file (tests/test_achievements.py checks it).
 *
 * Outside RecompLauncher (no RL_SESSION) every call of the library returns straight away, so this
 * always ships. RL_ACH_TEST=<list.json> tests it without the launcher (docs/ACHIEVEMENTS.md). */
#define _GNU_SOURCE
#include "runtime.h"
#include "../third_party/rl-achievements/sdk/include/rl_achievements.h"
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

/* PS4 trophy id -> event name. 0 (the platinum) has none: finishing the list is "Mastered". */
static const char *const EVENTS[40] = {
    [1]="ending_yharnam_sunrise", [2]="ending_honoring_wishes", [3]="ending_childhoods_beginning",
    [4]="boss_yharnam_pthumerian_queen", [5]="all_hunter_weapons", [6]="all_hunter_tools",
    [7]="weapon_master", [8]="blood_gem_master", [9]="rune_master", [10]="enter_cainhurst",
    [11]="enter_the_choir", [12]="source_of_the_dream", [13]="nightmare_lecture_building",
    [14]="boss_father_gascoigne", [15]="boss_vicar_amelia", [16]="boss_shadow_of_yharnam",
    [17]="boss_rom", [18]="boss_one_reborn", [19]="boss_micolash", [20]="boss_mergos_wet_nurse",
    [21]="boss_cleric_beast", [22]="boss_blood_starved_beast", [23]="boss_witch_of_hemwick",
    [24]="boss_darkbeast_paarl", [25]="boss_amygdala", [26]="boss_martyr_logarius",
    [27]="boss_celestial_emissary", [28]="boss_ebrietas", [29]="blood_gem_contact",
    [30]="rune_contact", [31]="chalice_pthumeru", [32]="chalice_ailing_loran", [33]="chalice_isz",
    [34]="all_old_hunter_weapons", [35]="boss_orphan_of_kos", [36]="boss_ludwig",
    [37]="boss_lady_maria", [38]="boss_living_failures", [39]="boss_laurence",
};

static int started, save_pending;
static pthread_mutex_t start_lock = PTHREAD_MUTEX_INITIALIZER;

/* The library hears from the launcher (and finds it again if the link drops) in rl_ach_frame; the
 * game has no frame hook the runtime owns, so a thread calls it about 30 times a second. */
static void *pump(void *arg) {
    (void)arg;
    for (;;) {
        struct timespec nap = {0, 33 * 1000 * 1000};
        rl_ach_frame();
        nanosleep(&nap, NULL);
    }
    return NULL;
}

/* patches.py writes the cheats that are on (one per line) to BB_CHEATS_FILE: unlocks then count as Casual. */
static int cheats_on(void) {
    const char *path = getenv("BB_CHEATS_FILE");
    int c = 0;
    FILE *file = path && *path ? fopen(path, "r") : NULL;
    if (!file) return 0;
    c = fgetc(file);
    fclose(file);
    return c != EOF;
}

void runtime_achievements_start(void) {
    pthread_mutex_lock(&start_lock);
    if (started) { pthread_mutex_unlock(&start_lock); return; }
    started = 1;
    pthread_mutex_unlock(&start_lock);
    if (!getenv("RL_SESSION") && !getenv("RL_ACH_TEST")) return;
    rl_ach_set_info("bloodborne-pc", NULL);
    rl_ach_init("ps4", NULL, NULL);
    if (save_pending) rl_ach_save_loaded(); /* the save was mounted before the trophy context */
    if (cheats_on()) rl_ach_casual("cheats");
    pthread_t thread;
    if (!pthread_create(&thread, NULL, pump, NULL)) pthread_detach(thread);
}

/* The trophies the player already had (the log from earlier sessions): kept, never Ranked. */
void runtime_achievements_have(int id) {
    if (id > 0 && id < 40 && EVENTS[id]) rl_ach_event_earlier(EVENTS[id]);
}

void runtime_achievements_loaded(void) {
    pthread_mutex_lock(&start_lock);
    const int running = started;
    if (!running) save_pending = 1;
    pthread_mutex_unlock(&start_lock);
    if (running) rl_ach_save_loaded();
}

/* A trophy the game unlocked just now. */
void runtime_achievements_unlocked(int id) {
    if (id > 0 && id < 40 && EVENTS[id]) rl_ach_event(EVENTS[id]);
}

/* The in-game trophy pop-up stays hidden when the launcher shows its own toast. */
int runtime_achievements_quiet(void) { return rl_ach_quiet_toasts(); }
