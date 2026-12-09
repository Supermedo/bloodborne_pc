/*
 * RetroAchievements for recomps, part of rl-achievements.
 * Recomp Achievements License 1.0 (see LICENSE). Uses rcheevos (MIT) from RetroAchievements.org.
 *
 * Optional: build with RL_ACH_RETROACHIEVEMENTS=ON (CMake) or define RL_ACH_WITH_RA. Without it,
 * every call below does nothing and rl_ra_enable returns 0, so the same game code builds either way.
 *
 * It runs inside the game and talks to retroachievements.org directly. It never goes through
 * RecompLauncher: RetroAchievements unlocks don't count for Recomp Achievements, and the launcher
 * never sees the player's RetroAchievements account. It works with or without RecompLauncher.
 *
 * Casual (softcore) only. RetroAchievements allows recomps to use a game's existing set in casual
 * mode; there is no call to turn hardcore on.
 *
 *   rl_ach_init("n64", read_ram, NULL);              // as for Recomp Achievements: memory is shared
 *   rl_ra_enable("MyRecomp", "1.3.0");               // your game's name and version, sent as its User-Agent
 *   rl_ra_set_data_dir(config_dir);                  // where the sign-in is remembered (a token, never the password)
 *   rl_ra_on_notice(show_notice, NULL);              // unlock popups and other messages, drawn your way
 *   rl_ra_load_game_file(rom_path);                  // which RetroAchievements game this is, from the player's copy
 *   rl_ach_frame();                                  // once per frame, as before: checks both systems
 *
 *   rl_ra_login(user, password);                     // from your settings screen, first time only
 */
#ifndef RL_RETROACHIEVEMENTS_H
#define RL_RETROACHIEVEMENTS_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Show this wherever RetroAchievements is used: your sign-in screen, achievement list and credits. */
#define RL_RA_CREDIT "Powered by RetroAchievements (retroachievements.org)"

/* ---- turning it on ------------------------------------------------------- */

/* Turns RetroAchievements on. name: your game's own product name, letters, digits, '.', '_' and
 * '-' only (no spaces), never RecompLauncher's or another game's. version: your release version,
 * starting with a number that goes up with each release ("1.3.0", "1.3.0-beta2", "20261206").
 * Together they make the User-Agent RetroAchievements asks for, for example
 * "MyRecomp/1.3.0 (Windows 10.0) rl_achievements/2 rcheevos/12.4".
 * Call after rl_ach_init, which gives the console and the memory reader.
 * Returns 1 when on, 0 when it isn't built in, the name or version is refused, rl_ach_init hasn't
 * run, or the console has no RetroAchievements support. */
int rl_ra_enable(const char* name, const char* version);

/* 1 when the library was built with RetroAchievements. */
int rl_ra_available(void);

/* Folder where the sign-in is remembered (retroachievements.json: user name and token). Use your
 * game's own settings folder. Without it the player signs in each time the game starts.
 * Call before rl_ra_enable to sign in again automatically at start. */
void rl_ra_set_data_dir(const char* dir_utf8);

/* ---- signing in ------------------------------------------------------------ */

/* Signs in with the player's RetroAchievements user name and password. Only the token
 * RetroAchievements sends back is kept; the password is never stored. The answer arrives as a
 * notice (RL_RA_NOTICE_SIGNED_IN or RL_RA_NOTICE_SIGN_IN_FAILED) during a later rl_ach_frame or rl_ra_idle. */
void rl_ra_login(const char* user, const char* password);

/* Signs out and forgets the remembered sign-in. */
void rl_ra_logout(void);

/* ---- which game ------------------------------------------------------------ */

/* Tell it which RetroAchievements game this is. Pick one; call it once the game data is known.
 * If the player isn't signed in yet, it waits and loads after sign-in.
 *  - file: the player's own ROM or disc image (the original file, before any patching or
 *    extracting). The fingerprint RetroAchievements uses is worked out from it.
 *  - data: the same, already in memory.
 *  - hash: the fingerprint itself, when your recomp only accepts one exact copy of the game
 *    and you already checked it (for example the 32-character MD5 RetroAchievements lists for it).
 * If RetroAchievements doesn't know the copy, an RL_RA_NOTICE_GAME_NOT_FOUND notice says so and the
 * RetroAchievements part stays quiet for the session. */
void rl_ra_load_game_file(const char* path_utf8);
void rl_ra_load_game_data(const uint8_t* data, size_t size);
void rl_ra_load_game_hash(const char* hash);

/* The game reset (the console's reset button, back to the title screen by a reset). */
void rl_ra_reset(void);

/* Call about once a second while the game is paused (instead of rl_ach_frame), so sign-in,
 * sending unlocks and staying connected carry on. */
void rl_ra_idle(void);

/* 1: stop checking RetroAchievements' rules for now, for example while gameplay-changing mods or
 * cheats are on. 0: carry on. The rules expect the original game. */
void rl_ra_hold(int hold);

/* ---- where things stand ---------------------------------------------------- */

enum {
  RL_RA_OFF = 0,          /* not enabled, or not built in */
  RL_RA_SIGNED_OUT,       /* enabled, nobody signed in */
  RL_RA_SIGNING_IN,
  RL_RA_SIGNED_IN,        /* signed in, no game loaded yet */
  RL_RA_LOADING,
  RL_RA_ACTIVE,           /* signed in and the game's set is running */
  RL_RA_NO_GAME           /* signed in, but RetroAchievements doesn't know this copy or has no set */
};
int rl_ra_status(void);

/* The signed-in player's display name, or "" when nobody is signed in. */
const char* rl_ra_user(void);

/* The game's title on RetroAchievements, or "" before one is loaded. */
const char* rl_ra_game_title(void);

/* ---- notices: popups and messages ---------------------------------------- */

enum {
  RL_RA_NOTICE_SIGNED_IN = 1,   /* text: "Signed in as <name>" */
  RL_RA_NOTICE_SIGN_IN_FAILED,     /* text: why (wrong password, no connection) */
  RL_RA_NOTICE_SIGN_IN_AGAIN,  /* the remembered sign-in no longer works: ask the player to sign in again */
  RL_RA_NOTICE_GAME_READY,         /* title: the game; text: "3 of 40 achievements unlocked" or "No achievements yet" */
  RL_RA_NOTICE_GAME_NOT_FOUND,     /* RetroAchievements doesn't know this copy of the game */
  RL_RA_NOTICE_UNLOCK,             /* title: the achievement; text: its description; points; image_url */
  RL_RA_NOTICE_COMPLETED,          /* every achievement in the set unlocked: title "Completed <game>" */
  RL_RA_NOTICE_PROGRESS,           /* progress on a measured achievement: title the achievement, text "12/30" */
  RL_RA_NOTICE_PROGRESS_HIDE,      /* hide the progress popup */
  RL_RA_NOTICE_CHALLENGE_SHOW,     /* a challenge is under way: show the achievement's small icon */
  RL_RA_NOTICE_CHALLENGE_HIDE,
  RL_RA_NOTICE_SERVER_ERROR,       /* RetroAchievements refused something: text says what */
  RL_RA_NOTICE_DISCONNECTED,       /* offline: unlocks are kept and sent later */
  RL_RA_NOTICE_RECONNECTED         /* back online: everything waiting was sent */
};

typedef struct rl_ra_notice_t {
  int kind;               /* one of the RL_RA_ values above */
  uint32_t id;            /* the achievement's RetroAchievements id, when there is one */
  const char* title;      /* ready to show, never NULL */
  const char* text;       /* ready to show, never NULL */
  const char* image_url;  /* a picture to show with it (badge or game icon), or "" */
  uint32_t points;        /* the achievement's points, or 0 */
} rl_ra_notice_t;

/* Called on the thread that calls rl_ach_frame or rl_ra_idle, never from another thread.
 * The strings are only valid during the call. Label RetroAchievements popups as RetroAchievements,
 * so players can tell them from Recomp Achievements ones (RecompLauncher shows those).
 * Without a callback, notices are written to stderr. */
typedef void (*rl_ra_notice_fn)(const rl_ra_notice_t* notice, void* ud);
void rl_ra_on_notice(rl_ra_notice_fn fn, void* ud);

/* ---- the achievement list, for your own screen ----------------------------- */

typedef struct rl_ra_achievement_t {
  const char* group;      /* "Unlocked", "Locked", "Almost There", "Unsupported" and so on */
  uint32_t id;
  const char* title;
  const char* description;
  uint32_t points;
  int unlocked;           /* 1 when the player has it */
  const char* progress;   /* "12/30", or "" */
  const char* image_url;  /* the badge (unlocked) or the greyed badge (locked) */
} rl_ra_achievement_t;

/* Calls fn once per achievement in the loaded set, in the order to show them. Returns how many.
 * The strings are only valid during the call. */
typedef void (*rl_ra_list_fn)(const rl_ra_achievement_t* achievement, void* ud);
int rl_ra_list(rl_ra_list_fn fn, void* ud);

/* ---- save states ------------------------------------------------------------ */

/* Only for recomps with save states: keep RetroAchievements' rule progress with the state so
 * half-done rules carry on correctly after loading it. rl_ra_state_load(NULL, 0) for a state
 * saved without it. */
size_t rl_ra_state_size(void);
int rl_ra_state_save(uint8_t* buffer, size_t size);
int rl_ra_state_load(const uint8_t* buffer, size_t size);

/* ---- internet ------------------------------------------------------------- */

/* Built in: WinHTTP on Windows, the system's libcurl on Linux and macOS (loaded when first
 * needed, so there is nothing to link). Games with their own HTTP code, or on other systems
 * (Android), can give it here instead. fn must send the request (POST when post_data isn't NULL,
 * with content_type and user_agent as headers) and call done(token, status, body, length) once,
 * from any thread. status: the HTTP status code, or -1 when it couldn't connect. */
typedef void (*rl_ra_http_done_fn)(void* token, int status, const char* body, size_t length);
typedef void (*rl_ra_http_fn)(const char* url, const char* post_data, const char* content_type,
                              const char* user_agent, rl_ra_http_done_fn done, void* token, void* ud);
void rl_ra_set_http(rl_ra_http_fn fn, void* ud);

/* The User-Agent being sent, for your logs or an About screen. "" before rl_ra_enable. */
const char* rl_ra_user_agent(void);

/* Optional: rcheevos' own log lines, for your log file. */
typedef void (*rl_ra_log_fn)(const char* line, void* ud);
void rl_ra_on_log(rl_ra_log_fn fn, void* ud);

/* Tests only: another server instead of retroachievements.org. */
void rl_ra_set_host(const char* host);

/* Stops RetroAchievements and frees everything. rl_ach_shutdown calls it too. */
void rl_ra_shutdown(void);

#ifdef __cplusplus
}
#endif

#endif
