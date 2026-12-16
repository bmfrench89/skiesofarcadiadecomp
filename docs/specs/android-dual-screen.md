# Android Dual-Screen Companion (portability L12i)

*Written 2026-12-16 for [PLAN-NEXT.md](../PLAN-NEXT.md) `D-48`, extending [android.md](android.md) (`L12c`–`L12g`).*

## 1. Goal

Give dual-screen Android handhelds (starting with the **AYN Thor**) a native, context-aware secondary companion dashboard on the bottom display (`Screen-2`) running in-process alongside `SoaActivity` on the top display. The companion renders live overworld, dungeon, character battle, ship battle, and custom-content (`savext`) telemetry and provides 1-tap touch controls without ever stealing gamepad focus from Display 0 or firing `SDL_EVENT_WINDOW_FOCUS_LOST`.

---

## 2. Hardware Target

Verified via `adb` audit of the connected **AYN Thor** (`9fbfa2d1`):

| Property | Value |
|---|---|
| **SoC / ABI** | `QCS8550` (Snapdragon 8 Gen 2), `arm64-v8a`, 4 KB page size |
| **OS Floor** | Android 13 (API 33, matching [android.md](android.md) `minSdk 33`) |
| **Top Display (`displayId = 0`, `"Built-in Screen"`)** | `1920x1080` (16:9), 369 dpi, 60/120 Hz -> runs `SoaActivity` (`SDL_Window`) |
| **Bottom Display (`displayId = 4`, `"Screen-2"`)** | `TYPE_INTERNAL`, `FLAG_PRESENTATION`, `1240x1080` (`~31:27`, `538x444 dp`), 369 dpi, 120/60 Hz (`55px` system inset unless immersive flags are applied) |

---

## 3. Architecture (GAFT Best-Practice Pattern)

### 3.1 Single-APK In-Process `Presentation`
- `SoaCompanionPresentation extends android.app.Presentation` runs inside the same APK process as `SoaActivity` (`android/`), avoiding cross-process IPC, local sockets, and duplicate state serialization.
- **Display Discovery & Filtering**: Queried via `DisplayManager.getDisplays(DisplayManager.DISPLAY_CATEGORY_PRESENTATION)`, filtered to internal secondary screens (`Display.getType() == Display.TYPE_INTERNAL` or display name `"Screen-2"`, skipping external HDMI/TV displays unless explicitly opted in).
- **Hot-Plug & Blanking Lifecycle**: A `DisplayManager.DisplayListener` (`onDisplayAdded`, `onDisplayChanged`, `onDisplayRemoved`) attaches or detaches `SoaCompanionPresentation`, gated on `Display.getState() == Display.STATE_ON` so the presentation tears down or suspends cleanly when the Thor's Top-Only blanking turns `Screen-2` off.

### 3.2 Zero Focus Stealing
- `SoaCompanionPresentation`'s window sets:
  - `WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE`
  - `WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL`
  - `WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN`
- An immersive `WindowInsetsController` hides system status/navigation bars on `Screen-2` so the layout reclaims the `55px` system inset and fills the full `1240x1080` (`538x444 dp`) canvas.
- Because the presentation window is non-focusable and non-modal, taps on the bottom screen never pull D-pad/gamepad focus away from `SoaActivity` on Display 0 and never emit `SDL_EVENT_WINDOW_FOCUS_LOST`.

### 3.3 Cutscene / Event-Lock Auto-Dim
- The runtime computes an `event_locked` gate every snapshot tick whenever any of the following hold:
  - `story_flag(1087)` (`0x80310BC0` bit 31) is set;
  - `SOA_SCRIPT_ENTRY_BUSY` (`0x8030E714`) == `1`;
  - `SOA_FIELD_STATE != 8`.
- When `event_locked != 0`, the bottom-screen Touch Deck dims visually and suppresses unsafe state-mutating actions (Save Anywhere, Encounter Rate changes, Moon Stone swaps, and battle boost toggles). Both the UI layer and the C runtime command drain enforce this gate.

### 3.4 Zero-IPC Lock-Free Bridge (`runtime/companion.c`)
- **Snapshot Producer (`on_frame_end`, ~15–30 Hz)**: `runtime/companion.c` (portable C17, compiled into `libsoa_runtime.so` and unit-testable on desktop/CI) packs guest RAM and mod state into a fixed-size, versioned `SoaCompanionSnapshot` struct at `on_frame_end`, throttled to ~15–30 Hz to stay negligible on CPU and battery.
- **Direct `ByteBuffer` Transport**: `runtime/android.c` exposes the backing memory of `SoaCompanionSnapshot` (or double-buffered snapshot slots with a generation sequence counter) to `SoaActivity` via JNI `NewDirectByteBuffer`. `SoaCompanionPresentation` reads directly from the `ByteBuffer` on its UI refresh cadence with zero heap allocations per frame.
- **Touch Command Ring (`on_safe_point`)**: Bottom-screen taps call a lightweight JNI entry point that appends a fixed-size `SoaCompanionCmd` into a lock-free SPSC ring buffer inside `runtime/companion.c`. The guest thread drains pending commands at `on_safe_point`.

---

## 4. Context-Aware Bottom-Screen Modes (`1240x1080`, ~31:27)

The bottom screen uses a fixed three-band layout tuned for `538x444 dp`:
1. **Top Band — Persistent Status Header**: Current mode/location badge, Gold, Party HP/MP/SP strip, active mod/boost summary, and Cutscene/Event-Lock status indicator.
2. **Center Band — Context Panel**: Automatically tracks the active game mode (`Scene`, `SOA_SKY_MODE`, `map`), with a manual tab toggle for the **Expansion Log**.
3. **Bottom Band — Persistent Touch Deck**: 1-tap host actions, dimmed whenever `event_locked != 0`.

### 4.1 Sky / Overworld Mode (`Scene == 6 && SOA_SKY_MODE == 1`)
- **Discovery & Island Radar**: `B[51]` discovery count, vanilla discovery flags `2900..2987`, plus mod-claimed custom islands and discoveries surfaced via `savext`.
- **12x14 World Visited Grid**: Live tile-reveal map driven by flags `1312..1479`.
- **Story Synopsis**: Current chapter/objective index from `B[2..6]`.
- **Cham / Abirik / Cupil Tracker**: Live counts/progress from `0x8030BB22..24`.
- **Crew & Bounties**: Recruited crew flags `1039..1082` and bounty status from `B[100..108]`.

### 4.2 Dungeon / Field Mode (`Scene == 6 && SOA_SKY_MODE == 0 && map < 500`)
- **16x16 `kmap` Exploration Grid**: Live fog-of-war map read from `0x80310B3C` (`flagmap` base), highlighting visited cells and current sector.
- **Area Treasure Chest Counter**: Opened vs. total chests from flags `2048..2166` plus mod-claimed custom dungeon chest flags via `savext`.
- **Party Quick Strip**: Live HP, MP, and equipped Weapon Moon Stone colors per party slot.
- **Encounter Rate Slider**: Direct control over `0x8030B7AD` (`0x`, `0.5x`, `1x`, `2x`).

### 4.3 Character / Boss Battle Mode (`Scene == 7`)
- **Live Turn-Order Timeline**: Ordered actor sequence from `0x803092F4` with active selection cursor `0x80347335`.
- **Spirit Gauge**: Current/max/per-turn Spirit from `*0x80347390 + 6/8/10`.
- **Enemy & Boss Tactical Scanner (`0x80309DE4[4..11]`)**:
  - Exact HP / Max HP bars (`+20/+24`);
  - 6-color Moon Stone resistance matrix (`+40..51`: Green, Red, Purple, Blue, Yellow, Silver);
  - Active buffs and ailments bitfield (`+28`).
- **Tactical Toggles**: Tap-to-swap Party Weapon Moon Stone color and battle boost toggles.

### 4.4 Ship Battle Mode (`Scene == 6 && map >= 500`)
- **Ship Hull & SP Comparison**: Player and enemy hull/SP read from `*0x8034727C`, `0x80308EF8`, and `0x803063F0`.
- **Equipped Cannons**: Active cannon slots (`+0x298`) plus Harpoon / MoonStone readiness.
- **4-Phase Round Forecast**: Phase-by-phase action preview from `S + 62*p` and `S + 292/1444`.
- **Phase-2 Hook (`K5`)**: Reserved fields in `SoaCompanionSnapshot` for the 88-byte `*0x803472A8` C-icon, danger-color, and torpedo timeline fields, enabled once `K5` mapping completes.

### 4.5 Persistent Touch Deck & Expansion Log
- **Persistent Touch Deck** (always reachable at the bottom edge):
  - **Turbo**: `tick_turbo_toggle()`
  - **Save Anywhere**: `savenow_request()` (gated by `!event_locked`)
  - **Encounter Toggle**: cycles/sets `0x8030B7AD` (gated by `!event_locked`)
  - **Port / Mod Menu**: `window_menu_toggle()`
- **Expansion Log** (accessible via header pill or custom-content tab):
  - Tracks custom islands discovered, custom dungeon completion flags, and custom boss bounties persisted through `savext`.

---

## 5. Telemetry Contract (`SoaCompanionSnapshot`)

Fixed-size, little-endian POD struct (`#pragma pack(push, 1)` / explicit padding, static-asserted size) shared between C17 and Kotlin/Java via direct `ByteBuffer`:

| Field Group | Key Fields | Source / Notes |
|---|---|---|
| **Header** | `magic` (`0x534F4143`), `abi_version` (`1`), `seq` (seqlock counter: odd while writing, even when stable), `struct_bytes`, `frame_counter` | Written atomically around pack in `runtime/companion.c` |
| **Mode & Gate** | `scene`, `sky_mode`, `map_id`, `event_locked`, `story_flag_1087`, `script_entry_busy`, `field_state`, `turbo_active`, `menu_open` | `Scene`, `SOA_SKY_MODE`, `map`, `0x80310BC0` bit 31, `0x8030E714`, `SOA_FIELD_STATE` |
| **Party & Economy** | `gold`, `party_hp[4]`, `party_max_hp[4]`, `party_mp[4]`, `party_max_mp[4]`, `party_stone[4]`, `encounter_rate_mode` | `0x8030B7AD` + party structs |
| **Sky / Overworld** | `discovery_count`, `discovery_bits[16]` (`2900..2987` + custom), `visited_grid[24]` (`12x14` bitset, `1312..1479`), `story_b[5]` (`B[2..6]`), `cham_abirik_cupil[3]` (`0x8030BB22..24`), `crew_bits[8]` (`1039..1082`), `bounty_b[9]` (`B[100..108]`) | `B[51]`, flag arrays, `savext` |
| **Dungeon / Field** | `kmap_grid[256]` (`16x16` from `0x80310B3C`), `chest_opened`, `chest_total`, `custom_chest_opened`, `custom_chest_total` | `flagmap` base, `2048..2166`, `savext` |
| **Battle (`Scene == 7`)** | `turn_order[16]`, `turn_cursor`, `spirit_cur`, `spirit_max`, `spirit_regen`, `enemies[8]` (`valid`, `hp`, `max_hp`, `status_bits`, `resists[6]`) | `0x803092F4`, `0x80347335`, `*0x80347390 + 6/8/10`, `0x80309DE4[4..11]` (`+20/+24/+28/+40..51`) |
| **Ship Battle** | `ship_hp`, `ship_max_hp`, `enemy_ship_hp`, `enemy_ship_max_hp`, `ship_sp`, `cannons[8]`, `harpoon_ready`, `moonstone_ready`, `phase_forecast[4]`, `k5_valid`, `k5_phase2_reserved[88]` | `*0x8034727C`, `0x80308EF8`, `0x803063F0`, `+0x298`, `S + 62*p`, `S + 292/1444`, `*0x803472A8` (`K5`) |
| **Expansion (`savext`)** | `custom_islands_found`, `custom_islands_total`, `custom_dungeons_cleared`, `custom_dungeons_total`, `custom_bounties_cleared`, `custom_bounties_total`, `custom_flags[32]` | Read from runtime `savext` registry |

To guarantee tear-free reads without blocking the guest thread, Java checks `seq` before and after copying/reading fields from the direct `ByteBuffer` (retrying if `seq` is odd or changed during the read).

---

## 6. Touch Command Queue (`SoaCompanionCmd`)

Commands from `Screen-2` are enqueued into a fixed-capacity (e.g., 32-entry) SPSC ring buffer in `runtime/companion.c` and drained on the guest thread at `on_safe_point`:

| Opcode | Payload | Runtime Action | Event-Lock Gated |
|---|---|---|---|
| `SOA_COMP_CMD_TURBO_TOGGLE` | none | `tick_turbo_toggle()` | No (always allowed) |
| `SOA_COMP_CMD_MENU_TOGGLE` | none | `window_menu_toggle()` | No (always allowed) |
| `SOA_COMP_CMD_SAVENOW` | none | `savenow_request()` | Yes (dropped if `event_locked`) |
| `SOA_COMP_CMD_SET_ENCOUNTER` | `rate_code` (`0`=`0x`, `1`=`0.5x`, `2`=`1x`, `3`=`2x`) | Writes `0x8030B7AD` | Yes (dropped if `event_locked`) |
| `SOA_COMP_CMD_SWAP_STONE` | `party_slot`, `stone_color` | Updates party weapon Moon Stone | Yes (dropped if `event_locked` or invalid state) |
| `SOA_COMP_CMD_BOOST_TOGGLE` | `boost_id` | Toggles registered battle boost | Yes (dropped if `event_locked`) |

Re-checking `event_locked` at `on_safe_point` prevents race conditions when a tap lands in the frame a cutscene begins.

---

## 7. Phased Slices (`L12i-1`..`L12i-3`)

| Slice | Scope & Files | Done Criteria |
|---|---|---|
| **L12i-1: Telemetry Snapshot, Command Queue & JNI Bridge** | `runtime/companion.c`, `runtime/companion.h`, `runtime/android.c`, `SoaActivity.java`, `proguard-rules.pro`, unit tests (`tools/tests/`) | `companion.c` compiles cleanly on Windows, Linux, and Android NDK; C/Python tests verify fixed `SoaCompanionSnapshot` layout, seqlock stability, `SoaCompanionCmd` ring buffer enqueue/drain, and `event_locked` rejection; `test_android_jni.py` and `python tools/guard.py` pass |
| **L12i-2: `SoaCompanionPresentation`, Touch Deck & Sky/Dungeon Modes** | `SoaCompanionPresentation.java`, `SoaActivity.java`, `android/app/src/main/res/`, `runtime/companion.c` | On AYN Thor (`9fbfa2d1`), `Presentation` attaches only to internal `Screen-2` (`1240x1080`, `TYPE_INTERNAL`), applies `FLAG_NOT_FOCUSABLE \| FLAG_NOT_TOUCH_MODAL \| FLAG_LAYOUT_IN_SCREEN` + immersive `WindowInsetsController` (reclaiming the `55px` inset), respects `STATE_ON` blanking, never fires `SDL_EVENT_WINDOW_FOCUS_LOST` on bottom taps, renders Status Header + Sky/Overworld Mode + Dungeon `kmap` Mode + Touch Deck + `savext` Expansion Log, and auto-dims on cutscene/event lock |
| **L12i-3: Battle & Ship Battle Modes + `K5` Phase-2 Hook** | `SoaCompanionPresentation.java`, `runtime/companion.c` | Character/Boss Battle Mode renders live Turn-Order Timeline, Spirit Gauge, 8-slot Enemy Tactical Scanner (HP, 6-color Moon Stone matrix, buffs/ailments), and tap-to-swap Moon Stone; Ship Battle Mode renders Hull/SP, Cannons, 4-Phase Forecast, and enables `K5` Phase-2 C-icon/danger-color/torpedo timeline fields once `*0x803472A8` is mapped; Display 0 frame pacing stays unaffected on Thor |
