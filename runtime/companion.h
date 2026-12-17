/*
 * Dual-screen companion telemetry & safe-point command queue (L12i-1).
 *
 * Portable C17 module compiled into the runtime on all targets (Windows, Linux,
 * Android libsoa_runtime.so). Packs a fixed-size, versioned, little-endian
 * snapshot from big-endian guest MEM1 at frame end (strictly read-only on MEM1
 * so replay hashes and determinism are unaffected) and drains touch commands
 * from a lock-free SPSC/locked ring buffer at the main-loop safe point.
 */
#ifndef SOA_COMPANION_H
#define SOA_COMPANION_H

#include <stddef.h>
#include <stdint.h>

#define SOA_COMPANION_MAGIC      0x534F4143u /* 'SOAC' */
#define SOA_COMPANION_ABI        3u
#define SOA_COMPANION_CMD_CAP    32u
#define SOA_COMPANION_CLAIMS_MAX 12u

enum {
    SOA_COMP_CMD_NONE = 0,
    SOA_COMP_CMD_TURBO_TOGGLE = 1,
    SOA_COMP_CMD_SET_ENCOUNTER = 2,   /* arg: 0, 25, 50, 100, or -1 */
    SOA_COMP_CMD_CYCLE_ENCOUNTERS = 3,
    SOA_COMP_CMD_SAVENOW = 4,
    SOA_COMP_CMD_MENU_TOGGLE = 5,
    SOA_COMP_CMD_SWAP_STONE = 6       /* arg: (party_slot << 8) | (stone & 0xFF) */
};

typedef struct {
    int16_t  hp;
    int16_t  hp_max;
    uint8_t  mp;
    uint8_t  mp_max;
    uint8_t  level;
    uint8_t  stone;   /* 0..5 in battle if valid, 0xFF otherwise */
    uint8_t  present; /* non-zero if in active/joined party */
    uint8_t  pad[3];
} SoaCompanionPartyMember;

typedef struct {
    uint8_t  present;        /* actor pointer valid in guest RAM */
    uint8_t  alive;          /* present && !(status & 0x2100) && hp > 0 */
    uint8_t  weapon_element; /* actor+256 */
    uint8_t  mp;             /* actor+254 (party slots) */
    int16_t  id;             /* 0x80309DCC[slot] */
    uint8_t  mp_max;         /* party char+14 for slots 0..3 */
    uint8_t  pad_a;
    int32_t  hp;             /* actor+20 */
    int32_t  hp_max;         /* actor+24 */
    uint32_t status;         /* actor+28 */
    int16_t  elem_mult[6];   /* actor+40..51: Green, Red, Purple, Blue, Yellow, Silver */
} SoaCompanionActor;

typedef struct {
    char     mod_id[16];     /* NUL-terminated short mod id */
    char     claim_name[24]; /* NUL-terminated claim name */
    uint16_t flag_id;        /* assigned story flag (24576..27327) */
    uint8_t  state;          /* 0 or 1 from story_flag(flag_id) */
    uint8_t  pad;
} SoaCompanionModClaim;

typedef struct {
    uint8_t  danger;          /* 0=Safe, 1=Caution, 2=Danger (S+62*p+0x30 / grid+0x89) */
    uint8_t  crit_flags;      /* bit0=player C!, bit1=enemy C!, bit2=torp/special telegraph */
    int8_t   first_strike;    /* 1=player first, 0=enemy first, -1=unknown (S+62*p+0x2C) */
    int8_t   outcome;         /* 0=ongoing, 1=enemy sunk, 2=player sunk (S+62*p+0x2E) */
    int8_t   player_cmd_type; /* 0..7 action category, -1 unset (S+62*p+0x3A) */
    int8_t   player_sub_mode; /* 0=Main, 1=Sec, 2=Torp, 3=Special, -1 unset (S+62*p+0x3F) */
    int8_t   enemy_cmd_type;  /* 0..7 enemy category, -1 unset (S+62*p+0x52) */
    int8_t   enemy_sub_mode;  /* 3=Special, -1 unset (S+62*p+0x57) */
    int16_t  player_sub_id;   /* weapon slot / spell / item id (S+62*p+0x40) */
    int16_t  enemy_sub_id;    /* enemy sub-id (S+62*p+0x58) */
    int16_t  player_sp_delta; /* S + 0x124 + 0x90*p + 2 */
    int16_t  enemy_sp_delta;  /* S + 0x5A4 + 0x90*p + 2 */
    int32_t  player_dmg;      /* S + 0x124 + 0x90*p + 12 */
    int32_t  enemy_dmg;       /* S + 0x5A4 + 0x90*p + 12 */
} SoaCompanionShipPhase;

typedef struct {
    int8_t   char_id;         /* 0..5 character ID, -1 empty (0x803063F0+0x1C6+0x1C*i+0x0B) */
    uint8_t  level;           /* +0x0C */
    uint8_t  mp;              /* +0x0E */
    uint8_t  mp_max;          /* +0x0D */
    int8_t   cmd_type;        /* 0..7 queued action type, -1 unset (0x80308EA4+5*i+0) */
    int8_t   cmd_slot;        /* weapon/item/crew slot (0x80308EA4+5*i+2) */
    int8_t   cmd_param;       /* spell/target param (0x80308EA4+5*i+3) */
    int8_t   cmd_charge;      /* repeat/charge count (0x80308EA4+5*i+4) */
} SoaCompanionShipCrewCmd;

typedef struct {
    int16_t  item_id;         /* +0x12 (-1 empty, 0x1AE Harpoon, 0x1AF MoonStone) */
    int16_t  atk;             /* +0x16 */
    int16_t  hit;             /* +0x1A (-1 for Special Cannons) */
    int8_t   sub_type;        /* +0x14: 0=Main, 1=Sec, 2=Torp, 3=Special, -1=empty */
    int8_t   element;         /* +0x15: 0..5, 6=None, -1=empty */
    uint8_t  sp_cost;         /* +0x1F (plus +0x20 when ship+0xFC == 3) */
    uint8_t  ready;           /* 0=locked/no SP, 1=ready, 2=special armed/ready */
    char     name[18];        /* NUL-terminated ASCII name from +0x00..+0x10 */
} SoaCompanionShipWeapon;

typedef struct {
    /* Header (24 bytes, +0..+23) */
    uint32_t magic;
    uint32_t abi_version;
    uint32_t seq;            /* seqlock: odd while writing, even when stable */
    uint32_t struct_bytes;
    uint32_t frame_counter;
    uint32_t mod_count;

    /* Mode & Event Gate (32 bytes, +24..+55) */
    uint32_t scene;          /* 0x803475CC (6 field, 7 battle) */
    uint32_t field_state;    /* 0x80311AEC (8 running) */
    uint32_t map_num;        /* 0x80311AC0 */
    uint32_t sky_mode;       /* 0x80347464 (1 sky/world) */
    uint8_t  map_letter;     /* 0x80311AC8 */
    uint8_t  event_locked;   /* 1 if flag(1087) || script_busy || (scene == 6 && field_state != 8) */
    uint8_t  turbo_active;
    uint8_t  menu_open;
    int8_t   encounter_mult; /* s8(0x8030B7AD): -1 default, 0 off, 25 0.5x, 50 1x, 100 2x */
    uint8_t  story_flag_1087;
    uint8_t  script_busy;
    uint8_t  active_party[4]; /* 0x8030BB1C[0..3] */
    uint8_t  chams;           /* 0x8030BB24 */
    uint8_t  abirik_chams;    /* 0x8030BB23 */
    uint8_t  cupil_form;      /* 0x8030BB22 */
    uint8_t  discoveries;     /* B[51] at 0x80310A4F */
    uint8_t  pad0;

    /* Economy & Counters (20 bytes, +56..+75) */
    int32_t  gold;           /* 0x8030BB40 */
    uint32_t rating;         /* 0x8030BB3C */
    uint16_t chests_opened;  /* popcount of story flags 2048..2166 */
    uint16_t chests_total;   /* 119 */
    uint16_t claims_count;   /* mod_claims_count() */
    uint8_t  story_b[5];     /* B[2..6] at 0x80310A1E..22 */
    uint8_t  pad1;

    /* Party Summary (72 bytes, +76..+147) */
    SoaCompanionPartyMember party[6];

    /* World & Dungeon Exploration (56 bytes, +148..+203) */
    uint8_t  world_visited_bits[24]; /* flags 1312..1479 (12x14 grid, 168 bits) */
    uint8_t  kmap_bits[32];          /* 256-bit (16x16) flagmap window at 0x80310B3C */

    /* Character / Boss Battle (Scene == 7) (+204..+615) */
    uint32_t battle_phase;   /* 0x8034733C */
    uint8_t  battle_round;   /* 0x80347340 */
    uint8_t  order_cursor;   /* 0x80347335 */
    uint8_t  acting_slot;    /* 0x80347334 */
    uint8_t  battle_valid;   /* 1 when scene == 7 and battle context pointer is valid */
    int16_t  sp_cur;         /* ctx+8 */
    int16_t  sp_rem;         /* ctx+10 */
    int16_t  sp_max;         /* ctx+6 */
    int8_t   turn_order[12]; /* 0x803092F4[0..11] */
    uint8_t  pad2[2];
    SoaCompanionActor actors[12];

    /* Ship Battle (Scene == 6 && map_num >= 500) (24 bytes, +616..+639) */
    int32_t  ship_hp;
    int32_t  ship_max_hp;
    int32_t  enemy_ship_hp;
    int32_t  enemy_ship_max_hp;
    int16_t  ship_sp;        /* 0x803063F0 + 8 */
    int16_t  ship_sp_max;    /* 0x803063F0 + 6 */
    int16_t  ship_sp_regen;  /* 0x803063F0 + 12 */
    uint8_t  ship_valid;     /* 1 when scene == 6 && map_num >= 500 */
    uint8_t  pad3;

    /* L12i-2 Dungeon kmap, Per-Room Chests, Crew & Bounties (24 bytes, +640..+663) */
    uint16_t kmap_flag_base;
    uint16_t kmap_cells_explored;
    uint8_t  has_kmap;
    uint8_t  area_chests_opened;
    uint8_t  area_chests_total;
    uint8_t  pad4;
    uint32_t crew_mask;           /* bits 0..21 from story_flag(1039 + i) */
    uint8_t  crew_count;          /* 0..22 */
    uint8_t  bounties_claimed;    /* B[108] at 0x80310A88 */
    uint8_t  bounties[8];         /* B[100..107] at 0x80310A80..87 (0..3) */
    uint8_t  active_claims_count; /* 0..12 populated mod_claims */
    uint8_t  pad5;

    /* L12i-2 Custom Mod Quest Claims (528 bytes, +664..+1191) */
    SoaCompanionModClaim mod_claims[SOA_COMPANION_CLAIMS_MAX];

    /* L12i-3 Ship Battle 4x4 Tactical Grid, Crew Commands & Cannon Loadout (280 bytes, +1192..+1471) */
    SoaCompanionShipPhase   ship_phases[4];
    SoaCompanionShipCrewCmd ship_crew[4];
    SoaCompanionShipWeapon  ship_weapons[5];
    int16_t  ship_sp_rem;         /* 0x80306738 + 0x16 */
    int16_t  ship_special_id;     /* B[268] at 0x80310B28 */
    int8_t   ship_active_phase;   /* 0..3 from 0x803472B4 (-1 if inactive) */
    uint8_t  ship_phase_count;    /* 0..4 from 0x803472D0 */
    int8_t   ship_wheel_state;    /* 0..16 from 0x80306738 + 0 */
    int8_t   ship_wheel_slot;     /* 0..3 from 0x80306738 + 2 */
    uint8_t  ship_special_switch; /* B[266] at 0x80310B26 (0=locked, 1=player, 3=enemy) */
    int8_t   ship_torpedo_turns;  /* 0..6 from 0x80346F20->+0x24->+0x5D (-1 none) */
    uint8_t  ship_crit_switch;    /* B[269] at 0x80310B29 */
    uint8_t  pad6;
} SoaCompanionSnapshot;

#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
_Static_assert(sizeof(SoaCompanionPartyMember) == 12, "SoaCompanionPartyMember must be 12 bytes");
_Static_assert(sizeof(SoaCompanionActor) == 32, "SoaCompanionActor must be 32 bytes");
_Static_assert(sizeof(SoaCompanionModClaim) == 44, "SoaCompanionModClaim must be 44 bytes");
_Static_assert(sizeof(SoaCompanionShipPhase) == 24, "SoaCompanionShipPhase must be 24 bytes");
_Static_assert(sizeof(SoaCompanionShipCrewCmd) == 8, "SoaCompanionShipCrewCmd must be 8 bytes");
_Static_assert(sizeof(SoaCompanionShipWeapon) == 28, "SoaCompanionShipWeapon must be 28 bytes");
_Static_assert(sizeof(SoaCompanionSnapshot) == 1472, "SoaCompanionSnapshot must be 1472 bytes");
#endif

void companion_init(void);
void companion_reset(void);
void companion_update(const uint8_t* mem1);
int companion_read_snapshot(SoaCompanionSnapshot* out);
int companion_enqueue_cmd(int32_t cmd, int32_t arg);
size_t companion_pending_count(void);

#endif
