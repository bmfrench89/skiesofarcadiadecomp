/*
 * The screen and the controller off Windows (portability L10): an SDL3
 * window on its own thread, as window.c's Win32 one is, showing each frame
 * the renderer copies out, with live input from the keyboard or any gamepad
 * SDL knows for controller ports 1 and 2. Built only when SOA_SDL is defined,
 * which tools/recompile.py does on Linux when tools/fetch_sdl.py has filled
 * vendor/sdl3; window.c keeps Windows (D2).
 *
 * It does what window.c does, in the same words where the words are shared:
 * the keyboard layout (arrows/WASD main stick, IJKL C-stick, X = A, Z = B,
 * C = X, V = Y, Enter/Space = START, R = Z, Q = L, E = R, T/F/G/H = D-pad;
 * Escape leaves fullscreen or closes, F11 or Alt+Enter toggles borderless
 * fullscreen), the gamepad mapping with XInput's dead zones and trigger
 * threshold, the host buttons (LB, View, the stick clicks, Tab), rumble on
 * port 1, `unfocused` mute and pause, SOA_SCALE, SOA_SCALER, SOA_FULLSCREEN,
 * P5a's filters, SOA_WINDOW_TEST, and the [present] report.
 *
 * The frame is scaled on the CPU by picture_scale, as the DXGI presenter
 * scales it, into a client-sized texture that the renderer shows 1:1, held
 * for g_interval refreshes by the renderer's vsync where it allows that.
 *
 * Every SDL call is on the window's thread. The guest thread asks for the
 * pads through window_pad, so this thread reads the keyboard and the pads
 * after each batch of events and leaves what it read under a lock; a key or
 * a stick moving is an event, so the wait below ends at once. The motor is
 * the other way round: si.c's sink leaves the speed, and this thread applies
 * it and wakes for it.
 */
#ifdef SOA_SDL
#include <SDL3/SDL.h>
#include "cpu.h"
#include "gxr.h"
#include "gxv.h"
#include "interp_rate.h"
#include "picture.h"
#include "plat.h"
#include "clock.h"
#include "menu.h"
#include "overlay.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

long gxr_presented(void);
void hle_report(void);
void hle_on_report(void (*fn)(void));
uint64_t irq_retrace_count(void);
void watchdog_fallback(void);
void si_set_motor_sink(void (*fn)(unsigned speed));
void si_set_motor_window(int open);
void si_motor_stop(void);
int tick_turbo_now(void);
int tick_turbo_toggle(void);
void clock_pause(int on);
void audio_set_muted(int on);
void gxv_present_suspend(void);

/* ---- SDL's start, shared with audio_sdl.c ----------------------------------
 * The window's thread and the sound's both start parts of SDL, and SDL's
 * init counts are not made for two threads at once: one lock. SDL's own
 * SIGINT and SIGTERM handlers stay out, so a signal means what it means
 * without a window. */
static PlatLock g_init_lock;

int soa_sdl_init(unsigned flags, const char** why)
{
    static int once;
    int ok;
    plat_lock(&g_init_lock);
    if (!once) {
        once = 1;
        SDL_SetHint(SDL_HINT_NO_SIGNAL_HANDLERS, "1");
        SDL_SetAppMetadata("Skies of Arcadia Legends -- native", NULL, "soa");
    }
    ok = SDL_InitSubSystem((SDL_InitFlags)flags);
    if (!ok && why) *why = SDL_GetError();
    plat_unlock(&g_init_lock);
    return ok;
}

static SDL_Window* g_win;
static SDL_Renderer* g_ren;
static SDL_Texture* g_tex;
static volatile int g_open;
static int g_scale; /* SOA_SCALE, or 0: the largest whole multiple of 640x480 that fits the display */
static uint8_t* g_bgra; /* the frame converted, BGRA, for P5a and the scaler */
static int g_shown_w, g_shown_h;
static int g_ring_on;     /* the frames come from gxr's screen ring (H17b) */
static GxrShown g_frame;  /* the ring's slot being shown: the UI thread's until its next take */
/* H17b: refreshes each image is held while in-between images are shown, 0
 * while they are not; and what was shown, for the report (window.c's). */
static unsigned g_mid_ivl;
static plat_a32 g_shown_mid, g_shown_cut, g_shown_none;
static uint8_t* g_scaled; /* the texture's contents, client-sized */
static int g_bw, g_bh;
static Uint32 g_wake; /* the event type that wakes this thread: data 1 fs, 2 motor, 3 menu, 4 fresh GPU frame */
static int g_vk;      /* 1 when the GPU presents its own picture (V8: gxv's swap chain) */
static int g_flash;   /* the flash limiter is on: the CPU decides its blend, even with the GPU presenting */
static char g_interp_tell[80];
static int g_interp_off;
static unsigned g_interp_hz;
static int g_pace_ready;

/* ---- the paced presenter: window.c's H8, on SDL's renderer ---------------- */
static unsigned g_interval = 2;  /* refreshes each frame is held */
static int g_vsync;              /* what the renderer agreed to hold each present for: 0 none */
static double g_refresh_ms = 0;  /* the display's refresh period, as SDL's mode says */
static unsigned g_present_failed, g_resize_failed;
static PicFilterState* g_filters; /* P5a: gamma, colour-blind, flash limit; NULL with none set */
static uint64_t* g_pt;            /* plat_mono_raw at each present */
static size_t g_pt_n, g_pt_cap;
static uint64_t* g_pw; /* the ticks of each present's own work, the frame to the texture */
static size_t g_pw_n, g_pw_cap;
static uint64_t g_pw_t0;
static uint64_t g_guest0, g_host0;
static int g_drift_started;
static PlatLock g_times_lock; /* g_pt and g_pw: the window appends, the report reads */

/* ---- the window that fits (H19a) ------------------------------------------ */
static int g_scaler = PICTURE_INTEGER;
static int g_fullscreen;
static volatile int g_resized;
static uint64_t g_mouse_at; /* SDL_GetTicks at the last mouse movement, for hiding the cursor */
static int g_unfocused_mute; /* `unfocused = mute` (M5b) */
static int g_unfocused_pause; /* `unfocused = pause` (M19) */
static int g_turbo_shown;
static volatile int g_away; /* another window has the focus */

static void times_append(uint64_t** a, size_t* n, size_t* cap, uint64_t v)
{
    plat_lock(&g_times_lock);
    if (*n == *cap) {
        size_t c = *cap ? *cap * 2 : 4096;
        uint64_t* p = (uint64_t*)realloc(*a, c * sizeof *p);
        if (!p) {
            plat_unlock(&g_times_lock);
            return;
        }
        *a = p;
        *cap = c;
    }
    (*a)[(*n)++] = v;
    plat_unlock(&g_times_lock);
}

static void note_present(void)
{
    uint64_t now = plat_mono_raw();
    times_append(&g_pt, &g_pt_n, &g_pt_cap, now);
    if (!g_drift_started) {
        g_host0 = now;
        g_guest0 = irq_retrace_count();
        g_drift_started = 1;
    }
}

static void note_present_work(void)
{
    times_append(&g_pw, &g_pw_n, &g_pw_cap, plat_mono_raw() - g_pw_t0);
}

static int cmp_u64(const void* a, const void* b)
{
    uint64_t x = *(const uint64_t*)a, y = *(const uint64_t*)b;
    return (x > y) - (x < y);
}

static double ms_of(uint64_t ticks) { return 1000.0 * (double)ticks / plat_mono_hz(); }

/* window.c's report, line for line: the histogram in refreshes of the
 * display, the present's own work, P5a's counts, the failures and the drift. */
static void present_report(void)
{
    double period_ms = g_refresh_ms > 0.0 ? g_refresh_ms : 1000.0 / 60.0;
    size_t i, n;
    unsigned bins[5] = {0, 0, 0, 0, 0};
    uint64_t* d;
    char what[96];
    plat_lock(&g_times_lock);
    n = g_pt_n > 1 ? g_pt_n - 1 : 0;
    snprintf(what, sizeof what, g_vk ? "vulkan swap chain, from the GPU" : "sdl3 %s renderer",
             g_ren ? SDL_GetRendererName(g_ren) : "no");
    if (!n || !(d = (uint64_t*)malloc(n * sizeof *d))) {
        fprintf(stderr, "[present] %s: fewer than two frames presented\n", what);
        plat_unlock(&g_times_lock);
        return;
    }
    for (i = 0; i < n; i++) {
        int r = (int)(ms_of(g_pt[i + 1] - g_pt[i]) / period_ms + 0.5);
        bins[r < 1 ? 0 : (r > 4 ? 4 : r)]++;
        d[i] = g_pt[i + 1] - g_pt[i];
    }
    qsort(d, n, sizeof *d, cmp_u64);
    fprintf(stderr,
            "[present] %s: %zu intervals between presents at a %.2f ms refresh (%.1f Hz): under 1 refresh %u, 1: %u, "
            "2: %u, 3: %u, 4 or more: %u; p50 %.1f ms, p99 %.1f ms\n",
            what, n, period_ms, 1000.0 / period_ms, bins[0], bins[1], bins[2], bins[3], bins[4], ms_of(d[n / 2]),
            ms_of(d[(n * 99) / 100]));
    free(d);
    n = g_pw_n;
    if (n && (d = (uint64_t*)malloc(n * sizeof *d)) != NULL) {
        memcpy(d, g_pw, n * sizeof *d);
        qsort(d, n, sizeof *d, cmp_u64);
        fprintf(stderr, "[present] the work of a present, the frame to the back buffer%s: p50 %.2f ms, p99 %.2f ms, max %.2f ms over %zu\n",
                g_filters ? " with the picture's filters" : "", ms_of(d[n / 2]), ms_of(d[(n * 99) / 100]), ms_of(d[n - 1]), n);
        free(d);
    }
    if (g_filters) {
        unsigned long long frames, held;
        double most;
        picture_filter_counts(g_filters, &frames, &held, &most);
        if (g_vk && !g_flash)
            fprintf(stderr, "[picture] the filters ran on the GPU, at the size it drew (V8b); [gxv] counts the frames\n");
        else
            fprintf(stderr, "[picture] %llu frame(s) filtered%s; the flash limiter held %llu back, and at most %.2f%% of the "
                            "picture flashed more than three times in a second (the limit is under 25%%)\n",
                    frames, g_vk ? " on the CPU for the flash limiter's decision, which the GPU applied (V8b)" : "", held,
                    100.0 * most);
    }
    fprintf(stderr, "[present] %u failed present(s), %u failed resize(s)\n", g_present_failed, g_resize_failed);
    if (gxr_interp() && g_vk) {
        unsigned long long m, c, z;
        gxv_present_interp_counts(&m, &c, &z);
        fprintf(stderr, "[interp] shown by the GPU's presenter: %llu in-between images; %llu frames held at a cut, %llu "
                        "with none (over budget, or not built)\n", m, c, z);
    } else if (gxr_interp())
        fprintf(stderr, "[interp] shown: %ld in-between images; %ld frames held at a cut, %ld with none (over budget, or "
                        "not built); %ld frames replaced in the ring before they were shown\n",
                (long)plat_load32(&g_shown_mid), (long)plat_load32(&g_shown_cut), (long)plat_load32(&g_shown_none),
                gxr_ring_missed());
    if (g_drift_started && g_pt_n > 1) {
        double secs = (double)(g_pt[g_pt_n - 1] - g_host0) / plat_mono_hz();
        double guest = (double)(irq_retrace_count() - g_guest0);
        if (secs > 1.0)
            fprintf(stderr, "[present] the guest's VI ran %.3f Hz over %.1f s of presents, the display %.3f Hz (H9)\n",
                    guest / secs, secs, 1000.0 / period_ms);
    }
    plat_unlock(&g_times_lock);
}

/* The refresh period of the display the window is on, from its mode; 0
 * when the mode does not say. */
static double refresh_ms(void)
{
    const SDL_DisplayMode* m = SDL_GetCurrentDisplayMode(SDL_GetDisplayForWindow(g_win));
    if (m && m->refresh_rate_numerator > 0 && m->refresh_rate_denominator > 0)
        return 1000.0 * (double)m->refresh_rate_denominator / (double)m->refresh_rate_numerator;
    if (m && m->refresh_rate > 0.0f) return 1000.0 / (double)m->refresh_rate;
    return 0.0;
}

/* The renderer's vsync to g_interval refreshes, or every refresh where it
 * holds only one: this loop presents only a new frame, so 30 frames a
 * second still take every other refresh at 60 Hz, as the next refresh
 * rather than a promise. */
static void set_vsync(void)
{
    if (g_vk) {
        g_vsync = (int)g_interval; /* FIFO presents one refresh per interval inside gxv_present */
        return;
    }
    if (!g_ren) { g_vsync = 0; return; }
    if (SDL_SetRenderVSync(g_ren, (int)g_interval)) g_vsync = (int)g_interval;
    else if (SDL_SetRenderVSync(g_ren, 1)) g_vsync = 1;
    else g_vsync = 0;
}

static unsigned monitor_hz(void)
{
    double ms = g_refresh_ms > 0.0 ? g_refresh_ms : refresh_ms();
    return ms > 0.0 ? interp_rate_round(1000.0 / ms) : 0u;
}

static void interp_tell(void)
{
    static int was = -1;
    int now, cap = gxr_interp_cap();
    char line[120];
    if (!gxr_interp() || !g_pace_ready) return;
    now = g_interp_off ? 2 : !gxr_interp_running() ? 0 : cap ? 1000 + cap : 1;
    if (now == was) return;
    if (now == 2) snprintf(line, sizeof line, "Smooth motion off: %s", g_interp_tell);
    else if (now == 0) snprintf(line, sizeof line, "Smooth motion paused: the game is running behind");
    else if (cap) snprintf(line, sizeof line, "Smooth motion: %d images a second, the game is running behind", cap);
    else if (was == 0) snprintf(line, sizeof line, "Smooth motion on again");
    else if (g_interp_hz) snprintf(line, sizeof line, "Smooth motion: %u images a second, the display's rate", g_interp_hz);
    else snprintf(line, sizeof line, "Smooth motion: 60 images a second");
    menu_notice(line, 4000);
    fprintf(stderr, "[notice] frame %ld: %s\n", gxr_presented(), line);
    was = now;
}

/* H17b: in-between images are shown where the display is at a whole multiple
 * of 60 Hz, the renderer's vsync holds that many refreshes, and turbo is off;
 * the producer is told either way. Said when it changes (window.c's rule). */
static void interp_pace(double hz)
{
    static int said = -1;
    const char* why = NULL;
    unsigned n = present_interp(hz);
    if (!gxr_interp()) return;
    if (gxr_interp_display() && g_vk) {
        unsigned rate = monitor_hz();
        if (!rate) rate = interp_rate_round(hz);
        if (g_turbo_shown) why = "turbo is on, which shows 60 real frames a second instead";
        else if (rate < INTERP_RATE_MIN) why = "the display refreshes under 30 times a second";
        gxr_interp_rate(why ? 0u : rate);
        gxv_present_display(why ? 0u : rate);
        g_mid_ivl = why ? 0 : 1;
        gxv_present_interp(g_mid_ivl);
        gxr_interp_show(!why);
        if (!why) {
            g_interval = 1;
            set_vsync();
        }
        g_interp_off = why != NULL;
        g_interp_hz = rate;
        snprintf(g_interp_tell, sizeof g_interp_tell, "%s",
                 g_turbo_shown ? "turbo is on" : "the display refreshes under 30 times a second");
        if (said != (int)(why ? 0 : rate)) {
            said = (int)(why ? 0 : rate);
            if (!why)
                fprintf(stderr, "[interp] in-between images at the display's own rate, %u Hz, one image a refresh (H17c-b); "
                                "the newest frame reaches the screen up to a frame later than without\n", rate);
            else
                fprintf(stderr, "[interp] in-between images not shown, so none is built: %s (%u Hz)\n", why, rate);
        }
        return;
    }
    if (gxr_interp_display()) {
        static int told;
        if (!told++)
            fprintf(stderr, "[interp] SOA_INTERP=display needs the GPU's presenter; one in-between image at 60, 120, 180 "
                            "or 240 Hz, as SOA_INTERP=1\n");
    }
    /* a check's knob: shown at any rate, one refresh an image, so the path runs on a display that
     * cannot pace it evenly (85 Hz); never for play */
    if (!n && getenv("SOA_INTERP_ANYRATE") && atoi(getenv("SOA_INTERP_ANYRATE"))) n = 1;
    if (!n) why = "the display is not at a whole multiple of 60 Hz";
    else if (g_turbo_shown) why = "turbo is on, which shows 60 real frames a second instead";
    else {
        g_interval = n;
        set_vsync();
        if (g_vsync != (int)n) why = "the renderer's vsync cannot hold the refreshes it needs";
    }
    g_mid_ivl = why ? 0 : n;
    g_interp_off = why != NULL;
    g_interp_hz = 0;
    if (why && !n)
        snprintf(g_interp_tell, sizeof g_interp_tell, "the display is at %.0f Hz; interp = display serves any rate", hz);
    else if (why && g_turbo_shown)
        snprintf(g_interp_tell, sizeof g_interp_tell, "turbo is on");
    else if (why)
        snprintf(g_interp_tell, sizeof g_interp_tell, "this presenter cannot pace them");
    if (g_vk) gxv_present_interp(g_mid_ivl);
    gxr_interp_show(g_mid_ivl != 0);
    if (said != (int)g_mid_ivl) {
        said = (int)g_mid_ivl;
        if (g_mid_ivl)
            fprintf(stderr, "[interp] in-between images shown at %.1f Hz, each image held %u refresh(es); every real frame "
                            "a 60 Hz refresh later than without\n", hz, g_mid_ivl);
        else
            fprintf(stderr, "[interp] in-between images not shown, so none is built: %s (%.1f Hz)\n", why, hz);
    }
}

static void pace(int fps)
{
    double hz = g_refresh_ms > 0.0 ? 1000.0 / g_refresh_ms : 60.0;
    g_interval = present_interval(hz, fps);
    set_vsync();
    interp_pace(hz);
}

/* ---- rumble (si.c, M18) ---------------------------------------------------- */
static plat_a64 g_motor_want; /* the speed si.c asked for, 0-65535 */
static unsigned g_motor_applied;
static uint64_t g_motor_at;

static void wake(int what)
{
    SDL_Event e;
    SDL_zero(e);
    e.type = g_wake;
    e.user.code = what;
    SDL_PushEvent(&e); /* the one SDL call made from other threads: SDL says it may be */
}

static void fresh_signal(void)
{
    if (g_open && g_wake) wake(4);
}

static void motor(unsigned speed)
{
    plat_xchg64(&g_motor_want, (int64_t)speed);
    if (g_wake) wake(2);
}

/* ---- the pads -------------------------------------------------------------- */
#define MAX_PADS 8
static SDL_Gamepad* g_pads[MAX_PADS]; /* in the order they came: port 1 is the first, port 2 the next */
static int g_npads;

typedef struct {
    int present;
    uint16_t buttons;
    uint8_t stick[2], cstick[2], trig[2];
} PadOut;
static PadOut g_out1, g_out2;
static uint16_t g_host_out;
static PlatLock g_in_lock;

/* The letters by the layout in use, as Win32's virtual keys are: the key
 * that types an X is A, wherever it is. */
enum { KX, KZ, KC, KV, KR, KQ, KE, KT, KG, KF, KH, KA, KD, KW, KS, KJ, KL, KI, KK, KCOUNT };
static const SDL_Keycode g_letters[KCOUNT] = {SDLK_X, SDLK_Z, SDLK_C, SDLK_V, SDLK_R, SDLK_Q, SDLK_E,
                                              SDLK_T, SDLK_G, SDLK_F, SDLK_H, SDLK_A, SDLK_D, SDLK_W,
                                              SDLK_S, SDLK_J, SDLK_L, SDLK_I, SDLK_K};
static SDL_Scancode g_sc[KCOUNT];

static void read_layout(void)
{
    int i;
    for (i = 0; i < KCOUNT; i++) g_sc[i] = SDL_GetScancodeFromKey(g_letters[i], NULL);
}

static uint8_t stick_byte(int v)
{
    return (uint8_t)(v < 0 ? 0 : v > 255 ? 255 : v);
}

/* One gamepad in the game's terms, for port 1 and port 2 alike: window.c's
 * map_xinput with SDL's names. XInput's triggers are 0-255 and SDL's 0-32767,
 * and SDL's Y axes point down where XInput's point up. */
static uint16_t map_pad(SDL_Gamepad* g, int* sx, int* sy, int* cx, int* cy, int* lt, int* rt)
{
    uint16_t b = 0;
    int l = SDL_GetGamepadAxis(g, SDL_GAMEPAD_AXIS_LEFT_TRIGGER) * 255 / 32767;
    int r = SDL_GetGamepadAxis(g, SDL_GAMEPAD_AXIS_RIGHT_TRIGGER) * 255 / 32767;
    int lx = SDL_GetGamepadAxis(g, SDL_GAMEPAD_AXIS_LEFTX), ly = -(int)SDL_GetGamepadAxis(g, SDL_GAMEPAD_AXIS_LEFTY);
    int rx = SDL_GetGamepadAxis(g, SDL_GAMEPAD_AXIS_RIGHTX), ry = -(int)SDL_GetGamepadAxis(g, SDL_GAMEPAD_AXIS_RIGHTY);
    if (ly > 32767) ly = 32767;
    if (ry > 32767) ry = 32767;
    if (SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_SOUTH)) b |= 0x0100;
    if (SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_EAST)) b |= 0x0200;
    if (SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_WEST)) b |= 0x0400;
    if (SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_NORTH)) b |= 0x0800;
    if (SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_START)) b |= 0x1000;
    if (SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_RIGHT_SHOULDER)) b |= 0x0010;
    if (SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_DPAD_UP)) b |= 0x0008;
    if (SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_DPAD_DOWN)) b |= 0x0004;
    if (SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_DPAD_LEFT)) b |= 0x0001;
    if (SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_DPAD_RIGHT)) b |= 0x0002;
    if (l > 30) { b |= 0x0040; *lt = l; }
    if (r > 30) { b |= 0x0020; *rt = r; }
    if (abs(lx) > 7849 || abs(ly) > 7849) { *sx = 128 + lx / 258; *sy = 128 + ly / 258; }
    if (abs(rx) > 8689 || abs(ry) > 8689) { *cx = 128 + rx / 258; *cy = 128 + ry / 258; }
    return b;
}

static void pad_out(PadOut* o, uint16_t b, int sx, int sy, int cx, int cy, int lt, int rt)
{
    o->present = 1;
    o->buttons = b;
    o->stick[0] = stick_byte(sx);
    o->stick[1] = stick_byte(sy);
    o->cstick[0] = stick_byte(cx);
    o->cstick[1] = stick_byte(cy);
    o->trig[0] = (uint8_t)lt;
    o->trig[1] = (uint8_t)rt;
}

/* The keyboard (while the window has the focus) and the pads, read here and
 * left for window_pad, window_pad2 and window_host. */
static void read_input(void)
{
    PadOut p1, p2;
    uint16_t b = 0, host = 0;
    int sx = 128, sy = 128, cx = 128, cy = 128, lt = 0, rt = 0;
    int muted = g_unfocused_mute && g_away;
    memset(&p2, 0, sizeof p2);
    if (SDL_GetKeyboardFocus() == g_win) {
        const bool* k = SDL_GetKeyboardState(NULL);
        int alt = (SDL_GetModState() & SDL_KMOD_ALT) != 0;
#define K(i) k[g_sc[i]]
        if (K(KX)) b |= 0x0100; /* A */
        if (K(KZ)) b |= 0x0200; /* B */
        if (K(KC)) b |= 0x0400; /* X */
        if (K(KV)) b |= 0x0800; /* Y */
        if ((k[SDL_SCANCODE_RETURN] && !alt) || k[SDL_SCANCODE_SPACE]) b |= 0x1000; /* START; Alt+Enter is fullscreen */
        if (K(KR)) b |= 0x0010; /* Z */
        if (K(KQ)) { b |= 0x0040; lt = 255; }
        if (K(KE)) { b |= 0x0020; rt = 255; }
        if (K(KT)) b |= 0x0008;
        if (K(KG)) b |= 0x0004;
        if (K(KF)) b |= 0x0001;
        if (K(KH)) b |= 0x0002;
        if (k[SDL_SCANCODE_LEFT] || K(KA)) sx = 0;
        if (k[SDL_SCANCODE_RIGHT] || K(KD)) sx = 255;
        if (k[SDL_SCANCODE_UP] || K(KW)) sy = 255;
        if (k[SDL_SCANCODE_DOWN] || K(KS)) sy = 0;
        if (K(KJ)) cx = 0;
        if (K(KL)) cx = 255;
        if (K(KI)) cy = 255;
        if (K(KK)) cy = 0;
        if (k[SDL_SCANCODE_TAB]) host |= 0x1;
#undef K
    }
    if (g_npads > 0 && !muted) {
        SDL_Gamepad* g = g_pads[0];
        b |= map_pad(g, &sx, &sy, &cx, &cy, &lt, &rt);
        if (SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_LEFT_SHOULDER)) host |= 0x1;
        if (SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_BACK)) host |= 0x2;
        if (SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_LEFT_STICK)) host |= 0x4;
        if (SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_RIGHT_STICK)) host |= 0x8;
    }
    pad_out(&p1, b, sx, sy, cx, cy, lt, rt);
    if (g_npads > 1) {
        /* port 2 (P10a): connected, and let go while another window has the
         * focus under `unfocused = mute`, so a co-op mod keeps its player */
        int sx2 = 128, sy2 = 128, cx2 = 128, cy2 = 128, lt2 = 0, rt2 = 0;
        uint16_t b2 = muted ? 0 : map_pad(g_pads[1], &sx2, &sy2, &cx2, &cy2, &lt2, &rt2);
        pad_out(&p2, b2, sx2, sy2, cx2, cy2, lt2, rt2);
    }
    plat_lock(&g_in_lock);
    g_out1 = p1;
    g_out2 = p2;
    g_host_out = host;
    plat_unlock(&g_in_lock);
}

static void pad_added(SDL_JoystickID id)
{
    SDL_Gamepad* g;
    if (g_npads == MAX_PADS || !(g = SDL_OpenGamepad(id))) return;
    g_pads[g_npads++] = g;
    fprintf(stderr, "[window] gamepad \"%s\" is port %d's\n", SDL_GetGamepadName(g), g_npads);
    g_motor_applied = 0; /* port 1 may be a new pad: the motor again */
}

static void pad_removed(SDL_JoystickID id)
{
    int i;
    for (i = 0; i < g_npads; i++)
        if (SDL_GetGamepadID(g_pads[i]) == id) {
            fprintf(stderr, "[window] gamepad \"%s\" left port %d\n", SDL_GetGamepadName(g_pads[i]), i + 1);
            SDL_CloseGamepad(g_pads[i]);
            memmove(&g_pads[i], &g_pads[i + 1], (size_t)(g_npads - i - 1) * sizeof g_pads[0]);
            g_npads--;
            g_motor_applied = 0;
            return;
        }
}

/* The speed si.c last asked for, on port 1's pad. SDL's rumble lasts as long
 * as it is told to, so a motor that stays on is told again each second, and
 * stops by itself within 1.5 s of the program that started it ending. */
static void apply_motor(void)
{
    unsigned want = (unsigned)plat_load64(&g_motor_want);
    uint64_t now = SDL_GetTicks();
    if (!g_npads) return;
    if (want == g_motor_applied && (!want || now - g_motor_at < 1000)) return;
    SDL_RumbleGamepad(g_pads[0], (Uint16)want, (Uint16)want, want ? 1500 : 0);
    g_motor_applied = want;
    g_motor_at = now;
}

/* ---- the window ----------------------------------------------------------- */
static void set_fullscreen(int on)
{
    if (!g_win || on == g_fullscreen) return;
    SDL_SetWindowFullscreenMode(g_win, NULL); /* borderless, at the desktop's mode */
    SDL_SetWindowFullscreen(g_win, on != 0);
    g_fullscreen = on;
}

static void close_window(void)
{
    g_open = 0;
    if (g_vk) gxv_on_publish(NULL);
    si_set_motor_window(0);
    si_motor_stop();
    apply_motor();
    fprintf(stderr, "[window] closed\n");
    hle_report();
    /* window.c's reason: closing is how a recording ends, and _exit does not flush */
    fflush(NULL);
    _exit(0);
}

static int present_overlay(uint8_t* bgra, int w, int h, int stride)
{
    int px, py, pw, ph, j, drew;
    if (!overlay_take() || !gxv_present_picture(&px, &py, &pw, &ph)) return menu_draw_overlay(bgra, w, h, stride);
    for (j = 0; j < h; j++) memset(bgra + (size_t)j * (size_t)stride, 0, (size_t)w * 4);
    drew = overlay_draw(bgra, w, h, stride, px, py, pw, ph, 1);
    return menu_draw_overlay_over(bgra, w, h, stride) || drew;
}

/* The renderer's newest frame into g_bgra and through P5a's filters, timed
 * at the display's clock so the flash limiter counts seconds as shown. */
static double filter_image(uint64_t t0, const uint8_t* src, int w, int h)
{
    int x, y;
    double a = 1.0;
    if (!g_bgra) g_bgra = (uint8_t*)malloc((size_t)EFB_W * EFB_H * 4);
    if (!g_bgra) return 1.0;
    for (y = 0; y < h; y++) {
        const uint8_t* s = src + (size_t)y * EFB_W * 4;
        uint8_t* d = g_bgra + (size_t)y * w * 4;
        for (x = 0; x < w; x++) { d[0] = s[2]; d[1] = s[1]; d[2] = s[0]; d[3] = 255; s += 4; d += 4; }
    }
    if (g_filters) {
        static unsigned logged;
        a = picture_filter(g_filters, g_bgra, w, h, (double)t0 / plat_mono_hz());
        if (a < 1.0 && logged++ < 20)
            fprintf(stderr, "[picture] frame %ld: held back from a flash, shown %.0f%% of the way%s\n", gxr_presented(),
                    100.0 * a, logged == 20 ? " (the last of these lines)" : "");
    }
    g_shown_w = w;
    g_shown_h = h;
    return a;
}

static double filter_on_cpu(uint64_t t0)
{
    int w, h;
    const uint8_t* src = g_ring_on ? g_frame.real : gxr_screen(&w, &h);
    if (g_ring_on) { w = g_frame.w; h = g_frame.h; }
    return filter_image(t0, src, w, h);
}

/* g_bgra into a client-sized texture where picture_layout puts it, nearest
 * neighbour with black bars -- the DXGI presenter's picture_scale -- shown
 * 1:1 and presented, held by the renderer's vsync. */
static void sdl_present(int w, int h)
{
    int bw = 0, bh = 0;
    PicRect r;
    if (!g_bgra || !SDL_GetCurrentRenderOutputSize(g_ren, &bw, &bh) || bw < 1 || bh < 1) return;
    if (bw != g_bw || bh != g_bh) {
        uint8_t* s = (uint8_t*)realloc(g_scaled, (size_t)bw * bh * 4);
        if (g_tex) SDL_DestroyTexture(g_tex);
        g_tex = s ? SDL_CreateTexture(g_ren, SDL_PIXELFORMAT_XRGB8888, SDL_TEXTUREACCESS_STREAMING, bw, bh) : NULL;
        if (s) g_scaled = s;
        if (!g_tex) {
            g_resize_failed++;
            g_bw = g_bh = 0;
            return;
        }
        SDL_SetTextureScaleMode(g_tex, SDL_SCALEMODE_NEAREST);
        g_bw = bw;
        g_bh = bh;
    }
    r = picture_layout(w, h, g_bw, g_bh, g_scaler);
    if (r.w < 1 || r.h < 1) return;
    picture_scale(g_bgra, w, h, g_scaled, g_bw, g_bh, g_scaler);
    if (overlay_take()) overlay_draw(g_scaled, g_bw, g_bh, g_bw * 4, r.x, r.y, r.w, r.h, 0); /* M20: under the menu */
    menu_draw(g_scaled, g_bw, g_bh, g_bw * 4); /* M8: over the scaled copy only, when it is open */
    if (!SDL_UpdateTexture(g_tex, NULL, g_scaled, g_bw * 4) || !SDL_RenderTexture(g_ren, g_tex, NULL, NULL)) {
        g_present_failed++;
        return;
    }
    note_present_work();
    if (!SDL_RenderPresent(g_ren)) g_present_failed++;
    note_present();
}

/* A new frame from the renderer (`fresh`), or the one shown, at a new size. */
static void present(int fresh)
{
    g_pw_t0 = plat_mono_raw();
    if (g_vk) {
        int w = 0, h = 0;
        double a = fresh && g_flash ? filter_on_cpu(g_pw_t0) : 1.0;
        if (gxv_present(fresh, g_interval, g_scaler, a, &w, &h)) {
            g_shown_w = w;
            g_shown_h = h;
            note_present_work();
            note_present();
        }
        return;
    }
    if (fresh && g_ring_on && g_mid_ivl) {
        /* H17b: the in-between image for one 60 Hz refresh, unless the frame
         * is a cut or had none; the frame's own present then waits on vsync */
        if (g_frame.mid && !g_frame.cut) {
            filter_image(g_pw_t0, g_frame.mid, g_frame.w, g_frame.h);
            sdl_present(g_shown_w, g_shown_h);
            plat_inc32(&g_shown_mid);
            g_pw_t0 = plat_mono_raw();
        } else {
            plat_inc32(g_frame.cut ? &g_shown_cut : &g_shown_none);
        }
    }
    if (fresh || !g_shown_w) filter_on_cpu(g_pw_t0);
    if (g_shown_w) sdl_present(g_shown_w, g_shown_h);
}

/* SOA_WINDOW_TEST=fs@300,win@600,size:1000x700@900 (H19a's check), as window.c. */
typedef struct { long frame; int kind, w, h; } WindowAct; /* kind 0 fs, 1 win, 2 size */
static WindowAct g_acts[16];
static int g_act_n, g_act_i;

static void window_test_parse(void)
{
    const char* p = getenv("SOA_WINDOW_TEST");
    while (p && *p && g_act_n < 16) {
        WindowAct a;
        char* end;
        memset(&a, 0, sizeof a);
        if (!strncmp(p, "fs@", 3)) { a.kind = 0; p += 3; }
        else if (!strncmp(p, "win@", 4)) { a.kind = 1; p += 4; }
        else if (!strncmp(p, "size:", 5)) {
            a.kind = 2;
            a.w = (int)strtol(p + 5, &end, 10);
            if (*end != 'x') break;
            a.h = (int)strtol(end + 1, &end, 10);
            if (*end != '@') break;
            p = end + 1;
        } else break;
        a.frame = strtol(p, &end, 10);
        if (end == p) break;
        g_acts[g_act_n++] = a;
        p = *end == ',' ? end + 1 : end;
    }
    if (p && *p) fprintf(stderr, "[window] SOA_WINDOW_TEST not understood from \"%s\" on; that part is ignored\n", p);
}

static void window_line(long frame)
{
    int cw = 0, ch = 0, sw = g_shown_w ? g_shown_w : 640, sh = g_shown_h ? g_shown_h : 480;
    const SDL_DisplayMode* m = SDL_GetCurrentDisplayMode(SDL_GetDisplayForWindow(g_win));
    PicRect r;
    SDL_GetWindowSizeInPixels(g_win, &cw, &ch);
    r = picture_layout(sw, sh, cw, ch, g_scaler);
    fprintf(stderr, "[window] frame %ld: client %dx%d, image %dx%d at +%d+%d, from %dx%d, monitor %dx%d, mode %s %s\n",
            frame, cw, ch, r.w, r.h, r.x, r.y, sw, sh, m ? (int)(m->w * m->pixel_density) : 0,
            m ? (int)(m->h * m->pixel_density) : 0, g_scaler == PICTURE_FIT ? "fit" : "integer",
            g_fullscreen ? "fullscreen" : "window");
}

static void on_focus(int away)
{
    if (away) si_motor_stop(); /* nothing buzzes on the desk while the person looks elsewhere */
    g_away = away;
    if (g_unfocused_mute) audio_set_muted(away);
    if (g_unfocused_pause) clock_pause(away);
}

/* ---- M8: the menu (docs/specs/menu.md), as window.c has it --------------- */

static int g_menu_turbo; /* turbo as the menu shows it: a toggle lands at the next safe point */

static void menu_act(int act)
{
    if (act & MENU_ACT_FULLSCREEN) set_fullscreen(!g_fullscreen);
    if (act & MENU_ACT_TURBO) {
        tick_turbo_toggle();
        g_menu_turbo = !g_menu_turbo;
    }
    menu_set_state(g_fullscreen, g_menu_turbo);
    if (act & MENU_ACT_CLOSE) {
        clock_pause_for(CLOCK_PAUSE_MENU, 0);
        fprintf(stderr, "[menu] closed\n");
    }
    if (act & MENU_ACT_QUIT) close_window();
    if (act & MENU_ACT_SAVE_NOW) savenow_request(); /* M7a: the next safe point decides */
    if ((act & (MENU_ACT_REDRAW | MENU_ACT_CLOSE | MENU_ACT_FULLSCREEN)) && g_shown_w) present(0);
}

/* F1 or View+LS: opened -- the game held under the menu's reason, and drawn
 * again, since no frame comes while it is held -- or closed. */
static void menu_toggle_ui(void)
{
    if (menu_is_open()) {
        menu_act(menu_input(MENU_TOGGLE));
        return;
    }
    if (!g_shown_w) return;
    g_menu_turbo = tick_turbo_now();
    menu_set_state(g_fullscreen, g_menu_turbo);
    menu_open();
    clock_pause_for(CLOCK_PAUSE_MENU, 1);
    fprintf(stderr, "[menu] open at frame %ld\n", gxr_presented());
    present(0);
}

/* A key or a pad button, while the menu is open: 1 when it was the menu's. */
static int menu_event(const SDL_Event* e)
{
    int k = -1;
    if (e->type == SDL_EVENT_KEY_DOWN) {
        SDL_Keycode key = e->key.key;
        if (key == SDLK_F1) {
            if (!e->key.repeat) menu_toggle_ui();
            return 1;
        }
        if (!menu_is_open()) return 0;
        k = key == SDLK_UP ? MENU_UP : key == SDLK_DOWN ? MENU_DOWN : key == SDLK_LEFT ? MENU_LEFT
          : key == SDLK_RIGHT ? MENU_RIGHT : key == SDLK_PAGEUP ? MENU_BIG_LEFT : key == SDLK_PAGEDOWN ? MENU_BIG_RIGHT
          : key == SDLK_RETURN || key == SDLK_SPACE ? MENU_OK : key == SDLK_ESCAPE || key == SDLK_BACKSPACE ? MENU_BACK
          : -1;
    } else if (e->type == SDL_EVENT_GAMEPAD_BUTTON_DOWN && menu_is_open()) {
        SDL_Gamepad* g = SDL_GetGamepadFromID(e->gbutton.which);
        int b = e->gbutton.button;
        if ((b == SDL_GAMEPAD_BUTTON_BACK || b == SDL_GAMEPAD_BUTTON_LEFT_STICK) && g &&
            SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_BACK) && SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_LEFT_STICK)) {
            menu_toggle_ui();
            return 1;
        }
        k = b == SDL_GAMEPAD_BUTTON_DPAD_UP ? MENU_UP : b == SDL_GAMEPAD_BUTTON_DPAD_DOWN ? MENU_DOWN
          : b == SDL_GAMEPAD_BUTTON_DPAD_LEFT ? MENU_LEFT : b == SDL_GAMEPAD_BUTTON_DPAD_RIGHT ? MENU_RIGHT
          : b == SDL_GAMEPAD_BUTTON_LEFT_SHOULDER ? MENU_BIG_LEFT : b == SDL_GAMEPAD_BUTTON_RIGHT_SHOULDER ? MENU_BIG_RIGHT
          : b == SDL_GAMEPAD_BUTTON_SOUTH ? MENU_OK : b == SDL_GAMEPAD_BUTTON_EAST ? MENU_BACK : -1;
    } else {
        return 0;
    }
    if (k >= 0) menu_act(menu_input(k));
    return menu_is_open() || k >= 0;
}

static void on_event(const SDL_Event* e)
{
    if (menu_event(e)) return;
    switch (e->type) {
    case SDL_EVENT_QUIT:
    case SDL_EVENT_WINDOW_CLOSE_REQUESTED:
        close_window();
        break;
    case SDL_EVENT_KEY_DOWN:
        if (e->key.repeat) break;
        if (e->key.key == SDLK_ESCAPE) {
            if (g_fullscreen) set_fullscreen(0); /* Escape leaves fullscreen first (Q-O3) */
            else close_window();
        } else if (e->key.key == SDLK_F11 || (e->key.key == SDLK_RETURN && (e->key.mod & SDL_KMOD_ALT))) {
            set_fullscreen(!g_fullscreen);
        }
        break;
    case SDL_EVENT_KEYMAP_CHANGED:
        read_layout();
        break;
    case SDL_EVENT_WINDOW_FOCUS_GAINED:
        on_focus(0);
        break;
    case SDL_EVENT_WINDOW_FOCUS_LOST:
        on_focus(1);
        break;
    case SDL_EVENT_WINDOW_PIXEL_SIZE_CHANGED:
    case SDL_EVENT_WINDOW_RESTORED:
    case SDL_EVENT_DID_ENTER_FOREGROUND:
        g_resized = 1;
        break;
    case SDL_EVENT_RENDER_DEVICE_RESET:
        /* the GPU's context went (an Android app's can, while it is away), and
         * the texture with it: made again at the next present, which follows
         * at once with the last frame (specs/android.md 3.9) */
        if (g_tex) SDL_DestroyTexture(g_tex);
        g_tex = NULL;
        g_bw = g_bh = 0;
        g_resized = 1;
        break;
    case SDL_EVENT_WINDOW_ENTER_FULLSCREEN:
        g_fullscreen = 1;
        g_resized = 1;
        break;
    case SDL_EVENT_WINDOW_LEAVE_FULLSCREEN:
        g_fullscreen = 0;
        g_resized = 1;
        break;
    case SDL_EVENT_WINDOW_DISPLAY_CHANGED:
    case SDL_EVENT_DISPLAY_CURRENT_MODE_CHANGED: {
        double hz;
        if (!g_pace_ready) break;
        g_refresh_ms = refresh_ms();
        pace(g_turbo_shown ? 60 : 30);
        hz = g_refresh_ms > 0.0 ? 1000.0 / g_refresh_ms : 60.0;
        fprintf(stderr, "[window] the display changed: %.1f Hz, each frame held %u refresh(es)\n", hz, g_interval);
        break;
    }
    case SDL_EVENT_MOUSE_MOTION:
        g_mouse_at = SDL_GetTicks();
        break;
    case SDL_EVENT_GAMEPAD_ADDED:
        pad_added(e->gdevice.which);
        break;
    case SDL_EVENT_GAMEPAD_REMOVED:
        pad_removed(e->gdevice.which);
        break;
    default:
        if (e->type == g_wake && e->user.code == 1) set_fullscreen(!g_fullscreen);
        if (e->type == g_wake && e->user.code == 3) menu_toggle_ui();
        break;
    }
}

/* The cursor goes in fullscreen, and after two seconds of no movement in a window. */
static void cursor(void)
{
    int hide = g_fullscreen || SDL_GetTicks() - g_mouse_at > 2000;
    if (hide && SDL_CursorVisible()) SDL_HideCursor();
    else if (!hide && !SDL_CursorVisible()) SDL_ShowCursor();
}

/* The largest whole multiple of 640x480 whose window fits the display's
 * usable area, a title bar's height left over (SDL cannot say how tall the
 * frame is before there is one). */
static int fit_scale(void)
{
    SDL_Rect u = {0, 0, 1280, 1024};
    int s;
    SDL_GetDisplayUsableBounds(SDL_GetPrimaryDisplay(), &u);
    for (s = 1; s < 16; s++)
        if (640 * (s + 1) > u.w || 480 * (s + 1) + 40 > u.h) break;
    return s;
}

static void headless(const char* what, const char* why)
{
    /* the watchdog stood down because this window was coming; without either,
     * nothing would ever end the run */
    fprintf(stderr, "[window] %s: %s; the run continues headless\n", what, why);
    g_open = 0;
    watchdog_fallback();
}

/* A phone's home button, a system's sleep: the game holds (M19). Caught as
 * the event is sent, on the thread that sends it, not in the loop below:
 * on Android SDL's pump blocks whichever thread calls it for as long as the
 * app is away, so the loop heard of the background only once it was back,
 * just before the foreground, and the game ran on unseen (FINDINGS "L12c";
 * specs/android.md 3.9, 3.11). */
static bool SDLCALL lifecycle_watch(void* userdata, SDL_Event* e)
{
    (void)userdata;
    if (e->type == SDL_EVENT_WILL_ENTER_BACKGROUND) {
        si_motor_stop();
        clock_pause(1);
        if (g_vk) gxv_present_suspend();
    } else if (e->type == SDL_EVENT_DID_ENTER_FOREGROUND) {
        clock_pause(0);
    }
    return true;
}

static void ui_thread(void* arg)
{
    const char* why = "";
    long last = -1;
    (void)arg;
    if (!soa_sdl_init(SDL_INIT_VIDEO | SDL_INIT_GAMEPAD, &why)) {
        headless("SDL could not start its video", why);
        return;
    }
    g_wake = SDL_RegisterEvents(1);
    SDL_AddEventWatch(lifecycle_watch, NULL);
    if (!g_scale) g_scale = fit_scale();
    {
        const char* p = getenv("SOA_PRESENTER");
        const char* fs = getenv("SOA_FULLSCREEN");
        const char* sc = getenv("SOA_SCALER");
        const char* uf = getenv("SOA_UNFOCUSED");
        const SDL_DisplayMode* m;
        int want_vk = gxv_running() && !(p && (!strcmp(p, "sdl") || !strcmp(p, "cpu") || !strcmp(p, "gdi") || !strcmp(p, "dxgi")));
        int cw = 0, ch = 0;
        double hz;
        SDL_WindowFlags base_flags = SDL_WINDOW_RESIZABLE | SDL_WINDOW_HIGH_PIXEL_DENSITY;
        if (want_vk) {
            g_win = SDL_CreateWindow("Skies of Arcadia Legends -- native", 640 * g_scale, 480 * g_scale,
                                     base_flags | SDL_WINDOW_VULKAN);
            if (!g_win) {
                fprintf(stderr, "[window] SDL could not make a Vulkan window (%s); falling back to SDL renderer\n",
                        SDL_GetError());
                want_vk = 0;
            }
        }
        if (!g_win) g_win = SDL_CreateWindow("Skies of Arcadia Legends -- native", 640 * g_scale, 480 * g_scale, base_flags);
        if (!g_win) {
            headless("SDL could not make a window", SDL_GetError());
            return;
        }
        g_mouse_at = SDL_GetTicks();
        read_layout();
        if (uf && !strcmp(uf, "mute")) g_unfocused_mute = 1;
        else if (uf && !strcmp(uf, "pause")) g_unfocused_pause = 1;
        else if (uf && *uf && strcmp(uf, "run"))
            fprintf(stderr, "[window] SOA_UNFOCUSED=%s is not run, mute or pause; run\n", uf);
        if (sc && !strcmp(sc, "fit")) g_scaler = PICTURE_FIT;
        else if (sc && *sc && strcmp(sc, "integer"))
            fprintf(stderr, "[window] SOA_SCALER=%s is not integer or fit; integer\n", sc);
        {
            PicFilters pf;
            char text[160];
            if (!picture_filters_parse(&pf, getenv("SOA_GAMMA"), getenv("SOA_COLORBLIND"), getenv("SOA_COLORBLIND_MODE"),
                                       getenv("SOA_FLASH_LIMIT"), text, sizeof text))
                fprintf(stderr, "[picture] %s\n", text);
            if (picture_filters_any(&pf) && (g_filters = picture_filters_new(&pf)) != NULL) {
                picture_filters_name(&pf, text, sizeof text);
                fprintf(stderr, "[picture] %s\n", text);
                g_flash = pf.flash_limit;
            }
        }
        /* a phone's game fills its screen, past the system bars, unless soa.ini or
         * the environment says fullscreen = 0: only that leaves room for the
         * picture at 2x on a screen 1080 tall */
#ifdef __ANDROID__
        if (!fs || !*fs || atoi(fs)) set_fullscreen(1);
#else
        if (fs && atoi(fs)) set_fullscreen(1);
#endif
        SDL_SyncWindow(g_win);
        if (want_vk) {
            char why_vk[256];
            PicTables tables;
            SDL_GetWindowSizeInPixels(g_win, &cw, &ch);
            if (cw < 1 || ch < 1) {
                cw = 640 * g_scale;
                ch = 480 * g_scale;
            }
            if (g_filters) picture_filter_tables(g_filters, &tables);
            if (g_filters && !gxv_present_filters(&tables)) {
                fprintf(stderr, "[window] the GPU's filter pass could not be made; presenting with SDL\n");
            } else if (gxv_present_open(NULL, g_win, cw, ch, why_vk, sizeof why_vk)) {
                g_vk = 1;
                gxv_present_overlay(present_overlay);
                gxv_on_publish(fresh_signal);
            } else {
                fprintf(stderr, "[window] the GPU presenter could not start: %s; presenting with SDL\n", why_vk);
            }
        }
        if (!g_vk) {
            if (want_vk) {
                int was_fs = g_fullscreen;
                SDL_DestroyWindow(g_win);
                g_fullscreen = 0;
                g_win = SDL_CreateWindow("Skies of Arcadia Legends -- native", 640 * g_scale, 480 * g_scale, base_flags);
                if (!g_win) {
                    headless("SDL could not make a window", SDL_GetError());
                    return;
                }
                if (was_fs) set_fullscreen(1);
                SDL_SyncWindow(g_win);
            }
            if (!(g_ren = SDL_CreateRenderer(g_win, NULL))) {
                headless("SDL could not make a renderer", SDL_GetError());
                return;
            }
        }
        m = SDL_GetCurrentDisplayMode(SDL_GetDisplayForWindow(g_win));
        g_refresh_ms = refresh_ms();
        hz = g_refresh_ms > 0.0 ? 1000.0 / g_refresh_ms : 60.0;
        g_pace_ready = 1;
        pace(30); /* a 30-a-second frame held a whole number of refreshes only where the rate is a multiple of 30 (H9) */
        hle_on_report(present_report);
        fprintf(stderr, "[window] the display refreshes every %.2f ms (%.1f Hz; the mode says %.2f Hz)%s\n", g_refresh_ms,
                hz, m ? (double)m->refresh_rate : 0.0,
                g_interval == 1 ? ", not a multiple of 30: each frame takes the next refresh" : "");
    }
    window_test_parse();
    read_input(); /* before the port can ask: an unread snapshot is the stick hard left and down */
    g_open = 1;
    si_set_motor_sink(motor);
    si_set_motor_window(1);
    if (g_vk)
        fprintf(stderr, "[window] open at %dx, presenting from the GPU with a Vulkan swap chain (video %s), each frame held %u refresh(es)\n",
                g_scale, SDL_GetCurrentVideoDriver(), g_interval);
    else
        fprintf(stderr, "[window] open at %dx, presenting with SDL3's %s renderer (video %s), each frame held %u refresh(es)%s\n",
                g_scale, SDL_GetRendererName(g_ren), SDL_GetCurrentVideoDriver(), g_interval,
                g_vsync == (int)g_interval ? "" : g_vsync ? " by this loop, the renderer holding one" : " by this loop, the renderer holding none");
    for (;;) {
        SDL_Event e;
        long now;
        int logged_resize = 0;
        while (SDL_PollEvent(&e)) on_event(&e);
        apply_motor();
        read_input();
        cursor();
        now = gxr_presented();
        if (tick_turbo_now() != g_turbo_shown) {
            /* at turbo the game makes up to 60 images a second (M11a) */
            g_turbo_shown = tick_turbo_now();
            pace(g_turbo_shown ? 60 : 30);
            fprintf(stderr, "[window] frame %ld: turbo %s, each frame held %u refresh(es)\n", now,
                    g_turbo_shown ? "on" : "off", g_interval);
        }
        if (g_act_i < g_act_n && now >= g_acts[g_act_i].frame) {
            const WindowAct* a = &g_acts[g_act_i++];
            if (a->kind == 0) set_fullscreen(1);
            else if (a->kind == 1) set_fullscreen(0);
            else {
                set_fullscreen(0);
                SDL_SyncWindow(g_win);
                SDL_SetWindowSize(g_win, a->w, a->h);
            }
            SDL_SyncWindow(g_win); /* what the switch asked of the window system, done */
            while (SDL_PollEvent(&e)) on_event(&e);
            logged_resize = 1;
        }
        if (g_resized) {
            g_resized = 0;
            if (g_vk) {
                int cw = 0, ch = 0;
                SDL_GetWindowSizeInPixels(g_win, &cw, &ch);
                if (cw > 0 && ch > 0) {
                    gxv_present_resize(cw, ch);
                    if (g_shown_w) present(0); /* the last frame again, at the new size */
                }
            } else if (g_shown_w) {
                present(0); /* the last frame again, at the new size */
            }
        }
        if (logged_resize) window_line(now);
        if (g_ring_on) {
            if (gxr_ring_take(&g_frame)) present(1);
        } else if (g_vk) {
            if (gxv_screen_fresh()) present(1);
        } else if (now != last) {
            last = now;
            present(1);
        }
        interp_tell();
        SDL_WaitEventTimeout(NULL, 8);
    }
}

void window_start(void)
{
    static PlatThread t;
    const char* env = getenv("SOA_SCALE");
    if (env && atoi(env) > 0) g_scale = atoi(env);
    /* The CPU renderer's frames through the screen ring (H17b, B1), taken before
     * the first command; the GPU's presenter has its own. */
    if (!gxv_running()) {
        gxr_ring_enable();
        g_ring_on = 1;
    }
    if (!plat_thread_start(&t, ui_thread, NULL, 0)) {
        fprintf(stderr, "[window] cannot start the UI thread; the run continues headless\n");
        watchdog_fallback();
        return;
    }
    plat_thread_detach(&t);
}

int window_open(void)
{
    return g_open;
}

/* The View+LB chord (CH1): fullscreen on or off, on the window's thread. */
int window_toggle_fullscreen(void)
{
    if (!g_open) return 0;
    wake(1);
    return 1;
}

/* The View+LS chord (M8): the menu, on the window's thread. */
int window_menu_toggle(void)
{
    if (!g_open) return 0;
    wake(3);
    return 1;
}

/* Port 1: the keyboard while the window has the focus, and the first pad. */
int window_pad(uint16_t* buttons, uint8_t stick[2], uint8_t cstick[2], uint8_t trig[2])
{
    PadOut o;
    if (!g_open) return 0;
    plat_lock(&g_in_lock);
    o = g_out1;
    plat_unlock(&g_in_lock);
    *buttons = o.buttons;
    memcpy(stick, o.stick, 2);
    memcpy(cstick, o.cstick, 2);
    memcpy(trig, o.trig, 2);
    return 1;
}

/* Port 2 (P10a): the next pad, for mods only; 0 with none. */
int window_pad2(uint16_t* buttons, uint8_t stick[2], uint8_t cstick[2], uint8_t trig[2])
{
    PadOut o;
    if (!g_open) return 0;
    plat_lock(&g_in_lock);
    o = g_out2;
    plat_unlock(&g_in_lock);
    if (!o.present) return 0;
    *buttons = o.buttons;
    memcpy(stick, o.stick, 2);
    memcpy(cstick, o.cstick, 2);
    memcpy(trig, o.trig, 2);
    return 1;
}

/* The host buttons (CH1): LB, View and the stick clicks of port 1's pad, and Tab. */
int window_host(uint16_t* host)
{
    if (!g_open) return 0;
    plat_lock(&g_in_lock);
    *host = g_host_out;
    plat_unlock(&g_in_lock);
    return 1;
}
#endif
