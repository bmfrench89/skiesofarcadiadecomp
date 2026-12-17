<!-- Static analysis from translated PPC C in gen/chunk_006.c, gen/chunk_007.c,
     and tables in extracted/sys/main.dol. Only directly observed addresses, offsets,
     and function behaviors are recorded below. -->

# K5 — Ship Battle 4×4 Tactical Grid, Timeline & Cannon Loadout

Ship battles run inside `SCENE_FIELD` (`6`) whenever `map_num >= 500` (`fn_8012A634`, [ship-worldmap.md](ship-worldmap.md)).
The tactical timeline, 4×4 planning grid, crew command wheel, and equipped ship cannon tables live in fixed `MEM1` globals and heap-allocated battle structs below.

---

## 1. Core Timeline & Ship Battle Globals (SDA `r13 = 0x8034E720`)

| Address | SDA Offset | Type | Meaning | Verified In |
|---|---|---|---|---|
| `0x80347278` | `r13 - 0x74A8` | `s32` | Battle outcome (`1` = win, `3` = loss) | `fn_8014419C` ([battle-system.md](battle-system.md)) |
| `0x8034727C` | `r13 - 0x74A4` | `u32` (`S*`) | Pointer to `0xAB4`-byte `SOA_SHIP_BATTLE_STATE` (`S`) | `fn_80143928`, `fn_80144CE4`, `fn_8015C4D8` |
| `0x8034729C` | `r13 - 0x7484` | `s32` | Enemy ship count (`fn_8015A888` loop bound) | `fn_8015A888` (`L_8015A9F8`) |
| `0x803472A4` | `r13 - 0x747C` | `u32` (`E*`) | Pointer to active array of `0x58`-byte (88 B) timeline entries | `fn_80143928`, `fn_8015C1E4`, `fn_8015C4D8` |
| `0x803472A8` | `r13 - 0x7478` | `u32` (`D*`) | Pointer to timeline timing descriptor (`+0x04..+0x18` frame thresholds) | `fn_8015AA18`, `fn_8015BB58` |
| `0x803472AC` | `r13 - 0x7474` | `u32` | Enemy ship ID / index | `fn_80159F28`, `fn_8015A36C`, `fn_8015A780` |
| `0x803472B0` | `r13 - 0x7470` | `u32` | Player ship ID / index | `fn_80159F28`, `fn_8015A36C`, `fn_8015A780` |
| `0x803472B4` | `r13 - 0x746C` | `s32` | Active playback phase index `p` (`0..3`) | `fn_8015A36C`, `fn_8015A780`, `fn_8015B358`, `fn_8015C1E4` |
| `0x803472D0` | `r13 - 0x7450` | `s32` | Active phase count (`0..4`) | `fn_8015C4D8` (`L_8015C5D4`), `fn_8012A634` |
| `0x80346F20` | `r13 - 0x7800` | `u32` | Torpedo countdown HUD widget pointer | `fn_8012D508` |
| `0x80346F38` | `r13 - 0x77E8` | `u32` | Timeline text / alert overlay widget pointer (`8` slots: 4 player + 4 enemy) | `fn_8012F75C`, `fn_8012F958`, `fn_8012FB10`, `fn_8012FE2C` |
| `0x80346F48` | `r13 - 0x77D8` | `u32` | 4×4 Tactical Forecast Grid widget pointer | `fn_80131598`..`fn_80131A04`, `fn_801321DC` |

---

## 2. Ship Battle State `S = *0x8034727C` (`0xAB4` Bytes)

### 2.1 Top-Level Fields & 62-Byte Per-Phase Records (`S + 62*p`, `p = 0..3`)

`fn_8015C4D8` copies up to `*0x803472D0` (up to `4`) `0x58`-byte timeline entries `E = (*0x803472A4) + 0x58*p` into `62`-byte (`0x3E`) phase records inside `S`:

| Offset in `S` | Type | Meaning | Verified In |
|---|---|---|---|
| `+0x00` | `s16` | Player phase flag/bitmask (`& ~1` cleared when player special cooldown reaches 0) | `fn_80144A7C`, `fn_80144CE4` |
| `+0x02` | `s16` | Enemy phase flag/bitmask (`& ~1` cleared when enemy special cooldown reaches 0) | `fn_80144A7C`, `fn_80144CE4` |
| `+0x04` | `s16` | Resolution pause/lock (`0` while resolving phases) | `fn_80144CE4` |
| `+0x20` | `u32` | Player ship runtime struct pointer (`0x803063F0 + 0x238`) | `fn_80143FA4`, `fn_80144400`, `companion.c` |
| `+0x24` | `u32` | Enemy ship runtime struct pointer | `fn_8015A888`, `companion.c` |
| `+0x28` | `s8` | Initial/base phase index offset | `fn_80144400`, `fn_80144680` |
| `+0x29` / `+0x2A` | `u8` | Phase reset flags (cleared to `0` at end of `fn_80144680`) | `fn_80144680` (`L_80144A38`) |
| `62*p + 0x2C` (`+44`) | `s16` | **First-strike side** (`1` = player acts first; else enemy acts first, set by `fn_80147CC8`) | `fn_80144CE4`, `fn_80143FA4`, `fn_801457C4` |
| `62*p + 0x2E` (`+46`) | `s16` | Phase outcome (`0` = ongoing, `1` = enemy sunk, `2` = player sunk) | `fn_8014419C`, `fn_8015C4D8` |
| `62*p + 0x30` (`+48`) | `s16` | **Danger / Tactical Condition Rating** from `table_802E6FFC[E + 0x1C]` (`0x802E6FFC = {0, 0, 0, 1, 0, 2}`) | `fn_8015C4D8` (`0x8015C544`) |
| `62*p + 0x32` (`+50`) | `s16` | Modifier `E + 0x24` | `fn_8015C4D8` |
| `62*p + 0x34` (`+52`) | `s16` | Modifier `E + 0x2C` | `fn_8015C4D8` |
| `62*p + 0x36` (`+54`) | `s16` | Modifier `E + 0x28` | `fn_8015C4D8` |
| `62*p + 0x38` (`+56`) | `s16` | Modifier `E + 0x30` | `fn_8015C4D8` |

### 2.2 Player & Enemy 24-Byte Phase Action Records (`S + 62*p + 0x3A` and `+0x52`)

`fn_80144400` populates the player record at `S + 62*p + 0x3A`; `fn_8015C4D8` / `fn_80143734` populate the enemy record at `S + 62*p + 0x52` (if `E + 0x48 != -1`):

| Player Off (`+0x3A`) | Enemy Off (`+0x52`) | Type | Meaning |
|---|---|---|---|
| `+0x3A` (`+0`) | `+0x52` (`+0`) | `s8` | Command / action category (`0..7`, see §2.3) |
| `+0x3B` (`+1`) | `+0x53` (`+1`) | `s8` | Sub-flag (cleared to `0` by `fn_80144400`) |
| `+0x3C` (`+2`) | `+0x54` (`+2`) | `s8` | Player: acting crew slot (`0..3`); Enemy: arm class `table_802E6F58[ship+0x10]` (`0..3`) |
| `+0x3D` (`+3`) | `+0x55` (`+3`) | `s8` | Crew member char ID (`SHIP_PARTY_BASE + 0x1C6` char index, or `B` table lookup at `0x8030B9FC`) |
| `+0x3F` (`+5`) | `+0x57` (`+5`) | `s8` | Player: weapon sub-type (`0` Main, `1` Secondary, `2` Torpedo, **`3` Special Cannon**); Enemy: `3` checked in `fn_8015B358` |
| `+0x40` (`+6`) | `+0x58` (`+6`) | `s16` | Weapon slot (`0..4`) / Crew or Item slot (`s8(cmd+2)`); Enemy: `E + 0x4C` |
| `+0x42` (`+8`) | `+0x5A` (`+8`) | `s8` | Target / repeat selector (`cmd + 4`); Enemy: `E + 0x54` |
| `+0x43` (`+9`) | `+0x5B` (`+9`) | `s8` | Effect / element / arm ID (`0x6B` damage, spell `+0x11`, etc.) |
| `+0x46` (`+12`) | `+0x5E` (`+12`) | `s16` | Sub-ID: Spell ID / Item ID / Crew ID (`E + 0x50` for enemy) |
| `+0x48` (`+14`) | `+0x60` (`+14`) | `s16` | Runtime flags (`0x02` = Guard / 0.5× damage set by `fn_801439E0`, `fn_80144CE4`) |
| `+0x4E` (`+20`) | `+0x66` (`+20`) | `s16` | Secondary effect element / mode |
| `+0x50` (`+22`) | `+0x68` (`+22`) | `u8` | Broken-arm / window highlight bitmask (`bits 0..3 -> 0x200/0x400/0x080/0x020` in `fn_8015A780`) |
| `+0x51` (`+23`) | `+0x69` (`+23`) | `u8` | Resolved-turn side flag written by `fn_80144CE4` |

### 2.3 Action Category Enum (`0..7`, `0x802E5D90` / `0x802E5D70` / `0x802E7070`)

Verified identically across `fn_80144400` (`0x802E5D90`), `fn_80143928` (`0x802E5D70`), `fn_80159D48`, and `fn_8015ADCC` (`0x802E7070`):

| Value | Category | Data Table / Resolution Evidence |
|---|---|---|
| `-1` (`0xFF`) | Empty / Unset | Cleared by `fn_80141610` (`L_8014171C`); mapped to index `8` in `fn_80159D48` |
| `0` | None / Idle | `0x8014466C` (no-op); `fn_80143928` (`L_80143A7C`) |
| `1` | **Ship Item** | `0x801445A0` reads `SHIP_PARTY_BASE + 0x14E`, looks up `0x802D8A2C + (id - 480)*0x24` (`fn_80159D48`) |
| `2` | **Crew Special** | `0x801445E0` reads `SHIP_PARTY_BASE + 0x00E`, looks up `0x802C7C34 + (id - 240)*0x24` (`fn_80159D48`) |
| `3` | **Guard / Evade** | `fn_80143928` (`L_801439E0`) sets `+0x0E |= 2`; `fn_80146BF4` halves incoming damage |
| `4` | **Cannon / Weapon** | `0x80144544` reads `(S+0x20)` equipped weapon slot `0..4` (`*0x22`), `fn_80159D48` reads weapon name at `SHIP_PARTY_BASE + 0x298 + 0x22*slot` |
| `5` | **Magic** | `0x8014456C` / `fn_80159D48` look up `0x802C4BF0 + id*0x30` |
| `6` | **Wait / Escape / Orders** | `0x80144664`; `fn_80159D48` indexes `0x802E6F58 + 0x98` (`"Awaiting Orders"`, `"Target Lost"`, `"Assessing Damage"`) |
| `7` | **Enemy Arm / Special** | `0x80144624` / `fn_80159D48` look up `0x802D8E64 + id*0x24` |
| `8` | Critical-window override | Written into `0x80306E38` entry `+0x00` by `fn_8015C1E4` when `entry+0x07 != 0` and `B[269] = 1` |

### 2.4 144-Byte Result Blocks (`S + 0x124 + 0x90*p`, `S + 0x5A4 + 0x90*p`) & `0x80306E38`

- **Player result block (`p = 0..3`)**: `S + 0x124 + 0x90*p` (`S + 292 + 144*p`)
- **Enemy result block (`p = 0..3`)**: `S + 0x5A4 + 0x90*p` (`S + 1444 + 144*p`)
- **Active acting-order copy (`S + 0xA24`)**: copied by `fn_8015C1E4` into **`0x80306E38`** (player `0x90` B) and **`0x80306EC8`** (`0x80306E38 + 0x90`, enemy `0x90` B):
  - `+0x00` (`s16`): count of 16-byte attack records (`0..8`)
  - `+0x02` (`s16`): **SP delta / remaining SP** (`fn_80143FA4` subtracts weapon SP cost at `+0x126`; `fn_80143928` subtracts spell SP; `fn_8015B358` checks `> 0`)
  - `+0x04` (`s32`): enemy-side or alt SP/status (`fn_8015A36C` reads `+0x5AC`)
  - `+0x08` (`s32`): total heal amount
  - `+0x0C` (`s32`): **total damage** (`fn_80159F28` negates `+0x0C` at `0x80306E38` to update damage/bar display)
  - `+0x10 + 16*k`: 16-byte attack records (`+0x00` `s8` action type, `+0x07` `s8` **critical / special trigger flag**, `+0x08` `s16` sub-ID, `+0x0C` `s32` value)

---

## 3. Party Ship Block `0x803063F0` (`fn_80135598`) & Command Wheel (`0x80306738`, `0x80308EA4`)

### 3.1 `0x803063F0` Party Ship Block

| Offset | Address | Type | Meaning | Verified In |
|---|---|---|---|---|
| `+0x06` | `0x803063F6` | `s16` | Ship Max SP | `companion.c`, `fn_80141610` |
| `+0x08` | `0x803063F8` | `s16` | Ship Current SP | `companion.c`, `fn_80141610:L_801418F0` |
| `+0x0C` | `0x803063FC` | `s16` | Ship SP Regen | `companion.c` |
| `+0x14E` | `0x8030653E` | `30 × 4 B` | Ship item inventory / torpedo turn structs (`+0x00` `s16` ID) | `fn_80143928`, `fn_80144400` (`L_801445A0`) |
| `+0x1C6` | `0x803065B6` | `4 × 0x1C` (28 B) | **4 Crew Slots**: `+0x0B` (`s8`) char ID (`< 0` empty), `+0x0C` (`u8`) level, `+0x0D` (`u8`) Max MP, `+0x0E` (`u8`) Cur MP | `fn_80141610`, `fn_80143928` |
| `+0x238` | `0x80306628` | Ship Obj | Player Ship Runtime Object: `+0x14` Max HP, `+0x18` Cur HP, `+0xFC` status (`== 3` enables weapon `+0x20` bonus SP cost in `fn_80141610`) | `fn_80141610`, `companion.c` |
| **`+0x298`** | `0x80306688` | **`5 × 0x22` (34 B)** | **5 Equipped Ship Weapon Slots** (populated by `fn_80134D1C` from `0x802D7E4C + (id - 400)*0x24`) | `fn_80134D1C`, `fn_80141610`, `fn_80144400`, `fn_80159D48`, `fn_8021A5F0..A6E8` |

### 3.2 Equipped Ship Weapon Struct (`0x803063F0 + 0x298 + 0x22*slot`, 34 Bytes)

| Offset | Type | Meaning | Verified In |
|---|---|---|---|
| `+0x00..+0x10` | `char[17]` | NUL-terminated ASCII weapon name (read directly by HUD in `fn_80159D48`) | `fn_80134D1C`, `fn_80159D48` (`0x80159DE0`) |
| `+0x12` | `s16` | **Weapon Item ID** (`-1` (`0xFFFF`) when empty; **`0x1AE` (430) = Harpoon Cannon**, **`0x1AF` (431) = MoonStone Cannon**) | `0x802D7E4C` table, `fn_80134D1C` |
| `+0x14` | `s8` | **Sub-type**: `0` = Main Cannon, `1` = Secondary Cannon, `2` = Torpedo, **`3` = Special Cannon**, `-1` = empty | `fn_80134D1C`, `fn_80143FA4`, `fn_8015B358` |
| `+0x15` | `s8` | **Element** (`0..5` elements, `6` = None, `-1` = empty) | `fn_80134D1C`, `fn_80144400` (`L_80144544`) |
| `+0x16` | `s16` | **ATK** (`fn_8021A6E8`, e.g., Harpoon base 350, MoonStone base 800, scaled by gunner trait) | `fn_8021A6E8`, `0x802D7E4C` |
| `+0x1A` | `s16` | **Hit%** (`fn_8021A620`; `-1` for Special Cannons `sub == 3`) | `fn_8021A620`, `0x802D7E4C` |
| `+0x1E` | `u8` | Torpedo turns / secondary param (`fn_8021A608`, from DOL `+0x18`) | `fn_8021A608`, `fn_80144400` (`+0x14`) |
| `+0x1F` | `u8` | **SP Cost** (`fn_8021A5F0`, from DOL `+0x19`; Harpoon `15`, MoonStone `20`) | `fn_80141610:30109`, `fn_8021A5F0` |
| `+0x20` | `u8` | Conditional bonus SP cost (added when ship `+0xFC == 3`) | `fn_80141610:30111` |

### 3.3 Command Input Wheel (`0x80306738`) & Queued 4-Turn Choices (`0x80308EA4`)

- **`0x80306738`** (Command Wheel State, `fn_80141610`, jump table `0x802E5D08` with 17 states `0..16`):
  - `+0x00` (`s8`): wheel state (`0..16`)
  - `+0x01` (`s8`): sub-state
  - `+0x02` (`s8`): **active crew/turn slot cursor (`0..3`)**
  - `+0x16` (`s16`): **remaining SP preview** (`ship_sp - queued_sp_cost`, clamped `>= 0` in `fn_80141610:L_801418F0`)
- **`0x80308E90 + 0x14 = 0x80308EA4`** (`4 × 5` bytes, `fn_80141610` & `fn_80144400`):
  - Slot `i` (`0..3`) at `0x80308EA4 + 5*i`:
    - `+0x00` (`s8`): action category (`-1` unset, `0..7` per §2.3)
    - `+0x01` (`s8`): crew slot (`0..3`)
    - `+0x02` (`s8`): weapon slot (`0..4`) / item index / crew choice index
    - `+0x03` (`s8`): spell / target / sub-param
    - `+0x04` (`s8`): repeat / charge count (`+1` multiplied by SP cost in `fn_80141610:30121`)

---

## 4. Special Cannon Switch `B[266]` & Top-Screen Tactical HUD Widgets

### 4.1 `fn_8015B358` & Script Flags `B[265..269]` (`0x80310A1C + 0x109..0x10D`)

In `fn_8015B358` (`gen/chunk_007.c:94580–94851`):
- Reads active phase `p = *0x803472B4` (`S + 62*p`).
- Checks if the acting side (`player` or `enemy`) has action type `4` (Cannon) AND sub-mode (`+0x3F` / `+0x57`) `== 3` (**Special Cannon**):
  - Writes `B[268]` (`0x80310B28`, `u8` via `stb`) = `(uint8_t)*(s16)(+0x40 / +0x58)` (player weapon slot `0..4` or enemy special sub-ID).
  - Sets **`B[266]` (`0x80310B26`)** = **`1`** (player firing Special Cannon, e.g. Harpoon / MoonStone Cannon) or **`3`** (enemy firing special).
- Mode `5` (Magic) similarly sets `B[265]` (`0x80310B25`) = `2` (player) or `4` (enemy) and writes spell ID into `B[271]` / `B[272]` (`fn_8015ADCC`), while `fn_8015C1E4` sets **`B[269]` (`0x80310B29`) = `1`** when an acting-order `0x80306E38` entry triggers `+0x07 != 0` (critical/special window).

### 4.2 Top-Screen Tactical Grid & Overlay Widgets

1. **4×4 Tactical Forecast Grid (`0x80346F48 -> +0x24`, `grid`)**:
   - `+0x02` (`u8`): phase visibility/count; `+0x03` (`u8`): active row/turn (`fn_801315EC`).
   - `+0x04` (`f32`): pulsing alpha parameter used when cell state is `0`.
   - `+0x09 + 16*turn + 4*col` (`s8`): cell icon index `0..24` (`-1` empty; `fn_80131630`, `fn_80131658`, `fn_80131A04`).
   - **`+0x89 + 4*turn + col` (`s8`)**: **cell danger/highlight code** (`fn_8013160C`, `fn_80131658`, `fn_80131A04`):
     - `-1`: empty / uncolored
     - `0`: **`0xB4808040`** pulsing caution/amber highlight
     - `1`: **`0x28808040`** safe/teal-green highlight
     - `2`: **`0xB4404080`** crimson danger (also written across future turns `1..torp_turns` by `fn_8013FC80` at line `25191`)
     - `>= 3`: mode `2` fallback
   - `+0xA9..+0xAC` (`u8[4]`): 4-column summary markers (`fn_801315A8`).
   - `+0xAD` (`s8`): active turn cursor highlight (`fn_80131598`, compared in `fn_80131820`).

2. **8-Slot Timeline Text & `C!` Alert Overlay (`0x80346F38 -> +0x24`, `ovl`)**:
   - Slots `0..3` are player turns (drawn at `x = 3..8`, `y = 0x1A5 - 32*row` by `fn_8012F958`/`fn_8012FE2C`), `4..7` are enemy turns (`x = 0x1AC..0x1B1`).
   - `+0x02..+0x09` (`u8[8]`): per-slot visible (`fn_8012F6F8`).
   - `+0x0A..+0x11` (`s8[8]`): **alert/badge mode** (`fn_8012F6E0`, drawn by `fn_8012FB10`):
     - `-1`: none
     - `0`: sprite **`0x25`** (critical / opportunity `C!` badge, driven by `fn_8015983C` → `fn_80159948` checking `0x80306E38` `+0x07`)
     - `1`: sprite **`0x26`** (alternate alert badge)
     - `2`: red numeric/damage text **`0xFFE62020`**
     - `4`: green numeric/heal text **`0xFF21FA20`**
   - `+0x14..+0x30` (`s32[8]`): numeric values (`fn_8012F6C4`).
   - `+0x34..+0x50` (`u32[8]`): string pointers built by `fn_80159D48` (`fn_8012F710`).

3. **Wing / Arm Status Widgets (`0x80306DB8[0..7]`)**:
   - `+0x04` (`u16`): arm highlight bitmask (`0x400 / 0x200 / 0x080 / 0x020`, driven from `S+62*p+0x50` / `+0x68` by `fn_8015A780` and `fn_80145CA4`).
   - `+0x12` (`s16`): texture index into `0x802E6F00` (`0 = ts001010`, `1 = ts001033`, `2 = ts001020`, `3 = ts001026`, `4 = ts001027`; set to `1/3/4/5` by `fn_80159F28` / `fn_8015A36C` / `fn_8015A888`).

4. **Torpedo Countdown HUD (`0x80346F20 -> +0x24`)**:
   - `+0x5C` (`s8`): initial torpedo flight duration (`turns`); `+0x5D` (`s8`): remaining turns `0..6` (dispatched via `0x802E5A50` in `fn_8012D508`, selecting sprites `0x14..0x19` and `0x2D..0x32`).
