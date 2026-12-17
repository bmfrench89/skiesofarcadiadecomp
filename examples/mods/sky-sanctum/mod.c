/*
 * Sky Sanctum (Phase 3 vertical-slice expansion mod, I7 + T8b + X4):
 *
 * 1) Event Battle 250 — "Aether Warden" (Boss ID 247) 3-phase Moon Stone shift:
 *    - Phase 1 (100% - 60% HP): Silver/Blue Aether Shield
 *    - Phase 2 (60% - 25% HP):  Red/Yellow Overdrive
 *    - Phase 3 (< 25% HP):      Shifting Prismatic Resonance (rotates per round)
 *
 * 2) Event Battle 251 (X4 5-distinct-ID trial) — "Astral Sovereign" (ID 249) +
 *    4 Elemental Prism Cores (Pyro 30, Aero 41, Cryo 89, Volt 109):
 *    - Each living Prism Core fortifies Sovereign's barrier for that Moon Stone
 *      element (multiplier 2 = 20% damage).
 *    - Destroying a Prism Core shatters that shield and exposes a severe
 *      elemental weakness (multiplier 18 = 180% damage) on Astral Sovereign.
 *    - Sets the 5th claimed story flag (`astral_trial_cleared`) on victory.
 *
 * 3) Scoped In-Battle Nameplates (`api->texture_provider`):
 *    - Swaps the embedded 64x64 target nameplate GVRs ONLY while the matching
 *      custom boss ID (247 or 249) is active in battle, leaving vanilla battles
 *      (Youjin 248, Boo 250, wild Loopers 30/41/89/109) untouched.
 */
#include "soa_mod.h"
#include "soa_gamedata.h"
#include "nameplates.h"

#include <stdint.h>
#include <stdio.h>

#define SCENE_BATTLE 7u

#define BOSS_WARDEN_ID 247u
#define BOSS_SOVEREIGN_ID 249u
#define CORE_PYRO_ID 30u
#define CORE_AERO_ID 41u
#define CORE_CRYO_ID 89u
#define CORE_VOLT_ID 109u

/* Untouched vanilla GVR payload source hashes from runtime/gxr_tev.c */
#define HASH_MG119_NAMEPLATE 0xe08b382789e17662ull /* ID 247/248 */
#define HASH_MG121_NAMEPLATE 0x4059dac6448b7ef7ull /* ID 249/250 */
#define HASH_MB030_NAMEPLATE 0x279abaef3649ec98ull /* ID 30 */
#define HASH_MB041_NAMEPLATE 0x47cd480b07798ffbull /* ID 41 */
#define HASH_MB089_NAMEPLATE 0x3372a2d9cfaf6ab7ull /* ID 89 */
#define HASH_MB109_NAMEPLATE 0xf340055fe9b5e8c1ull /* ID 109 */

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
static uint32_t g_flag_trial;

static int g_in_warden_fight;
static int g_warden_slot = -1;
static int g_phase;
static uint32_t g_round_last;
static int32_t g_warden_hp;
static int32_t g_warden_hp_max;

static int g_in_sovereign_fight;
static int g_sovereign_slot = -1;
static int g_core_mask = -1;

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

static int find_enemy_slot(uint32_t want_id, uint32_t* out_actor)
{
    int slot;
    for (slot = 4; slot < 12; slot++) {
        uint16_t eid = 0;
        uint32_t actor = 0;
        if (!g_api->read16(SOA_BATTLE_ACTOR_IDS + 2u * (uint32_t)slot, &eid)) continue;
        if ((uint32_t)eid != want_id) continue;
        if (!g_api->read32(SOA_BATTLE_ACTORS + 4u * (uint32_t)slot, &actor) || !actor) continue;
        if (out_actor) *out_actor = actor;
        return slot;
    }
    return -1;
}

static int battle_has_enemy_id(uint32_t want_id)
{
    int slot;
    for (slot = 4; slot < 12; slot++) {
        uint16_t eid = 0;
        if (g_api->read16(SOA_BATTLE_ACTOR_IDS + 2u * (uint32_t)slot, &eid) &&
            (uint32_t)eid == want_id) {
            return 1;
        }
    }
    return 0;
}

static int is_enemy_alive(uint32_t want_id)
{
    uint32_t actor = 0, st = 0;
    int32_t hp = 0;
    if (find_enemy_slot(want_id, &actor) < 0) return 0;
    if (!g_api->read32(actor + ACTOR_STATUS_OFF, &st) || (st & STATUS_NOT_PRESENT)) return 0;
    if (!g_api->read32(actor + ACTOR_HP_OFF, (uint32_t*)&hp) || hp <= 0) return 0;
    return 1;
}

static void write_actor_elements(uint32_t actor, const int16_t elems[6])
{
    uint32_t k;
    for (k = 0; k < 6u; k++) {
        uint16_t raw = (uint16_t)elems[k];
        g_api->write16(actor + ACTOR_ELEM_OFF + 2u * k, raw);
        g_api->write16(actor + ACTOR_BASE_ELEM_OFF + 2u * k, raw);
    }
}

static void apply_phase_elements(uint32_t actor, int phase, uint32_t round_num)
{
    const int16_t* elems;
    if (phase == 1) elems = k_phase1_elems;
    else if (phase == 2) elems = k_phase2_elems;
    else elems = k_phase3_elems[round_num % 3u];
    write_actor_elements(actor, elems);
}

static void evaluate_warden_phase(uint32_t round_num, int force_apply)
{
    uint32_t actor = 0, st = 0;
    int32_t hp = 0, hp_max = 0;
    int slot = find_enemy_slot(BOSS_WARDEN_ID, &actor);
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

static int compute_core_mask(int* out_alive_count)
{
    int mask = 0;
    int alive = 0;
    if (is_enemy_alive(CORE_PYRO_ID)) { mask |= 1; alive++; }
    if (is_enemy_alive(CORE_AERO_ID)) { mask |= 2; alive++; }
    if (is_enemy_alive(CORE_CRYO_ID)) { mask |= 4; alive++; }
    if (is_enemy_alive(CORE_VOLT_ID)) { mask |= 8; alive++; }
    if (out_alive_count) *out_alive_count = alive;
    return mask;
}

static void evaluate_sovereign_synergy(int force_apply)
{
    uint32_t actor = 0, st = 0;
    int slot = find_enemy_slot(BOSS_SOVEREIGN_ID, &actor);
    int alive = 0;
    int mask;
    int16_t elems[6];

    if (slot < 0) return;
    g_in_sovereign_fight = 1;
    g_sovereign_slot = slot;
    if (!g_api->read32(actor + ACTOR_STATUS_OFF, &st) || (st & STATUS_NOT_PRESENT)) return;

    mask = compute_core_mask(&alive);
    if (!force_apply && mask == g_core_mask) return;

    /* Map core mask bits to Skies actor element multipliers [Green, Red, Blue, Purple, Yellow, Silver] */
    elems[0] = (mask & 2) ? 2 : 18;  /* Aero -> Green */
    elems[1] = (mask & 1) ? 2 : 18;  /* Pyro -> Red */
    elems[2] = (mask & 4) ? 2 : 18;  /* Cryo -> Blue */
    elems[3] = (alive >= 2) ? 4 : 15; /* Purple */
    elems[4] = (mask & 8) ? 2 : 18;  /* Volt -> Yellow */
    elems[5] = (alive >= 3) ? 3 : ((alive >= 1) ? 6 : 15); /* Silver singularity */

    write_actor_elements(actor, elems);
    {
        char line[128];
        snprintf(
            line,
            sizeof line,
            "Astral Sovereign barrier mask=0x%X (%d/4 cores active; elems=%d,%d,%d,%d,%d,%d)",
            mask,
            alive,
            elems[0],
            elems[1],
            elems[2],
            elems[3],
            elems[4],
            elems[5]
        );
        g_api->log(line);
    }
    g_core_mask = mask;
}

static void on_enemy_spawn(void* user, uint32_t actor, uint32_t record)
{
    uint32_t actor_chk = 0;
    (void)user;
    (void)record;
    if (find_enemy_slot(BOSS_WARDEN_ID, &actor_chk) >= 0 && actor_chk == actor) {
        g_phase = 0;
        g_round_last = 0;
        evaluate_warden_phase(0u, 1);
    }
    if (find_enemy_slot(BOSS_SOVEREIGN_ID, NULL) >= 0) {
        g_in_sovereign_fight = 1;
        evaluate_sovereign_synergy(1);
    }
}

static void on_round_end(void* user, uint32_t round)
{
    (void)user;
    evaluate_warden_phase(round, 0);
    evaluate_sovereign_synergy(0);
}

static void on_rewards(void* user, SoaRewards* rewards)
{
    (void)user;
    (void)rewards;
    if (g_in_warden_fight) {
        set_story_flag(g_flag_warden);
        g_api->log("Aether Warden defeated; persistent claim flag set");
    }
    if (g_in_sovereign_fight) {
        set_story_flag(g_flag_trial);
        g_api->log("Astral Sovereign defeated; trial claim flag set");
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
        g_in_sovereign_fight = 0;
        g_sovereign_slot = -1;
        g_core_mask = -1;
    }
}

static int on_texture_provide(void* user, uint64_t hash, uint32_t fmt, uint32_t w, uint32_t h,
                              const uint8_t* rgba, SoaImage* out)
{
    (void)user;
    (void)fmt;
    (void)w;
    (void)h;
    (void)rgba;
    if (!g_api || g_api->scene() != SCENE_BATTLE) return 0;

    if (hash == HASH_MG119_NAMEPLATE && battle_has_enemy_id(BOSS_WARDEN_ID)) {
        out->w = K_WARDEN_NAMEPLATE_W;
        out->h = K_WARDEN_NAMEPLATE_H;
        out->rgba = k_warden_nameplate;
        return 1;
    }

    if (battle_has_enemy_id(BOSS_SOVEREIGN_ID)) {
        if (hash == HASH_MG121_NAMEPLATE) {
            out->w = K_SOVEREIGN_NAMEPLATE_W;
            out->h = K_SOVEREIGN_NAMEPLATE_H;
            out->rgba = k_sovereign_nameplate;
            return 1;
        }
        if (hash == HASH_MB030_NAMEPLATE) {
            out->w = K_PYRO_CORE_NAMEPLATE_W;
            out->h = K_PYRO_CORE_NAMEPLATE_H;
            out->rgba = k_pyro_core_nameplate;
            return 1;
        }
        if (hash == HASH_MB041_NAMEPLATE) {
            out->w = K_AERO_CORE_NAMEPLATE_W;
            out->h = K_AERO_CORE_NAMEPLATE_H;
            out->rgba = k_aero_core_nameplate;
            return 1;
        }
        if (hash == HASH_MB089_NAMEPLATE) {
            out->w = K_CRYO_CORE_NAMEPLATE_W;
            out->h = K_CRYO_CORE_NAMEPLATE_H;
            out->rgba = k_cryo_core_nameplate;
            return 1;
        }
        if (hash == HASH_MB109_NAMEPLATE) {
            out->w = K_VOLT_CORE_NAMEPLATE_W;
            out->h = K_VOLT_CORE_NAMEPLATE_H;
            out->rgba = k_volt_core_nameplate;
            return 1;
        }
    }
    return 0;
}

static void on_frame_end(void* user)
{
    uint32_t actor = 0, st = 0;
    int32_t hp = 0, hp_max = 0;
    char banner[128];
    const char* tag;
    uint32_t accent;
    (void)user;

    if (!g_hud || g_api->scene() != SCENE_BATTLE) return;

    if (find_enemy_slot(BOSS_WARDEN_ID, &actor) >= 0) {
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
        return;
    }

    if (find_enemy_slot(BOSS_SOVEREIGN_ID, &actor) >= 0) {
        int alive = 0;
        int mask;
        if (!g_api->read32(actor + ACTOR_STATUS_OFF, &st) || (st & STATUS_NOT_PRESENT)) return;
        if (!g_api->read32(actor + ACTOR_HP_OFF, (uint32_t*)&hp)) return;
        if (!g_api->read32(actor + ACTOR_HP_MAX_OFF, (uint32_t*)&hp_max) || hp_max <= 0) return;

        mask = compute_core_mask(&alive);
        if (g_core_mask != mask) {
            evaluate_sovereign_synergy(1);
        }
        snprintf(
            banner,
            sizeof banner,
            "ASTRAL SOVEREIGN  CORES:%d/4 [%c%c%c%c]  %d/%d",
            alive,
            (mask & 1) ? 'P' : '-',
            (mask & 2) ? 'A' : '-',
            (mask & 4) ? 'C' : '-',
            (mask & 8) ? 'V' : '-',
            (int)hp,
            (int)hp_max
        );
        accent = alive > 0 ? 0xC478FFFFu : 0xFFE868FFu;
        g_api->draw_rect(104, 6, 432, 16, 0x100820B8u);
        g_api->draw_rect(104, 6, 4, 16, accent);
        g_api->draw_text(114, 10, 1, 0xFFFFFFFFu, banner);
    }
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
    api->claim("flag", "astral_trial_cleared", &g_flag_trial);

    if (!api->on_enemy_spawn(on_enemy_spawn, NULL) ||
        !api->on_round_end(on_round_end, NULL) ||
        !api->on_rewards(on_rewards, NULL) ||
        !api->on_scene_change(on_scene_change, NULL) ||
        !api->texture_provider(on_texture_provide, NULL) ||
        !api->on_frame_end(on_frame_end, NULL)) {
        api->log("sky-sanctum failed to register callbacks");
        return 1;
    }

    snprintf(
        line,
        sizeof line,
        "sky-sanctum initialized (hud=%d flags=%u,%u,%u,%u)",
        g_hud,
        (unsigned)g_flag_discovered,
        (unsigned)g_flag_chest,
        (unsigned)g_flag_warden,
        (unsigned)g_flag_trial
    );
    api->log(line);
    return 0;
}
