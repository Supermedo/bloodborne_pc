/* libScePad on SDL3 gamepads, with a keyboard fallback. SDL events are pumped
 * by the window thread (gpu/shim/window.cpp); here state is only sampled.
 *
 * Bindings (keyboard, controller and mouse) come from input.ini, parsed by
 * runtime_input_config.c; see specs/keyboard-and-mouse/spec-design-keyboard-mouse-input.md.
 * Without an input.ini (a fresh install), the defaults it generates reproduce the previous
 * fixed layout, except: the keyboard now works together with a connected controller (MIX-001,
 * where it used to be keyboard-only-without-a-controller), Q is R3 (lock-on) instead of
 * Triangle, and C is also R3 (kept, so existing muscle memory for lock-on does not break):
 *   WASD left stick, arrow keys right stick, Space Cross, LShift Circle,
 *   E Square, V Triangle, 1 L1, 3 R1, R L2, F R2, Z L3, Q/C R3,
 *   Enter Options, Tab left touchpad, Backspace right touchpad,
 *   IJKL d-pad (I up, K down, J left, L right). */
#define _GNU_SOURCE
#include "runtime.h"
#include "gpu/bbgpu.h"
#include "runtime_input_config.h"
#include <errno.h>
#include "runtime_atlas_release.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <pthread.h>
#include <time.h>
#include <math.h>
#include <SDL3/SDL.h>
#include <sys/stat.h>

#define ERR_INVALID_ARG ((int32_t)0x80920001)
#define ERR_INVALID_HANDLE ((int32_t)0x80920003)
#define ERR_ALREADY_OPENED ((int32_t)0x80920004)
#define ERR_NOT_INITIALIZED ((int32_t)0x80920005)
#define PAD_HANDLE 1

enum {
    BTN_L3=0x2, BTN_R3=0x4, BTN_OPTIONS=0x8, BTN_UP=0x10, BTN_RIGHT=0x20, BTN_DOWN=0x40, BTN_LEFT=0x80,
    BTN_L2=0x100, BTN_R2=0x200, BTN_L1=0x400, BTN_R1=0x800, BTN_TRIANGLE=0x1000, BTN_CIRCLE=0x2000,
    BTN_CROSS=0x4000, BTN_SQUARE=0x8000, BTN_TOUCHPAD=0x100000,
};
typedef struct { uint16_t x, y; uint8_t id, reserve[3]; } PadTouch;
typedef struct {
    uint32_t buttons;
    uint8_t left_x, left_y, right_x, right_y;
    uint8_t l2, r2, analog_padding[2];
    float orientation[4], acceleration[3], angular_velocity[3];
    uint8_t touch_count, touch_reserve[3];
    uint32_t touch_held_time;
    PadTouch touches[2];
    uint8_t connected, pad0[3];
    uint64_t timestamp;
    uint8_t extension[16];
    uint8_t connected_count, reserve[2], unique_length, unique[12];
} PadData;
typedef struct {
    float pixel_density; uint16_t resolution_x, resolution_y;
    uint8_t dead_zone_left, dead_zone_right, connection_type, connected_count;
    uint8_t connected, pad[3];
    int32_t device_class;
    uint8_t reserve[8];
} ControllerInfo;
_Static_assert(sizeof(PadData)==120,"OrbisPadData layout");
_Static_assert(sizeof(PadTouch)==8,"OrbisPadTouch layout");
_Static_assert(__builtin_offsetof(PadData,touches)==60,"OrbisPadData touch offset");
_Static_assert(__builtin_offsetof(PadData,timestamp)==80,"OrbisPadData timestamp offset");
_Static_assert(sizeof(ControllerInfo)==28,"OrbisPadControllerInformation layout");

static pthread_mutex_t lock=PTHREAD_MUTEX_INITIALIZER;
static int initialized, opened, sdl_ready;
static SDL_Gamepad *gamepad;
static size_t reads;
static uint8_t connected_count;
static uint64_t last_mouse_sample_us; /* CNV-003: dt since the previous mouse-to-stick sample */
static double smoothed_mouse_stick_x, smoothed_mouse_stick_y; /* mouse_to_axis's EMA state */
static double lock_switch_x, lock_switch_y;  /* lock_switch_flick: motion gathered while locked on */
static int lock_flick_x, lock_flick_y;       /* the flick being sent */
static uint64_t lock_flick_until_us, lock_flick_ready_us;

static uint64_t now_us(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC,&t); return (uint64_t)t.tv_sec*1000000u+(uint64_t)t.tv_nsec/1000u; }
static uint8_t trigger(int16_t v) { int x=v>>7; return (uint8_t)(x<0 ? 0 : x>255 ? 255 : x); }
static uint16_t touch_axis(float v, int max) {
    return (uint16_t)(v<=0.0f ? 0 : v>=1.0f ? max : (int)(v*max+0.5f));
}
static void touch_click(PadData *d, int right) {
    d->buttons|=BTN_TOUCHPAD;
    d->touch_count=1;
    d->touches[0]=(PadTouch){.x=right ? 1440 : 480,.y=471,.id=0};
}

/* Every connected gamepad is kept open; the game reads one of them (`gamepad`): the first SDL
 * lists, until another one gets a button press or a stick or trigger pushed out (an edge, so a
 * device that always reports the same held state never takes over). A PC can list a gamepad
 * nobody holds - a virtual "Xbox 360 Controller" left by DS4Windows/ViGEm, Steam's - before the
 * real one, and the game then read no input at all (forum #908: three listed, the first silent).
 * BB_PAD_FOLLOW=0: always the first one, as before. Called under lock. */
#define PAD_SLOTS 8
typedef struct { SDL_Gamepad *pad; SDL_JoystickID id; uint64_t held; uint32_t pushed; } PadSlot;
static PadSlot pad_slots[PAD_SLOTS];
static int pad_slot_count, pad_follow=-1;
static uint64_t pad_scan_us;

/* The buttons held and the axes pushed out (hysteresis: out over 20000, back in under 8000). */
static uint64_t pad_state(SDL_Gamepad *p, uint32_t was_pushed, uint32_t *pushed) {
    uint64_t held=0;
    for (int b=0; b<SDL_GAMEPAD_BUTTON_COUNT && b<64; ++b)
        if (SDL_GetGamepadButton(p,(SDL_GamepadButton)b)) held|=1ull<<b;
    uint32_t out=0;
    for (int a=0; a<SDL_GAMEPAD_AXIS_COUNT && a<32; ++a) {
        int v=SDL_GetGamepadAxis(p,(SDL_GamepadAxis)a);
        if (v<0) v=-v;
        if (v>20000 || (v>8000 && ((was_pushed>>a)&1u))) out|=1u<<a;
    }
    *pushed=out;
    return held;
}

/* Closes the gamepads that are gone and opens the new ones (only the first with BB_PAD_FOLLOW=0). */
static void pad_scan(void) {
    for (int i=0; i<pad_slot_count;) {
        if (SDL_GamepadConnected(pad_slots[i].pad)) { ++i; continue; }
        if (pad_slots[i].pad==gamepad) gamepad=NULL;
        SDL_CloseGamepad(pad_slots[i].pad);
        pad_slots[i]=pad_slots[--pad_slot_count];
    }
    if (!pad_follow && pad_slot_count>0) return;
    int count=0;
    SDL_JoystickID *ids=SDL_GetGamepads(&count);
    for (int k=0; ids && k<count && pad_slot_count<PAD_SLOTS; ++k) {
        int known=0;
        for (int i=0; i<pad_slot_count && !known; ++i) known=pad_slots[i].id==ids[k];
        if (known) continue;
        SDL_Gamepad *p=SDL_OpenGamepad(ids[k]);
        if (!p) continue;
        PadSlot *s=&pad_slots[pad_slot_count++];
        s->pad=p; s->id=ids[k];
        s->held=pad_state(p,0,&s->pushed);  /* held at connection: not a press */
        if (!pad_follow) break;
    }
    SDL_free(ids);
}

static SDL_Gamepad *current_gamepad(void) {
    if (!sdl_ready) sdl_ready = SDL_WasInit(SDL_INIT_GAMEPAD) ? 1 : SDL_InitSubSystem(SDL_INIT_GAMEPAD) ? 1 : -1;
    if (sdl_ready<0) return NULL;
    if (pad_follow<0) { const char *e=getenv("BB_PAD_FOLLOW"); pad_follow=!(e && e[0]=='0'); }
    const uint64_t now=now_us();
    if (!gamepad || !SDL_GamepadConnected(gamepad) || (pad_follow && now-pad_scan_us>500000)) {
        pad_scan_us=now;
        pad_scan();
        if (!gamepad && pad_slot_count>0) {
            gamepad=pad_slots[0].pad;
            ++connected_count;
            printf("Runtime: gamepad connected: %s\n",SDL_GetGamepadName(gamepad));
            if (pad_slot_count>1)
                printf("Runtime: %d gamepads listed; the game follows the one that gets input\n",pad_slot_count);
        }
    }
    if (pad_follow && pad_slot_count>1) {
        /* The read one stays when it got input too: two listed devices that mirror each other
         * (Steam's virtual pad and the real one) would otherwise trade places on every press. */
        SDL_Gamepad *next=NULL;
        int current_pressed=0;
        for (int i=0; i<pad_slot_count; ++i) {
            PadSlot *s=&pad_slots[i];
            uint32_t pushed;
            const uint64_t held=pad_state(s->pad,s->pushed,&pushed);
            const int pressed=(held & ~s->held) || (pushed & ~s->pushed);
            s->held=held; s->pushed=pushed;
            if (!pressed) continue;
            if (s->pad==gamepad) current_pressed=1;
            else if (!next) next=s->pad;
        }
        if (next && !current_pressed) {
            printf("Runtime: gamepad switched to %s (it has input)\n",SDL_GetGamepadName(next));
            gamepad=next;
        }
    }
    return gamepad;
}
/* Button-like outputs (not the stick/axis ones): the bit each sets in d->buttons, or 0 for
 * l2/r2 (handled separately, since they also carry an analog value) and for outputs that are
 * not plain buttons (touchpad sides, half-axes, halfmode, hotkeys). */
static uint32_t button_bit(InputOutput out) {
    switch (out) {
    case OUT_CROSS: return BTN_CROSS; case OUT_CIRCLE: return BTN_CIRCLE;
    case OUT_SQUARE: return BTN_SQUARE; case OUT_TRIANGLE: return BTN_TRIANGLE;
    case OUT_L1: return BTN_L1; case OUT_R1: return BTN_R1;
    case OUT_L3: return BTN_L3; case OUT_R3: return BTN_R3; case OUT_OPTIONS: return BTN_OPTIONS;
    case OUT_PAD_UP: return BTN_UP; case OUT_PAD_DOWN: return BTN_DOWN;
    case OUT_PAD_LEFT: return BTN_LEFT; case OUT_PAD_RIGHT: return BTN_RIGHT;
    default: return 0;
    }
}

/* Host state read once per sample() so every binding is evaluated against the same instant
 * (pressing a key exactly as SDL delivers the gamepad event would otherwise see different
 * states depending on which binding happens to be checked first). */
typedef struct {
    const bool *keys;      /* SDL_GetKeyboardState result, or NULL if no video subsystem */
    SDL_Gamepad *gamepad;   /* current_gamepad() result, or NULL if none connected */
    uint32_t mouse_buttons; /* bbgpu_mouse_take's buttons: SDL_BUTTON_MASK() bits (T5) */
    uint32_t mouse_wheel;   /* bbgpu_mouse_take's wheel: bit 0 up, 1 down, 2 left, 3 right */
    int back_combo;         /* Back drives the touchpad halves (touchpad_combo) */
    int back_down;          /* ... and is held now */
    /* Combos (lshift + leftbutton) with every input held now: a binding whose inputs are all
     * part of a larger held combo does not fire (binding_consumed). */
    const InputBinding *held_combos[OUT_COUNT*INPUT_MAX_BINDINGS_PER_OUTPUT];
    int held_combo_count;
} HostState;

/* A gamepad button as the bindings see it. With the touchpad combo, Back and (while Back is
 * held) d-pad left/right belong to the combo and read as released. */
static int cbutton_held(const HostState *host, int32_t button) {
    if (!host->gamepad) return 0;
    if (host->back_combo && (button==SDL_GAMEPAD_BUTTON_BACK ||
                             (host->back_down && (button==SDL_GAMEPAD_BUTTON_DPAD_LEFT ||
                                                  button==SDL_GAMEPAD_BUTTON_DPAD_RIGHT))))
        return 0;
    return SDL_GetGamepadButton(host->gamepad,(SDL_GamepadButton)button);
}

/* Pads without a touch surface (Xbox and other XInput pads) have only Back for the touchpad,
 * and the game needs both halves (left: gestures, right: key items and the right choice of some
 * prompts). While Back is bound to nothing but touchpad_left (the default), Back + d-pad left or
 * right clicks that half as long as the d-pad is held, and Back alone clicks the left half for
 * 150 ms when it is released, so Back + right does not open the gestures first. */
static int back_combo_wanted(SDL_Gamepad *g, const InputConfig *cfg) {
    if (!g || SDL_GetNumGamepadTouchpads(g)>0) return 0;
    for (int o=0;o<OUT_COUNT;++o)
        for (int i=0;i<cfg->table.binding_count[o];++i) {
            const InputBinding *b=&cfg->table.bindings[o][i];
            if (b->kind==IN_CBUTTON && b->value==SDL_GAMEPAD_BUTTON_BACK && o!=OUT_TOUCHPAD_LEFT) return 0;
        }
    return 1;
}
static void touchpad_combo(const HostState *host, PadData *d) {
    static int was_down, combo;
    static uint64_t click_until;
    int side=-1;
    if (host->back_down) {
        if (!was_down) combo=0;
        const int left=SDL_GetGamepadButton(host->gamepad,SDL_GAMEPAD_BUTTON_DPAD_LEFT);
        const int right=SDL_GetGamepadButton(host->gamepad,SDL_GAMEPAD_BUTTON_DPAD_RIGHT);
        if (left || right) { side=right ? 1 : 0; combo=1; }
    } else if (was_down && !combo) {
        click_until=d->timestamp+150000;
    }
    was_down=host->back_down;
    if (side<0 && d->timestamp<click_until) side=0;
    if (side>=0 && !d->touch_count) touch_click(d,side);
}

/* Evaluates one binding against the current host state (MIX-002/003/004): for a button-like
 * binding, 1 if held, 0 otherwise; for an axis-like binding, the signed contribution in axis
 * units (-127..127, OUT_AXIS_LEFT_X etc. included, scaled from the physical stick/trigger).
 * `is_button_output` tells which of the two readings the caller wants (an axis binding on a
 * button-like output, or vice versa, each have their own threshold rule, applied by the
 * caller -- see OUT-004/OUT-005). */
static int input_held(const HostState *host, const InputBinding *b) {
    switch (b->kind) {
    case IN_KEY: return host->keys && host->keys[b->value];
    case IN_CBUTTON: return cbutton_held(host,b->value);
    case IN_AXIS: {
        /* OUT-004: a trigger (l2/r2) bound to a button-like output uses the 0..255 trigger
         * threshold. A full stick axis (axis_left_x etc.) bound to a button-like output is not
         * covered by name in the spec; treated like a half-axis (OUT-005's threshold) since it
         * is the same physical reading, just not split by sign at the binding site. */
        if (!host->gamepad) return 0;
        int16_t raw=SDL_GetGamepadAxis(host->gamepad,(SDL_GamepadAxis)b->value);
        if (b->value==SDL_GAMEPAD_AXIS_LEFT_TRIGGER || b->value==SDL_GAMEPAD_AXIS_RIGHT_TRIGGER)
            return trigger(raw)>INPUT_TRIGGER_BUTTON_THRESHOLD;
        return abs(raw>>8)>INPUT_HALF_AXIS_BUTTON_THRESHOLD;
    }
    case IN_AXIS_HALF: {
        if (!host->gamepad) return 0;
        int16_t raw=SDL_GetGamepadAxis(host->gamepad,(SDL_GamepadAxis)b->value);
        int v=raw>>8; /* -128..127 */
        return b->half_sign>0 ? v>INPUT_HALF_AXIS_BUTTON_THRESHOLD : -v>INPUT_HALF_AXIS_BUTTON_THRESHOLD;
    }
    /* MOU-006: mouse bindings only ever fire while bbgpu_mouse_take reported captured=1 --
     * enforced by sample_host() zeroing host->mouse_buttons/mouse_wheel outright when not
     * captured, so this function does not need to re-check capture itself. */
    case IN_MOUSE_BUTTON: return (host->mouse_buttons & SDL_BUTTON_MASK(b->value))!=0;
    case IN_MOUSE_WHEEL: return (host->mouse_wheel & (1u<<b->value))!=0;
    case IN_NONE: default: return 0;
    }
}

/* Combos (shadPS4's "output = a, b, c"): every input held, with priority for the larger one.
 * Holding lshift + leftbutton fires "r2 = lshift, leftbutton" and not "r1 = leftbutton" or a
 * binding on lshift alone, as in shadPS4. Only digital inputs take part (the parser rejects an
 * analog one in a combo), so an analog binding is never consumed. */
static int digital_input(InputKind kind) {
    return kind==IN_KEY || kind==IN_MOUSE_BUTTON || kind==IN_MOUSE_WHEEL || kind==IN_CBUTTON;
}
static int combo_part_held(const HostState *host, InputKind kind, int32_t value) {
    const InputBinding part={kind,value,0,0,{{0}}};
    return input_held(host,&part);
}
static int all_inputs_held(const HostState *host, const InputBinding *b) {
    if (!input_held(host,b)) return 0;
    for (int i=0;i<b->extra_count;++i)
        if (!combo_part_held(host,b->extra[i].kind,b->extra[i].value)) return 0;
    return 1;
}
static int combo_has_input(const InputBinding *combo, InputKind kind, int32_t value) {
    if (combo->kind==kind && combo->value==value) return 1;
    for (int i=0;i<combo->extra_count;++i)
        if (combo->extra[i].kind==kind && combo->extra[i].value==value) return 1;
    return 0;
}
/* True if a held combo with more inputs than `b` contains all of `b`'s inputs. */
static int binding_consumed(const HostState *host, const InputBinding *b) {
    if (!digital_input(b->kind)) return 0;
    for (int c=0;c<host->held_combo_count;++c) {
        const InputBinding *combo=host->held_combos[c];
        if (combo==b || combo->extra_count<=b->extra_count) continue;
        int inside=combo_has_input(combo,b->kind,b->value);
        for (int i=0;inside && i<b->extra_count;++i) inside=combo_has_input(combo,b->extra[i].kind,b->extra[i].value);
        if (inside) return 1;
    }
    return 0;
}
static void find_held_combos(HostState *host, const InputConfig *cfg) {
    host->held_combo_count=0;
    for (int o=0;o<OUT_COUNT;++o)
        for (int i=0;i<cfg->table.binding_count[o];++i) {
            const InputBinding *b=&cfg->table.bindings[o][i];
            if (b->extra_count && all_inputs_held(host,b)) host->held_combos[host->held_combo_count++]=b;
        }
}
static int binding_held(const HostState *host, const InputBinding *b) {
    return all_inputs_held(host,b) && !binding_consumed(host,b);
}
/* Signed axis-unit contribution (-127..127) of one binding toward the stick it is bound to;
 * 0 for anything that is not an axis-like input. A plain key/button bound to a half-axis
 * output contributes a full deflection (KBD-006), matching the previous fixed-layout behavior. */
static int binding_axis_value(const HostState *host, const InputBinding *b, int half_sign) {
    /* Keys and buttons (and combos of them): a full deflection while held. */
    if (digital_input(b->kind)) return binding_held(host,b) ? 127*half_sign : 0;
    switch (b->kind) {
    case IN_AXIS_HALF: {
        if (!host->gamepad) return 0;
        int16_t raw=SDL_GetGamepadAxis(host->gamepad,(SDL_GamepadAxis)b->value);
        int v=raw>>8;
        return b->half_sign>0 ? (v>0 ? v : 0) : (v<0 ? -v : 0);
    }
    case IN_AXIS: /* a full physical axis bound to another full axis output (axis_left_x=axis_right_x) */
        return host->gamepad ? (SDL_GetGamepadAxis(host->gamepad,(SDL_GamepadAxis)b->value)>>8) : 0;
    default: return 0; /* IN_NONE */
    }
}
/* Sums every binding on `out` (MIX-003), clamped to -127..127. */
static int axis_output_value(const HostState *host, const InputConfig *cfg, InputOutput out, int half_sign) {
    long sum=0;
    for (int i=0;i<cfg->table.binding_count[out];++i)
        sum+=binding_axis_value(host,&cfg->table.bindings[out][i],half_sign);
    return sum<-127 ? -127 : sum>127 ? 127 : (int)sum;
}

/* stick_socd: one axis's two half-axis outputs (minus <= 0, plus >= 0). With last_wins, holding
 * both gives the direction pressed most recently (keyboard "snap tap"), so rolling from A to D
 * never sums to a neutral stick that ends a sprint; otherwise (neutral) they add up and cancel,
 * shadPS4's behavior. `*_since` is when each side became active (0 = not active). */
typedef struct { uint64_t minus_since, plus_since; } AxisPairState;
static AxisPairState axis_pairs[4]; /* left x, left y, right x, right y */
static int resolve_axis_pair(AxisPairState *s, int minus, int plus, int last_wins, uint64_t now) {
    if (minus) { if (!s->minus_since) s->minus_since=now; } else s->minus_since=0;
    if (plus) { if (!s->plus_since) s->plus_since=now; } else s->plus_since=0;
    if (last_wins && minus && plus) {
        if (s->plus_since>s->minus_since) return plus;
        if (s->minus_since>s->plus_since) return minus;
    }
    return minus+plus; /* one side only, or pressed in the same sample */
}

/* Keys, buttons and a d-pad give each half-axis output exactly 0 or +-127; an analog half stick
 * gives anything in between. Only the digital kind is held or shaped below. */
static int stick_value_is_digital(int v) { return v==0 || v==127 || v==-127; }

/* stick_release_delay_ms: when the digital left stick goes back to neutral, keep its last
 * direction for this long, so releasing one key just before pressing the next one does not
 * flash a neutral sample either. Any new direction replaces it immediately. An analog half
 * stick is never held. */
typedef struct { int x, y; uint64_t active_at; } StickReleaseState;
static StickReleaseState left_release;
static void hold_stick_on_release(StickReleaseState *s, int *x, int *y, int delay_ms, uint64_t now) {
    if (*x || *y) { s->x=*x; s->y=*y; s->active_at=now; return; }
    if (delay_ms>0 && (s->x || s->y) && stick_value_is_digital(s->x) && stick_value_is_digital(s->y) &&
        now-s->active_at<(uint64_t)delay_ms*1000u) { *x=s->x; *y=s->y; return; }
    s->x=s->y=0;
}

/* stick_circular / stick_turn_rate: make the digital left stick behave like a real thumbstick.
 * Only digital input is shaped (each axis exactly 0 or +-127); an analog half stick and a
 * full-axis binding (the controller default, added after this) are never touched.
 * Measured by cassioKenji (PR #74): the game picks walk or run by the larger axis (a square
 * gate), and it ends a sprint when the stick's direction moves 45 degrees or more between two
 * reads, while the same turn in steps keeps it. So the stick stays on the square (the larger
 * axis is 127 at every angle) unless `circular` puts it on the round gate, and with a turn rate
 * no sample turns more than kStickMaxStepRad. A half turn (A <-> D, W <-> S) has no shortest
 * way round: it goes through forward, or through the right when both ways are sideways. The
 * angle starts fresh from the pressed direction whenever the stick was neutral. */
#define kStickMaxStepRad (30.0*3.14159265358979323846/180.0)
#define kStickHalfTurnRad (170.0*3.14159265358979323846/180.0)
typedef struct { double angle; uint64_t at; int active; } StickShapeState;
static StickShapeState left_shape;
static void shape_digital_stick(StickShapeState *s, int *x, int *y, int circular, int turn_rate, uint64_t now) {
    if (!*x && !*y) { s->active=0; return; }
    if (!stick_value_is_digital(*x) || !stick_value_is_digital(*y)) { s->active=0; return; } /* analog: untouched */
    const double pi=3.14159265358979323846;
    double target=atan2((double)*y,(double)*x);
    if (turn_rate>0 && s->active) {
        double diff=fmod(target-s->angle+3.0*pi,2.0*pi)-pi; /* -pi..pi, shortest way round */
        double step=fmin(turn_rate*pi/180.0*(double)(now-s->at)/1e6,kStickMaxStepRad);
        double dir=diff>0 ? 1.0 : -1.0;
        if (fabs(diff)>kStickHalfTurnRad) {
            /* Half way round counter-clockwise is angle+pi/2; forward is y < 0. */
            double hy=sin(s->angle+pi/2.0), hx=cos(s->angle+pi/2.0);
            dir=hy<-1e-9 ? 1.0 : hy>1e-9 ? -1.0 : hx>0 ? 1.0 : -1.0;
        }
        if (fabs(diff)<=step) s->angle=target;
        else s->angle=atan2(sin(s->angle+dir*step),cos(s->angle+dir*step));
    } else {
        s->angle=target;
    }
    s->active=1; s->at=now;
    if (!circular && turn_rate<=0) return; /* off: leave the raw square values untouched */
    /* On the square the larger axis is 127; on the circle the radius is. */
    double c=cos(s->angle), sn=sin(s->angle);
    double k=circular ? 127.0 : 127.0/fmax(fabs(c),fabs(sn));
    int ox=(int)lround(c*k), oy=(int)lround(sn*k);
    *x=ox<-127?-127:ox>127?127:ox;
    *y=oy<-127?-127:oy>127?127:oy;
}
/* True if any binding on `out` is currently held (MIX-002: OR). */
static int button_output_held(const HostState *host, const InputConfig *cfg, InputOutput out) {
    for (int i=0;i<cfg->table.binding_count[out];++i)
        if (binding_held(host,&cfg->table.bindings[out][i])) return 1;
    return 0;
}
/* DZN-001: shadPS4's ApplyDeadzone, ported -- below inner: 0; inner..outer: linear ramp to 127;
 * above outer: 127. Applied to the magnitude, sign preserved. */
static int apply_deadzone(int value, int inner, int outer) {
    int mag=abs(value);
    if (mag<=inner) return 0;
    if (mag>=outer) return value<0 ? -127 : 127;
    long scaled=(127L*(mag-inner))/(outer-inner);
    return value<0 ? -(int)scaled : (int)scaled;
}

/* MIX-004 / DZN-001: combine the destination trigger's bindings before deadzone.
 * A key/button contributes a full press; a later idle axis must not overwrite it.
 * Config limits use 1..127, scaled to the trigger's 0..255 range. Keep the default
 * (1,127) exactly as before so existing trigger sensitivity is unchanged. */
static uint8_t trigger_output_value(const HostState *host, const InputConfig *cfg,
                                    InputOutput out, DeadzoneTarget target) {
    int value=0;
    for (int i=0;i<cfg->table.binding_count[out];++i) {
        const InputBinding *b=&cfg->table.bindings[out][i];
        if (b->kind==IN_AXIS) {
            if (host->gamepad) value+=trigger(SDL_GetGamepadAxis(host->gamepad,(SDL_GamepadAxis)b->value));
        } else if (binding_held(host,b)) value+=255;
    }
    if (value>255) value=255;
    const AxisDeadzone *dz=&cfg->deadzone[target];
    if (dz->inner==1 && dz->outer==127) return (uint8_t)value;
    const int inner=dz->inner*255/127, outer=dz->outer*255/127;
    /* Outer first also makes equal limits a step, including full travel at 127,127. */
    if (value>=outer) return 255;
    if (value<=inner) return 0;
    return (uint8_t)((value-inner)*255/(outer-inner));
}

/* MOU-009: converts raw mouse motion straight into shadPS4's linear response (magnitude*speed +
 * speed_offset*128, over a 33 ms window -- shadPS4's fixed poll interval, kept as the unit
 * mouse_movement_params' defaults are tuned for), with no filtering of the raw delta itself, and
 * then lerps the *output* stick value toward that target instead of jumping straight to it.
 * `smoothed_mouse_stick_x`/`smoothed_mouse_stick_y` (module-level state, same pattern as
 * `last_mouse_sample_us`, kept under their old names despite now holding a stick value rather
 * than a velocity) persist across calls and are reset to 0 whenever capture starts or ends --
 * MOU-005/CNV-002, see the caller in sample_host.
 *
 * History (four iterations, all found by playing, not by a test): the first port of shadPS4's
 * EmulateJoystick clamped speed up to a hard floor (deadzone_offset*128) whenever any motion was
 * seen -- a step function. At a high sample rate (this port's 150 FPS vs. shadPS4's fixed 33 ms/
 * ~30 Hz poll), a slow mouse move delivers tiny per-sample deltas that each jumped straight to
 * that floor and back to 0 the instant motion stopped: "micro-jumps". A second version replaced
 * the floor with a ramp scaling the linear response by each sample's *instantaneous* magnitude
 * (`1 - exp(-magnitude/k)`); that removed the magnitude=0 jump but was still stateless -- during
 * a fast 180-degree reversal, magnitude dips near zero at the inflection point (the hand
 * decelerates, reverses, accelerates), so the ramp reset mid-gesture and felt like the camera
 * stalled exactly when the reversal needed to be fastest; the same statelessness made even a
 * single fast flick from a standstill start slow, since the first sample always began the ramp
 * at 0. A third version filtered *velocity* (dx/dt, dy/dt) with a per-component EMA before the
 * formula, which fixed the reversal stall and slow start, but amplified the mouse's own sampling
 * noise: velocity is a derivative, and dividing small, irregular per-sample dt/dx by each other
 * at a high poll rate makes the filtered input itself noisy, which read as the camera starting
 * "too fast" and feeling jittery/"crispy" even after turning sensitivity down (the jitter isn't
 * in the sensitivity, it's upstream of it).
 *
 * This version moves the smoothing from input space (velocity) to output space (the stick value
 * the player actually perceives as camera rotation): the raw-delta formula runs unfiltered every
 * call (so it reacts immediately, with no reversal-stall or slow-start risk -- there is no
 * velocity history to reset), and only the final x/y stick value is lerped toward that target
 * with the same `alpha=1-exp(-dt_ms/tau_ms)` shape as before. This damps perceptual jitter
 * (whatever noise is in one sample's raw delta can only move the stick part-way toward it) without
 * reintroducing the reversal stall, since a lerp has no near-zero singularity to stall at -- it
 * just lerps straight through a sign change. `tau_ms=25` keeps a flick's 90%-of-target response
 * under 100 ms (imperceptible as lag) while still visibly damping single-pixel-level jitter at
 * high poll rates (tried 15 ms first; 25 ms cut the residual jitter spread by about a fifth for
 * under 35 ms of extra settle time, found by sweeping the constant and comparing both).
 * deadzone_offset no longer gates a floor or a ramp (there is no branch left to gate): it
 * is unused by this formula and kept in MouseParams only because mouse_movement_params still
 * carries three values in input.ini and the launcher still exposes a "Smoothness" slider for it
 * -- T5's follow-up may repurpose or retire it. */
static void mouse_to_axis(float dx, float dy, double dt_ms, const MouseParams *mouse, int *out_x, int *out_y) {
    const double tau_ms=25.0;
    double alpha=1.0-exp(-dt_ms/tau_ms);
    /* Scale the raw delta to "px per 33 ms" (shadPS4's fixed poll window) so the same physical
     * mouse speed produces the same magnitude regardless of this port's actual frame rate --
     * without this, a 150 FPS sample would see 1/4.5 of the delta a 33 ms/~30 Hz sample would for
     * the same hand motion, making sensitivity depend on FPS. This is a plain per-sample scale,
     * not a time filter, so it adds no state and no lag of its own. */
    double sdx=(double)dx*(33.0/dt_ms), sdy=(double)dy*(33.0/dt_ms);
    double magnitude=sqrt(sdx*sdx+sdy*sdy);
    double target_x=0.0, target_y=0.0;
    if (magnitude>=0.01) {
        /* speed_offset*128 is a sizeable minimum push (shadPS4's default, 0.125, is ~16 of 128
         * units) meant to raise the response for slow movement -- but switching it fully on/off
         * right at this magnitude>=0.01 boundary means the slightest jitter around that boundary
         * (the mouse delivering a 0 px sample, then a 1 px sample, then 0 again) toggles a 16-unit
         * contribution on and off every sample. The output lerp smooths that over several frames,
         * but doesn't remove it, since each toggle still perturbs the lerp's target. Fading
         * speed_offset in linearly over a short ramp (0 to ramp_mag) instead of switching it on
         * at full strength removes that remaining source of jitter without changing how a normal,
         * continuous slow movement feels (the ramp covers less than a pixel of travel). */
        const double ramp_mag=1.0;
        double offset_fade=magnitude<ramp_mag ? magnitude/ramp_mag : 1.0;
        double speed=magnitude*mouse->speed+mouse->speed_offset*128.0*offset_fade;
        if (speed>128.0) speed=128.0;
        double angle=atan2(sdy,sdx);
        target_x=cos(angle)*speed;
        target_y=sin(angle)*speed;
    }
    smoothed_mouse_stick_x+=(target_x-smoothed_mouse_stick_x)*alpha;
    smoothed_mouse_stick_y+=(target_y-smoothed_mouse_stick_y)*alpha;
    int x=(int)lround(smoothed_mouse_stick_x), y=(int)lround(smoothed_mouse_stick_y);
    *out_x=x<-127?-127:x>127?127:x;
    *out_y=y<-127?-127:y>127?127:y;
}

/* Lock-on target switching with the direct mouse camera, as in Dark Souls III on PC: while
 * locked on, the game turns the camera and the right stick only switches targets, with a flick.
 * Mouse motion through mouse_to_axis gave a flick only for very fast swipes (a normal move stays
 * well inside the game's threshold, and the output lerp softens it further), so moving the mouse
 * did not switch. Here motion is gathered (fading over ~150 ms, so slow drift does not add up),
 * and once it passes mouse_lock_switch counts the stick is pushed fully that way for 100 ms, then
 * left neutral for 250 ms so the game sees each flick on its own. Returns 1 while it sends one. */
static int lock_switch_flick(float dx, float dy, double dt_ms, int threshold, int *out_x, int *out_y) {
    const uint64_t now=now_us();
    const double fade=exp(-dt_ms/150.0);
    lock_switch_x=lock_switch_x*fade+dx;
    lock_switch_y=lock_switch_y*fade+dy;
    if (now>=lock_flick_ready_us && (fabs(lock_switch_x)>=threshold || fabs(lock_switch_y)>=threshold)) {
        const int horizontal=fabs(lock_switch_x)>=fabs(lock_switch_y);
        lock_flick_x=horizontal ? (lock_switch_x<0 ? -127 : 127) : 0;
        lock_flick_y=horizontal ? 0 : (lock_switch_y<0 ? -127 : 127);
        printf("Mouse: lock-on switch %s\n",lock_flick_x<0 ? "left" : lock_flick_x>0 ? "right" : lock_flick_y<0 ? "up" : "down");
        lock_flick_until_us=now+100000;
        lock_flick_ready_us=now+350000;
        lock_switch_x=lock_switch_y=0.0;
    }
    if (now<lock_flick_until_us) { *out_x=lock_flick_x; *out_y=lock_flick_y; return 1; }
    if (now<lock_flick_ready_us) lock_switch_x=lock_switch_y=0.0; /* no motion saved up meanwhile */
    *out_x=*out_y=0;
    return 0;
}

/* GUD-002: the loaded config is immutable once published; a reload (F8) builds a whole new one
 * off the pad lock (I/O stays off the hot path) and only the pointer swap happens under `lock`,
 * which already serializes every call into this file through pad_read_state. */
static InputConfig default_config;
static InputConfig *loaded_config; /* NULL until pad_open's first load; falls back to defaults */
static int config_initialized;

/* Button prompts (gpu/shim/bbport_prompts.cpp): the actions each of the game's key-guide icons
 * stands for, in bbport_prompt_icons.h's order. Each icon is named after its role and shows a
 * button (KG_OK shows Circle): the keyboard icon is that button's key. */
#define PROMPT_ICONS 20
static const InputOutput prompt_outputs[PROMPT_ICONS][4]={
    {OUT_CROSS}, {OUT_L1}, {OUT_L2}, {OUT_L3},
    {OUT_AXIS_LEFT_Y_MINUS,OUT_AXIS_LEFT_X_MINUS,OUT_AXIS_LEFT_Y_PLUS,OUT_AXIS_LEFT_X_PLUS}, /* LS: WASD */
    {OUT_PAD_DOWN}, {OUT_PAD_LEFT,OUT_PAD_RIGHT}, {OUT_PAD_UP}, {OUT_PAD_UP,OUT_PAD_DOWN},
    {OUT_PAD_UP,OUT_PAD_DOWN,OUT_PAD_LEFT,OUT_PAD_RIGHT},
    {OUT_CIRCLE}, {OUT_R1}, {OUT_R2}, {OUT_R3},
    {OUT_AXIS_RIGHT_Y_MINUS,OUT_AXIS_RIGHT_X_MINUS,OUT_AXIS_RIGHT_Y_PLUS,OUT_AXIS_RIGHT_X_PLUS}, /* RS */
    {OUT_SQUARE}, {OUT_TRIANGLE}, {OUT_OPTIONS}, {OUT_TOUCHPAD_LEFT}, {OUT_TOUCHPAD_RIGHT},
};
static const int prompt_output_count[PROMPT_ICONS]={1,1,1,1,4,1,2,1,2,4,1,1,1,1,4,1,1,1,1,1};
/* What the icons show on keyboard and mouse: each action's first keyboard or mouse binding, and
 * "mouse" for a stick the mouse drives. */
static void configure_prompts(const InputConfig *cfg) {
    static char text[PROMPT_ICONS][128];
    const char *list[PROMPT_ICONS];
    for (int icon=0;icon<PROMPT_ICONS;++icon) {
        size_t used=0;
        text[icon][0]=0;
        const int stick=icon==4 ? 1 : icon==14 ? 2 : 0;
        if (stick && cfg->mouse.stick==stick) snprintf(text[icon],sizeof(text[icon]),"mouse");
        else for (int k=0;k<prompt_output_count[icon];++k) {
            const InputOutput out=prompt_outputs[icon][k];
            for (int i=0;i<cfg->table.binding_count[out];++i) {
                char one[64];
                if (!input_binding_keyboard_text(&cfg->table.bindings[out][i],one,sizeof(one))) continue;
                int n=snprintf(text[icon]+used,sizeof(text[icon])-used,"%s%s",used ? " " : "",one);
                if (n>0 && (size_t)n<sizeof(text[icon])-used) used+=(size_t)n;
                break;
            }
        }
        list[icon]=text[icon];
    }
    bbgpu_prompts_configure(list,PROMPT_ICONS);
    /* On a controller: the button each one-action icon's action is bound to ("" for none), so
     * a rebound action shows its new button. */
    const char *pad[PROMPT_ICONS];
    for (int icon=0;icon<PROMPT_ICONS;++icon) {
        pad[icon]="";
        if (prompt_output_count[icon]!=1) continue;
        const InputOutput out=prompt_outputs[icon][0];
        for (int i=0;i<cfg->table.binding_count[out];++i) {
            const char *name=input_binding_controller_name(&cfg->table.bindings[out][i]);
            if (name) { pad[icon]=name; break; }
        }
    }
    bbgpu_prompts_configure_pad(pad,PROMPT_ICONS);
}
static void ensure_config_loaded(void) {
    if (config_initialized) return;
    config_initialized=1;
    input_config_defaults(&default_config);
    char path[1024];
    InputConfig *fresh=malloc(sizeof(*fresh));
    if (fresh && input_config_path(path,sizeof(path)) && input_config_load(fresh,path)) {
        loaded_config=fresh;
        if (fresh->warnings) printf("Input config: %s loaded, %u line(s) ignored (see above)\n",path,fresh->warnings);
        else printf("Input config: %s loaded\n",path);
    } else {
        free(fresh);
        puts("Input config: using built-in defaults");
    }
    bbgpu_input_configure(loaded_config ? loaded_config->mouse.stick!=0 : 0,
                          loaded_config ? loaded_config->toggle_scancode : default_config.toggle_scancode,
                          loaded_config ? loaded_config->reload_scancode : default_config.reload_scancode);
    const MouseParams *mouse=loaded_config ? &loaded_config->mouse : &default_config.mouse;
    configure_prompts(loaded_config ? loaded_config : &default_config);
    bbgpu_mouse_camera_configure(loaded_config ? mouse->camera_direct : 0,mouse->camera_sensitivity,
                                 input_mouse_scale_x(mouse),input_mouse_scale_y(mouse),mouse->camera_sync);
}
/* CFG-008: called once per sample() (under `lock`), reloads if the window thread set the F8
 * flag. The read of the new file (input_config_load, I/O) happens before the critical section
 * that follows would matter, but since sample() itself always runs under `lock` already, the
 * brief extra time here is the same class of work pad_read_state already does under that lock
 * every frame (SDL calls); a config file is small and local, unlike a blocking I/O wait. */
static void reload_config_if_requested(void) {
    if (!bbgpu_input_reload_requested()) return;
    char path[1024];
    InputConfig *fresh=malloc(sizeof(*fresh));
    if (!fresh) return;
    if (input_config_path(path,sizeof(path)) && input_config_load(fresh,path)) {
        InputConfig *old=loaded_config;
        loaded_config=fresh;
        free(old);
        if (fresh->warnings) printf("Input config: %s reloaded, %u line(s) ignored (see above)\n",path,fresh->warnings);
        else printf("Input config: %s reloaded\n",path);
        bbgpu_input_configure(loaded_config->mouse.stick!=0,loaded_config->toggle_scancode,loaded_config->reload_scancode);
        const MouseParams *mouse=&loaded_config->mouse;
        configure_prompts(loaded_config);
        bbgpu_mouse_camera_configure(mouse->camera_direct,mouse->camera_sensitivity,
                                     input_mouse_scale_x(mouse),input_mouse_scale_y(mouse),mouse->camera_sync);
    } else {
        free(fresh);
    }
}
/* CFG-003: loaded lazily on the first sample() after scePadOpen rather than inside pad_open
 * itself -- both run under `lock`, and the first call into sample_host() is effectively
 * "on open" from the game's point of view (nothing reads the pad before scePadOpen returns). */
static const InputConfig *active_config(void) {
    ensure_config_loaded();
    return loaded_config ? loaded_config : &default_config;
}

static void sample_host(PadData *d) {
    memset(d,0,sizeof(*d));
    d->left_x=d->left_y=d->right_x=d->right_y=128;
    d->orientation[3]=1.0f;
    d->connected=1; d->connected_count=connected_count ? connected_count : 1;
    d->timestamp=now_us();
    SDL_Gamepad *g=current_gamepad();
    /* The controller as it is now, not as the window thread last took its events (up to a
     * millisecond or two before): SDL locks its joysticks for this itself. */
    if (g) SDL_UpdateGamepads();
    /* Atlas consumes the same mapped controls as the game. Keep sampling while
     * it owns input; the completed sample is neutralized after routing below. */
    if (bbgpu_overlay_captures_input() && !bbgpu_atlas_captures_input()) return;
    const InputConfig *cfg=active_config();
    BbMouseInput mouse; bbgpu_mouse_take(&mouse); /* MOU-008: drains dx/dy; buttons/wheel persist */
    static HostState host; /* ~1 KB with the held-combo list: kept off the game thread's stack */
    host=(HostState){SDL_WasInit(SDL_INIT_VIDEO) ? SDL_GetKeyboardState(NULL) : NULL, g,
        mouse.captured ? mouse.buttons : 0, mouse.captured ? mouse.wheel : 0, 0, 0, {0}, 0};
    host.back_combo=back_combo_wanted(g,cfg);
    host.back_down=host.back_combo && SDL_GetGamepadButton(g,SDL_GAMEPAD_BUTTON_BACK);
    find_held_combos(&host,cfg);

    /* MIX-001/002: keyboard, controller (and, from T5, mouse) are read together, buttons ORed.
     * OUT_L2/OUT_R2 are skipped here (button_bit returns 0 for them anyway) and handled below,
     * since they also carry an analog value that a plain button/key binding must snap to 255. */
    static const InputOutput plain_buttons[]={
        OUT_CROSS,OUT_CIRCLE,OUT_SQUARE,OUT_TRIANGLE,OUT_L1,OUT_R1,OUT_L3,OUT_R3,OUT_OPTIONS,
        OUT_PAD_UP,OUT_PAD_DOWN,OUT_PAD_LEFT,OUT_PAD_RIGHT,
    };
    for (size_t i=0;i<sizeof(plain_buttons)/sizeof(*plain_buttons);++i) {
        InputOutput out=plain_buttons[i];
        if (button_output_held(&host,cfg,out)) d->buttons|=button_bit(out);
    }
    /* OUT-003/OUT-004: derive both the analog value and button bit from the combined,
     * deadzone-adjusted trigger output. Digital bindings still give a full 255 press. */
    d->l2=trigger_output_value(&host,cfg,OUT_L2,DEADZONE_L2);
    d->r2=trigger_output_value(&host,cfg,OUT_R2,DEADZONE_R2);
    if (d->l2>INPUT_TRIGGER_BUTTON_THRESHOLD) d->buttons|=BTN_L2;
    if (d->r2>INPUT_TRIGGER_BUTTON_THRESHOLD) d->buttons|=BTN_R2;

    /* MIX-003/HLF-001/DZN-001: sticks, summed across sources, then deadzone, then halfmode. */
    /* Half-axis outputs (keys, buttons, half sticks) first: opposite directions are resolved
     * (stick_socd) and a left-stick release can be held briefly (stick_release_delay_ms), so
     * switching A -> D never passes through neutral. Full-axis bindings are added after. */
    const uint64_t now_sample=now_us();
    const int last_wins=cfg->stick_socd_last;
    int lx=resolve_axis_pair(&axis_pairs[0],axis_output_value(&host,cfg,OUT_AXIS_LEFT_X_MINUS,-1),
                             axis_output_value(&host,cfg,OUT_AXIS_LEFT_X_PLUS,1),last_wins,now_sample);
    int ly=resolve_axis_pair(&axis_pairs[1],axis_output_value(&host,cfg,OUT_AXIS_LEFT_Y_MINUS,-1),
                             axis_output_value(&host,cfg,OUT_AXIS_LEFT_Y_PLUS,1),last_wins,now_sample);
    int rx=resolve_axis_pair(&axis_pairs[2],axis_output_value(&host,cfg,OUT_AXIS_RIGHT_X_MINUS,-1),
                             axis_output_value(&host,cfg,OUT_AXIS_RIGHT_X_PLUS,1),last_wins,now_sample);
    int ry=resolve_axis_pair(&axis_pairs[3],axis_output_value(&host,cfg,OUT_AXIS_RIGHT_Y_MINUS,-1),
                             axis_output_value(&host,cfg,OUT_AXIS_RIGHT_Y_PLUS,1),last_wins,now_sample);
    hold_stick_on_release(&left_release,&lx,&ly,cfg->stick_release_delay_ms,now_sample);
    shape_digital_stick(&left_shape,&lx,&ly,cfg->stick_circular,cfg->stick_turn_rate,now_sample);
    lx+=axis_output_value(&host,cfg,OUT_AXIS_LEFT_X,1);
    ly+=axis_output_value(&host,cfg,OUT_AXIS_LEFT_Y,1);
    rx+=axis_output_value(&host,cfg,OUT_AXIS_RIGHT_X,1);
    ry+=axis_output_value(&host,cfg,OUT_AXIS_RIGHT_Y,1);
    lx=lx<-127?-127:lx>127?127:lx; ly=ly<-127?-127:ly>127?127:ly;
    rx=rx<-127?-127:rx>127?127:rx; ry=ry<-127?-127:ry>127?127:ry;
    lx=apply_deadzone(lx,cfg->deadzone[DEADZONE_LEFT_STICK].inner,cfg->deadzone[DEADZONE_LEFT_STICK].outer);
    ly=apply_deadzone(ly,cfg->deadzone[DEADZONE_LEFT_STICK].inner,cfg->deadzone[DEADZONE_LEFT_STICK].outer);
    rx=apply_deadzone(rx,cfg->deadzone[DEADZONE_RIGHT_STICK].inner,cfg->deadzone[DEADZONE_RIGHT_STICK].outer);
    ry=apply_deadzone(ry,cfg->deadzone[DEADZONE_RIGHT_STICK].inner,cfg->deadzone[DEADZONE_RIGHT_STICK].outer);

    /* CNV-001/MOU-009: the mouse contribution is added after the stick's own deadzone, not
     * before it -- mouse_to_axis's own output-value lerp already keeps small/slow motion from
     * producing a jumpy or oversized contribution (see its doc comment), so running the result
     * through apply_deadzone too would just chop off the small end of an already-smooth curve. */
    if (mouse.captured && cfg->mouse.stick) {
        uint64_t now=now_us();
        double dt_ms=last_mouse_sample_us ? (double)(now-last_mouse_sample_us)/1000.0 : 33.0;
        if (dt_ms<1.0) dt_ms=1.0;
        if (dt_ms>100.0) dt_ms=100.0;
        last_mouse_sample_us=now;
        const float sx=mouse.dx*input_mouse_scale_x(&cfg->mouse), sy=mouse.dy*input_mouse_scale_y(&cfg->mouse);
        int mx=0, my=0;
        static int was_locked=-1;
        static double locked_motion;
        if (mouse.locked_on!=was_locked) {
            if (was_locked>=0 && mouse.locked_on) printf("Mouse: lock-on seen: mouse motion switches targets\n");
            else if (was_locked>=0) printf("Mouse: lock-on ended (%.0f counts of mouse motion meanwhile)\n",locked_motion);
            was_locked=mouse.locked_on;
            locked_motion=0.0;
        }
        if (mouse.locked_on) locked_motion+=fabs(mouse.dx)+fabs(mouse.dy);
        if (mouse.locked_on && cfg->mouse.lock_switch>0) {
            /* The right stick switches targets; the stick's smoothing starts fresh afterwards. */
            smoothed_mouse_stick_x=smoothed_mouse_stick_y=0.0;
            if (lock_switch_flick(sx,sy,dt_ms,cfg->mouse.lock_switch,&mx,&my)) { rx=mx; ry=my; }
        } else {
            lock_switch_x=lock_switch_y=0.0;
            mouse_to_axis(sx,sy,dt_ms,&cfg->mouse,&mx,&my);
            int *tx=cfg->mouse.stick==1 ? &lx : &rx, *ty=cfg->mouse.stick==1 ? &ly : &ry;
            *tx+=mx; *ty+=my;
            *tx=*tx<-127?-127:*tx>127?127:*tx; *ty=*ty<-127?-127:*ty>127?127:*ty;
        }
    } else {
        /* MOU-005/CNV-002: no stale dt or velocity-filter memory survives a capture gap -- the
         * next capture must start the EMA fresh, not carry over speed from before the gap. */
        last_mouse_sample_us=0;
        smoothed_mouse_stick_x=smoothed_mouse_stick_y=0.0;
        lock_switch_x=lock_switch_y=0.0;
    }

    if (button_output_held(&host,cfg,OUT_LEFTJOYSTICK_HALFMODE)) { lx/=2; ly/=2; }
    if (button_output_held(&host,cfg,OUT_RIGHTJOYSTICK_HALFMODE)) { rx/=2; ry/=2; }
    d->left_x=(uint8_t)(128+lx); d->left_y=(uint8_t)(128+ly);
    d->right_x=(uint8_t)(128+rx); d->right_y=(uint8_t)(128+ry);

    /* OUT-002: the physical touchpad (real finger position/click) is unaffected by remap. */
    if (g) {
        if ((!host.back_combo && SDL_GetGamepadButton(g,SDL_GAMEPAD_BUTTON_BACK)) ||
            SDL_GetGamepadButton(g,SDL_GAMEPAD_BUTTON_TOUCHPAD))
            d->buttons|=BTN_TOUCHPAD;
        if (SDL_GetNumGamepadTouchpads(g)>0) {
            const int fingers=SDL_GetNumGamepadTouchpadFingers(g,0);
            for (int finger=0;finger<fingers && d->touch_count<2;++finger) {
                bool down=false;
                float x=0, y=0;
                if (SDL_GetGamepadTouchpadFinger(g,0,finger,&down,&x,&y,NULL) && down) {
                    d->touches[d->touch_count++]=(PadTouch){.x=touch_axis(x,1919),
                        .y=touch_axis(y,942),.id=(uint8_t)finger};
                }
            }
        }
        // Back/Select on pads without a touch surface is a left-side click.
        if ((d->buttons & BTN_TOUCHPAD) && !d->touch_count) touch_click(d,0);
        if (host.back_combo) touchpad_combo(&host,d);
    }
    /* OUT-001: touchpad_left/center/right outputs, remappable, independent of the physical pad. */
    if (button_output_held(&host,cfg,OUT_TOUCHPAD_LEFT)) touch_click(d,0);
    if (button_output_held(&host,cfg,OUT_TOUCHPAD_RIGHT)) touch_click(d,1);
    if (button_output_held(&host,cfg,OUT_TOUCHPAD_CENTER)) { d->buttons|=BTN_TOUCHPAD; d->touch_count=1; d->touches[0]=(PadTouch){.x=960,.y=471,.id=0}; }
}

/* BB_PAD_FILE=<file>: scripted input for automated runs. The file holds whitespace-separated
 * tokens, re-read when it changes: button names (cross circle square triangle l1 r1 l2 r2 l3 r3
 * options touchpad touchpad_left touchpad_right up down left right) are held while listed;
 * touchpad defaults to a left-side click; lx= ly= rx= ry= (0..255) override
 * the sticks. An empty file releases everything. */
static struct { uint32_t buttons; int stick[4]; int touch_side; } injected={0,{-1,-1,-1,-1},-1};
static int replay_armed;      /* 1 while a BB_PAD_REPLAY recording plays, 2 once it ended */
static uint64_t replay_start; /* 0: (re)start at the next sample */
static void read_inject(void) {
    static const char *path; static int checked; static uint64_t last_check; static struct timespec mtime;
    if (!checked) { path=getenv("BB_PAD_FILE"); checked=1; }
    if (!path || !*path) return;
    uint64_t now=now_us();
    if (now-last_check<20000) return;
    last_check=now;
    struct stat st;
    if (stat(path,&st)!=0) return;
#ifdef _WIN32
    /* Whole-second mtimes: the size tells two edits within a second apart. */
    if (st.st_mtime==mtime.tv_sec && st.st_size==mtime.tv_nsec) return;
    mtime=(struct timespec){st.st_mtime,(long)st.st_size};
#else
    if (st.st_mtim.tv_sec==mtime.tv_sec && st.st_mtim.tv_nsec==mtime.tv_nsec) return;
    mtime=st.st_mtim;
#endif
    FILE *f=fopen(path,"r");
    if (!f) return;
    static const struct { const char *name; uint32_t ps; } names[]={
        {"cross",BTN_CROSS}, {"circle",BTN_CIRCLE}, {"square",BTN_SQUARE}, {"triangle",BTN_TRIANGLE},
        {"l1",BTN_L1}, {"r1",BTN_R1}, {"l2",BTN_L2}, {"r2",BTN_R2}, {"l3",BTN_L3}, {"r3",BTN_R3},
        {"options",BTN_OPTIONS}, {"touchpad",BTN_TOUCHPAD},
        {"up",BTN_UP}, {"down",BTN_DOWN}, {"left",BTN_LEFT}, {"right",BTN_RIGHT},
    };
    static const char *sticks[]={"lx=","ly=","rx=","ry="};
    injected.buttons=0;
    injected.touch_side=-1;
    for (int i=0;i<4;++i) injected.stick[i]=-1;
    char token[64];
    while (fscanf(f,"%63s",token)==1) {
        if (!strcmp(token,"replay") && replay_armed!=1) { replay_armed=1; replay_start=0; } /* BB_PAD_REPLAY */
        if (!strcmp(token,"touchpad_left") || !strcmp(token,"touchpad_right")) {
            injected.buttons|=BTN_TOUCHPAD;
            injected.touch_side=!strcmp(token,"touchpad_right");
        }
        for (size_t i=0;i<sizeof(names)/sizeof(*names);++i) if (!strcmp(token,names[i].name)) injected.buttons|=names[i].ps;
        for (int i=0;i<4;++i) if (!strncmp(token,sticks[i],3)) { int v=atoi(token+3); injected.stick[i]=v<0 ? 0 : v>255 ? 255 : v; }
    }
    fclose(f);
    printf("Runtime: pad file: buttons 0x%x sticks %d %d %d %d\n",injected.buttons,
           injected.stick[0],injected.stick[1],injected.stick[2],injected.stick[3]);
}
/* BB_PAD_RECORD=<file>: F9 starts and stops recording the pad state (gamepad or keyboard) with
 * the time since F9; BB_PAD_REPLAY=<file> plays such a recording back, started by the token
 * "replay" in BB_PAD_FILE (scripted tests repeat a route the player ran once). Lines: ms buttons
 * lx ly rx ry l2 r2, written when the state changes. */
typedef struct { uint32_t ms, buttons; uint8_t axes[4], l2, r2; } PadSample;
static FILE *record_file;
static uint64_t record_start;
static PadSample record_last;
static void record_sample(const PadData *d) {
    static const char *path; static int checked, f9_was_down;
    if (!checked) { path=getenv("BB_PAD_RECORD"); checked=1; }
    if (!path || !*path || !sdl_ready) return;
    const bool *k=SDL_GetKeyboardState(NULL);
    const int f9=k && k[SDL_SCANCODE_F9];
    if (f9 && !f9_was_down) {
        if (record_file) {
            fclose(record_file); record_file=NULL;
            printf("Runtime: pad recording stopped (%s)\n",path);
        } else if ((record_file=fopen(path,"w"))) {
            record_start=now_us();
            memset(&record_last,0xff,sizeof(record_last));
            printf("Runtime: pad recording started (%s, F9 stops)\n",path);
        } else {
            /* e.g. C:\ itself, which needs administrator rights: said, not silently nothing. */
            printf("Runtime: pad recording cannot write %s: %s\n",path,strerror(errno));
        }
    }
    f9_was_down=f9;
    if (!record_file) return;
    PadSample s={(uint32_t)((now_us()-record_start)/1000),d->buttons,
                 {d->left_x,d->left_y,d->right_x,d->right_y},d->l2,d->r2};
    if (s.buttons==record_last.buttons && !memcmp(s.axes,record_last.axes,4) &&
        s.l2==record_last.l2 && s.r2==record_last.r2) return;
    record_last=s;
    fprintf(record_file,"%u %u %u %u %u %u %u %u\n",s.ms,s.buttons,s.axes[0],s.axes[1],s.axes[2],
            s.axes[3],s.l2,s.r2);
    fflush(record_file);
}
static PadSample *replay; static size_t replay_count, replay_next;
static void replay_sample(PadData *d) {
    if (!replay_armed) return;
    if (!replay_start) {
        /* Read at every start: a test with several routes writes the next one into the same file
         * (read once, every later "replay" played the first route again). */
        {
            replay_count=0;
            const char *path=getenv("BB_PAD_REPLAY");
            FILE *f=path ? fopen(path,"r") : NULL;
            PadSample s; unsigned v[8]; size_t cap=0;
            while (f && fscanf(f,"%u %u %u %u %u %u %u %u",&v[0],&v[1],&v[2],&v[3],&v[4],&v[5],&v[6],&v[7])==8) {
                s=(PadSample){v[0],v[1],{(uint8_t)v[2],(uint8_t)v[3],(uint8_t)v[4],(uint8_t)v[5]},(uint8_t)v[6],(uint8_t)v[7]};
                if (replay_count==cap && !(replay=realloc(replay,(cap=cap ? cap*2 : 1024)*sizeof(*replay)))) break;
                replay[replay_count++]=s;
            }
            if (f) fclose(f);
            printf("Runtime: pad replay of %zu samples from %s\n",replay_count,path ? path : "(unset)");
        }
        replay_start=now_us();
        replay_next=0;
    }
    const uint32_t ms=(uint32_t)((now_us()-replay_start)/1000);
    while (replay_next<replay_count && replay[replay_next].ms<=ms) ++replay_next;
    if (!replay_next) return;
    if (replay_next==replay_count && ms>replay[replay_count-1].ms+500) {
        if (replay_armed==1) { puts("Runtime: pad replay finished"); replay_armed=2; }
        return;
    }
    const PadSample *s=&replay[replay_next-1];
    d->buttons=s->buttons;
    d->left_x=s->axes[0]; d->left_y=s->axes[1]; d->right_x=s->axes[2]; d->right_y=s->axes[3];
    d->l2=s->l2; d->r2=s->r2;
}
/* After the menu or the text dialog closes, buttons still held (the Cross that accepted a
 * name) stay hidden until released: the game would take them as a new press. */
static int hold_after_capture;
static BbAtlasRelease atlas_release;
/* Touches as the DualShock 4 reports them: every finger that goes down gets a new id (1..127, kept
 * while it stays down) and the time since the first one went down. With id 0 and no hold time
 * the game ignores touchpad presses: no gesture menu from the touchpad, Back or a key. */
static void touch_ids(PadData *d) {
    static uint8_t next_id=1, ids[2]; static int down[2]; static uint64_t since;
    for (int i=0;i<2;++i) {
        const int now=i<d->touch_count;
        if (now && !down[i]) { ids[i]=next_id; next_id=next_id==127 ? 1 : next_id+1; }
        down[i]=now;
        if (now) d->touches[i].id=ids[i];
    }
    if (!d->touch_count) since=0;
    else if (!since) since=d->timestamp;
    d->touch_held_time=d->touch_count ? (uint32_t)(d->timestamp-since) : 0;
}
void bbgpu_input_note_read(void); /* gpu/shim/bbgpu.cpp: input freshness log */
static void sample(PadData *d) {
    bbgpu_input_note_read();
    reload_config_if_requested();
    sample_host(d);
    if (bbgpu_overlay_captures_input() && !bbgpu_atlas_captures_input()) { hold_after_capture=1; return; }
    record_sample(d);
    read_inject();
    replay_sample(d);
    d->buttons|=injected.buttons;
    if (injected.touch_side>=0) touch_click(d,injected.touch_side);
    else if ((d->buttons & BTN_TOUCHPAD) && !d->touch_count) touch_click(d,0);
    if (injected.buttons & BTN_L2) d->l2=255;
    if (injected.buttons & BTN_R2) d->r2=255;
    uint8_t *axes[4]={&d->left_x,&d->left_y,&d->right_x,&d->right_y};
    for (int i=0;i<4;++i) if (injected.stick[i]>=0) *axes[i]=(uint8_t)injected.stick[i];
    const uint32_t raw_buttons=d->buttons;
    uint8_t sampled_axes[4]={d->left_x,d->left_y,d->right_x,d->right_y};
    uint8_t sampled_triggers[2]={d->l2,d->r2};
    const int atlas_capture_before=bbgpu_atlas_captures_input();
    d->buttons=bbgpu_atlas_route_pad(d->buttons,d->left_x,d->left_y,d->right_x,d->right_y);
    if (atlas_capture_before || bbgpu_atlas_captures_input()) {
        bb_atlas_remember(&atlas_release,raw_buttons,sampled_axes,sampled_triggers);
        d->buttons=0;d->left_x=d->left_y=d->right_x=d->right_y=128;
        d->l2=d->r2=0;d->touch_count=0;
        touch_ids(d);
        return;
    }
    bb_atlas_release_filter(&atlas_release,raw_buttons,&d->buttons,sampled_axes,sampled_triggers);
    d->left_x=sampled_axes[0];d->left_y=sampled_axes[1];
    d->right_x=sampled_axes[2];d->right_y=sampled_axes[3];
    d->l2=sampled_triggers[0];d->r2=sampled_triggers[1];
    if (!(d->buttons & BTN_TOUCHPAD))d->touch_count=0;
    touch_ids(d);
    if (hold_after_capture) {
        if (d->buttons) d->buttons=0;
        else hold_after_capture=0;
    }
}

static ABI int32_t pad_init(void) { pthread_mutex_lock(&lock); initialized=1; pthread_mutex_unlock(&lock); return 0; }
static ABI int32_t pad_open(int32_t user, int32_t type, int32_t index, const void *param) {
    (void)param;
    if (!initialized) return ERR_NOT_INITIALIZED;
    if (user!=1) return ERR_INVALID_ARG;
    if (type!=0 && type!=2) return ERR_INVALID_ARG; /* standard / special port */
    if (index) return ERR_INVALID_ARG;
    pthread_mutex_lock(&lock);
    int already=opened; opened=1;
    pthread_mutex_unlock(&lock);
    if (already) return ERR_ALREADY_OPENED;
    puts("Runtime: pad opened for user 1 (SDL gamepad or keyboard)");
    return PAD_HANDLE;
}
static ABI int32_t pad_close(int32_t handle) {
    if (handle!=PAD_HANDLE || !opened) return ERR_INVALID_HANDLE;
    opened=0; return 0;
}
static ABI int32_t pad_read_state(int32_t handle, PadData *data) {
    if (handle!=PAD_HANDLE || !opened) return ERR_INVALID_HANDLE;
    if (!data) return ERR_INVALID_ARG;
    pthread_mutex_lock(&lock);
    sample(data); ++reads;
    pthread_mutex_unlock(&lock);
    return 0;
}
/* Buffered read: the port samples once per call, so one entry is returned. */
static ABI int32_t pad_read(int32_t handle, PadData *data, int32_t count) {
    if (handle!=PAD_HANDLE || !opened) return ERR_INVALID_HANDLE;
    if (!data || count<1 || count>64) return ERR_INVALID_ARG;
    pad_read_state(handle,data);
    return 1;
}
static ABI int32_t pad_info(int32_t handle, ControllerInfo *info) {
    if (handle!=PAD_HANDLE || !opened) return ERR_INVALID_HANDLE;
    if (!info) return ERR_INVALID_ARG;
    memset(info,0,sizeof(*info));
    info->pixel_density=44.86f; info->resolution_x=1920; info->resolution_y=943;
    info->dead_zone_left=info->dead_zone_right=2;
    info->connection_type=0; info->connected=1; info->device_class=0;
    pthread_mutex_lock(&lock);
    current_gamepad();
    info->connected_count=connected_count ? connected_count : 1;
    pthread_mutex_unlock(&lock);
    return 0;
}
static ABI int32_t pad_vibration(int32_t handle, const uint8_t *param) {
    if (handle!=PAD_HANDLE || !opened) return ERR_INVALID_HANDLE;
    if (!param) return ERR_INVALID_ARG;
    pthread_mutex_lock(&lock);
    SDL_Gamepad *g=current_gamepad();
    if (g) SDL_RumbleGamepad(g,(uint16_t)(param[0]*257),(uint16_t)(param[1]*257),1000);
    pthread_mutex_unlock(&lock);
    return 0;
}
static ABI int32_t pad_ok_handle(int32_t handle) { return handle==PAD_HANDLE && opened ? 0 : ERR_INVALID_HANDLE; }
static ABI int32_t pad_ok_handle_flag(int32_t handle, uint8_t flag) { (void)flag; return pad_ok_handle(handle); }

static const RuntimeExport exports[]={
    {"scePadInit",pad_init}, {"scePadOpen",pad_open}, {"scePadClose",pad_close},
    {"scePadReadState",pad_read_state}, {"scePadRead",pad_read},
    {"scePadGetControllerInformation",pad_info}, {"scePadSetVibration",pad_vibration},
    {"scePadResetOrientation",pad_ok_handle},
    {"scePadSetAngularVelocityDeadbandState",pad_ok_handle_flag}, {"scePadSetTiltCorrectionState",pad_ok_handle_flag},
    {"scePadSetMotionSensorState",pad_ok_handle_flag},
};
uintptr_t runtime_pad_resolve(const char *name) { return RUNTIME_LOOKUP(exports,name); }
void runtime_pad_report(void) { printf("Runtime: pad reads=%zu, gamepad=%s\n",reads,gamepad ? SDL_GetGamepadName(gamepad) : "none"); }
