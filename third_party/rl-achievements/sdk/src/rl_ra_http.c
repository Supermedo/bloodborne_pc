/* Built-in internet requests for the RetroAchievements part. Recomp Achievements License 1.0, see LICENSE.
 * Windows: WinHTTP (part of Windows). Linux and macOS: the system's libcurl, loaded at run time so
 * the game needs nothing extra to build or start. Each request runs on its own short-lived thread
 * and hands the answer to done(), which queues it for the game thread. */
#include "rl_retroachievements.h"

#ifdef RL_ACH_WITH_RA

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MAX_BODY (32u * 1024u * 1024u)
#define TIMEOUT_S 30

typedef struct job {
  char* url;
  char* post;
  char* ctype;
  char* ua;
  rl_ra_http_done_fn done;
  void* token;
} job;

static char* dup(const char* s) {
  size_t n;
  char* d;
  if (!s) return NULL;
  n = strlen(s) + 1;
  d = (char*)malloc(n);
  if (d) memcpy(d, s, n);
  return d;
}

static void job_free(job* j) {
  free(j->url);
  free(j->post);
  free(j->ctype);
  free(j->ua);
  free(j);
}

typedef struct body { char* data; size_t len, cap; int too_big; } body;

static int body_add(body* b, const void* p, size_t n) {
  if (b->len + n > MAX_BODY) { b->too_big = 1; return 0; }
  if (b->len + n + 1 > b->cap) {
    size_t cap = b->cap ? b->cap * 2 : 16384;
    char* d;
    while (cap < b->len + n + 1) cap *= 2;
    d = (char*)realloc(b->data, cap);
    if (!d) return 0;
    b->data = d;
    b->cap = cap;
  }
  memcpy(b->data + b->len, p, n);
  b->len += n;
  b->data[b->len] = 0;
  return 1;
}

#ifdef _WIN32
/* ---- Windows: WinHTTP -------------------------------------------------------- */
#  define WIN32_LEAN_AND_MEAN
#  include <windows.h>
#  include <winhttp.h>

static wchar_t* widen(const char* s) {
  int n;
  wchar_t* w;
  if (!s) return NULL;
  n = MultiByteToWideChar(CP_UTF8, 0, s, -1, NULL, 0);
  if (n <= 0) return NULL;
  w = (wchar_t*)malloc((size_t)n * sizeof(wchar_t));
  if (w && !MultiByteToWideChar(CP_UTF8, 0, s, -1, w, n)) { free(w); return NULL; }
  return w;
}

static int request(const job* j, body* out) {
  int status = -1;
  wchar_t *wurl = widen(j->url), *wua = widen(j->ua), *host = NULL, *path = NULL, *headers = NULL;
  HINTERNET session = NULL, conn = NULL, req = NULL;
  URL_COMPONENTS uc;
  if (!wurl || !wua) goto done;
  memset(&uc, 0, sizeof uc);
  uc.dwStructSize = sizeof uc;
  uc.dwHostNameLength = (DWORD)-1;
  uc.dwUrlPathLength = (DWORD)-1;
  uc.dwExtraInfoLength = (DWORD)-1;
  if (!WinHttpCrackUrl(wurl, 0, 0, &uc)) goto done;
  host = (wchar_t*)calloc(uc.dwHostNameLength + 1, sizeof(wchar_t));
  path = (wchar_t*)calloc(uc.dwUrlPathLength + uc.dwExtraInfoLength + 2, sizeof(wchar_t));
  if (!host || !path) goto done;
  memcpy(host, uc.lpszHostName, uc.dwHostNameLength * sizeof(wchar_t));
  if (uc.dwUrlPathLength) memcpy(path, uc.lpszUrlPath, uc.dwUrlPathLength * sizeof(wchar_t));
  else path[0] = L'/';
  if (uc.dwExtraInfoLength) memcpy(path + (uc.dwUrlPathLength ? uc.dwUrlPathLength : 1), uc.lpszExtraInfo, uc.dwExtraInfoLength * sizeof(wchar_t));

  /* WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY needs Windows 8.1; fall back to the default proxy before that. */
  session = WinHttpOpen(wua, 4 /* WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY */, WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
  if (!session) session = WinHttpOpen(wua, WINHTTP_ACCESS_TYPE_DEFAULT_PROXY, WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
  if (!session) goto done;
  WinHttpSetTimeouts(session, TIMEOUT_S * 1000, TIMEOUT_S * 1000, TIMEOUT_S * 1000, TIMEOUT_S * 1000);
  conn = WinHttpConnect(session, host, uc.nPort, 0);
  if (!conn) goto done;
  req = WinHttpOpenRequest(conn, j->post ? L"POST" : L"GET", path, NULL, WINHTTP_NO_REFERER, WINHTTP_DEFAULT_ACCEPT_TYPES,
                           uc.nScheme == INTERNET_SCHEME_HTTPS ? WINHTTP_FLAG_SECURE : 0);
  if (!req) goto done;
  if (j->post) {
    char line[256];
    snprintf(line, sizeof line, "Content-Type: %s", j->ctype ? j->ctype : "application/x-www-form-urlencoded");
    headers = widen(line);
  }
  if (!WinHttpSendRequest(req, headers ? headers : WINHTTP_NO_ADDITIONAL_HEADERS, headers ? (DWORD)-1L : 0,
                          j->post ? (LPVOID)j->post : WINHTTP_NO_REQUEST_DATA, j->post ? (DWORD)strlen(j->post) : 0,
                          j->post ? (DWORD)strlen(j->post) : 0, 0))
    goto done;
  if (!WinHttpReceiveResponse(req, NULL)) goto done;
  {
    DWORD code = 0, size = sizeof code;
    if (!WinHttpQueryHeaders(req, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER, WINHTTP_HEADER_NAME_BY_INDEX, &code, &size, WINHTTP_NO_HEADER_INDEX))
      goto done;
    for (;;) {
      char buf[16384];
      DWORD got = 0;
      if (!WinHttpReadData(req, buf, sizeof buf, &got)) goto done;
      if (got == 0) break;
      if (!body_add(out, buf, got)) goto done;
    }
    status = (int)code;
  }
done:
  if (req) WinHttpCloseHandle(req);
  if (conn) WinHttpCloseHandle(conn);
  if (session) WinHttpCloseHandle(session);
  free(wurl); free(wua); free(host); free(path); free(headers);
  return status;
}

int rl__ra_http_builtin_usable(void) { return 1; }

static DWORD WINAPI worker(LPVOID p) {
  job* j = (job*)p;
  body b;
  int status;
  memset(&b, 0, sizeof b);
  status = request(j, &b);
  if (b.too_big) status = -1;
  j->done(j->token, status, b.data, status > 0 ? b.len : 0);
  free(b.data);
  job_free(j);
  return 0;
}

static int start(job* j) {
  HANDLE t = CreateThread(NULL, 0, worker, j, 0, NULL);
  if (!t) return 0;
  CloseHandle(t);
  return 1;
}

#else
/* ---- Linux and macOS: libcurl, loaded at run time ------------------------------- */
#  include <dlfcn.h>
#  include <pthread.h>

/* libcurl's stable option numbers (curl.h; unchanged since they were added). */
#  define RL_CURLOPT_WRITEDATA 10001
#  define RL_CURLOPT_URL 10002
#  define RL_CURLOPT_WRITEFUNCTION 20011
#  define RL_CURLOPT_TIMEOUT 13
#  define RL_CURLOPT_POSTFIELDS 10015
#  define RL_CURLOPT_USERAGENT 10018
#  define RL_CURLOPT_HTTPHEADER 10023
#  define RL_CURLOPT_POSTFIELDSIZE 60
#  define RL_CURLOPT_CONNECTTIMEOUT 78
#  define RL_CURLOPT_NOSIGNAL 99
#  define RL_CURLOPT_ACCEPT_ENCODING 10102
#  define RL_CURLINFO_RESPONSE_CODE 0x200002
#  define RL_CURL_GLOBAL_DEFAULT 3

typedef struct curl_slist_s curl_slist_s;
static struct {
  int (*global_init)(long);
  void* (*easy_init)(void);
  int (*easy_setopt)(void*, int, ...);
  int (*easy_perform)(void*);
  int (*easy_getinfo)(void*, int, ...);
  void (*easy_cleanup)(void*);
  curl_slist_s* (*slist_append)(curl_slist_s*, const char*);
  void (*slist_free_all)(curl_slist_s*);
  int ok;
} C;
static pthread_once_t c_once = PTHREAD_ONCE_INIT;

static void curl_load(void) {
  static const char* names[] = {
#  ifdef __APPLE__
    "/usr/lib/libcurl.4.dylib", "libcurl.4.dylib", "libcurl.dylib",
#  else
    "libcurl.so.4", "libcurl-gnutls.so.4", "libcurl-nss.so.4", "libcurl.so",
#  endif
    NULL
  };
  void* lib = NULL;
  int i;
  for (i = 0; names[i] && !lib; i++) lib = dlopen(names[i], RTLD_NOW | RTLD_LOCAL);
  if (!lib) return;
#  define SYM(field, name) *(void**)(&C.field) = dlsym(lib, name)
  SYM(global_init, "curl_global_init");
  SYM(easy_init, "curl_easy_init");
  SYM(easy_setopt, "curl_easy_setopt");
  SYM(easy_perform, "curl_easy_perform");
  SYM(easy_getinfo, "curl_easy_getinfo");
  SYM(easy_cleanup, "curl_easy_cleanup");
  SYM(slist_append, "curl_slist_append");
  SYM(slist_free_all, "curl_slist_free_all");
#  undef SYM
  if (!C.global_init || !C.easy_init || !C.easy_setopt || !C.easy_perform || !C.easy_getinfo || !C.easy_cleanup ||
      !C.slist_append || !C.slist_free_all)
    return;
  if (C.global_init(RL_CURL_GLOBAL_DEFAULT) != 0) return;
  C.ok = 1;
}

int rl__ra_http_builtin_usable(void) {
#  if defined(__ANDROID__)
  return 0; /* no system libcurl: games give their own requests with rl_ra_set_http */
#  else
  pthread_once(&c_once, curl_load);
  return C.ok;
#  endif
}

static size_t on_data(char* p, size_t size, size_t n, void* ud) {
  return body_add((body*)ud, p, size * n) ? size * n : 0;
}

static int request(const job* j, body* out) {
  void* h;
  curl_slist_s* headers = NULL;
  long code = 0;
  int rc;
  if (!rl__ra_http_builtin_usable()) return -1;
  h = C.easy_init();
  if (!h) return -1;
  C.easy_setopt(h, RL_CURLOPT_URL, j->url);
  C.easy_setopt(h, RL_CURLOPT_USERAGENT, j->ua);
  C.easy_setopt(h, RL_CURLOPT_NOSIGNAL, 1L);
  C.easy_setopt(h, RL_CURLOPT_TIMEOUT, (long)TIMEOUT_S);
  C.easy_setopt(h, RL_CURLOPT_CONNECTTIMEOUT, 15L);
  C.easy_setopt(h, RL_CURLOPT_ACCEPT_ENCODING, "");
  C.easy_setopt(h, RL_CURLOPT_WRITEFUNCTION, on_data);
  C.easy_setopt(h, RL_CURLOPT_WRITEDATA, (void*)out);
  if (j->post) {
    char line[256];
    snprintf(line, sizeof line, "Content-Type: %s", j->ctype ? j->ctype : "application/x-www-form-urlencoded");
    headers = C.slist_append(NULL, line);
    if (headers) C.easy_setopt(h, RL_CURLOPT_HTTPHEADER, headers);
    C.easy_setopt(h, RL_CURLOPT_POSTFIELDSIZE, (long)strlen(j->post));
    C.easy_setopt(h, RL_CURLOPT_POSTFIELDS, j->post);
  }
  rc = C.easy_perform(h);
  if (rc == 0) C.easy_getinfo(h, RL_CURLINFO_RESPONSE_CODE, &code);
  C.easy_cleanup(h);
  if (headers) C.slist_free_all(headers);
  return (rc == 0 && code > 0) ? (int)code : -1;
}

static void* worker(void* p) {
  job* j = (job*)p;
  body b;
  int status;
  memset(&b, 0, sizeof b);
  status = request(j, &b);
  if (b.too_big) status = -1;
  j->done(j->token, status, b.data, status > 0 ? b.len : 0);
  free(b.data);
  job_free(j);
  return NULL;
}

static int start(job* j) {
  pthread_t t;
  pthread_attr_t a;
  int ok;
  pthread_attr_init(&a);
  pthread_attr_setdetachstate(&a, PTHREAD_CREATE_DETACHED);
  ok = pthread_create(&t, &a, worker, j) == 0;
  pthread_attr_destroy(&a);
  return ok;
}
#endif

void rl__ra_http_builtin(const char* url, const char* post_data, const char* content_type,
                         const char* user_agent, rl_ra_http_done_fn done, void* token, void* ud) {
  job* j = (job*)calloc(1, sizeof *j);
  (void)ud;
  if (!j) { done(token, -1, NULL, 0); return; }
  j->url = dup(url);
  j->post = dup(post_data);
  j->ctype = dup(content_type);
  j->ua = dup(user_agent);
  j->done = done;
  j->token = token;
  if (!j->url || !j->ua || (post_data && !j->post) || !start(j)) {
    job_free(j);
    done(token, -1, NULL, 0);
  }
}

#endif /* RL_ACH_WITH_RA */
