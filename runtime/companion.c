/*
 * Dual-screen companion telemetry & safe-point command queue (L12i-1).
 *
 * See runtime/companion.h and docs/specs/android-dual-screen.md.
 */
#include "companion.h"
#include "companion_maps.h"
#include "cpu.h"
#include "menu.h"
#include "mod.h"
#include "plat.h"
#include "soa_gamedata.h"

#include <string.h>

#define SCENE_FIELD   6u
#define SCENE_BATTLE  7u
#define FIELD_RUNNING 8u

#define FLAG_EVENT    1087u
#define CREW_FLAG0    1039u
#define CREW_FLAGS    22u
#define WORLD_FLAG0   1312u
#define WORLD_FLAGS   168u /* 12 x 14 world map visited grid */
#define CHEST_FLAG0   2048u
#define CHEST_FLAGS   119u /* flags 2048..2166 */

#define BOUNTY_VAR0        100u
#define BOUNTY_CLAIMED_VAR 108u
#define KMAP_ACTIVE_ID_ADDR 0x80346DC0u /* r13 - 0x7960, set by fn_800E2924 */

#define CUPIL_FORM_ADDR   0x8030BB22u
#define ABIRIK_CHAMS_ADDR 0x8030BB23u
#define CHAMS_ADDR        0x8030BB24u
#define RATING_ADDR       0x8030BB3Cu

#define SHIP_PARTY_BASE       0x803063F0u
#define SHIP_WHEEL_STATE_ADDR 0x80306738u
#define SHIP_ORDER_REC_ADDR   0x80306E38u
#define SHIP_QUEUE_ADDR       0x80308EA4u
#define SHIP_STATUS_BASE      0x80308EF8u
#define SHIP_TORP_WIDGET_ADDR 0x80346F20u
#define SHIP_OVL_WIDGET_ADDR  0x80346F38u
#define SHIP_GRID_WIDGET_ADDR 0x80346F48u
#define SHIP_ENEMY_ID         0x803472ACu
#define SHIP_PLAYER_ID        0x803472B0u
#define SHIP_ACTIVE_PHASE_ADDR 0x803472B4u
#define SHIP_PHASE_COUNT_ADDR 0x803472D0u

unsigned gx_frame_count(void);
int tick_on_safe_point(void (*fn)(CpuState*));
int tick_turbo_toggle(void);
int tick_turbo_now(void);
int window_menu_toggle(void);

typedef struct {
    int32_t cmd;
    int32_t arg;
} CompanionCmd;

static SoaCompanionSnapshot g_snap;
static plat_a32 g_seq;
static PlatLock g_cmd_lock;
static CompanionCmd g_ring[SOA_COMPANION_CMD_CAP];
static uint32_t g_ring_head;
static uint32_t g_ring_tail;
static int g_init_done;

/* ---- big-endian guest MEM1 helpers (read-only) ------------------------- */

static int guest_ok(uint32_t ea, uint32_t n)
{
    uint32_t off;
    if (!((ea >= 0x80000000u && ea < 0x80000000u + MEM1_SIZE) ||
          (ea >= 0xC0000000u && ea < 0xC0000000u + MEM1_SIZE)))
        return 0;
    off = ea & MEM_MASK;
    return n <= MEM1_SIZE - off;
}

static uint8_t gr8(const uint8_t* mem1, uint32_t ea)
{
    return guest_ok(ea, 1u) ? mem1[ea & MEM_MASK] : 0u;
}

static uint16_t gr16(const uint8_t* mem1, uint32_t ea)
{
    const uint8_t* p;
    if (!guest_ok(ea, 2u)) return 0u;
    p = mem1 + (ea & MEM_MASK);
    return (uint16_t)((uint16_t)p[0] << 8 | p[1]);
}

static uint32_t gr32(const uint8_t* mem1, uint32_t ea)
{
    const uint8_t* p;
    if (!guest_ok(ea, 4u)) return 0u;
    p = mem1 + (ea & MEM_MASK);
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
}

static int story_flag_raw(const uint8_t* mem1, uint32_t flag)
{
    uint32_t word = gr32(mem1, SOA_STORY_FLAGS + 4u * (flag >> 5));
    return (int)((word >> (flag & 31u)) & 1u);
}

static int compute_event_locked_raw(const uint8_t* mem1, uint32_t scene, uint32_t field_state,
                                    uint8_t* out_flag1087, uint8_t* out_busy)
{
    uint8_t f1087 = (uint8_t)story_flag_raw(mem1, FLAG_EVENT);
    uint8_t busy = gr32(mem1, SOA_SCRIPT_ENTRY_BUSY) != 0u ? 1u : 0u;
    if (out_flag1087) *out_flag1087 = f1087;
    if (out_busy) *out_busy = busy;
    return (f1087 != 0u || busy != 0u || (scene == SCENE_FIELD && field_state != FIELD_RUNNING)) ? 1 : 0;
}

static int lookup_kmap_base(uint32_t map_id, uint16_t active_kmap, uint16_t* out_base)
{
    uint32_t i;
    int found = 0;
    uint16_t fallback = 0u;
    for (i = 0; i < SOA_KMAP_ENTRY_COUNT; i++) {
        if (k_kmap_entries[i].map_id == map_id) {
            if (active_kmap != 0u && k_kmap_entries[i].kmap_id == active_kmap) {
                *out_base = k_kmap_entries[i].flag_base;
                return 1;
            }
            if (!found) {
                fallback = k_kmap_entries[i].flag_base;
                found = 1;
            }
        } else if (k_kmap_entries[i].map_id > map_id) {
            break;
        }
    }
    if (found) {
        *out_base = fallback;
        return 1;
    }
    return 0;
}

/* ---- snapshot producer & tear-free reader ------------------------------ */

void companion_update(const uint8_t* mem1)
{
    SoaCompanionSnapshot tmp;
    ModClaimInfo qclaims[SOA_COMPANION_CLAIMS_MAX];
    int qn;
    uint32_t i, s;

    memset(&tmp, 0, sizeof tmp);
    tmp.magic = SOA_COMPANION_MAGIC;
    tmp.abi_version = SOA_COMPANION_ABI;
    tmp.struct_bytes = (uint32_t)sizeof(SoaCompanionSnapshot);
    tmp.frame_counter = gx_frame_count();
    tmp.mod_count = (uint32_t)mod_menu_count();
    tmp.chests_total = CHEST_FLAGS;
    tmp.claims_count = (uint16_t)mod_claims_count();
    tmp.turbo_active = tick_turbo_now() ? 1u : 0u;
    tmp.menu_open = menu_is_open() ? 1u : 0u;
    for (i = 0; i < 4u; i++) tmp.active_party[i] = 0xFFu;
    for (i = 0; i < 6u; i++) tmp.party[i].stone = 0xFFu;
    for (i = 0; i < 12u; i++) tmp.turn_order[i] = -1;
    for (i = 0; i < 4u; i++) {
        tmp.ship_phases[i].first_strike = -1;
        tmp.ship_phases[i].player_cmd_type = -1;
        tmp.ship_phases[i].player_sub_mode = -1;
        tmp.ship_phases[i].enemy_cmd_type = -1;
        tmp.ship_phases[i].enemy_sub_mode = -1;
        tmp.ship_crew[i].char_id = -1;
        tmp.ship_crew[i].cmd_type = -1;
        tmp.ship_crew[i].cmd_slot = -1;
        tmp.ship_crew[i].cmd_param = -1;
        tmp.ship_crew[i].cmd_charge = -1;
    }
    for (i = 0; i < 5u; i++) {
        tmp.ship_weapons[i].item_id = -1;
        tmp.ship_weapons[i].hit = -1;
        tmp.ship_weapons[i].sub_type = -1;
        tmp.ship_weapons[i].element = -1;
    }
    tmp.ship_active_phase = -1;
    tmp.ship_wheel_state = -1;
    tmp.ship_wheel_slot = -1;
    tmp.ship_torpedo_turns = -1;

    qn = mod_query_claims(qclaims, (int)SOA_COMPANION_CLAIMS_MAX);
    if (qn < 0) qn = 0;
    if (qn > (int)SOA_COMPANION_CLAIMS_MAX) qn = (int)SOA_COMPANION_CLAIMS_MAX;
    tmp.active_claims_count = (uint8_t)qn;
    for (i = 0; i < (uint32_t)qn; i++) {
        memcpy(tmp.mod_claims[i].mod_id, qclaims[i].mod_id, sizeof tmp.mod_claims[i].mod_id);
        memcpy(tmp.mod_claims[i].claim_name, qclaims[i].claim_name, sizeof tmp.mod_claims[i].claim_name);
        tmp.mod_claims[i].mod_id[sizeof tmp.mod_claims[i].mod_id - 1u] = '\0';
        tmp.mod_claims[i].claim_name[sizeof tmp.mod_claims[i].claim_name - 1u] = '\0';
        tmp.mod_claims[i].flag_id = qclaims[i].flag_id;
        tmp.mod_claims[i].state = (mem1 && story_flag_raw(mem1, qclaims[i].flag_id)) ? 1u : 0u;
    }

    if (mem1) {
        uint32_t party_bits;
        uint16_t chests = 0u;

        tmp.scene = gr32(mem1, SOA_SCENE);
        tmp.field_state = gr32(mem1, SOA_FIELD_STATE);
        tmp.map_num = gr32(mem1, SOA_MAP_NUMBER);
        tmp.sky_mode = gr32(mem1, SOA_SKY_MODE);
        tmp.map_letter = gr8(mem1, SOA_MAP_LETTER);
        tmp.event_locked = (uint8_t)compute_event_locked_raw(
            mem1, tmp.scene, tmp.field_state, &tmp.story_flag_1087, &tmp.script_busy);
        tmp.encounter_mult = (int8_t)gr8(mem1, SOA_ENCOUNTER_MULTIPLIER);

        for (i = 0; i < 4u; i++) tmp.active_party[i] = gr8(mem1, SOA_PARTY_ACTIVE + i);
        tmp.cupil_form = gr8(mem1, CUPIL_FORM_ADDR);
        tmp.abirik_chams = gr8(mem1, ABIRIK_CHAMS_ADDR);
        tmp.chams = gr8(mem1, CHAMS_ADDR);
        tmp.discoveries = gr8(mem1, SOA_STORY_VARS + 51u);

        tmp.gold = (int32_t)gr32(mem1, SOA_PARTY_GOLD);
        tmp.rating = gr32(mem1, RATING_ADDR);
        for (i = 0; i < 5u; i++) tmp.story_b[i] = gr8(mem1, SOA_STORY_VARS + 2u + i);

        for (i = 0; i < CHEST_FLAGS; i++) {
            if (story_flag_raw(mem1, CHEST_FLAG0 + i)) chests++;
        }
        tmp.chests_opened = chests;

        for (i = 0; i < WORLD_FLAGS; i++) {
            if (story_flag_raw(mem1, WORLD_FLAG0 + i)) {
                tmp.world_visited_bits[i >> 3] |= (uint8_t)(1u << (i & 7u));
            }
        }
        if (tmp.scene == SCENE_FIELD && tmp.map_num < 500u) {
            uint32_t map_id = (tmp.map_num << 8) | (uint32_t)tmp.map_letter;
            if (tmp.sky_mode == 0u) {
                uint16_t active_kmap = gr16(mem1, KMAP_ACTIVE_ID_ADDR);
                uint16_t kmap_base = 0u;
                if (lookup_kmap_base(map_id, active_kmap, &kmap_base)) {
                    uint16_t explored = 0u;
                    tmp.has_kmap = 1u;
                    tmp.kmap_flag_base = kmap_base;
                    for (i = 0; i < 256u; i++) {
                        if (story_flag_raw(mem1, (uint32_t)kmap_base + i)) {
                            tmp.kmap_bits[i >> 3] |= (uint8_t)(1u << (i & 7u));
                            explored++;
                        }
                    }
                    tmp.kmap_cells_explored = explored;
                }
            }
            for (i = 0; i < SOA_CHEST_MAP_COUNT; i++) {
                if (k_chest_maps[i].map_id == map_id) {
                    uint8_t k, cnt = k_chest_maps[i].count;
                    uint8_t off = k_chest_maps[i].offset;
                    uint8_t opened = 0u;
                    tmp.area_chests_total = cnt;
                    for (k = 0; k < cnt; k++) {
                        uint32_t idx = k_chest_indices[off + k];
                        if (story_flag_raw(mem1, CHEST_FLAG0 + idx)) opened++;
                    }
                    tmp.area_chests_opened = opened;
                    break;
                }
                if (k_chest_maps[i].map_id > map_id) break;
            }
        }

        {
            uint32_t cmask = 0u;
            uint8_t ccount = 0u;
            for (i = 0; i < CREW_FLAGS; i++) {
                if (story_flag_raw(mem1, CREW_FLAG0 + i)) {
                    cmask |= (1u << i);
                    ccount++;
                }
            }
            tmp.crew_mask = cmask;
            tmp.crew_count = ccount;
        }
        for (i = 0; i < 8u; i++) {
            tmp.bounties[i] = gr8(mem1, SOA_STORY_VARS + BOUNTY_VAR0 + i);
        }
        tmp.bounties_claimed = gr8(mem1, SOA_STORY_VARS + BOUNTY_CLAIMED_VAR);

        party_bits = gr32(mem1, SOA_PARTY_MEMBERS);
        for (i = 0; i < 6u; i++) {
            uint32_t ch = SOA_PARTY_CHARACTER + 92u * i;
            tmp.party[i].hp = (int16_t)gr16(mem1, ch + 24u);
            tmp.party[i].hp_max = (int16_t)gr16(mem1, ch + 26u);
            tmp.party[i].mp = gr8(mem1, ch + 13u);
            tmp.party[i].mp_max = gr8(mem1, ch + 14u);
            tmp.party[i].level = gr8(mem1, ch + 11u);
            tmp.party[i].present = ((party_bits >> (1032u - 1024u + i)) & 1u) ? 1u : 0u;
        }
        for (i = 0; i < 4u; i++) {
            uint8_t ch = tmp.active_party[i];
            if (ch < 6u) tmp.party[ch].present = 1u;
        }

        if (tmp.scene == SCENE_BATTLE) {
            uint32_t ctx = gr32(mem1, SOA_BATTLE_CONTEXT);
            tmp.battle_phase = gr32(mem1, SOA_BATTLE_PHASE);
            tmp.battle_round = gr8(mem1, SOA_BATTLE_ROUND);
            tmp.order_cursor = gr8(mem1, SOA_BATTLE_ORDER_CURSOR);
            tmp.acting_slot = gr8(mem1, SOA_BATTLE_ACTING);
            if (guest_ok(ctx, 16u)) {
                tmp.battle_valid = 1u;
                tmp.sp_max = (int16_t)gr16(mem1, ctx + 6u);
                tmp.sp_cur = (int16_t)gr16(mem1, ctx + 8u);
                tmp.sp_rem = (int16_t)gr16(mem1, ctx + 10u);
            }
            for (i = 0; i < 12u; i++) {
                uint32_t actor = gr32(mem1, SOA_BATTLE_ACTORS + 4u * i);
                tmp.turn_order[i] = (int8_t)gr8(mem1, SOA_BATTLE_TURN_ORDER + i);
                tmp.actors[i].id = (int16_t)gr16(mem1, SOA_BATTLE_ACTOR_IDS + 2u * i);
                if (guest_ok(actor, 276u)) {
                    uint32_t k;
                    uint32_t st = gr32(mem1, actor + 28u);
                    int32_t hp = (int32_t)gr32(mem1, actor + 20u);
                    tmp.actors[i].present = 1u;
                    tmp.actors[i].hp = hp;
                    tmp.actors[i].hp_max = (int32_t)gr32(mem1, actor + 24u);
                    tmp.actors[i].status = st;
                    tmp.actors[i].weapon_element = gr8(mem1, actor + 256u);
                    tmp.actors[i].mp = gr8(mem1, actor + 254u);
                    tmp.actors[i].alive = ((st & 0x2100u) == 0u && hp > 0) ? 1u : 0u;
                    for (k = 0; k < 6u; k++) {
                        tmp.actors[i].elem_mult[k] = (int16_t)gr16(mem1, actor + 40u + 2u * k);
                    }
                    if (i < 4u && tmp.active_party[i] < 6u) {
                        uint8_t ch = tmp.active_party[i];
                        tmp.actors[i].mp_max = tmp.party[ch].mp_max;
                        tmp.party[ch].stone = tmp.actors[i].weapon_element;
                    }
                }
            }
        }

        if (tmp.scene == SCENE_FIELD && tmp.map_num >= 500u) {
            uint32_t sb = gr32(mem1, SOA_SHIP_BATTLE_STATE);
            tmp.ship_valid = 1u;
            tmp.ship_sp_max = (int16_t)gr16(mem1, SHIP_PARTY_BASE + 6u);
            tmp.ship_sp = (int16_t)gr16(mem1, SHIP_PARTY_BASE + 8u);
            tmp.ship_sp_regen = (int16_t)gr16(mem1, SHIP_PARTY_BASE + 12u);

            if (guest_ok(sb, 40u)) {
                uint32_t pship = gr32(mem1, sb + 32u);
                uint32_t eship = gr32(mem1, sb + 36u);
                if (guest_ok(pship, 28u)) {
                    tmp.ship_max_hp = (int32_t)gr32(mem1, pship + 20u);
                    tmp.ship_hp = (int32_t)gr32(mem1, pship + 24u);
                }
                if (guest_ok(eship, 28u)) {
                    tmp.enemy_ship_max_hp = (int32_t)gr32(mem1, eship + 20u);
                    tmp.enemy_ship_hp = (int32_t)gr32(mem1, eship + 24u);
                }
            }
            if (tmp.ship_max_hp <= 0) {
                /* Fallback via party ship battle struct and 0x80308EF8 slots */
                tmp.ship_max_hp = (int32_t)gr32(mem1, SHIP_PARTY_BASE + 0x238u + 0x14u);
                tmp.ship_hp = (int32_t)gr32(mem1, SHIP_PARTY_BASE + 0x238u + 0x18u);
                {
                    uint32_t pid = gr32(mem1, SHIP_PLAYER_ID);
                    uint32_t eid = gr32(mem1, SHIP_ENEMY_ID);
                    if (pid < 8u) {
                        uint32_t rec = SHIP_STATUS_BASE + pid * 20u;
                        int32_t hp = (int32_t)gr32(mem1, rec + 8u);
                        int32_t mx = (int32_t)gr32(mem1, rec + 12u);
                        if (mx > 0) {
                            tmp.ship_hp = hp;
                            tmp.ship_max_hp = mx;
                        }
                    }
                    if (eid < 8u && tmp.enemy_ship_max_hp <= 0) {
                        uint32_t rec = SHIP_STATUS_BASE + eid * 20u;
                        tmp.enemy_ship_hp = (int32_t)gr32(mem1, rec + 8u);
                        tmp.enemy_ship_max_hp = (int32_t)gr32(mem1, rec + 12u);
                    }
                }
            }

            {
                uint32_t act_phase = gr32(mem1, SHIP_ACTIVE_PHASE_ADDR);
                uint32_t phase_cnt = gr32(mem1, SHIP_PHASE_COUNT_ADDR);
                uint32_t torp_w = gr32(mem1, SHIP_TORP_WIDGET_ADDR);
                uint32_t ovl_w = gr32(mem1, SHIP_OVL_WIDGET_ADDR);
                uint32_t grid_w = gr32(mem1, SHIP_GRID_WIDGET_ADDR);
                uint32_t ovl_d = 0u;
                uint32_t grid_d = 0u;
                uint8_t pship_status = gr8(mem1, SHIP_PARTY_BASE + 0x238u + 0xFCu);

                if (phase_cnt > 4u) phase_cnt = 4u;
                tmp.ship_phase_count = (uint8_t)phase_cnt;
                tmp.ship_active_phase = (act_phase < 4u) ? (int8_t)act_phase : -1;
                tmp.ship_wheel_state = (int8_t)gr8(mem1, SHIP_WHEEL_STATE_ADDR + 0u);
                tmp.ship_wheel_slot = (int8_t)gr8(mem1, SHIP_WHEEL_STATE_ADDR + 2u);
                tmp.ship_sp_rem = (int16_t)gr16(mem1, SHIP_WHEEL_STATE_ADDR + 0x16u);
                tmp.ship_special_switch = gr8(mem1, SOA_STORY_VARS + 266u);
                tmp.ship_special_id = (int16_t)gr8(mem1, SOA_STORY_VARS + 268u);
                tmp.ship_crit_switch = gr8(mem1, SOA_STORY_VARS + 269u);

                if (guest_ok(torp_w, 0x28u)) {
                    uint32_t td = gr32(mem1, torp_w + 0x24u);
                    if (guest_ok(td, 0x60u)) {
                        int8_t rem = (int8_t)gr8(mem1, td + 0x5Du);
                        if (rem >= 0 && rem <= 6) tmp.ship_torpedo_turns = rem;
                    }
                }
                if (guest_ok(ovl_w, 0x28u)) {
                    uint32_t od = gr32(mem1, ovl_w + 0x24u);
                    if (guest_ok(od, 0x54u)) ovl_d = od;
                }
                if (guest_ok(grid_w, 0x28u)) {
                    uint32_t gd = gr32(mem1, grid_w + 0x24u);
                    if (guest_ok(gd, 0xB0u)) {
                        grid_d = gd;
                        if (tmp.ship_active_phase < 0) {
                            int8_t cur = (int8_t)gr8(mem1, grid_d + 0xADu);
                            if (cur >= 0 && cur < 4) tmp.ship_active_phase = cur;
                        }
                    }
                }

                for (i = 0; i < 4u; i++) {
                    uint32_t cbase = SHIP_PARTY_BASE + 0x1C6u + 0x1Cu * i;
                    uint32_t qbase = SHIP_QUEUE_ADDR + 5u * i;
                    tmp.ship_crew[i].char_id = (int8_t)gr8(mem1, cbase + 0x0Bu);
                    tmp.ship_crew[i].level = gr8(mem1, cbase + 0x0Cu);
                    tmp.ship_crew[i].mp_max = gr8(mem1, cbase + 0x0Du);
                    tmp.ship_crew[i].mp = gr8(mem1, cbase + 0x0Eu);
                    tmp.ship_crew[i].cmd_type = (int8_t)gr8(mem1, qbase + 0u);
                    tmp.ship_crew[i].cmd_slot = (int8_t)gr8(mem1, qbase + 2u);
                    tmp.ship_crew[i].cmd_param = (int8_t)gr8(mem1, qbase + 3u);
                    tmp.ship_crew[i].cmd_charge = (int8_t)gr8(mem1, qbase + 4u);
                }

                for (i = 0; i < 5u; i++) {
                    uint32_t wbase = SHIP_PARTY_BASE + 0x298u + 0x22u * i;
                    int16_t wid = (int16_t)gr16(mem1, wbase + 0x12u);
                    if (wid > 0) {
                        uint8_t cost = gr8(mem1, wbase + 0x1Fu);
                        uint8_t bonus = (pship_status == 3u) ? gr8(mem1, wbase + 0x20u) : 0u;
                        uint16_t total_cost = (uint16_t)cost + (uint16_t)bonus;
                        int8_t sub = (int8_t)gr8(mem1, wbase + 0x14u);
                        int has_sp = (tmp.ship_sp >= (int16_t)total_cost) ? 1 : 0;
                        uint32_t k;
                        tmp.ship_weapons[i].item_id = wid;
                        tmp.ship_weapons[i].sub_type = sub;
                        tmp.ship_weapons[i].element = (int8_t)gr8(mem1, wbase + 0x15u);
                        tmp.ship_weapons[i].atk = (int16_t)gr16(mem1, wbase + 0x16u);
                        tmp.ship_weapons[i].hit = (int16_t)gr16(mem1, wbase + 0x1Au);
                        tmp.ship_weapons[i].sp_cost = (uint8_t)(total_cost > 255u ? 255u : total_cost);
                        for (k = 0; k < 17u; k++) {
                            uint8_t ch = gr8(mem1, wbase + k);
                            tmp.ship_weapons[i].name[k] = (char)ch;
                            if (ch == 0u) break;
                        }
                        tmp.ship_weapons[i].name[17] = '\0';
                        if (sub == 3) {
                            if (tmp.ship_special_switch == 1u &&
                                ((int32_t)i == (int32_t)tmp.ship_special_id || has_sp)) {
                                tmp.ship_weapons[i].ready = 2u;
                            } else if (has_sp && tmp.ship_crit_switch != 0u) {
                                tmp.ship_weapons[i].ready = 2u;
                            } else {
                                tmp.ship_weapons[i].ready = (uint8_t)has_sp;
                            }
                        } else {
                            tmp.ship_weapons[i].ready = (uint8_t)has_sp;
                        }
                    }
                }

                for (i = 0; i < 4u; i++) {
                    uint8_t danger = 0u;
                    uint8_t cf = 0u;
                    uint32_t r;

                    if (guest_ok(sb, 0xAB4u)) {
                        uint32_t prec = sb + 62u * i;
                        uint32_t pres = sb + 0x124u + 0x90u * i;
                        uint32_t eres = sb + 0x5A4u + 0x90u * i;
                        int16_t raw_danger = (int16_t)gr16(mem1, prec + 0x30u);
                        int16_t fs = (int16_t)gr16(mem1, prec + 0x2Cu);
                        int16_t outc = (int16_t)gr16(mem1, prec + 0x2Eu);
                        uint8_t p_mask = gr8(mem1, prec + 0x50u);
                        uint8_t e_mask = gr8(mem1, prec + 0x68u);

                        if (raw_danger == 1) danger = 1u;
                        else if (raw_danger >= 2) danger = 2u;

                        tmp.ship_phases[i].first_strike = (fs >= 0 && fs <= 1) ? (int8_t)fs : -1;
                        tmp.ship_phases[i].outcome = (int8_t)outc;
                        tmp.ship_phases[i].player_cmd_type = (int8_t)gr8(mem1, prec + 0x3Au);
                        tmp.ship_phases[i].player_sub_mode = (int8_t)gr8(mem1, prec + 0x3Fu);
                        tmp.ship_phases[i].player_sub_id = (int16_t)gr16(mem1, prec + 0x40u);
                        tmp.ship_phases[i].enemy_cmd_type = (int8_t)gr8(mem1, prec + 0x52u);
                        tmp.ship_phases[i].enemy_sub_mode = (int8_t)gr8(mem1, prec + 0x57u);
                        tmp.ship_phases[i].enemy_sub_id = (int16_t)gr16(mem1, prec + 0x58u);
                        tmp.ship_phases[i].player_sp_delta = (int16_t)gr16(mem1, pres + 2u);
                        tmp.ship_phases[i].enemy_sp_delta = (int16_t)gr16(mem1, eres + 2u);
                        tmp.ship_phases[i].player_dmg = (int32_t)gr32(mem1, pres + 12u);
                        tmp.ship_phases[i].enemy_dmg = (int32_t)gr32(mem1, eres + 12u);

                        if (p_mask != 0u) cf |= 0x01u;
                        if (e_mask != 0u) cf |= 0x02u;
                        if (tmp.ship_phases[i].player_sub_mode == 3) cf |= 0x01u;
                        if (tmp.ship_phases[i].enemy_sub_mode == 3) cf |= 0x04u;
                    }

                    if (grid_d != 0u) {
                        for (r = 0; r < 4u; r++) {
                            int8_t cell = (int8_t)gr8(mem1, grid_d + 0x89u + 4u * i + r);
                            if (cell == 2) {
                                danger = 2u;
                                cf |= 0x04u;
                            } else if (cell == 0 && danger == 0u) {
                                danger = 1u;
                            }
                        }
                    }

                    if (ovl_d != 0u) {
                        if ((int8_t)gr8(mem1, ovl_d + 0x0Au + i) == 0) cf |= 0x01u;
                        if ((int8_t)gr8(mem1, ovl_d + 0x0Eu + i) == 0) cf |= 0x02u;
                    }

                    if ((int32_t)i == (int32_t)tmp.ship_active_phase) {
                        uint32_t k;
                        if (tmp.ship_crit_switch != 0u) cf |= 0x01u;
                        for (k = 0; k < 4u; k++) {
                            if ((int8_t)gr8(mem1, SHIP_ORDER_REC_ADDR + 0x10u + 16u * k + 7u) != 0)
                                cf |= 0x01u;
                            if ((int8_t)gr8(mem1, SHIP_ORDER_REC_ADDR + 0x90u + 0x10u + 16u * k + 7u) != 0)
                                cf |= 0x02u;
                        }
                    }

                    if (tmp.ship_crew[i].cmd_type == 4 && tmp.ship_crew[i].cmd_slot >= 0 &&
                        tmp.ship_crew[i].cmd_slot < 5 &&
                        tmp.ship_weapons[tmp.ship_crew[i].cmd_slot].sub_type == 3) {
                        cf |= 0x01u;
                    }
                    if (tmp.ship_torpedo_turns > 0 && tmp.ship_active_phase >= 0 &&
                        (int32_t)i == (int32_t)tmp.ship_active_phase + (int32_t)tmp.ship_torpedo_turns) {
                        cf |= 0x04u;
                    }

                    tmp.ship_phases[i].danger = danger;
                    tmp.ship_phases[i].crit_flags = cf;
                }
            }
        }
    }

    s = (uint32_t)plat_inc32(&g_seq); /* becomes odd while writing */
    plat_compiler_barrier();
    tmp.seq = s + 1u;
    g_snap = tmp;
    plat_compiler_barrier();
    plat_inc32(&g_seq); /* becomes even when stable */
}

int companion_read_snapshot(SoaCompanionSnapshot* out)
{
    int tries;
    if (!out) return 0;
    for (tries = 0; tries < 64; tries++) {
        int32_t s1 = plat_load32(&g_seq);
        if (s1 & 1) {
            plat_relax();
            continue;
        }
        memcpy(out, &g_snap, sizeof *out);
        plat_compiler_barrier();
        if (plat_load32(&g_seq) == s1) {
            out->seq = (uint32_t)s1;
            return out->magic == SOA_COMPANION_MAGIC ? 1 : 0;
        }
    }
    return 0;
}

/* ---- thread-safe command queue & safe-point drain ---------------------- */

int companion_enqueue_cmd(int32_t cmd, int32_t arg)
{
    int ok = 0;
    if (cmd <= SOA_COMP_CMD_NONE) return 0;
    plat_lock(&g_cmd_lock);
    if (g_ring_tail - g_ring_head < SOA_COMPANION_CMD_CAP) {
        uint32_t idx = g_ring_tail % SOA_COMPANION_CMD_CAP;
        g_ring[idx].cmd = cmd;
        g_ring[idx].arg = arg;
        g_ring_tail++;
        ok = 1;
    }
    plat_unlock(&g_cmd_lock);
    return ok;
}

size_t companion_pending_count(void)
{
    size_t n;
    plat_lock(&g_cmd_lock);
    n = (size_t)(g_ring_tail - g_ring_head);
    plat_unlock(&g_cmd_lock);
    return n;
}

static int valid_enc_rate(int32_t v)
{
    return v == -1 || v == 0 || v == 25 || v == 50 || v == 100;
}

static int8_t next_enc_rate(int8_t cur)
{
    if (cur == 0) return 25;
    if (cur == 25) return -1;
    if (cur == 50 || cur == -1) return 100;
    return 0;
}

static void apply_cmd(CpuState* s, const CompanionCmd* c, int locked, uint32_t scene)
{
    switch (c->cmd) {
    case SOA_COMP_CMD_TURBO_TOGGLE:
        tick_turbo_toggle();
        break;
    case SOA_COMP_CMD_MENU_TOGGLE:
        window_menu_toggle();
        break;
    case SOA_COMP_CMD_SAVENOW:
        if (!locked) savenow_request();
        break;
    case SOA_COMP_CMD_SET_ENCOUNTER:
        if (!locked && s && s->mem && valid_enc_rate(c->arg)) {
            mem_w8(s, SOA_ENCOUNTER_MULTIPLIER, (uint8_t)(int8_t)c->arg);
        }
        break;
    case SOA_COMP_CMD_CYCLE_ENCOUNTERS:
        if (!locked && s && s->mem) {
            int8_t cur = (int8_t)mem_r8(s, SOA_ENCOUNTER_MULTIPLIER);
            mem_w8(s, SOA_ENCOUNTER_MULTIPLIER, (uint8_t)next_enc_rate(cur));
        }
        break;
    case SOA_COMP_CMD_SWAP_STONE:
        if (!locked && s && s->mem && scene == SCENE_BATTLE) {
            uint32_t slot = (uint32_t)(c->arg >> 8) & 0xFFu;
            uint32_t stone = (uint32_t)c->arg & 0xFFu;
            if (slot < 4u && stone < 6u) {
                uint32_t actor = mem_r32(s, SOA_BATTLE_ACTORS + 4u * slot);
                if (guest_ok(actor, 276u)) {
                    mem_w8(s, actor + 256u, (uint8_t)stone);
                }
            }
        }
        break;
    default:
        break;
    }
}

static void companion_drain_safe_point(CpuState* s)
{
    CompanionCmd batch[SOA_COMPANION_CMD_CAP];
    uint32_t count = 0, i;
    int locked = 1;
    uint32_t scene = 0u;

    plat_lock(&g_cmd_lock);
    while (g_ring_head < g_ring_tail && count < SOA_COMPANION_CMD_CAP) {
        batch[count++] = g_ring[g_ring_head % SOA_COMPANION_CMD_CAP];
        g_ring_head++;
    }
    plat_unlock(&g_cmd_lock);

    if (!count) return;
    if (s && s->mem) {
        uint32_t fstate = gr32(s->mem, SOA_FIELD_STATE);
        scene = gr32(s->mem, SOA_SCENE);
        locked = compute_event_locked_raw(s->mem, scene, fstate, NULL, NULL);
    }
    for (i = 0; i < count; i++) apply_cmd(s, &batch[i], locked, scene);
}

void companion_reset(void)
{
    plat_lock(&g_cmd_lock);
    g_ring_head = 0u;
    g_ring_tail = 0u;
    plat_unlock(&g_cmd_lock);
    companion_update(NULL);
}

void companion_init(void)
{
    if (!g_init_done) {
        g_init_done = 1;
        tick_on_safe_point(companion_drain_safe_point);
    }
    companion_update(NULL);
}
