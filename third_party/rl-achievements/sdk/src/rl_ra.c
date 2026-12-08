/* RetroAchievements for recomps, part of rl-achievements. Recomp Achievements License 1.0, see LICENSE.
 * Uses rcheevos' rc_client (MIT, RetroAchievements.org).
 *
 * Everything here runs on the game's thread: rl_ach_frame / rl_ra_idle hand over finished internet
 * requests and raise the notices. Requests themselves run on short-lived worker threads. */
#include "rl_retroachievements.h"
#include "rl_internal.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef RL_ACH_WITH_RA

/* Built without RetroAchievements: every call does nothing. */
int rl_ra_enable(const char* name, const char* version) { (void)name; (void)version; return 0; }
int rl_ra_available(void) { return 0; }
void rl_ra_set_data_dir(const char* dir) { (void)dir; }
void rl_ra_login(const char* user, const char* password) { (void)user; (void)password; }
void rl_ra_logout(void) {}
void rl_ra_load_game_file(const char* path) { (void)path; }
void rl_ra_load_game_data(const uint8_t* data, size_t size) { (void)data; (void)size; }
void rl_ra_load_game_hash(const char* hash) { (void)hash; }
void rl_ra_reset(void) {}
void rl_ra_idle(void) {}
void rl_ra_hold(int hold) { (void)hold; }
int rl_ra_status(void) { return RL_RA_OFF; }
const char* rl_ra_user(void) { return ""; }
const char* rl_ra_game_title(void) { return ""; }
void rl_ra_on_notice(rl_ra_notice_fn fn, void* ud) { (void)fn; (void)ud; }
int rl_ra_list(rl_ra_list_fn fn, void* ud) { (void)fn; (void)ud; return 0; }
size_t rl_ra_state_size(void) { return 0; }
int rl_ra_state_save(uint8_t* buffer, size_t size) { (void)buffer; (void)size; return 0; }
int rl_ra_state_load(const uint8_t* buffer, size_t size) { (void)buffer; (void)size; return 0; }
void rl_ra_set_http(rl_ra_http_fn fn, void* ud) { (void)fn; (void)ud; }
const char* rl_ra_user_agent(void) { return ""; }
void rl_ra_on_log(rl_ra_log_fn fn, void* ud) { (void)fn; (void)ud; }
void rl_ra_set_host(const char* host) { (void)host; }
void rl_ra_shutdown(void) {}
void rl__ra_frame(void) {}
void rl__ra_shutdown(void) {}

#else

#include "rc_client.h"
#include "rc_consoles.h"
#include "rc_error.h"
#include "cJSON.h"

#ifdef _WIN32
#  define WIN32_LEAN_AND_MEAN
#  include <windows.h>
static CRITICAL_SECTION q_mutex;
static volatile LONG q_mutex_state; /* 0 none, 1 starting, 2 ready */
static void q_init(void) {
  if (InterlockedCompareExchange(&q_mutex_state, 1, 0) == 0) { InitializeCriticalSection(&q_mutex); q_mutex_state = 2; }
  while (q_mutex_state != 2) Sleep(0);
}
static void q_lock(void) { q_init(); EnterCriticalSection(&q_mutex); }
static void q_unlock(void) { LeaveCriticalSection(&q_mutex); }
static uint64_t now_ms(void) { return (uint64_t)GetTickCount64(); }
#else
#  include <pthread.h>
#  include <sys/stat.h>
#  include <sys/utsname.h>
#  include <time.h>
#  include <fcntl.h>
#  include <unistd.h>
static pthread_mutex_t q_mutex = PTHREAD_MUTEX_INITIALIZER;
static void q_lock(void) { pthread_mutex_lock(&q_mutex); }
static void q_unlock(void) { pthread_mutex_unlock(&q_mutex); }
static uint64_t now_ms(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (uint64_t)ts.tv_sec * 1000u + (uint64_t)ts.tv_nsec / 1000000u;
}
#endif

/* Built-in requests: rl_ra_http.c. */
void rl__ra_http_builtin(const char* url, const char* post_data, const char* content_type,
                         const char* user_agent, rl_ra_http_done_fn done, void* token, void* ud);
int rl__ra_http_builtin_usable(void);

#define RETRY_MS 60000u   /* sign-in or game lookup that failed for lack of a connection: try again */
#define TOKEN_FILE "retroachievements.json"

enum { WANT_NONE, WANT_FILE, WANT_DATA, WANT_HASH };
enum { GAME_NONE, GAME_LOADING, GAME_ACTIVE, GAME_NONE_FOUND };

static struct {
  rc_client_t* client;
  uint32_t console_id;
  char name[49];
  char version[33];
  char ua[320];
  char data_dir[512];
  char host[256];
  /* sign-in */
  int signing_in;
  int token_login;        /* the sign-in in flight used the remembered token */
  char saved_user[128];
  char saved_token[128];
  uint64_t retry_login_at;
  /* the game */
  int want;
  char* want_path;
  uint8_t* want_data;
  size_t want_size;
  char want_hash[64];
  int game;
  uint64_t retry_load_at;
  int hold;
  unsigned idle_tick;
  /* strings handed out */
  char user_name[128];
  char game_title[256];
  /* callbacks */
  rl_ra_notice_fn notice;
  void* notice_ud;
  rl_ra_http_fn http;
  void* http_ud;
  rl_ra_log_fn log;
  void* log_ud;
} R;

/* ---- finished requests, handed over to the game thread ------------------- */

typedef struct reply {
  struct reply* next;
  rc_client_server_callback_t callback;
  void* callback_data;
  unsigned gen;
  int status;
  char* body;
  size_t length;
} reply;

typedef struct request_token {
  rc_client_server_callback_t callback;
  void* callback_data;
  unsigned gen;
} request_token;

static reply* q_head;
static reply* q_tail;
static unsigned q_gen = 1; /* changes when the client is destroyed: older replies are dropped */

/* Any thread. */
static void http_done(void* token, int status, const char* body, size_t length) {
  request_token* t = (request_token*)token;
  reply* r = (reply*)calloc(1, sizeof *r);
  if (!t) return;
  if (r) {
    r->callback = t->callback;
    r->callback_data = t->callback_data;
    r->gen = t->gen;
    r->status = status;
    if (body && length) {
      r->body = (char*)malloc(length + 1);
      if (r->body) { memcpy(r->body, body, length); r->body[length] = 0; r->length = length; }
      else r->status = -1;
    }
    q_lock();
    if (q_tail) q_tail->next = r; else q_head = r;
    q_tail = r;
    q_unlock();
  }
  free(t);
}

static void drain(void) {
  reply* list;
  q_lock();
  list = q_head;
  q_head = q_tail = NULL;
  q_unlock();
  while (list) {
    reply* r = list;
    list = r->next;
    if (r->gen == q_gen && R.client && r->callback) {
      rc_api_server_response_t resp;
      memset(&resp, 0, sizeof resp);
      resp.body = r->body ? r->body : "";
      resp.body_length = r->body ? r->length : 0;
      resp.http_status_code = (r->status <= 0) ? RC_API_SERVER_RESPONSE_RETRYABLE_CLIENT_ERROR : r->status;
      r->callback(&resp, r->callback_data);
    }
    free(r->body);
    free(r);
  }
}

static void RC_CCONV server_call(const rc_api_request_t* request, rc_client_server_callback_t callback,
                                 void* callback_data, rc_client_t* client) {
  request_token* t = (request_token*)malloc(sizeof *t);
  (void)client;
  if (!t) {
    rc_api_server_response_t resp;
    memset(&resp, 0, sizeof resp);
    resp.http_status_code = RC_API_SERVER_RESPONSE_RETRYABLE_CLIENT_ERROR;
    callback(&resp, callback_data);
    return;
  }
  t->callback = callback;
  t->callback_data = callback_data;
  t->gen = q_gen;
  if (R.http) R.http(request->url, request->post_data, request->content_type, R.ua, http_done, t, R.http_ud);
  else rl__ra_http_builtin(request->url, request->post_data, request->content_type, R.ua, http_done, t, NULL);
}

static uint32_t RC_CCONV read_memory(uint32_t address, uint8_t* buffer, uint32_t num_bytes, rc_client_t* client) {
  rl_ach_read_fn fn = rl__read_fn();
  (void)client;
  return fn ? fn(address, buffer, num_bytes, rl__read_ud()) : 0;
}

static void RC_CCONV log_line(const char* message, const rc_client_t* client) {
  (void)client;
  if (R.log && message) R.log(message, R.log_ud);
}

/* ---- notices ------------------------------------------------------------- */

/* rcheevos' message, or a plain one when there is none (no connection gives an empty message). */
static const char* why(int result, const char* message) {
  if (message && message[0]) return message;
  if (result == RC_NO_RESPONSE || result == RC_API_FAILURE || result == RC_INVALID_STATE || result == 0)
    return "Couldn't reach RetroAchievements. Check the internet connection.";
  return rc_error_str(result);
}

static void notify(int kind, uint32_t id, const char* title, const char* text, const char* image, uint32_t points) {
  rl_ra_notice_t n;
  n.kind = kind;
  n.id = id;
  n.title = title ? title : "";
  n.text = text ? text : "";
  n.image_url = image ? image : "";
  n.points = points;
  if (R.notice) R.notice(&n, R.notice_ud);
  else fprintf(stderr, "[RetroAchievements] %s%s%s\n", n.title, (n.title[0] && n.text[0]) ? ": " : "", n.text);
}

/* ---- the remembered sign-in ---------------------------------------------- */

static int token_path(char* out, size_t size) {
  size_t n = strlen(R.data_dir);
  if (!n) return 0;
  return snprintf(out, size, "%s%s%s", R.data_dir,
                  (R.data_dir[n - 1] == '/' || R.data_dir[n - 1] == '\\') ? "" : "/", TOKEN_FILE) < (int)size;
}

static FILE* open_utf8(const char* path, const char* mode) {
#ifdef _WIN32
  wchar_t wpath[1024], wmode[8];
  if (!MultiByteToWideChar(CP_UTF8, 0, path, -1, wpath, 1024)) return NULL;
  if (!MultiByteToWideChar(CP_UTF8, 0, mode, -1, wmode, 8)) return NULL;
  return _wfopen(wpath, wmode);
#else
  if (mode[0] == 'w') {
    /* the token is a password substitute: readable by this user only */
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    return fd < 0 ? NULL : fdopen(fd, mode);
  }
  return fopen(path, mode);
#endif
}

static void remove_utf8(const char* path) {
#ifdef _WIN32
  wchar_t wpath[1024];
  if (MultiByteToWideChar(CP_UTF8, 0, path, -1, wpath, 1024)) _wremove(wpath);
#else
  remove(path);
#endif
}

static void token_load(void) {
  char path[600], buf[1024];
  FILE* f;
  size_t n;
  cJSON* j;
  R.saved_user[0] = R.saved_token[0] = 0;
  if (!token_path(path, sizeof path)) return;
  f = open_utf8(path, "rb");
  if (!f) return;
  n = fread(buf, 1, sizeof buf - 1, f);
  fclose(f);
  buf[n] = 0;
  j = cJSON_Parse(buf);
  if (j) {
    const cJSON* u = cJSON_GetObjectItemCaseSensitive(j, "user");
    const cJSON* t = cJSON_GetObjectItemCaseSensitive(j, "token");
    if (cJSON_IsString(u) && cJSON_IsString(t)) {
      snprintf(R.saved_user, sizeof R.saved_user, "%s", u->valuestring);
      snprintf(R.saved_token, sizeof R.saved_token, "%s", t->valuestring);
    }
    cJSON_Delete(j);
  }
}

static void token_save(const char* user, const char* token) {
  char path[600];
  cJSON* j;
  char* s;
  FILE* f;
  if (!user || !token || !token_path(path, sizeof path)) return;
  j = cJSON_CreateObject();
  if (!j) return;
  cJSON_AddStringToObject(j, "user", user);
  cJSON_AddStringToObject(j, "token", token);
  s = cJSON_Print(j);
  cJSON_Delete(j);
  if (!s) return;
  f = open_utf8(path, "wb");
  if (f) { fputs(s, f); fputc('\n', f); fclose(f); }
  free(s);
}

static void token_forget(void) {
  char path[600];
  R.saved_user[0] = R.saved_token[0] = 0;
  if (token_path(path, sizeof path)) remove_utf8(path);
}

/* ---- loading the game ----------------------------------------------------- */

static int signed_in(void) { return R.client && rc_client_get_user_info(R.client) != NULL; }

static void want_clear(void) {
  free(R.want_path);
  free(R.want_data);
  R.want_path = NULL;
  R.want_data = NULL;
  R.want_size = 0;
  R.want_hash[0] = 0;
  R.want = WANT_NONE;
}

static void RC_CCONV load_done(int result, const char* error_message, rc_client_t* client, void* ud) {
  (void)client; (void)ud;
  R.game_title[0] = 0;
  if (result == RC_OK) {
    const rc_client_game_t* game = rc_client_get_game_info(R.client);
    rc_client_user_game_summary_t sum;
    char text[128];
    memset(&sum, 0, sizeof sum);
    rc_client_get_user_game_summary(R.client, &sum);
    if (game && game->title) snprintf(R.game_title, sizeof R.game_title, "%s", game->title);
    if (game && game->hash && game->hash[0] && strlen(game->hash) < sizeof R.want_hash && R.want != WANT_HASH) {
      /* keep the fingerprint, not the file or a copy of the ROM, for loading again after a new sign-in */
      char hash[64];
      snprintf(hash, sizeof hash, "%s", game->hash);
      want_clear();
      snprintf(R.want_hash, sizeof R.want_hash, "%s", hash);
      R.want = WANT_HASH;
    }
    if (sum.num_promoted_achievements == 0) {
      R.game = GAME_NONE_FOUND;
      notify(RL_RA_NOTICE_GAME_NOT_FOUND, 0, R.game_title, "RetroAchievements has no achievements for this game yet", game ? game->badge_url : NULL, 0);
      return;
    }
    R.game = GAME_ACTIVE;
    snprintf(text, sizeof text, "%u of %u achievements unlocked (casual)", sum.num_unlocked_achievements, sum.num_promoted_achievements);
    notify(RL_RA_NOTICE_GAME_READY, game ? game->id : 0, R.game_title, text, game ? game->badge_url : NULL, sum.points_available);
  } else if (result == RC_NO_GAME_LOADED) {
    R.game = GAME_NONE_FOUND;
    want_clear();
    notify(RL_RA_NOTICE_GAME_NOT_FOUND, 0, "RetroAchievements", "RetroAchievements doesn't recognise this copy of the game", NULL, 0);
  } else if (result == RC_LOGIN_REQUIRED || result == RC_ABORTED) {
    R.game = GAME_NONE; /* loads again after sign-in */
  } else {
    R.game = GAME_NONE;
    R.retry_load_at = now_ms() + RETRY_MS;
    notify(RL_RA_NOTICE_SERVER_ERROR, 0, "RetroAchievements", why(result, error_message), NULL, 0);
  }
}

static void load_start(void) {
  if (!R.client || R.want == WANT_NONE || R.game != GAME_NONE || !signed_in()) return;
  if (R.retry_load_at && now_ms() < R.retry_load_at) return;
  R.retry_load_at = 0;
  R.game = GAME_LOADING;
  rc_client_set_hardcore_enabled(R.client, 0);
  if (R.want == WANT_HASH)
    rc_client_begin_load_game(R.client, R.want_hash, load_done, NULL);
  else if (R.want == WANT_FILE)
    rc_client_begin_identify_and_load_game(R.client, R.console_id, R.want_path, NULL, 0, load_done, NULL);
  else
    rc_client_begin_identify_and_load_game(R.client, R.console_id, NULL, R.want_data, R.want_size, load_done, NULL);
}

static void want_set(int kind) {
  if (R.client && rc_client_is_game_loaded(R.client)) rc_client_unload_game(R.client);
  R.game = GAME_NONE;
  R.game_title[0] = 0;
  R.retry_load_at = 0;
  R.want = kind;
  load_start();
}

/* ---- signing in ------------------------------------------------------------ */

static void RC_CCONV login_done(int result, const char* error_message, rc_client_t* client, void* ud) {
  int was_token = R.token_login;
  (void)client; (void)ud;
  R.signing_in = 0;
  R.token_login = 0;
  if (result == RC_OK) {
    const rc_client_user_t* u = rc_client_get_user_info(R.client);
    char text[160];
    R.retry_login_at = 0;
    if (u) {
      snprintf(R.user_name, sizeof R.user_name, "%s", u->display_name ? u->display_name : u->username);
      if (!was_token) token_save(u->username, u->token);
    }
    snprintf(text, sizeof text, "Signed in as %s", R.user_name);
    notify(RL_RA_NOTICE_SIGNED_IN, 0, "RetroAchievements", text, u ? u->avatar_url : NULL, 0);
    load_start();
    return;
  }
  R.user_name[0] = 0;
  if (was_token && (result == RC_INVALID_CREDENTIALS || result == RC_EXPIRED_TOKEN || result == RC_ACCESS_DENIED)) {
    token_forget();
    notify(RL_RA_NOTICE_SIGN_IN_AGAIN, 0, "RetroAchievements", "Please sign in to RetroAchievements again", NULL, 0);
    return;
  }
  if (was_token) R.retry_login_at = now_ms() + RETRY_MS; /* no connection: keep the token, try again */
  notify(RL_RA_NOTICE_SIGN_IN_FAILED, 0, "RetroAchievements", why(result, error_message), NULL, 0);
}

static void login_with_saved(void) {
  if (!R.client || R.signing_in || signed_in() || !R.saved_user[0] || !R.saved_token[0]) return;
  R.signing_in = 1;
  R.token_login = 1;
  rc_client_begin_login_with_token(R.client, R.saved_user, R.saved_token, login_done, NULL);
}

/* ---- events from rc_client ------------------------------------------------- */

static void RC_CCONV on_event(const rc_client_event_t* e, rc_client_t* client) {
  const rc_client_achievement_t* a = e->achievement;
  (void)client;
  switch (e->type) {
    case RC_CLIENT_EVENT_ACHIEVEMENT_TRIGGERED:
      if (a) notify(RL_RA_NOTICE_UNLOCK, a->id, a->title, a->description, a->badge_url, a->points);
      break;
    case RC_CLIENT_EVENT_GAME_COMPLETED: {
      char title[300];
      snprintf(title, sizeof title, "Completed %s", R.game_title);
      notify(RL_RA_NOTICE_COMPLETED, 0, title, R.user_name, NULL, 0);
      break;
    }
    case RC_CLIENT_EVENT_SUBSET_COMPLETED:
      if (e->subset) {
        char title[300];
        snprintf(title, sizeof title, "Completed %s", e->subset->title ? e->subset->title : R.game_title);
        notify(RL_RA_NOTICE_COMPLETED, e->subset->id, title, R.user_name, e->subset->badge_url, 0);
      }
      break;
    case RC_CLIENT_EVENT_ACHIEVEMENT_PROGRESS_INDICATOR_SHOW:
    case RC_CLIENT_EVENT_ACHIEVEMENT_PROGRESS_INDICATOR_UPDATE:
      if (a) notify(RL_RA_NOTICE_PROGRESS, a->id, a->title, a->measured_progress, a->badge_locked_url, a->points);
      break;
    case RC_CLIENT_EVENT_ACHIEVEMENT_PROGRESS_INDICATOR_HIDE:
      notify(RL_RA_NOTICE_PROGRESS_HIDE, 0, "", "", NULL, 0);
      break;
    case RC_CLIENT_EVENT_ACHIEVEMENT_CHALLENGE_INDICATOR_SHOW:
      if (a) notify(RL_RA_NOTICE_CHALLENGE_SHOW, a->id, a->title, a->description, a->badge_url, a->points);
      break;
    case RC_CLIENT_EVENT_ACHIEVEMENT_CHALLENGE_INDICATOR_HIDE:
      if (a) notify(RL_RA_NOTICE_CHALLENGE_HIDE, a->id, a->title, a->description, a->badge_url, a->points);
      break;
    case RC_CLIENT_EVENT_SERVER_ERROR:
      if (e->server_error) {
        char text[300];
        snprintf(text, sizeof text, "%s", e->server_error->error_message ? e->server_error->error_message : "Server error");
        notify(RL_RA_NOTICE_SERVER_ERROR, e->server_error->related_id, "RetroAchievements", text, NULL, 0);
      }
      break;
    case RC_CLIENT_EVENT_DISCONNECTED:
      notify(RL_RA_NOTICE_DISCONNECTED, 0, "RetroAchievements", "Offline: unlocks are kept and sent when the connection is back", NULL, 0);
      break;
    case RC_CLIENT_EVENT_RECONNECTED:
      notify(RL_RA_NOTICE_RECONNECTED, 0, "RetroAchievements", "Back online: unlocks sent", NULL, 0);
      break;
    default:
      /* Leaderboards don't run in casual mode; RESET only follows turning hardcore on, which can't happen. */
      break;
  }
}

/* ---- console names and the User-Agent ---------------------------------------- */

static const struct { const char* name; uint32_t id; } consoles[] = {
  {"n64", RC_CONSOLE_NINTENDO_64},     {"snes", RC_CONSOLE_SUPER_NINTENDO}, {"nes", RC_CONSOLE_NINTENDO},
  {"fds", RC_CONSOLE_FAMICOM_DISK_SYSTEM}, {"gb", RC_CONSOLE_GAMEBOY},      {"gbc", RC_CONSOLE_GAMEBOY_COLOR},
  {"gba", RC_CONSOLE_GAMEBOY_ADVANCE}, {"nds", RC_CONSOLE_NINTENDO_DS},   {"gc", RC_CONSOLE_GAMECUBE},
  {"wii", RC_CONSOLE_WII},             {"vb", RC_CONSOLE_VIRTUAL_BOY},     {"psx", RC_CONSOLE_PLAYSTATION},
  {"ps1", RC_CONSOLE_PLAYSTATION},     {"ps2", RC_CONSOLE_PLAYSTATION_2},  {"psp", RC_CONSOLE_PSP},
  {"dc", RC_CONSOLE_DREAMCAST},        {"saturn", RC_CONSOLE_SATURN},      {"md", RC_CONSOLE_MEGA_DRIVE},
  {"genesis", RC_CONSOLE_MEGA_DRIVE},  {"segacd", RC_CONSOLE_SEGA_CD},     {"32x", RC_CONSOLE_SEGA_32X},
  {"sms", RC_CONSOLE_MASTER_SYSTEM},   {"gg", RC_CONSOLE_GAME_GEAR},       {"pce", RC_CONSOLE_PC_ENGINE},
  {"pcecd", RC_CONSOLE_PC_ENGINE_CD},  {"arcade", RC_CONSOLE_ARCADE},      {"atari2600", RC_CONSOLE_ATARI_2600},
  {"lynx", RC_CONSOLE_ATARI_LYNX},     {"jaguar", RC_CONSOLE_ATARI_JAGUAR}, {"ngp", RC_CONSOLE_NEOGEO_POCKET},
  {"3do", RC_CONSOLE_3DO},             {"msx", RC_CONSOLE_MSX},
  {NULL, 0}
};

static uint32_t console_id(const char* name) {
  int i;
  if (!name) return 0;
  for (i = 0; consoles[i].name; i++) {
    const char* a = consoles[i].name;
    const char* b = name;
    while (*a && (*a == *b || *a == (*b | 0x20))) { a++; b++; }
    if (!*a && !*b) return consoles[i].id;
  }
  return 0;
}

static int name_ok(const char* s) {
  size_t n = 0;
  const char* p;
  if (!s || !*s) return 0;
  for (p = s; *p; p++, n++) {
    char c = *p;
    if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '.' || c == '_' || c == '-')) return 0;
  }
  if (n > 48) return 0;
  {
    /* never the launcher's name or the library's: RetroAchievements tells clients apart by it */
    static const char* taken[] = {"recomplauncher", "recompstore", "rl_achievements", "rcheevos", "retroarch", NULL};
    int i;
    for (i = 0; taken[i]; i++) {
      const char* a = taken[i];
      const char* b = s;
      while (*a && (*a == *b || *a == (*b | 0x20))) { a++; b++; }
      if (!*a && !*b) return 0;
    }
  }
  return 1;
}

static int version_ok(const char* s) {
  size_t n = 0;
  const char* p;
  if (!s || !(*s >= '0' && *s <= '9')) return 0;
  for (p = s; *p; p++, n++) {
    char c = *p;
    if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '.' || c == '_' || c == '-' || c == '+')) return 0;
  }
  return n <= 32;
}

/* "Windows NT 10.0.22631", "Linux 6.8.0", "Darwin 23.1.0": printable, no parentheses. */
static void system_info(char* out, size_t size) {
#ifdef _WIN32
  typedef LONG (WINAPI *rtl_get_version_fn)(OSVERSIONINFOW*);
  OSVERSIONINFOW v;
  HMODULE nt = GetModuleHandleA("ntdll.dll");
  rtl_get_version_fn get = nt ? (rtl_get_version_fn)(void*)GetProcAddress(nt, "RtlGetVersion") : NULL;
  memset(&v, 0, sizeof v);
  v.dwOSVersionInfoSize = sizeof v;
  if (get && get(&v) == 0) snprintf(out, size, "Windows NT %lu.%lu.%lu", v.dwMajorVersion, v.dwMinorVersion, v.dwBuildNumber);
  else snprintf(out, size, "Windows NT");
#else
  struct utsname u;
  char rel[64];
  size_t i, j = 0;
  if (uname(&u) != 0) { snprintf(out, size, "Unknown"); return; }
  for (i = 0; u.release[i] && j + 1 < sizeof rel; i++) {
    char c = u.release[i];
    if ((c >= '0' && c <= '9') || c == '.') rel[j++] = c;
    else break; /* "6.8.0-45-generic" -> "6.8.0" */
  }
  rel[j] = 0;
#  if defined(__ANDROID__)
  snprintf(out, size, "Android %s", rel);
#  else
  snprintf(out, size, "%s %s", u.sysname, rel);
#  endif
  for (i = 0; out[i]; i++) if (out[i] == '(' || out[i] == ')' || out[i] < 0x20) out[i] = ' ';
#endif
}

/* ---- public calls --------------------------------------------------------------- */

int rl_ra_available(void) { return 1; }

void rl_ra_set_data_dir(const char* dir) {
  snprintf(R.data_dir, sizeof R.data_dir, "%s", dir ? dir : "");
  if (R.client && !signed_in()) { token_load(); login_with_saved(); }
}

void rl_ra_on_notice(rl_ra_notice_fn fn, void* ud) { R.notice = fn; R.notice_ud = ud; }
void rl_ra_set_http(rl_ra_http_fn fn, void* ud) { R.http = fn; R.http_ud = ud; }
const char* rl_ra_user_agent(void) { return R.ua; }

void rl_ra_on_log(rl_ra_log_fn fn, void* ud) {
  R.log = fn;
  R.log_ud = ud;
  if (R.client) rc_client_enable_logging(R.client, fn ? RC_CLIENT_LOG_LEVEL_INFO : RC_CLIENT_LOG_LEVEL_NONE, fn ? log_line : NULL);
}

void rl_ra_set_host(const char* host) {
  snprintf(R.host, sizeof R.host, "%s", host ? host : "");
  if (R.client) rc_client_set_host(R.client, R.host[0] ? R.host : NULL);
}

int rl_ra_enable(const char* name, const char* version) {
  char sys[96], clause[64];
  uint32_t id;
  if (R.client) return 1;
  if (!name_ok(name) || !version_ok(version)) {
    fprintf(stderr, "[RetroAchievements] not enabled: the name must be your game's own (letters, digits, . _ -) and the version must start with a number\n");
    return 0;
  }
  if (!rl__read_fn()) {
    fprintf(stderr, "[RetroAchievements] not enabled: call rl_ach_init with the console and a memory reader first\n");
    return 0;
  }
  id = console_id(rl__console());
  if (!id) {
    fprintf(stderr, "[RetroAchievements] not enabled: RetroAchievements has no support for console \"%s\"\n", rl__console());
    return 0;
  }
  if (!R.http && !rl__ra_http_builtin_usable()) {
    fprintf(stderr, "[RetroAchievements] not enabled: no built-in internet code on this system, give your own with rl_ra_set_http\n");
    return 0;
  }
  R.client = rc_client_create(read_memory, server_call);
  if (!R.client) return 0;
  R.console_id = id;
  snprintf(R.name, sizeof R.name, "%s", name);
  snprintf(R.version, sizeof R.version, "%s", version);
  /* Casual only: RetroAchievements allows recomps in casual mode. There is no way to turn it on. */
  rc_client_set_hardcore_enabled(R.client, 0);
  rc_client_set_encore_mode_enabled(R.client, 0);
  rc_client_set_unpromoted_enabled(R.client, 0);
  rc_client_set_spectator_mode_enabled(R.client, 0);
  rc_client_set_event_handler(R.client, on_event);
  if (R.host[0]) rc_client_set_host(R.client, R.host);
  if (R.log) rc_client_enable_logging(R.client, RC_CLIENT_LOG_LEVEL_INFO, log_line);
  system_info(sys, sizeof sys);
  clause[0] = 0;
  rc_client_get_user_agent_clause(R.client, clause, sizeof clause);
  snprintf(R.ua, sizeof R.ua, "%s/%s (%s) rl_achievements/%s%s%s", R.name, R.version, sys, RL_ACH_LIB_VERSION, clause[0] ? " " : "", clause);
  token_load();
  login_with_saved();
  load_start();
  return 1;
}

void rl_ra_login(const char* user, const char* password) {
  if (!R.client) return;
  if (!user || !*user || !password || !*password) {
    notify(RL_RA_NOTICE_SIGN_IN_FAILED, 0, "RetroAchievements", "Enter your RetroAchievements user name and password", NULL, 0);
    return;
  }
  if (signed_in() || R.signing_in) rc_client_logout(R.client);
  if (R.game != GAME_NONE_FOUND) R.game = GAME_NONE;
  R.signing_in = 1;
  R.token_login = 0;
  R.retry_login_at = 0;
  rc_client_begin_login_with_password(R.client, user, password, login_done, NULL);
}

void rl_ra_logout(void) {
  if (!R.client) return;
  rc_client_logout(R.client); /* also unloads the game */
  R.signing_in = 0;
  R.user_name[0] = 0;
  R.game_title[0] = 0;
  R.retry_login_at = 0;
  if (R.game != GAME_NONE_FOUND) R.game = GAME_NONE;
  token_forget();
}

void rl_ra_load_game_file(const char* path) {
  size_t n;
  if (!path || !*path) return;
  want_clear();
  n = strlen(path) + 1;
  R.want_path = (char*)malloc(n);
  if (!R.want_path) return;
  memcpy(R.want_path, path, n);
  want_set(WANT_FILE);
}

void rl_ra_load_game_data(const uint8_t* data, size_t size) {
  if (!data || !size) return;
  want_clear();
  R.want_data = (uint8_t*)malloc(size);
  if (!R.want_data) return;
  memcpy(R.want_data, data, size);
  R.want_size = size;
  want_set(WANT_DATA);
}

void rl_ra_load_game_hash(const char* hash) {
  if (!hash || !*hash || strlen(hash) >= sizeof R.want_hash) return;
  want_clear();
  snprintf(R.want_hash, sizeof R.want_hash, "%s", hash);
  want_set(WANT_HASH);
}

void rl_ra_reset(void) { if (R.client) rc_client_reset(R.client); }
void rl_ra_hold(int hold) { R.hold = hold != 0; }

static void retries(void) {
  uint64_t t;
  if (!R.retry_login_at && !R.retry_load_at) return;
  t = now_ms();
  if (R.retry_login_at && t >= R.retry_login_at) { R.retry_login_at = 0; login_with_saved(); }
  if (R.retry_load_at && t >= R.retry_load_at) load_start();
}

void rl_ra_idle(void) {
  if (!R.client) return;
  drain();
  retries();
  if (R.client) rc_client_idle(R.client);
}

void rl__ra_frame(void) {
  if (!R.client) return;
  drain();
  if (!R.client) return;
  if (R.game == GAME_ACTIVE && !R.hold) {
    rc_client_do_frame(R.client);
  } else if (++R.idle_tick >= 30) { /* about twice a second at 60 frames: enough to keep things moving */
    R.idle_tick = 0;
    retries();
    rc_client_idle(R.client);
  }
}

int rl_ra_status(void) {
  if (!R.client) return RL_RA_OFF;
  if (R.signing_in) return RL_RA_SIGNING_IN;
  if (!signed_in()) return RL_RA_SIGNED_OUT;
  switch (R.game) {
    case GAME_LOADING: return RL_RA_LOADING;
    case GAME_ACTIVE: return RL_RA_ACTIVE;
    case GAME_NONE_FOUND: return RL_RA_NO_GAME;
    default: return RL_RA_SIGNED_IN;
  }
}

const char* rl_ra_user(void) { return signed_in() ? R.user_name : ""; }
const char* rl_ra_game_title(void) { return R.game_title; }

int rl_ra_list(rl_ra_list_fn fn, void* ud) {
  rc_client_achievement_list_t* list;
  uint32_t b, i;
  int count = 0;
  if (!R.client || R.game != GAME_ACTIVE) return 0;
  list = rc_client_create_achievement_list(R.client, RC_CLIENT_ACHIEVEMENT_CATEGORY_PROMOTED, RC_CLIENT_ACHIEVEMENT_LIST_GROUPING_PROGRESS);
  if (!list) return 0;
  for (b = 0; b < list->num_buckets; b++) {
    const rc_client_achievement_bucket_t* bucket = &list->buckets[b];
    for (i = 0; i < bucket->num_achievements; i++) {
      const rc_client_achievement_t* a = bucket->achievements[i];
      rl_ra_achievement_t out;
      out.group = bucket->label ? bucket->label : "";
      out.id = a->id;
      out.title = a->title ? a->title : "";
      out.description = a->description ? a->description : "";
      out.points = a->points;
      out.unlocked = a->unlocked != 0;
      out.progress = (a->measured_progress[0] && !a->unlocked) ? a->measured_progress : "";
      out.image_url = a->unlocked ? (a->badge_url ? a->badge_url : "") : (a->badge_locked_url ? a->badge_locked_url : "");
      if (fn) fn(&out, ud);
      count++;
    }
  }
  rc_client_destroy_achievement_list(list);
  return count;
}

size_t rl_ra_state_size(void) { return (R.client && R.game == GAME_ACTIVE) ? rc_client_progress_size(R.client) : 0; }

int rl_ra_state_save(uint8_t* buffer, size_t size) {
  if (!R.client || R.game != GAME_ACTIVE || !buffer) return 0;
  return rc_client_serialize_progress_sized(R.client, buffer, size) == RC_OK;
}

int rl_ra_state_load(const uint8_t* buffer, size_t size) {
  if (!R.client || R.game != GAME_ACTIVE) return 0;
  return rc_client_deserialize_progress_sized(R.client, buffer, buffer ? size : 0) == RC_OK;
}

void rl_ra_shutdown(void) {
  if (R.client) {
    rc_client_destroy(R.client);
    R.client = NULL;
  }
  q_lock();
  q_gen++; /* replies still on their way are dropped */
  q_unlock();
  drain();
  want_clear();
  R.signing_in = R.token_login = 0;
  R.game = GAME_NONE;
  R.user_name[0] = R.game_title[0] = R.ua[0] = 0;
  R.saved_user[0] = R.saved_token[0] = 0;
  R.retry_login_at = R.retry_load_at = 0;
  R.hold = 0;
}

void rl__ra_shutdown(void) { rl_ra_shutdown(); }

#endif /* RL_ACH_WITH_RA */
