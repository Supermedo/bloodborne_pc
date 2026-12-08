/* Between rl_achievements.c and rl_ra.c. Not part of the public API. */
#ifndef RL_INTERNAL_H
#define RL_INTERNAL_H

#include "rl_achievements.h"

/* The library's own version, sent in the RetroAchievements User-Agent. */
#define RL_ACH_LIB_VERSION "1.2"

/* What rl_ach_init was given (console "" and read NULL before it ran). */
const char* rl__console(void);
rl_ach_read_fn rl__read_fn(void);
void* rl__read_ud(void);

/* Called by rl_ach_frame and rl_ach_shutdown. */
void rl__ra_frame(void);
void rl__ra_shutdown(void);

#endif
