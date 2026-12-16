/*
 * Sky Sanctum (Phase 3 vertical-slice expansion mod, I7):
 *
 * Implements the "Aether Warden" (Boss ID 247, Event Battle 250) 3-phase
 * Moon Stone elemental resonance mechanic:
 *   - Phase 1 (100% - 60% HP): Silver/Blue Aether Shield
 *   - Phase 2 (60% - 25% HP):  Red/Yellow Overdrive
 *   - Phase 3 (< 25% HP):      Shifting Prismatic Resonance (rotates each round)
 *
 * Writes the 6 Moon Stone multipliers directly to actor +40..+51 (which
 * runtime/companion.c also reads and broadcasts to the Tactical Scanner) and
 * renders a top-center M20 HUD phase banner when enable_hud = 1.
 */
#include "soa_mod.h"
#include "soa_gamedata.h"

#include <stdint.h>
#include <stdio.h>

#define SCENE_BATTLE 7u
#define BOSS_WARDEN_ID 247u
#define ACTOR_HP_OFF 20u
#define ACTOR_HP_MAX_OFF 24u
#define ACTOR_STATUS_OFF 28u
#define ACTOR_ELEM_OFF 40u
#define ACTOR_BASE_ELEM_OFF 188u
#define STATUS_NOT_PRESENT 0x2100u

static const SoaModApi* g_api;
static int g_hud = 1;
static uint32_t g_flag_discovered;
static uint32_t g_flag_chest;
static uint32_t g_flag_warden;

static int g_in_warden_fight;
static int g_warden_slot = -1;
static int g_phase;
static uint32_t g_round_last;
static int32_t g_warden_hp;
static int32_t g_warden_hp_max;

static const int16_t k_phase1_elems[6] = {15, 12, 12, 3, 12, 2};
static const int16_t k_phase2_elems[6] = {12, 2, 15, 15, 3, 12};
static const int16_t k_phase3_elems[3][6] = {
    {2, 18, 12, 12, 4, 15},
    {15, 4, 2, 18, 12, 12},
    {12, 15, 4, 2, 18, 12},
};

static void set_story_flag(uint32_t flag)
{
    uint32_t addr, word = 0;
    if (!flag) return;
    addr = SOA_STORY_FLAGS + (flag / 32u) * 4u;
    if (g_api->read32(addr, &word)) {
        word |= (1u << (flag % 32u));
        g_api->write32(addr, word);
    }
}

static int find_warden_slot(uint32_t* out_actor)
{
    int slot;
    for (slot = 4; slot < 12; slot++) {
        uint16_t eid = 0;
        uint32_t actor = 0;
        if (!g_api->read16(SOA_BATTLE_ACTOR_IDS + 2u * (uint32_t)slot, &eid)) continue;
        if ((uint32_t)eid != BOSS_WARDEN_ID) continue;
        if (!g_api->read32(SOA_BATTLE_ACTORS + 4u * (uint32_t)slot, &actor) || !actor) continue;
        if (out_actor) *out_actor = actor;
        return slot;
    }
    return -1;
}

static void apply_phase_elements(uint32_t actor, int phase, uint32_t round_num)
{
    const int16_t* elems;
    uint32_t k;
    if (phase == 1) elems = k_phase1_elems;
    else if (phase == 2) elems = k_phase2_elems;
    else elems = k_phase3_elems[round_num % 3u];

    for (k = 0; k < 6u; k++) {
        uint16_t raw = (uint16_t)elems[k];
        g_api->write16(actor + ACTOR_ELEM_OFF + 2u * k, raw);
        g_api->write16(actor + ACTOR_BASE_ELEM_OFF + 2u * k, raw);
    }
}

static void evaluate_warden_phase(uint32_t round_num, int force_apply)
{
    uint32_t actor = 0, st = 0;
    int32_t hp = 0, hp_max = 0;
    int slot = find_warden_slot(&actor);
    int pct, new_phase;

    if (slot < 0) return;
    if (!g_api->read32(actor + ACTOR_HP_OFF, (uint32_t*)&hp)) return;
    if (!g_api->read32(actor + ACTOR_HP_MAX_OFF, (uint32_t*)&hp_max) || hp_max <= 0) return;
    g_api->read32(actor + ACTOR_STATUS_OFF, &st);

    g_in_warden_fight = 1;
    g_warden_slot = slot;
    g_warden_hp = hp;
    g_warden_hp_max = hp_max;
    if (st & STATUS_NOT_PRESENT) return;

    pct = (int)(((int64_t)hp * 100) / (int64_t)hp_max);
    if (pct >= 60) new_phase = 1;
    else if (pct >= 25) new_phase = 2;
    else new_phase = 3;

    if (force_apply || new_phase != g_phase || (new_phase == 3 && round_num != g_round_last)) {
        char line[128];
        apply_phase_elements(actor, new_phase, round_num);
        if (new_phase != g_phase || force_apply) {
            snprintf(
                line,
                sizeof line,
                "Aether Warden phase %d (HP %d/%d, %d%%, round %u)",
                new_phase,
                (int)hp,
                (int)hp_max,
                pct,
                (unsigned)round_num
            );
            g_api->log(line);
        }
        g_phase = new_phase;
        g_round_last = round_num;
    }
}

static void on_enemy_spawn(void* user, uint32_t actor, uint32_t record)
{
    uint32_t actor_chk = 0;
    (void)user;
    (void)record;
    if (find_warden_slot(&actor_chk) >= 0 && actor_chk == actor) {
        g_phase = 0;
        g_round_last = 0;
        evaluate_warden_phase(0u, 1);
    }
}

static void on_round_end(void* user, uint32_t round)
{
    (void)user;
    evaluate_warden_phase(round, 0);
}

static void on_rewards(void* user, SoaRewards* rewards)
{
    (void)user;
    (void)rewards;
    if (g_in_warden_fight) {
        set_story_flag(g_flag_warden);
        g_api->log("Aether Warden defeated; persistent claim flag set");
    }
}

static void on_scene_change(void* user, uint32_t from, uint32_t to)
{
    (void)user;
    (void)to;
    if (from == SCENE_BATTLE) {
        g_in_warden_fight = 0;
        g_warden_slot = -1;
        g_phase = 0;
        g_round_last = 0;
    }
}

static void on_frame_end(void* user)
{
    uint32_t actor = 0, st = 0;
    int32_t hp = 0, hp_max = 0;
    char banner[96];
    const char* tag;
    uint32_t accent;
    (void)user;

    if (!g_hud || g_api->scene() != SCENE_BATTLE) return;
    if (find_warden_slot(&actor) < 0) return;
    if (!g_api->read32(actor + ACTOR_STATUS_OFF, &st) || (st & STATUS_NOT_PRESENT)) return;
    if (!g_api->read32(actor + ACTOR_HP_OFF, (uint32_t*)&hp)) return;
    if (!g_api->read32(actor + ACTOR_HP_MAX_OFF, (uint32_t*)&hp_max) || hp_max <= 0) return;

    if (g_phase == 0) {
        uint8_t r8 = 0;
        g_api->read8(SOA_BATTLE_ROUND, &r8);
        evaluate_warden_phase((uint32_t)r8, 1);
    }
    if (g_phase == 1) {
        tag = "P1: AETHER SHIELD (SILVER/BLUE)";
        accent = 0x58B0FFFFu;
    } else if (g_phase == 2) {
        tag = "P2: OVERDRIVE (RED/YELLOW)";
        accent = 0xFF7040FFu;
    } else {
        tag = "P3: PRISMATIC SHIFT";
        accent = 0xE070FFFFu;
    }

    snprintf(banner, sizeof banner, "AETHER WARDEN  %s  %d/%d", tag, (int)hp, (int)hp_max);
    g_api->draw_rect(120, 6, 400, 16, 0x0C1020B8u);
    g_api->draw_rect(120, 6, 4, 16, accent);
    g_api->draw_text(130, 10, 1, 0xFFFFFFFFu, banner);
}

SOA_MOD_EXPORT int soa_mod_init(const SoaModApi* api, uint32_t version)
{
    int64_t hud_val = 1;
    char line[128];
    (void)version;
    if (api->size < SOA_MOD_HAS(draw_text)) {
        api->log("sky-sanctum requires SoaModApi with M20 draw_text and T2 claims");
        return 1;
    }
    g_api = api;
    if (api->option_int("enable_hud", &hud_val)) {
        g_hud = hud_val ? 1 : 0;
    }
    api->claim("flag", "sanctum_discovered", &g_flag_discovered);
    api->claim("flag", "sanctum_chest_1", &g_flag_chest);
    api->claim("flag", "warden_defeated", &g_flag_warden);

    if (!api->on_enemy_spawn(on_enemy_spawn, NULL) ||
        !api->on_round_end(on_round_end, NULL) ||
        !api->on_rewards(on_rewards, NULL) ||
        !api->on_scene_change(on_scene_change, NULL) ||
        !api->on_frame_end(on_frame_end, NULL)) {
        api->log("sky-sanctum failed to register callbacks");
        return 1;
    }

    snprintf(
        line,
        sizeof line,
        "sky-sanctum initialized (hud=%d flags=%u,%u,%u)",
        g_hud,
        (unsigned)g_flag_discovered,
        (unsigned)g_flag_chest,
        (unsigned)g_flag_warden
    );
    api->log(line);
    return 0;
}
