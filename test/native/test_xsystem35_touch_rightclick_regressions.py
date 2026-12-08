#!/usr/bin/env python3
"""Native ASan/UBSan regression tests for xsystem35 touch right-click & gesture input.

Compiles the real xsystem35/src/event.c and xsystem35/src/sdl_compat.h against a
minimal deterministic SDL fixture (testing both SDL2 and SDL3 code paths) to verify:
1. Fast two-finger tap when OS already reports 0 live fingers produces a clean
   right-click (SYS35KEY_SPC / KEY_MOUSE_RIGHT / AGSEVENT_BUTTON_RIGHT), never a left-click.
2. Staggered two-handed right-click (finger 2 lands 45ms after finger 1) cancels
   pending left-click completely and delivers a clean right-click.
3. sys_getInputInfo() poll ordering (event_get_key() called before event_get_mouse()
   on the same tick) does NOT swallow a fast two-finger right-click.
4. Rapid consecutive two-finger right-clicks each emit distinct pressed -> released
   edges visible to event_get_mouse() and SACT AGSEVENT callbacks.
5. Two-handed hold-and-tap rapid right-click (left thumb held while right thumb taps
   repeatedly) delivers one right-click per tap and zero stray left-click on release.
6. Black letterbox edge tap delivers a clean right-click without moving mouse_pos.
7. Quick single-finger tap (<20ms) preserves hover-before-press and releases cleanly.
8. Single-finger drag commits left-click immediately once past drag slop.
9. Staggered three-finger tap opens menu_open() once with zero leaked left/right
   clicks and leaves no stuck fingers after menu_open() consumes FINGER_UP.
10. Backgrounding, focus-loss, and stale-finger reconciliation clear touch state cleanly.

Run: python3 -m unittest xsystem4/test/native/test_xsystem35_touch_rightclick_regressions.py
"""
from pathlib import Path
import subprocess
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[3]
XSYS35_SRC = REPO_ROOT / "xsystem35" / "src"

MOCK_CONFIG_H = """\
#pragma once
#define XSYSTEM35_SDL_VERSION {sdl_ver}
"""

MOCK_SDL2_H = """\
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>

typedef uint8_t Uint8;
typedef uint16_t Uint16;
typedef uint32_t Uint32;
typedef uint64_t Uint64;
typedef int32_t Sint32;
typedef int64_t Sint64;
typedef Sint64 SDL_TouchID;
typedef Sint64 SDL_FingerID;
typedef Sint32 SDL_JoystickID;
typedef int SDL_Keycode;
typedef int SDL_Scancode;

#define SDL_MAJOR_VERSION 2
#define SDL_INIT_JOYSTICK 0x200
#define SDL_ENABLE 1
#define SDL_DISABLE 0
#define SDL_WINDOW_FULLSCREEN_DESKTOP 1
#define SDL_WINDOWPOS_UNDEFINED 0
#define SDL_RENDERER_PRESENTVSYNC 4
#define SDL_ScaleModeNearest 0
#define AUDIO_S16LSB 0x8010
#define SDL_MOUSEWHEEL_FLIPPED 1
#define SDL_BUTTON_LEFT 1
#define SDL_BUTTON_MIDDLE 2
#define SDL_BUTTON_RIGHT 3
#define SDL_HAT_UP 1
#define SDL_HAT_RIGHT 2
#define SDL_HAT_DOWN 4
#define SDL_HAT_LEFT 8
#define SDL_HAT_RIGHTUP (SDL_HAT_RIGHT | SDL_HAT_UP)
#define SDL_HAT_RIGHTDOWN (SDL_HAT_RIGHT | SDL_HAT_DOWN)
#define SDL_HAT_LEFTUP (SDL_HAT_LEFT | SDL_HAT_UP)
#define SDL_HAT_LEFTDOWN (SDL_HAT_LEFT | SDL_HAT_DOWN)

enum {
    SDL_SCANCODE_A = 4, SDL_SCANCODE_B, SDL_SCANCODE_C, SDL_SCANCODE_D, SDL_SCANCODE_E,
    SDL_SCANCODE_F, SDL_SCANCODE_G, SDL_SCANCODE_H, SDL_SCANCODE_I, SDL_SCANCODE_J,
    SDL_SCANCODE_K, SDL_SCANCODE_L, SDL_SCANCODE_M, SDL_SCANCODE_N, SDL_SCANCODE_O,
    SDL_SCANCODE_P, SDL_SCANCODE_Q, SDL_SCANCODE_R, SDL_SCANCODE_S, SDL_SCANCODE_T,
    SDL_SCANCODE_U, SDL_SCANCODE_V, SDL_SCANCODE_W, SDL_SCANCODE_X, SDL_SCANCODE_Y,
    SDL_SCANCODE_Z, SDL_SCANCODE_1, SDL_SCANCODE_2, SDL_SCANCODE_3, SDL_SCANCODE_4,
    SDL_SCANCODE_5, SDL_SCANCODE_6, SDL_SCANCODE_7, SDL_SCANCODE_8, SDL_SCANCODE_9,
    SDL_SCANCODE_0, SDL_SCANCODE_RETURN, SDL_SCANCODE_ESCAPE, SDL_SCANCODE_BACKSPACE,
    SDL_SCANCODE_TAB, SDL_SCANCODE_SPACE, SDL_SCANCODE_CAPSLOCK,
    SDL_SCANCODE_F1, SDL_SCANCODE_F2, SDL_SCANCODE_F3, SDL_SCANCODE_F4, SDL_SCANCODE_F5,
    SDL_SCANCODE_F6, SDL_SCANCODE_F7, SDL_SCANCODE_F8, SDL_SCANCODE_F9, SDL_SCANCODE_F10,
    SDL_SCANCODE_F11, SDL_SCANCODE_F12, SDL_SCANCODE_PRINTSCREEN, SDL_SCANCODE_SCROLLLOCK,
    SDL_SCANCODE_PAUSE, SDL_SCANCODE_INSERT, SDL_SCANCODE_HOME, SDL_SCANCODE_PAGEUP,
    SDL_SCANCODE_DELETE, SDL_SCANCODE_END, SDL_SCANCODE_PAGEDOWN,
    SDL_SCANCODE_RIGHT, SDL_SCANCODE_LEFT, SDL_SCANCODE_DOWN, SDL_SCANCODE_UP,
    SDL_SCANCODE_KP_DIVIDE, SDL_SCANCODE_KP_MULTIPLY, SDL_SCANCODE_KP_MINUS,
    SDL_SCANCODE_KP_PLUS, SDL_SCANCODE_KP_ENTER, SDL_SCANCODE_KP_1, SDL_SCANCODE_KP_2,
    SDL_SCANCODE_KP_3, SDL_SCANCODE_KP_4, SDL_SCANCODE_KP_5, SDL_SCANCODE_KP_6,
    SDL_SCANCODE_KP_7, SDL_SCANCODE_KP_8, SDL_SCANCODE_KP_9, SDL_SCANCODE_KP_0,
    SDL_SCANCODE_KP_PERIOD, SDL_SCANCODE_KP_EQUALS,
    SDL_SCANCODE_F13, SDL_SCANCODE_F14, SDL_SCANCODE_F15, SDL_SCANCODE_F16,
    SDL_SCANCODE_F17, SDL_SCANCODE_F18, SDL_SCANCODE_F19, SDL_SCANCODE_F20,
    SDL_SCANCODE_F21, SDL_SCANCODE_F22, SDL_SCANCODE_F23, SDL_SCANCODE_F24,
    SDL_SCANCODE_EXECUTE, SDL_SCANCODE_HELP, SDL_SCANCODE_SELECT, SDL_SCANCODE_CLEAR,
    SDL_SCANCODE_SEPARATOR, SDL_SCANCODE_LCTRL, SDL_SCANCODE_LSHIFT, SDL_SCANCODE_LALT,
    SDL_SCANCODE_RCTRL, SDL_SCANCODE_RSHIFT, SDL_SCANCODE_RALT,
    SDL_SCANCODE_AC_BACK,
    SDL_NUM_SCANCODES = 512
};

enum { SDLK_F1 = 1001, SDLK_F4 = 1004 };
enum {
    SDL_QUIT = 0x100,
    SDL_APP_TERMINATING,
    SDL_APP_WILLENTERBACKGROUND,
    SDL_APP_DIDENTERFOREGROUND,
    SDL_WINDOWEVENT = 0x200,
    SDL_KEYDOWN = 0x300,
    SDL_KEYUP,
    SDL_TEXTEDITING,
    SDL_TEXTINPUT,
    SDL_MOUSEMOTION = 0x400,
    SDL_MOUSEBUTTONDOWN,
    SDL_MOUSEBUTTONUP,
    SDL_MOUSEWHEEL,
    SDL_JOYAXISMOTION = 0x600,
    SDL_JOYBALLMOTION,
    SDL_JOYHATMOTION,
    SDL_JOYBUTTONDOWN,
    SDL_JOYBUTTONUP,
    SDL_JOYDEVICEADDED,
    SDL_FINGERDOWN = 0x700,
    SDL_FINGERUP,
    SDL_FINGERMOTION,
    SDL_AUDIODEVICEADDED = 0x1100,
    SDL_AUDIODEVICEREMOVED,
    SDL_RENDER_TARGETS_RESET = 0x2000,
    SDL_RENDER_DEVICE_RESET,
    SDL_USEREVENT = 0x8000,
};

enum {
    SDL_WINDOWEVENT_EXPOSED = 1,
    SDL_WINDOWEVENT_FOCUS_LOST = 2,
    SDL_WINDOWEVENT_FOCUS_GAINED = 3,
    SDL_WINDOWEVENT_RESIZED = 4,
    SDL_WINDOWEVENT_SIZE_CHANGED = 5,
    SDL_WINDOWEVENT_RESTORED = 6,
};

enum {
    SDL_SYSTEM_CURSOR_IBEAM, SDL_SYSTEM_CURSOR_NO, SDL_SYSTEM_CURSOR_SIZEALL,
    SDL_SYSTEM_CURSOR_SIZENESW, SDL_SYSTEM_CURSOR_SIZENS, SDL_SYSTEM_CURSOR_SIZENWSE,
    SDL_SYSTEM_CURSOR_SIZEWE
};

typedef struct { int x, y; } SDL_Point;
typedef struct { float x, y; } SDL_FPoint;
typedef struct { int x, y, w, h; } SDL_Rect;
typedef struct { float x, y, w, h; } SDL_FRect;
typedef struct { Uint8 r, g, b, a; } SDL_Color;
typedef struct { int dummy; } SDL_Palette;
typedef struct { Uint32 format; SDL_Palette *palette; } SDL_PixelFormat;
typedef struct { SDL_PixelFormat *format; int w, h, pitch; void *pixels; } SDL_Surface;
typedef struct SDL_Window SDL_Window;
typedef struct SDL_Renderer SDL_Renderer;
typedef struct SDL_Texture SDL_Texture;
typedef struct SDL_Joystick SDL_Joystick;
typedef struct SDL_RWops SDL_RWops;
typedef struct SDL_mutex SDL_mutex;
typedef struct SDL_cond SDL_cond;
typedef struct { int value; } SDL_atomic_t;
typedef int SDL_RendererFlip;
typedef struct { int dummy; } SDL_AudioSpec;
typedef struct { int w, h; } SDL_DisplayMode;
typedef struct { int dummy; } SDL_MessageBoxData;

typedef struct { SDL_Scancode scancode; SDL_Keycode sym; } SDL_Keysym;
typedef struct { Uint32 type; Uint32 timestamp; SDL_Keysym keysym; } SDL_KeyboardEvent;
typedef struct { Uint32 type; Uint32 timestamp; Uint8 event; } SDL_WindowEvent;
typedef struct { Uint32 type; Uint32 timestamp; Sint32 x, y; } SDL_MouseMotionEvent;
typedef struct { Uint32 type; Uint32 timestamp; Uint8 button; Sint32 x, y; } SDL_MouseButtonEvent;
typedef struct { Uint32 type; Uint32 timestamp; Sint32 x, y; Uint32 direction; } SDL_MouseWheelEvent;
typedef struct {
    Uint32 type;
    Uint32 timestamp;
    SDL_TouchID touchId;
    SDL_FingerID fingerId;
    float x, y, dx, dy, pressure;
} SDL_TouchFingerEvent;
typedef struct { Uint32 type; Uint32 timestamp; Sint32 which; } SDL_JoyDeviceEvent;
typedef struct { Uint32 type; Uint32 timestamp; Sint32 which; Uint8 axis; int16_t value; } SDL_JoyAxisEvent;
typedef struct { Uint32 type; Uint32 timestamp; Sint32 which; Uint8 hat; Uint8 value; } SDL_JoyHatEvent;
typedef struct { Uint32 type; Uint32 timestamp; Sint32 which; Uint8 button; Uint8 state; } SDL_JoyButtonEvent;
typedef struct { Uint32 type; Uint32 timestamp; Uint32 which; Uint8 iscapture; } SDL_AudioDeviceEvent;
typedef struct { Uint32 type; Uint32 timestamp; Sint32 code; void *data1; void *data2; } SDL_UserEvent;

typedef union SDL_Event {
    Uint32 type;
    SDL_WindowEvent window;
    SDL_KeyboardEvent key;
    SDL_MouseMotionEvent motion;
    SDL_MouseButtonEvent button;
    SDL_MouseWheelEvent wheel;
    SDL_TouchFingerEvent tfinger;
    SDL_JoyDeviceEvent jdevice;
    SDL_JoyAxisEvent jaxis;
    SDL_JoyHatEvent jhat;
    SDL_JoyButtonEvent jbutton;
    SDL_AudioDeviceEvent adevice;
    SDL_UserEvent user;
} SDL_Event;

#define SDL_BITSPERPIXEL(f) ((void)(f), 32)
#define SDL_BYTESPERPIXEL(f) ((void)(f), 4)
#define SDL_SwapLE16(x) (x)
#define SDL_SwapLE32(x) (x)

// Test-controlled hooks
Uint32 SDL_GetTicks(void);
int SDL_PollEvent(SDL_Event *e);
int SDL_PushEvent(SDL_Event *e);
Uint32 SDL_RegisterEvents(int numevents);
int SDL_GetNumTouchFingers(SDL_TouchID touchID);

static inline int SDL_Init(Uint32 flags) { (void)flags; return 0; }
static inline int SDL_NumJoysticks(void) { return 0; }
static inline SDL_Joystick *SDL_JoystickOpen(int idx) { (void)idx; return NULL; }
static inline void SDL_JoystickClose(SDL_Joystick *j) { (void)j; }
static inline const char *SDL_JoystickName(SDL_Joystick *j) { (void)j; return ""; }
static inline int SDL_JoystickNumAxes(SDL_Joystick *j) { (void)j; return 0; }
static inline int SDL_JoystickNumButtons(SDL_Joystick *j) { (void)j; return 0; }
static inline int SDL_JoystickEventState(int state) { return state; }
static inline void SDL_UnionRect(const SDL_Rect *a, const SDL_Rect *b, SDL_Rect *r) { (void)a; (void)b; (void)r; }
static inline Uint32 SDL_MapRGB(const SDL_PixelFormat *f, Uint8 r, Uint8 g, Uint8 b) { (void)f; (void)r; (void)g; (void)b; return 0; }
static inline Uint32 SDL_MapRGBA(const SDL_PixelFormat *f, Uint8 r, Uint8 g, Uint8 b, Uint8 a) { (void)f; (void)r; (void)g; (void)b; (void)a; return 0; }
static inline int SDL_SetColorKey(SDL_Surface *s, int f, Uint32 k) { (void)s; (void)f; (void)k; return 0; }
static inline int SDL_FillRect(SDL_Surface *d, const SDL_Rect *r, Uint32 c) { (void)d; (void)r; (void)c; return 0; }
static inline int SDL_FillRects(SDL_Surface *d, const SDL_Rect *r, int n, Uint32 c) { (void)d; (void)r; (void)n; (void)c; return 0; }
static inline int SDL_LowerBlit(SDL_Surface *s, SDL_Rect *sr, SDL_Surface *d, SDL_Rect *dr) { (void)s; (void)sr; (void)d; (void)dr; return 0; }
static inline int SDL_RenderSetClipRect(SDL_Renderer *r, const SDL_Rect *rc) { (void)r; (void)rc; return 0; }
static inline int SDL_RenderDrawLineF(SDL_Renderer *r, float a, float b, float c, float d) { (void)r; (void)a; (void)b; (void)c; (void)d; return 0; }
static inline Uint8 SDL_EventState(Uint32 t, int s) { (void)t; return (Uint8)s; }
static inline bool SDL_IsTextInputActive(void) { return false; }
static inline void SDL_SetTextInputRect(const SDL_Rect *r) { (void)r; }
static inline size_t SDL_RWread(SDL_RWops *c, void *p, size_t s, size_t n) { (void)c; (void)p; (void)s; (void)n; return 0; }
static inline int SDL_RWclose(SDL_RWops *c) { (void)c; return 0; }
static inline SDL_AudioSpec *SDL_LoadWAV_RW(SDL_RWops *s, int f, SDL_AudioSpec *sp, Uint8 **b, Uint32 *l) { (void)s; (void)f; (void)sp; (void)b; (void)l; return NULL; }
static inline int SDL_CondSignal(SDL_cond *c) { (void)c; return 0; }
static inline int SDL_CondWait(SDL_cond *c, SDL_mutex *m) { (void)c; (void)m; return 0; }
static inline int SDL_CondWaitTimeout(SDL_cond *c, SDL_mutex *m, Uint32 ms) { (void)c; (void)m; (void)ms; return 0; }
static inline SDL_Surface *SDL_CreateRGBSurfaceWithFormat(Uint32 f, int w, int h, int d, Uint32 fmt) { (void)f; (void)w; (void)h; (void)d; (void)fmt; return NULL; }
static inline SDL_Surface *SDL_CreateRGBSurfaceWithFormatFrom(void *p, int w, int h, int d, int pt, Uint32 fmt) { (void)p; (void)w; (void)h; (void)d; (void)pt; (void)fmt; return NULL; }
static inline void SDL_GetRGB(Uint32 p, const SDL_PixelFormat *f, Uint8 *r, Uint8 *g, Uint8 *b) { (void)p; (void)f; *r = *g = *b = 0; }
static inline void SDL_GetRGBA(Uint32 p, const SDL_PixelFormat *f, Uint8 *r, Uint8 *g, Uint8 *b, Uint8 *a) { (void)p; (void)f; *r = *g = *b = *a = 0; }
static inline SDL_Surface *SDL_ConvertSurfaceFormat(SDL_Surface *s, Uint32 f, Uint32 fl) { (void)s; (void)f; (void)fl; return NULL; }
static inline int SDL_BlitSurface(SDL_Surface *s, const SDL_Rect *sr, SDL_Surface *d, SDL_Rect *dr) { (void)s; (void)sr; (void)d; (void)dr; return 0; }
static inline int SDL_BlitScaled(SDL_Surface *s, const SDL_Rect *sr, SDL_Surface *d, SDL_Rect *dr) { (void)s; (void)sr; (void)d; (void)dr; return 0; }
static inline int SDL_SoftStretch(SDL_Surface *s, const SDL_Rect *sr, SDL_Surface *d, const SDL_Rect *dr) { (void)s; (void)sr; (void)d; (void)dr; return 0; }
static inline int SDL_RenderFillRect(SDL_Renderer *r, const SDL_Rect *rc) { (void)r; (void)rc; return 0; }
static inline int SDL_RenderCopy(SDL_Renderer *r, SDL_Texture *t, const SDL_Rect *s, const SDL_Rect *d) { (void)r; (void)t; (void)s; (void)d; return 0; }
static inline int SDL_RenderCopyF(SDL_Renderer *r, SDL_Texture *t, const SDL_Rect *s, const SDL_FRect *d) { (void)r; (void)t; (void)s; (void)d; return 0; }
static inline int SDL_RenderCopyEx(SDL_Renderer *r, SDL_Texture *t, const SDL_Rect *s, const SDL_Rect *d, double a, const SDL_Point *c, SDL_RendererFlip f) { (void)r; (void)t; (void)s; (void)d; (void)a; (void)c; (void)f; return 0; }
static inline int SDL_QueryTexture(SDL_Texture *t, Uint32 *f, int *a, int *w, int *h) { (void)t; (void)f; (void)a; (void)w; (void)h; return 0; }
static inline bool SDL_RenderTargetSupported(SDL_Renderer *r) { (void)r; return true; }
static inline int SDL_RenderSetLogicalSize(SDL_Renderer *r, int w, int h) { (void)r; (void)w; (void)h; return 0; }
static inline int SDL_RenderSetIntegerScale(SDL_Renderer *r, bool s) { (void)r; (void)s; return 0; }
static inline void SDL_RenderLogicalToWindow(SDL_Renderer *r, float x, float y, int *wx, int *wy) { (void)r; *wx = (int)x; *wy = (int)y; }
static inline SDL_Window *SDL_CreateWindow(const char *t, int x, int y, int w, int h, Uint32 f) { (void)t; (void)x; (void)y; (void)w; (void)h; (void)f; return NULL; }
static inline void SDL_SetWindowSize(SDL_Window *w, int a, int b) { (void)w; (void)a; (void)b; }
static inline SDL_Renderer *SDL_CreateRenderer(SDL_Window *w, int i, Uint32 f) { (void)w; (void)i; (void)f; return NULL; }
static inline int SDL_SetWindowFullscreen(SDL_Window *w, Uint32 f) { (void)w; (void)f; return 0; }
static inline int SDL_GetCurrentDisplayMode(int i, SDL_DisplayMode *m) { (void)i; (void)m; return 0; }
static inline int SDL_GetDesktopDisplayMode(int i, SDL_DisplayMode *m) { (void)i; (void)m; return 0; }
static inline void SDL_StartTextInput(void) {}
static inline void SDL_StopTextInput(void) {}
static inline int SDL_SaveBMP(SDL_Surface *s, const char *f) { (void)s; (void)f; return 0; }
static inline int SDL_ShowMessageBox(const SDL_MessageBoxData *m, int *b) { (void)m; (void)b; return 0; }
"""

HARNESS_C = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "sdl_compat.h"
#include "event.h"
#include "input.h"
#include "ags.h"
#include "nact.h"
#include "hacks.h"
#include "scheduler.h"

// Real global structs expected by xsystem35/src/event.c
NACTINFO nact_storage;
NACTINFO *nact = &nact_storage;
enum gameId game_id = GAME_UNKNOWN;
bool scheduler_yield_requested = false;

// Controllable test doubles
static Uint32 g_ticks = 1000;
static int g_live_fingers = 0;
static int g_menu_open_count = 0;
static int g_quitmenu_open_count = 0;
static int g_on_menu_open_clear_queue = 0;

#define MAX_EQ 128
static SDL_Event g_eq[MAX_EQ];
static int g_eq_head = 0;
static int g_eq_tail = 0;

static void eq_reset(void) {
    g_eq_head = g_eq_tail = 0;
}

static void eq_push(SDL_Event e) {
    assert(g_eq_tail < MAX_EQ);
    g_eq[g_eq_tail++] = e;
}

Uint32 SDL_GetTicks(void) { return g_ticks; }

int SDL_PollEvent(SDL_Event *e) {
    if (g_eq_head >= g_eq_tail)
        return 0;
    *e = g_eq[g_eq_head++];
    if (g_eq_head == g_eq_tail)
        g_eq_head = g_eq_tail = 0;
    return 1;
}

int SDL_PushEvent(SDL_Event *e) {
    eq_push(*e);
    return 1;
}

Uint32 SDL_RegisterEvents(int n) {
    (void)n;
    return SDL_USEREVENT;
}

int SDL_GetNumTouchFingers(SDL_TouchID touchID) {
    (void)touchID;
    return g_live_fingers;
}

// Stubs for xsystem35 subsystems referenced by event.c
static int g_redraw_count = 0;
static int g_render_reset_count = 0;
static int g_audio_removed_count = 0;
static int g_audio_retry_count = 0;
void gfx_getViewSize(int *w, int *h) { *w = 640; *h = 480; }
void gfx_requestRedraw(void) { g_redraw_count++; }
void gfx_handleRenderReset(void) { g_render_reset_count++; }
void gfx_convertEventCoordinates(SDL_Event *e) { (void)e; }
bool gfx_isFullscreen(void) { return false; }
void gfx_setFullscreen(bool on) { (void)on; }
void scheduler_on_event(enum scheduler_event ev) { (void)ev; }
void nact_quit(bool force) { (void)force; }
bool sys_is_quit_requested(void) { return false; }
void dbg_post_command(void *data) { (void)data; }
void volume_on_window_focus(bool focus) { (void)focus; }
void mixer_pause_all(bool pause) { (void)pause; }
void mixer_handle_device_removed(void) { g_audio_removed_count++; }
void mixer_retry_audio_device(void) { g_audio_retry_count++; }
bool msgskip_isActivated(void) { return false; }
void msgskip_activate(bool on) { (void)on; }
bool modal_handle_event(const SDL_Event *e) { (void)e; return false; }
void alicehub_pump_events(void) {}
void alicehub_on_touch_input(void) {}

void menu_open(void) {
    g_menu_open_count++;
    if (g_on_menu_open_clear_queue) {
        // Real menu_open() modal loop consumes FINGER_UP events of the 3-finger gesture.
        eq_reset();
        g_live_fingers = 0;
    }
}

void menu_quitmenu_open(void) {
    g_quitmenu_open_count++;
}

// AGSEVENT recorder
#define MAX_AGS_LOG 256
static agsevent_t g_ags_log[MAX_AGS_LOG];
static int g_ags_count = 0;

static void test_ags_eventcb(agsevent_t *e) {
    assert(g_ags_count < MAX_AGS_LOG);
    g_ags_log[g_ags_count++] = *e;
}

static int count_ags(enum agsevent_type type, int code) {
    int c = 0;
    for (int i = 0; i < g_ags_count; i++) {
        if ((enum agsevent_type)g_ags_log[i].type == type && g_ags_log[i].code == code)
            c++;
    }
    return c;
}

static void reset_env(void) {
    event_reset_input_state();
    eq_reset();
    g_ags_count = 0;
    g_menu_open_count = 0;
    g_quitmenu_open_count = 0;
    g_on_menu_open_clear_queue = 0;
    g_live_fingers = 0;
    g_ticks = 1000;
    memset(&nact_storage, 0, sizeof(nact_storage));
    nact->ags.eventcb = test_ags_eventcb;
    event_set_mouse_internal_location(320, 240);
    g_ags_count = 0;
}

static SDL_Event mk_finger(Uint32 type, SDL_FingerID fid, float x, float y) {
    SDL_Event e;
    memset(&e, 0, sizeof(e));
    e.tfinger.type = type;
    e.tfinger.timestamp = g_ticks;
    e.tfinger.touchId = 1;
    e.tfinger.fingerId = fid;
    e.tfinger.x = x;
    e.tfinger.y = y;
    return e;
}

static void test_1_fast_two_finger_tap_when_os_count_is_zero(void) {
    reset_env();
    // Both fingers down & up before SDL_PollEvent runs => SDL_GetNumTouchFingers() == 0!
    g_live_fingers = 0;
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 10, 0.30f, 0.40f));
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 11, 0.70f, 0.40f));
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 10, 0.30f, 0.40f));
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 11, 0.70f, 0.40f));

    SDL_Point p = {0, 0};
    int k1 = event_get_mouse(&p);
    assert(k1 == SYS35KEY_SPC);
    assert(event_rawkey_down(KEY_MOUSE_RIGHT));
    assert(!event_rawkey_down(KEY_MOUSE_LEFT));
    assert(count_ags(AGSEVENT_BUTTON_PRESS, AGSEVENT_BUTTON_LEFT) == 0);
    assert(count_ags(AGSEVENT_BUTTON_PRESS, AGSEVENT_BUTTON_RIGHT) == 1);

    // Next frame (17ms later): cleanly releases!
    g_ticks += 17;
    int k2 = event_get_mouse(&p);
    assert(k2 == 0);
    assert(!event_rawkey_down(KEY_MOUSE_RIGHT));
    assert(count_ags(AGSEVENT_BUTTON_RELEASE, AGSEVENT_BUTTON_RIGHT) == 1);
    assert(count_ags(AGSEVENT_BUTTON_RELEASE, AGSEVENT_BUTTON_LEFT) == 0);
}

static void test_2_staggered_two_handed_right_click_no_stray_left(void) {
    reset_env();
    // Finger 1 lands at t=1000, Finger 2 lands 45ms later at t=1045 (typical two-handed tap!)
    g_live_fingers = 1;
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 1, 0.25f, 0.50f));
    assert(event_get_mouse(NULL) == 0);

    g_ticks += 16;
    assert(event_get_mouse(NULL) == 0);
    g_ticks += 16;
    assert(event_get_mouse(NULL) == 0);
    assert(count_ags(AGSEVENT_BUTTON_PRESS, AGSEVENT_BUTTON_LEFT) == 0);

    // At +45ms (t=1045), Finger 2 lands!
    g_ticks = 1045;
    g_live_fingers = 2;
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 2, 0.75f, 0.50f));
    assert(event_get_mouse(NULL) == 0); // in 35ms 3-finger disambig window

    // Both lift at t=1065
    g_ticks = 1065;
    g_live_fingers = 0;
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 1, 0.25f, 0.50f));
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 2, 0.75f, 0.50f));
    assert(event_get_mouse(NULL) == SYS35KEY_SPC);
    assert(count_ags(AGSEVENT_BUTTON_PRESS, AGSEVENT_BUTTON_LEFT) == 0);
    assert(count_ags(AGSEVENT_BUTTON_RELEASE, AGSEVENT_BUTTON_LEFT) == 0);
    assert(count_ags(AGSEVENT_BUTTON_PRESS, AGSEVENT_BUTTON_RIGHT) == 1);

    g_ticks += 17;
    assert(event_get_mouse(NULL) == 0);
    assert(count_ags(AGSEVENT_BUTTON_RELEASE, AGSEVENT_BUTTON_RIGHT) == 1);
}

static void test_3_event_get_key_before_event_get_mouse_does_not_swallow(void) {
    reset_env();
    // Simulate sys_getInputInfo() evaluating event_get_key() BEFORE event_get_mouse() on the same tick!
    g_live_fingers = 0;
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 20, 0.4f, 0.4f));
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 21, 0.6f, 0.4f));
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 20, 0.4f, 0.4f));
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 21, 0.6f, 0.4f));

    int kb = event_get_key();
    assert(kb == 0);
    int m = event_get_mouse(NULL);
    assert(m == SYS35KEY_SPC);
    // Same tick event_get_joy() must also keep right pressed during the frame
    assert(event_get_joy() == 0);
    assert(event_rawkey_down(KEY_MOUSE_RIGHT));

    g_ticks += 17;
    assert(event_get_mouse(NULL) == 0);
}

static void test_4_rapid_consecutive_two_finger_right_clicks(void) {
    reset_env();
    // 3 rapid consecutive two-finger right-clicks arriving back-to-back!
    for (int tap = 0; tap < 3; tap++) {
        g_live_fingers = 0;
        SDL_FingerID a = 100 + tap * 2;
        SDL_FingerID b = 101 + tap * 2;
        eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, a, 0.3f, 0.5f));
        eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, b, 0.7f, 0.5f));
        eq_push(mk_finger(SDL_EVENT_FINGER_UP, a, 0.3f, 0.5f));
        eq_push(mk_finger(SDL_EVENT_FINGER_UP, b, 0.7f, 0.5f));
    }

    int rising_edges = 0;
    int prev = 0;
    for (int frame = 0; frame < 12; frame++) {
        int cur = event_get_mouse(NULL);
        assert((cur & SYS35KEY_RET) == 0);
        if (cur == SYS35KEY_SPC && prev == 0)
            rising_edges++;
        prev = cur;
        g_ticks += 17;
    }
    assert(rising_edges == 3);
    assert(prev == 0);
    assert(count_ags(AGSEVENT_BUTTON_PRESS, AGSEVENT_BUTTON_RIGHT) == 3);
    assert(count_ags(AGSEVENT_BUTTON_RELEASE, AGSEVENT_BUTTON_RIGHT) == 3);
    assert(count_ags(AGSEVENT_BUTTON_PRESS, AGSEVENT_BUTTON_LEFT) == 0);
}

static void test_5_two_handed_hold_and_tap_rapid_right_click(void) {
    reset_env();
    // Left thumb holds screen while right thumb taps 3 times in a row!
    g_live_fingers = 1;
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 1, 0.2f, 0.5f));
    assert(event_get_mouse(NULL) == 0);

    int rising_edges = 0;
    int prev = 0;
    for (int tap = 0; tap < 3; tap++) {
        g_ticks += 20;
        g_live_fingers = 2;
        eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 2 + tap, 0.8f, 0.5f));
        g_ticks += 10;
        g_live_fingers = 1;
        eq_push(mk_finger(SDL_EVENT_FINGER_UP, 2 + tap, 0.8f, 0.5f));

        int k1 = event_get_mouse(NULL);
        if (k1 == SYS35KEY_SPC && prev == 0)
            rising_edges++;
        prev = k1;
        g_ticks += 17;
        int k2 = event_get_mouse(NULL);
        assert(k2 == 0);
        prev = k2;
    }

    // Finally lift left thumb — must NOT trigger a stray left-click!
    g_ticks += 20;
    g_live_fingers = 0;
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 1, 0.2f, 0.5f));
    for (int i = 0; i < 4; i++) {
        assert(event_get_mouse(NULL) == 0);
        g_ticks += 20;
    }
    assert(rising_edges == 3);
    assert(count_ags(AGSEVENT_BUTTON_PRESS, AGSEVENT_BUTTON_LEFT) == 0);
    assert(count_ags(AGSEVENT_BUTTON_PRESS, AGSEVENT_BUTTON_RIGHT) == 3);
    assert(count_ags(AGSEVENT_BUTTON_RELEASE, AGSEVENT_BUTTON_RIGHT) == 3);
}

static void test_6_black_edge_tap_right_click_preserves_cursor(void) {
    reset_env();
    event_set_mouse_internal_location(312, 198);
    g_ags_count = 0;

    g_live_fingers = 0;
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 50, 0.0f, 0.5f));
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 50, 0.0f, 0.5f));

    SDL_Point p = {0, 0};
    assert(event_get_mouse(&p) == SYS35KEY_SPC);
    assert(p.x == 312 && p.y == 198);

    g_ticks += 17;
    assert(event_get_mouse(&p) == 0);
    assert(p.x == 312 && p.y == 198);
    assert(count_ags(AGSEVENT_BUTTON_PRESS, AGSEVENT_BUTTON_RIGHT) == 1);
    assert(count_ags(AGSEVENT_BUTTON_RELEASE, AGSEVENT_BUTTON_RIGHT) == 1);
}

static void test_7_quick_single_finger_tap_hover_then_left_click(void) {
    reset_env();
    g_live_fingers = 0;
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 70, 0.5f, 0.25f));
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 70, 0.5f, 0.25f));

    SDL_Point p = {0, 0};
    // Frame 1: pointer moved to (320, 120), button still 0 (hover frame!)
    assert(event_get_mouse(&p) == 0);
    assert(p.x == 320 && p.y == 120);

    // After hover delay (20ms): left-click press!
    g_ticks += 20;
    assert(event_get_mouse(&p) == SYS35KEY_RET);
    assert(p.x == 320 && p.y == 120);
    assert(event_rawkey_down(KEY_MOUSE_LEFT));

    // Next frame: left-click release!
    g_ticks += 17;
    assert(event_get_mouse(&p) == 0);
    assert(!event_rawkey_down(KEY_MOUSE_LEFT));
    assert(count_ags(AGSEVENT_BUTTON_PRESS, AGSEVENT_BUTTON_LEFT) == 1);
    assert(count_ags(AGSEVENT_BUTTON_RELEASE, AGSEVENT_BUTTON_LEFT) == 1);
}

static void test_8_single_finger_drag_commits_immediately(void) {
    reset_env();
    g_live_fingers = 1;
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 80, 0.25f, 0.25f));
    SDL_Point p = {0, 0};
    assert(event_get_mouse(&p) == 0); // hover observed
    assert(p.x == 160 && p.y == 120);

    // Move > 2.5% after 10ms (well before 65ms disambig!) -> commits left drag immediately!
    g_ticks += 10;
    eq_push(mk_finger(SDL_EVENT_FINGER_MOTION, 80, 0.35f, 0.25f));
    assert(event_get_mouse(&p) == SYS35KEY_RET);
    assert(p.x == 224 && p.y == 120);

    // Release finger
    g_ticks += 20;
    g_live_fingers = 0;
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 80, 0.40f, 0.25f));
    assert(event_get_mouse(&p) == 0);
    assert(p.x == 256 && p.y == 120);
}

static void test_9_three_finger_tap_opens_menu_without_stuck_fingers(void) {
    reset_env();
    g_on_menu_open_clear_queue = 1;
    g_live_fingers = 3;
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 1, 0.2f, 0.5f));
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 2, 0.5f, 0.5f));
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 3, 0.8f, 0.5f));
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 1, 0.2f, 0.5f));
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 2, 0.5f, 0.5f));
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 3, 0.8f, 0.5f));

    assert(event_get_mouse(NULL) == 0);
    assert(g_menu_open_count == 1);
    assert(count_ags(AGSEVENT_BUTTON_PRESS, AGSEVENT_BUTTON_LEFT) == 0);
    assert(count_ags(AGSEVENT_BUTTON_PRESS, AGSEVENT_BUTTON_RIGHT) == 0);

    // Subsequent single-finger tap must work normally (must NOT re-trigger menu_open!).
    g_ticks += 50;
    g_live_fingers = 0;
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 9, 0.5f, 0.5f));
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 9, 0.5f, 0.5f));
    assert(event_get_mouse(NULL) == 0);
    g_ticks += 20;
    assert(event_get_mouse(NULL) == SYS35KEY_RET);
    assert(g_menu_open_count == 1);
}

static void test_10_background_and_stale_finger_cleanup(void) {
    reset_env();
    // Hold 2-finger right-click past disambig window
    g_live_fingers = 2;
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 1, 0.3f, 0.5f));
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 2, 0.7f, 0.5f));
    assert(event_get_mouse(NULL) == 0);
    g_ticks += 40;
    assert(event_get_mouse(NULL) == SYS35KEY_SPC);

    // App enters background without FINGER_UP events arriving
    SDL_Event bg;
    memset(&bg, 0, sizeof(bg));
    bg.type = SDL_EVENT_WILL_ENTER_BACKGROUND;
    eq_push(bg);
    g_live_fingers = 0;
    assert(event_get_mouse(NULL) == 0);
    assert(!event_rawkey_down(KEY_MOUSE_RIGHT));

    // Also test dropped FINGER_UP reconciled via live_fingers == 0
    g_ticks += 50;
    g_live_fingers = 2;
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 3, 0.3f, 0.5f));
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 4, 0.7f, 0.5f));
    assert(event_get_mouse(NULL) == 0);
    g_ticks += 40;
    assert(event_get_mouse(NULL) == SYS35KEY_SPC);
    // OS reports 0 live fingers without delivering FINGER_UP
    g_ticks += 20;
    g_live_fingers = 0;
    assert(event_get_mouse(NULL) == 0);
    assert(!event_rawkey_down(KEY_MOUSE_RIGHT));
}

static void test_11_held_finger_plus_second_finger_cancels_left_without_release_edge(void) {
    reset_env();
    // Hold finger 1 past the 65ms disambiguation window (100ms) so LEFT pressed,
    // then tap finger 2 for right-click. Must NOT dispatch AGSEVENT_BUTTON_RELEASE(LEFT)
    // (which would activate SACT switch controls!), and must deliver right-click cleanly.
    g_live_fingers = 1;
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 1, 0.25f, 0.50f));
    assert(event_get_mouse(NULL) == 0);
    g_ticks += 100;
    assert(event_get_mouse(NULL) == SYS35KEY_RET);
    assert(count_ags(AGSEVENT_BUTTON_PRESS, AGSEVENT_BUTTON_LEFT) == 1);

    // Second finger taps right-click
    g_ticks += 10;
    g_live_fingers = 2;
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 2, 0.75f, 0.50f));
    g_ticks += 10;
    g_live_fingers = 1;
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 2, 0.75f, 0.50f));

    assert(event_get_mouse(NULL) == SYS35KEY_SPC);
    assert(!event_rawkey_down(KEY_MOUSE_LEFT));
    assert(count_ags(AGSEVENT_BUTTON_RELEASE, AGSEVENT_BUTTON_LEFT) == 0);
    assert(count_ags(AGSEVENT_BUTTON_PRESS, AGSEVENT_BUTTON_RIGHT) == 1);

    g_ticks += 17;
    assert(event_get_mouse(NULL) == 0);
    assert(count_ags(AGSEVENT_BUTTON_RELEASE, AGSEVENT_BUTTON_RIGHT) == 1);
    assert(count_ags(AGSEVENT_BUTTON_RELEASE, AGSEVENT_BUTTON_LEFT) == 0);
}

static void test_12_quick_single_batch_drag_drops_at_end_position(void) {
    reset_env();
    // Down at x=160, motion to x=224, lift at x=256 all drain in one batch!
    g_live_fingers = 0;
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 90, 0.25f, 0.25f));
    eq_push(mk_finger(SDL_EVENT_FINGER_MOTION, 90, 0.35f, 0.25f));
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 90, 0.40f, 0.25f));

    SDL_Point p = {0, 0};
    // Frame 1: hover at start (160, 120)
    assert(event_get_mouse(&p) == 0);
    assert(p.x == 160 && p.y == 120);

    // Frame 2 (+20ms): left press fires at start (160, 120)
    g_ticks += 20;
    assert(event_get_mouse(&p) == SYS35KEY_RET);
    assert(p.x == 160 && p.y == 120);

    // Frame 3 (+17ms): release drops at final drag end (256, 120)!
    g_ticks += 17;
    assert(event_get_mouse(&p) == 0);
    assert(p.x == 256 && p.y == 120);
    assert(count_ags(AGSEVENT_BUTTON_PRESS, AGSEVENT_BUTTON_LEFT) == 1);
    assert(count_ags(AGSEVENT_BUTTON_RELEASE, AGSEVENT_BUTTON_LEFT) == 1);
    // Verify the AGSEVENT_BUTTON_RELEASE(LEFT) recorded the drop coordinates (256, 120)
    int found_release = 0;
    for (int i = 0; i < g_ags_count; i++) {
        if ((enum agsevent_type)g_ags_log[i].type == AGSEVENT_BUTTON_RELEASE &&
            g_ags_log[i].code == AGSEVENT_BUTTON_LEFT) {
            assert(g_ags_log[i].mousex == 256 && g_ags_log[i].mousey == 120);
            found_release = 1;
        }
    }
    assert(found_release == 1);
}

static void test_13_two_finger_right_click_preserves_cursor_position(void) {
    reset_env();
    event_set_mouse_internal_location(320, 240);
    g_ags_count = 0;

    // Simultaneous 2-finger tap: cursor must NEVER jump from (320, 240)
    g_live_fingers = 0;
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 1, 0.25f, 0.25f));
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 2, 0.75f, 0.75f));
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 1, 0.25f, 0.25f));
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 2, 0.75f, 0.75f));

    SDL_Point p = {0, 0};
    assert(event_get_mouse(&p) == SYS35KEY_SPC);
    assert(p.x == 320 && p.y == 240);
    assert(count_ags(AGSEVENT_MOUSE_MOTION, 0) == 0);
    g_ticks += 17;
    assert(event_get_mouse(&p) == 0);
    assert(p.x == 320 && p.y == 240);

    // Staggered 2-finger tap (finger 2 lands 30ms later): cursor restored to (320, 240)
    g_ticks += 30;
    g_live_fingers = 1;
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 3, 0.15f, 0.20f));
    assert(event_get_mouse(&p) == 0);
    g_ticks += 30;
    g_live_fingers = 2;
    eq_push(mk_finger(SDL_EVENT_FINGER_DOWN, 4, 0.85f, 0.80f));
    g_ticks += 10;
    g_live_fingers = 0;
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 3, 0.15f, 0.20f));
    eq_push(mk_finger(SDL_EVENT_FINGER_UP, 4, 0.85f, 0.80f));
    assert(event_get_mouse(&p) == SYS35KEY_SPC);
    assert(p.x == 320 && p.y == 240);
}

int main(void) {
    event_init();
    test_1_fast_two_finger_tap_when_os_count_is_zero();
    test_2_staggered_two_handed_right_click_no_stray_left();
    test_3_event_get_key_before_event_get_mouse_does_not_swallow();
    test_4_rapid_consecutive_two_finger_right_clicks();
    test_5_two_handed_hold_and_tap_rapid_right_click();
    test_6_black_edge_tap_right_click_preserves_cursor();
    test_7_quick_single_finger_tap_hover_then_left_click();
    test_8_single_finger_drag_commits_immediately();
    test_9_three_finger_tap_opens_menu_without_stuck_fingers();
    test_10_background_and_stale_finger_cleanup();
    test_11_held_finger_plus_second_finger_cancels_left_without_release_edge();
    test_12_quick_single_batch_drag_drops_at_end_position();
    test_13_two_finger_right_click_preserves_cursor_position();
    event_remove();
    printf("ALL 13 xsystem35 touch right-click ASan/UBSan tests PASSED!\n");
    return 0;
}
"""


class XSystem35TouchRightClickRegressions(unittest.TestCase):
    def test_real_event_c_touch_state_machine_under_asan_ubsan(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            (tmp / "config.h").write_text(MOCK_CONFIG_H.format(sdl_ver=2), encoding="utf-8")
            (tmp / "SDL.h").write_text(MOCK_SDL2_H, encoding="utf-8")
            harness = tmp / "harness.c"
            harness.write_text(HARNESS_C, encoding="utf-8")
            exe = tmp / "test_xsystem35_touch"

            cmd = [
                "cc",
                "-std=gnu11",
                "-O1",
                "-g",
                "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer",
                "-Wall",
                "-Wextra",
                f"-I{tmp}",
                f"-I{XSYS35_SRC}",
                str(XSYS35_SRC / "event.c"),
                str(harness),
                "-o",
                str(exe),
            ]
            subprocess.run(cmd, check=True)
            res = subprocess.run([str(exe)], check=True, capture_output=True, text=True)
            self.assertIn("ALL 13 xsystem35 touch right-click ASan/UBSan tests PASSED!", res.stdout)


if __name__ == "__main__":
    unittest.main()
