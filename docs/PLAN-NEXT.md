<!-- Written 2026-09-25 by the planning session, read-only, at main 24d9235, and reviewed the same day at
main 012164a: a consistency check across this file and the four specs and against the repository, whose
fixes the specs' review logs list. Between the two, C5a (750cef0), P6b (79c9ad8), manifest 2's second
follow-up (b1199b3) and T0c (012164a) landed. Committed as dc0cc98; then updated at 1a09d4a after P1a
(090eea6) and the A5/B3 edits (1a09d4a) landed. Path in the repository: docs/PLAN-NEXT.md, the name docs/specs/now.md gives
it. It sequences four reviewed specs -- specs/comfort-pack.md, specs/disc-layer.md, specs/portability.md
and specs/gpu-backend.md, each revised after two reviews -- with the slices the committed plans already
hold, and with the implementation session's input of 2026-09-25 (it stopped at 574c683) and its facts
from later that day. Nothing here was run. [V] = read at a commit, file:line or in a FINDINGS entry named
here; [I] = inferred. Sizes are evenings: hours / a day / several days / week-plus / months. Rebuild
cost: none / --link / one retranslation. Owner marks a place where the owner must look, play or decide.
Record what a slice's run shows in docs/FINDINGS.md, and mark it done in the document that specifies it
and in this file's tables, in the same commit. -->

# What is next: the order after the pivot

**For the owner.** This page is the one place that says what happens next and in what order. The
other plans keep the details of each piece; this one only sequences them. On 2026-09-25 you asked for
a pivot and told the implementation session to go with the planning session's best recommendation. This
is that recommendation: finish the renderer step then in progress, then the comfort mods, then running
from your own disc, then groundwork for other platforms, then a decision on a GPU renderer, with 60 fps
interpolation after the comfort mods. D-1 asks you to confirm it. That renderer step is finished: at 574c683 the heaviest field
scene measured runs at the game's own 30 fps with every frame drawn, on a quiet machine [V, HANDOFF,
FINDINGS "Copy images", "Neighbour fences"]. The rest of the CPU renderer's speed work waits for the GPU
decision; 60 fps does not.

In order, with honest sizes [I, sums of the specs' own slice sizes]:

1. **The comfort pack** (about 4 weeks of evenings: 3.5 for the comfort slices,
   [specs/comfort-pack.md](specs/comfort-pack.md) §5, plus the gap fillers): fewer or no random
   battles, dialogue that advances itself, rumble, fullscreen, gamepad shortcuts, a clock that survives
   sleep, a double-click start, Dolphin saves, couch co-op, picture options, battle turbo.
2. **The picture right, then 60 fps** (3 to 4 weeks): fix a missing effect, probably character
   shadows, that the port has never drawn (C5). Its first check, C5a, ran at the start of step 1 and
   confirmed the cause (750cef0): the port draws the game's recorded draw lists at the wrong moment.
   Then 60 images a second by interpolation, first headless, then in a window.
3. **Your own disc, one copy** (about 1 week, plus the first 1.42 GB back during step 1): run straight
   from your own ISO, with a wrong disc refused by name.
4. **Portability groundwork** (2 to 3 weeks): a second compiler, CI on Linux and ARM, the render queue
   proved correct on any processor, and a Wine answer for the Steam Deck. The part that only matters
   once the port leaves Windows (M4b) waits until after the GPU decision.
5. **The GPU experiment and your decision** (3 to 4 weeks): an offline GPU renderer judged against
   the CPU one by a checker that is proven able to fail, and then your choice.

That is **about three to four months of evenings to the GPU decision**. If that answer matters sooner,
the experiment can follow step 2 directly (D-10 below).

**You are needed for these, batched into as few sittings as possible (section C8):**
- **One decision sitting now,** about 30 to 45 minutes of reading and answering. The main questions:
  which handheld you have and what refresh rate you play at, whether Android is a real goal, and whether
  `soa.exe` may hold your copy of the game's executable. Every other question has a default that
  applies if you say nothing (section D6).
- **Two play sessions on the handheld during step 1,** each about an hour. Several things already built
  are waiting for these checks (H8's presenter, M5's settings file).
- **In step 2,** a 20-minute look at re-captured frames, and a 30-minute windowed session at 60 fps.
- **The gate:** four side-by-side pictures and one decision.

**Two things to know before you start.** Your owner sessions use the same machine the implementation
session runs the game on, so nothing automated runs while you play. And the implementation session
cannot measure speed while you use the machine for anything heavy.

---

## 0. The owner's goal and answers of 2026-09-30: this section overrides the order below

**The owner's updated direction of 2026-12-15 (D-48), superseding D-46's Android/play-path freeze:**
1. **Native PC + Android parity resumes** alongside mod work: physical **AYN Thor** bring-up, `L12f` (SDL3/Android Vulkan), `L12g` (Android mods), and **`L12i` (AYN Thor Dual-Screen Companion)**, specified in [specs/android-dual-screen.md](specs/android-dual-screen.md) (`L12i-1`..`L12i-3`). *Phase 4 (`2026-12-16`):* `L12i-2` landed (`runtime/companion_maps.h` with `122` multi-floor `kmap` entries across `89` maps and `49` chest rooms, `22`-member Crew Roster, `8`-slot Bounty Board, and `12`-slot Expansion Quest checklist via `mod_query_claims`). *Wave 5 (`2026-12-17`):* `K5` & `L12i-3` landed (`docs/research/k5-ship-timeline.md`, `SoaCompanionSnapshot` ABI v3 at `1,472` B, and Display `4` Airship Tactical Bridge Dashboard with `4x4` danger/crit/torpedo forecast matrix & 5-slot cannon arsenal), plus the Linux Xvfb CI fix (`20` header-checked `gxv_*`/`gxr_*`/`menu_*` stubs in `tools/tests/test_window_sdl.py`).
2. **Cross-Platform Custom Content Expansion track** runs in parallel for new islands, dungeons, and bosses: `X4` cap lifts, dynamic map warp, `I7` deltas, `T2+` content claims (`savext`), `T4` `.sct` assembler, `T5` `.evp`/`.enp` compiler, a vertical-slice content pack, and `T8` geometry pipeline. *Phase 4 (`2026-12-16`):* `T8` (`tools/mld.py` `build`/`inject-mesh` for `.mesh.json`/`.obj`/`.mtl`/`.gltf` -> vertex-colored `NJCM` `0x2A` + `POF0` + `GRND`, plus `content_build.py` `mld_build`) and the 3D `sky-sanctum` upgrade (8-part crystal spire `fldIsland 499` across 16 `a099a..q.mld` phases + from-scratch chamber `360c` "Aether Pinnacle", `41` virtual FST files) landed and passed live on AYN Thor (`9fbfa2d1`). *Wave 5 (`2026-12-17`):* `T8b` `.GVR` texture & boss nameplate compiler (`tools/gvr.py` + UV-textured `NJTL`/`NJCM` `0x08`/`0x41`/`0x42` & `replace_texture` in `tools/mld.py` & `content_build.py`) and `sky-sanctum` UV/multi-boss upgrade (UV-textured `360c`, `"AETHER WARDEN"` & `"ASTRAL SOVEREIGN"` battle HUD nameplates + emblem portraits, and **Event Battle `251`** "Astral Sovereign & 4 Elemental Prism Cores" exercising `X4` with 5 distinct enemy IDs simultaneously + `astral_trial_cleared` 5th claimed flag) landed and passed live on AYN Thor (`9fbfa2d1`).
3. **Repository guardrails hold unchanged:** `tools/guard.py` zero game data in the tree or APK, and strict MIT clean-room separation from GPL-3.0 `SkiesOfArcadiaLegends-Recomp` (notes read freely, no code copied).

**The owner's earlier answer of 2026-10-27 (D-46), kept below for the mod platform foundation:**
Another recompilation (github.com/ogdanimal/SkiesOfArcadiaLegends-Recomp, GPL-3.0, one developer, started
2026-10-12) already ships betas for Windows, Linux, macOS and Android with widescreen (21:9 too, the HUD
at the edges), 60 fps, save states and data romhacks, and cannot run mods that change the game's code.
The owner plays the game there. This repository is the mod platform:
1. **Milestone 3** (PLAN-GAMEPLAY-MODS §E), its difficulty presets and boosts first: a spec for R3 and R4,
   then R4 (EXP, gold and magic EXP, Spirit, escape, no knock-outs), then R3 (Easy, Hard, Nightmare); then
   the rest of milestone 3, the research items (K2, K7, K8, K11) where a slice needs one, and a way for mods
   to draw (R5, P7). *R3 and R4 built 2026-10-27* (`docs/specs/battle-mods.md`,
   FINDINGS "Battle mods"): `mods/battle-boosts` and `mods/difficulty`, each off until set; the owner's
   Hard through one dungeon is R3's Done left. *The drawing built the same night as M20*
   (`docs/specs/mod-overlay.md`, FINDINGS "M20"): `draw_rect` and `draw_text`, over the picture on every
   presenter and never in the frames the checks hash; `examples/mods/battle-hp` draws each enemy's HP in a
   corner. *R5 built on it the same night* (`docs/specs/battle-info.md`, FINDINGS "Battle information"): `mods/battle-info`,
   each enemy's HP, the turn order and a battle log, each off until set; the bars over each enemy wait on
   where the game puts it on the screen, and names on gameplay Q5. *K11 done statically the same night*
   (FINDINGS "K11"): P7b's part line keys on the highest story flag set below 580; its one peek is planned,
   not run. Next: P7 (with K7), then T3 + K8, T5, R6 and K2.
2. **The play path in maintenance:** defects fixed with their checks, no new features (2026-10-27: the
   distribution review's two Setup defects, FINDINGS "Setup's two defects"). Dropped: widescreen
   (M10, M14, V9b; WS0's first look is kept as a record, FINDINGS "WS0, first look"), 60 fps polish (session
   D, H18, Android's 60 Hz request), and the Android play path beyond keeping it building (L12's Done on
   the Thor, L12e-h wait for a reason a mod gives them).
3. **The other port's notes may be read, its code never copied** (GPL-3.0 into this MIT project).
4. **The decompilation, the owner's D-47 the same night:** the same developer's matching decompilation
   (github.com/ogdanimal/SkiesOfArcadiaLegends-Decomp) is CC0, so it may come here: import its function names (1,185
   named against this repository's 321) and its research notes, credited; keep decompiling only what a mod
   must change (D-39); give matched code back to it if this side's ever grows. A decompilation never takes
   the disc's place: the game's data stays the player's own. Its SDK and MusyX files came from other
   projects under their own licences, checked before any is taken. *Imported 2026-10-27:* 839 names and
   the 17 notes, in `docs/research/ogdanimal-decomp/` (FINDINGS "D-47").
What follows below is the record of the play-everywhere order it replaces.

**The goal, in the owner's words:** "I want to be able to play it on any Windows or Android device."
The machine every session runs on, and the owner's handheld, is a **ROG Ally X** (Z1 Extreme, 7-inch
1920×1080 120 Hz FreeSync screen); the desktop display it docks to is the 3440×1440 85 Hz ultrawide.
The owner answered four questions, with the research behind them summarised in the session that asked:

| Question | Answer | Rows it settles |
|---|---|---|
| Where Android ranks | **The picture fix first (C5b, C5c), then the Android path (the portability core and the GPU spike), then 60 fps and the disc layer** | D-1 (amended), D-10, D-17 |
| Which Android devices | **Flagship phones and Android handhelds: Snapdragon 8 Gen 2 or newer.** Mid-range phones are out of scope | D-16; A2's reopen conditions do not grow a mid-range target |
| Third-party libraries | **Vulkan, SDL3 and a build-time shader compiler are allowed** | D-18, G2 (SDL3: yes); SPEC §1-2's no-dependency line is amended |
| What "any Windows device" covers | **Intel and AMD x86-64 PCs and handhelds, and the Steam Deck (Proton).** Not Windows on ARM, not very old or 2-core PCs | D-16, D-21 (keep today's floor), L1 (Proton) rises in value |

**What follows from the answers** [I, the session's reading; each is re-checked when its slice starts]:
- **G1 can no longer default to C.** Android flagships cannot hold 30 fps in heavy scenes on the CPU
  renderer (estimated 15-30 fps from benchmark ratios, port-performance.md), and the Steam Deck's 4-core
  Zen 2 is estimated at 12-17 fps in the heaviest field scene. So the gate becomes: do the spike's
  results justify A (Vulkan)? If they do not, Android is not playable, and the owner hears that plainly.
- **M4b is no longer "after the gate".** L6, L7 and L9 were deferred because they "pay only once a
  non-Windows build is a goal" (C4); it is one now.
- **The new order** [I]: C5b; C5c (owner look C, a first bless; both done 2026-10-01); then M4a (L2, L4b, L8, L3b, L1) and
  M4b (L7, L9, L6), then M5 (V0-V4b and the gate), then V5+ and the Android shell (L12, on SDL3). M2's
  60 fps half (H17a, H17b, H18) and M3 follow. Two consequences to resolve when their slices start:
  - **V2 assumed H17a had landed:** H17a adds `DrawCmd.efb` and its `claim_slot` routing, and V2 moves
    them into `gxr_cmd.h` (gpu-backend.md §6). With H17a later, V2 adds that field and routing itself.
  - **A phone needs the game's files on it:** M3's I1 (run from one ISO) and the store (G5, whose
    default "build the store when Android or the Deck is firm" now triggers) come before L12, not after.
- **After L7, the owner's answers of 2026-10-02:**
  - **L6, then M5.** L9 waits until I1 and I3 have landed in `mod.c`, `settings.c` and `hle.c`, as its
    spec asks. M5 does not need L9, and until L10 only the Linux CI leg runs L9's code.
  - **B5: CORE-MATH's `exp2f`/`log2f`, vendored under MIT, if MSVC builds them cleanly;** a
    hand-written pair otherwise.
  - **L6's `config/libm.tsv` may be pinned once the exhaustive comparison agrees.** Its commit quotes
    how many inputs the 50-digit reference arbitrated. A replay hash that moves still goes to the owner.
- **Before M5, the owner's answers of 2026-10-02:** **D-19, yes:** a GPU picture judged by a
  tolerance, with the CPU renderer kept as the pinned reference and the fallback. **D-20, yes:**
  about three to four weeks of evenings on V0-V4b before the gate. D-17 and D-18 were already
  settled by the table above (Android firm; Vulkan headers and a shader compiler may be fetched).
- **At the gate, the owner's answers of 2026-10-03:**
  - **The look:** the five side-by-sides in `build/gpuspike/review/` (the field pair that fails by
    design, a battle, a ship battle, the mask effect, the chained battle transition) judged right.
  - **G1: A, Vulkan.** V5 onward. H15d and H16 stay deferred: no target was named on which the CPU
    renderer, kept as reference and fallback, is too slow (A3's second condition).
  - **V0's level-of-detail blind spot:** closed by an exact check early in V5 (`loddiff`,
    specs/gpu-backend.md V5), not by a threshold change.
  - **D-26: 2× and 3×, 16:9, and 21:9 for the ultrawide.** V8 and V9 are wanted. 21:9 is in no spec
    yet: M10's anamorphic factor and V9's wide EFB are to follow the display's aspect, sized when M10
    starts.
  - **D-27: the GPU build first,** then the Android path; gameplay milestone 2 waits.
  - **G3, distribution: "What's the easiest for users. Do more research on this is needed and go with
    the best path forward for all users."** The research is
    [research/distribution.md](research/distribution.md), and the path chosen on that instruction:
    - **Windows and the Deck: a prebuilt runtime that builds the game on the player's machine from
      their own disc** (download, run, pick the disc, wait minutes once). The download holds no
      translated or decompiled game code.
    - **Android: a runtime-only APK that loads the game library built that way on a PC.** Building
      on the phone itself comes later, and only if it matters.
    - **Not prebuilt full binaries,** which most similar projects ship: on 2026-09-11 SNK took down a
      static recompilation's release archives. SPEC §2 rule 2 stands; rule 5 now says what a
      release may hold.
    - **When:** specified after V7 and built before L12, whose APK needs it. Until then players
      build from source. Two questions return before the first public release: registering the APK
      under the owner's ID, and signing the runtime.
    - **Specified 2026-10-04** in [specs/distribution.md](specs/distribution.md), as R1 to R5:
      - R1, `soa.exe` built by a fetched llvm-mingw with no Microsoft compiler, which may go
        early as a gap filler (**done** 2026-10-04, FINDINGS "R1");
      - R2, one command from disc image to install folder (**done** 2026-10-04, FINDINGS "R2");
      - R3, the package and a release workflow that drafts it (**done** 2026-10-04, FINDINGS "R3");
      - R4, the setup window (**built** 2026-10-04, FINDINGS "R4"; the owner's run on the Ally X
        is to come);
      - R5, Android's runtime-only APK, recorded for L12.
      Its Q-D1 (the bundled compiler) is asked before R1 starts.
- **The owner's answers of 2026-10-04:**
  - **Q-D1, the bundled compiler: yes.** llvm-mingw may be fetched at a pinned release into
    `vendor/`, never installed. Distribution R1 may start (specs/distribution.md).
  - **V9 is split.** V9a, 2x and 3x internal resolution, is built now, after V8 (landed the same
    day but for the owner's look, FINDINGS "V9a"). V9b, the wide EFB (16:9 and 21:9), waits for M10
    as written. D-26 asked for both; D-27 put the gameplay milestone
    that holds M10 after the GPU build.
  - **The Vulkan SDK may be installed** on this PC (winget). Its validation layer is wanted for the
    pipeline-library failure (FINDINGS "V7, fourth") and for every GPU check after it.
  - **The display:** the owner will set 60 or 120 Hz for the windowed sessions (V6b, V8), and is to
    be asked when one is ready.
- **The owner's answer of 2026-10-05: D-5, yes.** `soa.exe` may hold the player's own copy of the
  executable (disc-layer I3), given it was never shareable: replays and the self test then need no
  disc, and an image other than the one a build was made from is refused. Never attach `soa.exe` to
  an issue or send it to anyone.
- **The owner's answer of 2026-10-06, while L12's Done waits for the owner and the Thor: the box first,
  then R5's own Android sysroot.** The box is the one L12d found missing, saying why when a run stops
  mid-play (exit 9: a damaged block or the disc's storage gone), where the app had closed with the reason
  in the log alone; built the same day (FINDINGS "L12d's stop box"). Then the sysroot of specs/android.md
  §3.4, so Setup can build the phone's library without the NDK (D-31). Still the owner's: where L12g (mods
  on the emulator) and card import and export through the picker, proposed as its own slice L12h, come
  after it.
- **The owner's answers of 2026-10-07, on R5's sysroot** (D-34 to D-36), asked once a game library built
  through it had passed the emulator (the self test, replay 23/23 at 1, 2, 3 and 8 threads, `title` 4 of 4):
  **built where it is used**, from bionic's sources at a pinned commit, each file checked against a hash
  this repository holds, rather than built once by CI and published; **its licences shipped with their
  texts**, though not all are BSD; and **L12's Done on the Thor with a library built through it**, so that
  one session proves R5 on a phone.
- **R5's design, settled the same day** after four adversarial reviews, is
  [specs/android-sysroot.md](specs/android-sysroot.md), in four slices: R5-0, the package fixed; R5a, the
  sysroot's tool and then the route; R5b, the player's build and the package; R5c, Setup's checkbox and
  words, which wait for the owner's look. **R5-0 is done** (FINDINGS "R5-0"): since L10 a package's build
  had stopped at `import fetch_sdl`, and a package CI made did not carry the commit's `baked=`. **R5a part
  1 is done** (FINDINGS "R5a part 1"): `tools/fetch_android_sysroot.py` builds the sysroot from bionic's
  pinned files on every machine, its crt objects held to their pins on Ubuntu and Windows alike. **R5a part
  2 is done** (FINDINGS "R5a part 2"): `recompile.py` builds the game library through it, with no NDK, and on
  the emulator that library passed the self test, the replay 23/23 at 1-8 threads, `title` 4 of 4, the ten
  mutants and the player's path. **R5b is done** (FINDINGS "R5b"): a player's package builds the phone's
  library offline with what it carries, `player_build.py --target android-arm64`, the sysroot built on the
  player's PC from the package's 44 bionic files; the same bytes from two folders, and from the zip the release
  workflow drafted; on the emulator, a library built from the package passed the self test, the replay 23/23 at
  1-8 threads, `title` and the player's path. Its two owner items are open, and neither blocks: the licence
  texts' look (`build/r5-licences/index.html`, local), and one line on how the design read D-34 (its row
  below). **R5c is built** (FINDINGS "R5c", 2026-10-14, in a cloud session): Setup's Android box builds `soa.exe`
  and `libsoa_game.so` in one run, with a two-phase bar, a status chosen from the run's own lines and the phone's
  space counted; its four mutations are caught under Wine, and CI's `android-route` Windows leg runs its tests.
  **Its Done on this PC is met but for the 150% capture** (FINDINGS "R5c and M6 on the PC", 2026-10-14): the real
  run from the disc, the library equal to `player_build`'s, the bar from that run's log, the split timed at 59/41
  (60 stands), the tests under `noskip`. The 150% capture goes with the owner's sitting on the Ally X, and the owner's
  first bless of its words, with §1.3's questions, is the local page `build/setup-review/index.html`.

- **The owner's answers of 2026-10-14: two sessions, two tracks** (D-37 to D-39). The owner asked for the PC port to
  move on beside the Android path: "I want that working 100% and focusing on mods and improvements wherever we can."
  Two sessions now work at once. **The cloud session** has the repository and no game data, so it cannot run the
  game, and pushes to its own branch (§E item 10). **The PC session** is a Claude Code session the owner opens on
  this PC, and it runs the game.
  - **The PC session: make it 100% first** (D-37). In order:
    1. Merge the cloud branch into `main`, read CI, then R5c's Done lines that need this PC (HANDOFF). **Done
       2026-10-14** (FINDINGS "R5c and M6 on the PC"), with M6's game runs; the 150% capture moves to step 3.
    2. Scripted runs into what no run has reached, fixing what breaks, each with a FINDINGS entry. Its first slice
       writes down the runs and the invariants each must hold before any is run:
       - a boss or event battle;
       - Items used in battle;
       - a ship battle fought to its end (one stalled at its first turn with 3 of 41 SP, which FINDINGS §11
         first read as round 3 of 41; corrected in FINDINGS "Reach U3");
       - the story between the part-select jump points;
       - effect packages beyond the 20 of 576 ever loaded, with gxr's tripwires for the unmodelled GX features
         watched (`runtime/gxr.c`'s warn-once list).

       **Specified 2026-10-14** in [specs/reach.md](specs/reach.md), as U0 (the checks and a lab mod the runs need)
       and U1-U5 (the boss of part G's prison, an item in battle, a ship battle to its end, the story between the
       jump points by an entry walker, and the effect packages part by part), each with its invariants and the run
       that proves its check can fail. The owner's words that day: "continue with PC step 2 and keep going I want to game finished".
       **U4 played to the ending credits 2026-10-17** (FINDINGS "Reach U4", runs u4-L1 and u4-H18): every part's
       story, C to L. **U5's soaks 2026-10-17**: parts C to G, I and L in battle, and the effect-package ledger at
       119 of 576 with the story runs' names; LINEPTWIDTH the one renderer question.
    3. One owner sitting, the display at 60 or 120 Hz, confirming what is built but never checked: sessions A and B
       (C8), the windowed GPU session (V6b, V8, V9a), and R4's Setup run with the Android box ticked, its window
       captured at the Ally X's 150% (R5c's last Done line) and its words blessed (`build/setup-review/index.html`);
       and, since 2026-10-21, T10's: a small mod built from [MODDING.md](MODDING.md) alone, and H20's: a run on battery,
       its `[power]` line's mWh against `powercfg /batteryreport`; and M8a's: the menu opened with View+LS in a window, an
       encounter preset and a mod changed, the game started again, both applied.

    Then the owner chooses between mods (gameplay milestone 2's game-facing half: M8, M7, R0 and R1), 60 fps
    (H17a) and widescreen (M10). **Chosen 2026-10-21 (D-40): M8 first**, built ahead of the sitting:
    M8a done but for the owner's windowed check (FINDINGS "M8a", [specs/menu.md](specs/menu.md)), and M8b, the Vulkan
    presenter's overlay, 2026-10-22 (FINDINGS "M8b"). **Then 60 fps (D-41, 2026-10-22):** H17a done the same day
    (FINDINGS "H17a", [specs/interp.md](specs/interp.md)), headless; H17b, the images in a window, built the same day (FINDINGS "H17b"), its Done
    at session D, then V12 (D-42), built the same day (FINDINGS "V12"). **Then the gameplay core (D-43):** T9 first, built the same day (FINDINGS "T9"); T1's core, I6, 2026-10-23 (FINDINGS "I6"); R0 the same day, with R1's `on_damage` (FINDINGS "R0"); R1's other ten events the same day, alone, with M3d's in-game fault stop (FINDINGS "R1, the battle events"); X2, batch A's other half, the same day, with the honest save promise (D-44; FINDINGS "X2"): batch A is done. T2's core and K1 2026-10-24 (FINDINGS "T2", "K1": mods' flags from 24,576, the area maps owning up to 24,255); K6 and K12 the same day (FINDINGS "K6": a seeded battle repeats blow for blow; "K12": six free status bits): milestone 2's core list is done; M7a, save now, and M7b, the debug actions, the same day (FINDINGS "M7a", "M7b"), with I7 when a mod needs a delta. **Next: the event track**, milestone 2's last item, specified 2026-10-24 in [specs/event-track.md](specs/event-track.md) as E1 (the strict switch), E2 (pad 2 and the host buttons) and E3 (turbo, save now and the debug actions as `@` lines); E1 built the same day (FINDINGS "E1": `SOA_PAD_STRICT=1`, exit 11), E2 2026-10-25 (FINDINGS "E2": pad 2 and the host buttons recorded, a co-op battle replayed with no second pad). **Then 60 fps finished (D-45, 2026-10-25),** ahead of E3: the research ([research/60fps-across-ports.md](research/60fps-across-ports.md)) makes 60 the default on the GPU renderer once a display-rate mode serves any refresh, the fallback is visible, session D's classes are fixed (H18) and Android asks for 60; the display-rate mode first, its spec written first. Two defects found mapping for it fixed the same day (FINDINGS "Two defects in H17b and V12": a frame with the in-between stream off drawn at the midpoint, its copies to texture skipped; the GPU presenter dropping 5% of frames); the mode specified as **H17c** in [specs/interp-display.md](specs/interp-display.md), H17c-a (slices, headless) then H17c-b (at the display's rate); H17c-a built the same day (FINDINGS "H17c-a": up to 8 in-between images a frame on the GPU, about 0.9 ms of GPU a slice), and H17c-b (FINDINGS "H17c-b": `interp = display`, one image a refresh at the monitor's own rate, 81 a second at 85 Hz). Then H17d, D-45's second item (FINDINGS "H17d": a notice in the picture when smooth motion is shown, refused, paused or back), and H17e (FINDINGS "H17e": the budget stops for a slow game, not for its jitter; the cutscene aboard Alfonso's ship is where smooth motion really does slow the game, because the GPU's frame never overlaps the game's next). H17f tried that overlap the same day and took it out, measured to change nothing: the cutscene's frame is the producer's second draw and the consumer's recording of it, not the GPU (FINDINGS "H17f"). H17g's first part the same day (FINDINGS "H17g": each draw's TEV setup copied as far as it is read, the producer's setup 7-11% less, the cutscene unchanged: the consumer's serial path is its frame). H17h the next day (FINDINGS "H17h": two command buffers in flight, copies' images carried on the GPU; the cutscene in display mode at interpolation off's 33.4 ms, the battle in a window without an in-between image on 15% of frames against 57%). H17i tried the budget's come-back by the same median and took it out the same day: brought back sooner, the stream stopped again within 31 frames each time, so the battle's heavy stretches are too heavy for it (FINDINGS "H17i"). H17j's first look the same day (FINDINGS "H17j"): kept on in a window, frames 4000-7499 hold their pace, and the overload is 7500-8499 on the GPU. H17k the same day (FINDINGS "H17k": the budget takes in-between images away one at a time before it stops the stream; 60 images a second held through the battle's overload at 85 Hz), and H18a in part ahead of session D (FINDINGS "H18a": equal-key draws paired by position, so the opening's fog stays in the in-between images). Left of D-45's four: Android's 60 Hz request, which waits for the GPU backend on a phone (specs/android.md §3.12 amended the same day to ask for it), and session D's classes (H18), with Done 6 and 7 of H17c-b (60 Hz, another monitor) at that sitting; then the default becomes `display` on the GPU renderer. **E3 2026-10-26**, with 60 fps waiting on session D and a phone (FINDINGS "E3": turbo, save now and the debug actions recorded as `@turbo`, `@savenow` and `@action` lines and applied from a replay at their frames, the menu's rows taking nothing during one; a recorded event the replay cannot apply is the replay leaving its recording, exit 11 under `SOA_PAD_STRICT`): the event track is done, and with it gameplay milestone 2's list but for I7 (T1's deltas), held "until a mod needs a delta" by a session's note above, not by the owner. **Next: the owner's choice of what follows** (D-46).
  - **The cloud session, after R5c: the mod framework** (D-38).
    1. The mod tests' driver building without MSVC, so they run in CI and in the cloud: 67 of `test_mods.py`'s 73
       were `@needs_msvc`. **Done 2026-10-14** (FINDINGS "The mod tests without MSVC").
    2. M6, richer patches, moved ahead of M16, whose options for a byte need M6's widths (research/plan-gaps.md).
       **Done 2026-10-14**: built in the cloud (FINDINGS "M6"), its game runs on this PC (FINDINGS "R5c and M6 on
       the PC": part G at × 0 fought 0 battles, at × 1 five).
    3. M16, declared options. **Done 2026-10-21 on this PC** (FINDINGS "M16", [specs/mod-options.md](specs/mod-options.md)):
       `option = NAME TYPE [DOMAIN] DEFAULT` in `mod.ini`, values from `SOA_MOD_OPT` and soa.ini's `ID.NAME` lines,
       `${NAME}` in `patches.txt`, `option`/`option_int` for a DLL, the values in the recording; M8's page waits for M8.
    4. M17, load order and conflict reports. **Done 2026-10-21 on this PC** (FINDINGS "M17",
       [specs/mod-order.md](specs/mod-order.md)): `mod_order`/`SOA_MOD_ORDER` orders mods and turns them off,
       `overrides` lets one mod's writes land on another's, and two mods that can write the same bytes on one frame
       are refused with both lines; each mod's writes and callbacks are listed at load. M8's page waits for M8.
    5. T10, a modding guide and tool. **Done 2026-10-21 on this PC but for its owner check** (FINDINGS "T10",
       [specs/mod-kit.md](specs/mod-kit.md)): `tools/mod.py` (`new`, `build`, `check`, `test`, `api`),
       [MODDING.md](MODDING.md) and the generated [MODDING-API.md](MODDING-API.md); the fake guest moved into
       `tools/soa/modkit.py`. **Owner:** build a small mod from the guide alone, at the next sitting.

    Each is proven on this PC before it is called done.
  - **Decompilation stays targeted** (D-39): a function is decompiled only when a mod must change its insides
    (F4-F7, PLAN-60FPS-MODS.md); the broad grind stays parked.
  - This amends D-27's "gameplay milestone 2 waits": its framework items start in the cloud now, and its game-facing
    items wait for the owner's choice after the PC session's step 3. The Android path keeps its place: L12's Done on
    the Thor whenever the owner and the phone are free, and L12g and L12h after it, the owner's to place.
- **Still open, and still the owner's:** the primary

  display and refresh rate (D-2's remainder: 120 Hz on the Ally X; the ultrawide at 85 Hz; VRR is in
  no spec). For the sessions, 60 or 120 Hz, as answered above.
- **M1's remainder** (P1b, H20, M11a-skip, specs/display.md) lands as gap fillers when each unblocks. **P1b done
  2026-10-21** but for its sky run (FINDINGS "P1b"): the contrast passed in a116a at rate 45.

---

## A. The stopping point, recorded

### A1. Where the renderer stopped, and what has landed since

**Stopping point: 574c683** ("FINDINGS: H15d paused, with the 8-thread figures"). Nothing was in flight
[V, the implementation session's input of 2026-09-25]. What stood there:

- **30 fps reached.** The Dangral base runs at 29.8 fps drawn every frame on a quiet machine
  (HANDOFF, "State").
- **The guest has room.** The guest thread alone runs that scene at about 125 images a second, four
  times the cap (FINDINGS "H13, first steps").
- **The pixel path.** Field captures meet the 61 ns per fragment budget at 8 threads on a quiet
  machine; ship and sky scenes are 1.3 to 1.6 times short (FINDINGS "H15d paused").

**Landed since, in order** [V, `git log`]:

| Commit | What | Plan id |
|---|---|---|
| cb469d6 | The pivot: `docs/specs/now.md`; PLAN-60FPS-MODS status lines for H13, H15d, H16, H17a | now.md N1 |
| 3949028, b071949 | Manifest 2: a mod's id and version, `api` as a minimum, one API constant | N2 = MV2 |
| 1c7b780, 4041dfc | T0: 43 suffixes, 18 directories, the signature check over the whole tree; the 64-row table rule dropped, the mod-folder UTF-8 rule kept | N3 = T0 |
| c8274db | Acquire loads at every cross-thread read in the render queue | N4 = portability L0 |
| b911380 | P11's spike: the message window's state word, read in a run | N6's spike |
| 24d9235 | P6: the race seed pinned, and game-changing settings recorded | N5's P6 half |
| 750cef0 | C5a: recorded display lists confirmed; the port runs them at recording | gpu-backend C5a (PLAN C5a) |
| 79c9ad8 | P6 follow-up: each pin logged, the reload after a battle, the seed in effect | comfort P6b |
| b1199b3 | Manifest 2 follow-up: mods past the recording line keyed by id, not folder | MV2 |
| 012164a | T0c: card images and saves under any name, and history read for content | comfort T0c |

**P6 landed without the comfort spec's three additions** [V, `git show 24d9235`]. These were:
- no `[seed] pin:` line;
- `main.c`'s `extra[320]` unchanged;
- no log check in `test_seed.py`.

They became **P6b** ([specs/comfort-pack.md](specs/comfort-pack.md) 3.3 and its P6b slice), which
landed as 79c9ad8. Its run went to frame 13,500 and found the field loads after the battle that P6's
run, stopped at 12,000, could not see (FINDINGS "P6, followed up").

**The implementation session's order was C5a, then P6b, then P1a** (C1 says why C5a went first). C5a
and P6b have landed, and so have T0c and a manifest 2 follow-up, taken in between.

**Landed after dc0cc98:** **P1a** (090eea6), with its accessory case as a self-test case
(specs/comfort-pack.md P1a), and the A5 and B3 edits (1a09d4a). **In flight at 1a09d4a:** P11 in its
live checks, M18 written, and I2 being built in a separate worktree. Since then P11 (664f005), M18
(3d08479, but for the owner's check) and I2 (12077d1, but for the owner's prune) have landed, then
CH1 (d1000af), P11b (4c698f5) and H19a (63661a0), then M5b (9642613) and M19 (fe7e48f). CH1, H19a,
M5b and M19 wait only for the owner's checks, so **owner session A is ready** (C8). P3 has landed
(1d4bb73), but for the owner's check in session B. Then P10a (ca5bfa0), P5b (19fe931), the AI DMA's
pace fix with M19's follow-up (2169a6f), M11a (79bec43), P5a's native filters (5237e2e, f8ec2c1), P10b
(f740207), L3a (8bd7c79), L3a's review (cee8a5b), L2a (5af18b3) and L4a (1192647) landed. **The
implementation session stopped at 1192647 on 2026-09-30;** HANDOFF's "Where the last session stopped"
gives the pick-up order: L2, then H20, M11a-skip and specs/display.md as their specs land.

### A2. H13 is closed as "done enough"

**Done.** Two first steps landed in 042c6b1 and together took the Dangral guest ceiling from 114 to 125
images a second (FINDINGS "H13, first steps"):
- **H13a:** `psq` loads and stores without `ldexp`;
- **H13b:** the data-cache range calls bound as no-ops.

**Not done:**
- `fma` inline;
- `PSMTXConcat` native: it is not in the profile's top rows;
- **H13c,** the FIFO parse on its own thread. It is about 5% of the guest thread and breaks the
  synchronous frame end unless drained at the XFB copy.

**What reopens them.** Only a measured shortfall of the guest thread, in either of these cases:
- **(a) Turbo.** M11a's first step (specs/comfort-pack.md 3.14) measures the battle and world-map guest
  ceilings: H3's uncapped `[frametime]` in snapshot mode. It reopens H13 if either is under 60 images
  a second at p95.
- **(b) Interpolation.** H17a or H17b finds a scene where the guest thread, not the workers, misses
  the in-between budget. The guest thread's time per real frame, as H13 defines it (wall × (1 −
  `SelectThread` − the two spins)), plus building the in-between stream, is above 33.3 ms at p95,
  while worker busy time per real frame is below it.

**The rules once reopened:**
- Either measurement is taken interleaved against a saved base exe.
- The profile names which of the three pays before any is built: the `fma` rows, `PSMTXConcat`'s
  share, or the parse's 0.3 to 3.2 ms.
- `fma` inline then goes through portability L5's single `SOA_FMA` macro.
- `/arch:AVX2` needs decision D-21 (the CPU floor).

### A3. H15d and H16 wait for the GPU gate

**The state they stop in:**
- **H15d** is paused after its first step: per-pixel counters out of TLS, and the bilinear blend in
  SSE4.1. It is 7% faster at one thread and no faster at 8 (b377b1f, ff3a2c1; FINDINGS "H15d
  paused"). The next step would be the TEV's general path for the sky and ship scenes.
- **H16** (vertex setup onto the workers) never started. The producer is not the bottleneck today
  (FINDINGS "Copy images").

**Both return only on one of these, decided at gate G1 (section D1):**
- **The gate answers C or D** (no GPU backend, now or ever). H15d resumes at the TEV's general path,
  then H16. The gap FINDINGS recorded (ship and sky 1.3 to 1.6 times short) is re-measured first,
  because the corpus will have changed at C5c.
- **The gate answers A or B, but the CPU renderer, kept as reference and fallback, is too slow on a
  target you name at the gate** (for example the Z1 Extreme on battery, or a Deck under Proton).
  Proposed here, fixed at the gate:
  - the Dangral base drawn every frame under 30 fps at p50 on that target; or
  - H17b repeating more than a quarter of its in-between images in field scenes.
- **H16 alone** also returns if H17a's measurement finds the guest thread short (A2 (b)) and vertex
  setup is its largest share.

### A4. H17 is not blocked; H18 follows it

Interpolation happens on the guest thread, before any drawing:
1. match the draws of two frames;
2. interpolate their positions;
3. build a second command stream.

So it works whatever draws the commands. Both specs and the implementation session agree
(specs/gpu-backend.md 3.13; now.md). The order is:

- **H17a after the comfort pack,** and after C5b, since C5a confirmed the display-list finding (750cef0).
  C5 moves draws into display lists whose addresses are part of H10's pair key, so the match rates are
  re-measured first (C5b's Done).
- **Design H17a at the level of `DrawCmd`.** Its real work is a second EFB: `g_efb` and `g_efb_z` are
  globals that every pixel function indexes. H17a adopts specs/gpu-backend.md 3.1's routing now:
  - `uint8_t efb` in `DrawCmd`, set by `claim_slot` from a `g_target` that only the guest thread sets;
  - the CPU workers take a per-command EFB pointer.

  V2 later moves the struct into `gxr_cmd.h` without redoing it, and V12 draws the same commands on
  a GPU. H10's pair machinery (`pair_claim`, `pair_positions`, the rotation) is the core it reuses.
- **Then H17b** (live, with you at the window).
- **Then H18,** one artifact class at a time, only for the classes on your H17b list.

**One reading to confirm.** cb469d6's status lines put H18 with the deferred speed work ("deferred ...
with H16 and H18"). This plan follows the implementation session's reading: H18 follows H17b wherever
H17 goes. Its fixes (particles, reordered alpha, HUD, cuts, texture copies) are matching and fallback
rules on the guest thread, so the GPU decision does not change them. The status edits below make the
two lines agree. If you meant otherwise, say so at the first sitting (D-24).

### A5. The status edits `docs/PLAN-60FPS-MODS.md` needed

**Done, 1a09d4a.** cb469d6 made the H13, H15d, H16 and H17a edits, and 1a09d4a made the rest, listed
here as they were proposed. Each was a one-line change. Line numbers are at 012164a (this file has not
changed since 24d9235).

| Line | Today | Change to |
|---|---|---|
| after :9 | (nothing) | "**Order:** `docs/PLAN-NEXT.md` says what is next across all plans; this file keeps the H, M, F4+ and S slices." |
| :13 | "one decision: whether to reopen the GPU backend once the pixel-path work (H15d) reports how far it lands from 61 ns per fragment;" | "one decision: the GPU backend, taken at PLAN-NEXT's gate G1 after a three-to-four-week spike (`docs/specs/gpu-backend.md`);" |
| :64 | "... which PLAN parks under 'Not worth doing, or not yet'. Reopen it on H15's numbers." | "... reopened 2026-09-25 as a spike with a decision gate (`docs/specs/gpu-backend.md`; PLAN-NEXT M5, G1)." |
| :248 (H8) | "**Owner:** set 60 or 120 Hz, then the windowed session and the verdict." | append: "Batched into PLAN-NEXT's owner session A; the display's rate is decision G4." |
| :261 (H9) | "*several days, `--link`. **Owner:** one windowed session.*" | append: "*Deferred 2026-09-25: reopens if owner session A or D shows judder at 60 or 120 Hz. Its :270-271 Done lines are to be restated first (PLAN-GAMEPLAY-MODS F).*" |
| :283 (H11) | "The guest idle loop's half remains." | "The guest idle loop's half remains, unscheduled: it reopens when H20's power line shows its cost on battery, or with M19, which rewrites the clock that loop would sleep against." |
| :322 (H13c) | "*several days, `--link`.*" | "*several days, `--link`. Not started; closed with H13 as done enough, and reopened only under H13's condition (PLAN-NEXT A2).*" |
| :353 (H15c) | "... The sampler is next. FINDINGS "H15c"." | "... Done 2026-09-25: the sampler stage was subsumed (FINDINGS to say by what). FINDINGS "H15c"." |
| :357 (H15d) | "... deferred to that decision with H16 and H18." | "... deferred to the GPU gate (PLAN-NEXT G1) with H16; it returns under PLAN-NEXT A3's condition." |
| :363 (H16) | "... with H15d's rest and H18: ..." | "... with H15d's rest (H18 follows H17b instead): ... It returns under PLAN-NEXT A3's condition." |
| :371 (H17a) | "Ordered after milestone 1 of `docs/PLAN-GAMEPLAY-MODS.md` ... Its Done lines are to be restated ..." | "Ordered after the comfort pack and C5b (PLAN-NEXT M2). Commands reach their EFB through `DrawCmd.efb`, set in `claim_slot` (specs/gpu-backend.md 3.1). Its Done is restated per PLAN-GAMEPLAY-MODS F before it starts." |
| :380-381 (H17a Done) | "`SOA_HASH` lines identical to before"; "the real frames' `SOA_HASH` lines are still identical" | PLAN-GAMEPLAY-MODS.md:1405-1407's wording: **off**, replay and `title --check`; **on**, a same-run contrast of each real frame's `g_screen` hash before and after its in-between pass, with the mutation |
| :383 (H17b) | "**Owner:** judges it in a window." | append: "Owner session D (PLAN-NEXT); needs the display at 60 or 120 Hz (G4)." |
| :395 (H18) | "*a day to several days each.*" | "*a day to several days each. Follows H17b wherever H17 goes: its fixes are on the guest thread, so the GPU gate does not hold it. Only the classes on the owner's H17b list are built (PLAN-NEXT M2).*" |
| :520 (M5) | "**Owner:** turn one on and off without a terminal." | append: "Batched into owner session A (PLAN-NEXT)." |
| :567 (M8) | "*a day to several days, `--link`. **Owner:** ...*" | append: "*Scheduled with M7a/b as the first slices after the GPU gate (PLAN-NEXT, after M5), per PLAN-GAMEPLAY-MODS F.*" |
| :601 (M11) | "*hours, `--link`. After M2 and H13.*" | "*Split 2026-09-25: M11a (turbo up to 2×) is in the comfort pack (`docs/specs/comfort-pack.md`); M11b (past 2×) waits for M19 and S9.*" |
| :602 | "reusing the skip at `gxr.c:1534`" | "a skip in `gxr_draw_inner`; copies are not skipped, so it is specified only if M11a's measurement asks for it (comfort-pack 3.14)" |
| :607 | "The audio report is unchanged." | the one-run audio-rate check (PLAN-GAMEPLAY-MODS F, M11 entry). :270 (H9) needs the same change before H9 starts; :479 (M2) is done and stays as history |
| :721 | "The RNG is reseeded from `OSGetTick` on every map load" | "... on every map load and twice at every battle start (0x8000A1D0, 0x8000A1D8; P6, 24d9235)" |
| :847 (§C) | "## C. Recommended sequence" | add a first line: "*Superseded for order on 2026-09-25 by `docs/PLAN-NEXT.md`. The ordering rules below still hold.*" |

---

## B. The plan of record

### B1. One place says what is next

**This file owns the order.** It says:
- which slice comes next;
- which milestone each slice belongs to;
- where the owner is needed;
- which decisions gate what.

**It does not restate designs.** A slice's text lives in exactly one of the documents below.

| Document | What it owns now | Status |
|---|---|---|
| `docs/PLAN.md` | Ground truth (the status table at its top) and tracks A to G, including the proposed C5a-C5c and G3-G7 | Current; its "next phase" pointer moves here (B3) |
| `docs/PLAN-60FPS-MODS.md` | Tracks H (speed and pacing), M (mod framework), F4+ and S | Current; its §C order is superseded by this file |
| `docs/PLAN-GAMEPLAY-MODS.md` | Tracks P, K, T, R, N and X, rules 1 to 8, section F's proposals, questions Q1-Q11 | Current; milestone 1 is now specified by specs/comfort-pack.md, and T1 by specs/disc-layer.md |
| [specs/comfort-pack.md](specs/comfort-pack.md) | Implementation-ready milestone 1: P1a/b, P3, P5a/b, P6b, P10a/b, P11, P11b, M18, M19, M5b, CH1, H19a, M11a, T0c | Reviewed twice, then checked with this file |
| [specs/disc-layer.md](specs/disc-layer.md) | I1 to I8; T1 is I6-I8 | Reviewed twice, then checked with this file |
| [specs/portability.md](specs/portability.md) | L0 (done) to L12 | Reviewed twice, then checked with this file |
| [specs/gpu-backend.md](specs/gpu-backend.md) | C5a-C5c (proposed for PLAN.md Track C), V0 to V12, and the gate | Reviewed twice, then checked with this file |
| [specs/distribution.md](specs/distribution.md) | R1 to R5: the runtime package that builds the game on the player's machine (G3's route) | Written 2026-10-04, reviewed once against the code the same day |
| [specs/android.md](specs/android.md) | L12a to L12g: the Android shell, and the game library from the PC (R5's own slices are android-sysroot.md's) | Written 2026-10-05, reviewed once against the code the same day |
| [specs/android-sysroot.md](specs/android-sysroot.md) | R5-0 to R5c: the phone's game library built on the player's PC, through llvm-mingw and this repository's own Android sysroot (D-31, D-34 to D-36) | Settled 2026-10-07 after four adversarial reviews; R5-0, R5a and R5b done; R5c built, but for its run on the owner's PC and the first bless of its words |
| [specs/now.md](specs/now.md) | The first rows after the pivot | **Superseded**: every row has landed or is replaced (B3) |
| `docs/ROADMAP.md`, `HANDOFF.md`, `docs/FINDINGS.md` | What is done, what is known, what was tried | Unchanged in role |

### B2. When documents disagree

- **About what the code does:** the code wins, and the document is fixed in the commit that finds the
  difference.
- **About a slice's design:** the reviewed spec wins over the older plan text. The specs were
  re-verified against b071949 and corrected the plans in several places:
  - P11's address;
  - M11's frame skip;
  - M5's path rule;
  - T0's table limit.
- **About the order:** this file wins.
- **When a slice lands,** its commit marks it done in the document that specifies it and in this
  file's milestone table, and fixes every copy of any count it moved (CLAUDE.md, "Counts in prose
  rot").

### B3. Pointer edits the other documents needed

**Done, 1a09d4a** (and dc0cc98 for PLAN-GAMEPLAY-MODS's own lines). Listed here as they were proposed. Line numbers are at 012164a.

**Landing the specs.** One docs-only commit adds:
- `docs/specs/comfort-pack.md`, `docs/specs/disc-layer.md`, `docs/specs/portability.md` and
  `docs/specs/gpu-backend.md`;
- this file as `docs/PLAN-NEXT.md`.

**`docs/specs/now.md`**, a line under its title:
> *Superseded 2026-09-25 by `docs/PLAN-NEXT.md`. N1-N4 landed (cb469d6; 3949028, b071949; 1c7b780,
> 4041dfc; c8274db). N5's P6 landed as 24d9235 and its remainder, comfort-pack P6b, as 79c9ad8; its P1 is
> comfort-pack P1a/P1b. N6 is comfort-pack P11 (spike b911380), with hold-to-skip as P11b.*

**`docs/PLAN.md`:**

| Line | Change |
|---|---|
| :54-60 | "The next phase has its own plan: PLAN-60FPS-MODS.md ..." becomes: "**What is next, in order: [PLAN-NEXT.md](PLAN-NEXT.md).** The slices' text lives in PLAN-60FPS-MODS.md (H, M, F4+, S), PLAN-GAMEPLAY-MODS.md (P, K, T, R, N, X) and `docs/specs/`." |
| after :535 (end of C4) | Add "**C5a-C5c. Recorded display lists** -- *proposed 2026-09-25 in `docs/specs/gpu-backend.md` §6, re-reading FINDINGS H4's zero-size calls; scheduled in PLAN-NEXT M1 (C5a) and M2 (C5b, C5c).*" |
| after :896 (Track G intro) | Add "G3-G7 are proposed in PLAN-GAMEPLAY-MODS.md section F. G5's DOL line is disc-layer I3's stale-link guard, and G4's compiler half is portability L3a/L3b." |
| :954-958 | "A GPU backend ..." gains: "*Reopened 2026-09-25 as a three-to-four-week spike ending in the owner's decision: `docs/specs/gpu-backend.md`, PLAN-NEXT M5 and gate G1.*" |
| :17, :81 | "all 22 `runtime/*.c`": the runtime has 26 C files with `seed.c` [V, specs/portability.md 2.7]. Measure and fix every copy (`ci.yml:101`, PLAN.md :17 and :81, TESTING.md:190, SKILL.md:167, ARCHITECTURE.md:25) in the next commit that adds a runtime file, or now |

**`docs/PLAN-GAMEPLAY-MODS.md`:**

| Line | Change |
|---|---|
| after :13 | "**Order:** `docs/PLAN-NEXT.md`. Milestone 1 is specified in `docs/specs/comfort-pack.md`, and T1 in `docs/specs/disc-layer.md` (I6-I8)." |
| :66 | "H15c is under way" becomes "the renderer paused at 574c683; see PLAN-NEXT A" |
| :289 | "It is parked until H15d's numbers, and then it is your decision" becomes "It has a spike and a decision gate (`docs/specs/gpu-backend.md`; PLAN-NEXT M5, G1)" |
| :304 (P1) | append "*Specified as comfort-pack P1a (the mod) and P1b (the contrast); 'normal' writes nothing.*" |
| :342, :364, :441 (P3, P5, P10) | append "*Specified in `docs/specs/comfort-pack.md` as P3, P5a/P5b and P10a/P10b.*" |
| :377 (P6) | append "*Done 2026-09-25 (24d9235, and its follow-up 79c9ad8: the pin line, the config buffers and the log check; FINDINGS "P6: the race seed pinned ..." and "P6, followed up").*" |
| :463 (P11) | append "*Spike done (b911380): read the window through 0x80346E4C, then +36, with the state at 0x80346E64, not 0x80346E60, which the draw zeroes each frame. Built as comfort-pack P11; hold-to-skip is P11b, after CH1.*" |
| :629 (T0) | append "*Done 2026-09-25 (1c7b780, 4041dfc): 43 suffixes, 18 directories, the signature check; T0c (012164a) added card images and saves under any name and read history for content. The enemy-table check is T5's (012164a moved it there).*" |
| :637 (T1) | append "*Specified as disc-layer I6 (replace, add, alias), I7 (deltas) and I8 (per-map swaps), on I1's seam.*" |
| :1252 (milestone 1) | append "(specified in `docs/specs/comfort-pack.md`, which adds P6b, CH1, M5b, P10a, P11b, T0c and M11a)" |
| :1263 | "Go to 2, or to M9/M10 first" becomes "PLAN-NEXT's order follows milestone 1 (C5, H17, the disc layer, portability, the GPU spike); milestone 2 follows the gate" |
| :1268-1271 | "The first three slices" gains "*P6 and T0 are done; P1 and P11 are comfort-pack P1a and P11.*" |
| :1284 (Manifest v2) | append "*Done 2026-09-25 (3949028, b071949, b1199b3; FINDINGS "Manifest 2").*" |
| :1322, :1333, :1339, :1348, :1398 | append, in order: "*Specified as comfort-pack M18*", "*... M19*", "*... M5b*", "*... CH1*", "*... H19a*" |
| :1403 (H20) | append "*A gap filler in PLAN-NEXT M1; its Done is written first.*" |
| :1476 | "PLAN.md parks the GPU backend until H15d's numbers" becomes "a spike and gate in `docs/specs/gpu-backend.md` (PLAN-NEXT M5)" |

**`HANDOFF.md`:**
- **:382:** "The plan of record for the next phase is `docs/PLAN-60FPS-MODS.md`" becomes "What is
  next, in order, is `docs/PLAN-NEXT.md` (2026-09-25). PLAN-60FPS-MODS.md and PLAN-GAMEPLAY-MODS.md keep
  the slices."
- **:503:** "four `test_gxr_*` modules" becomes nine (portability L4b also fixes this).

**`README.md:26`:** add "and [docs/PLAN-NEXT.md](docs/PLAN-NEXT.md), the order".

**`CLAUDE.md:5-6`** (your call, since it is the project's instruction file): "Plan of record
docs/PLAN.md" could become "Plan of record docs/PLAN.md; what is next, in order, docs/PLAN-NEXT.md".

---

## C. Milestones, in order

### C0. At a glance

| Milestone | Slices | Size | What you get | You are needed |
|---|---|---|---|---|
| **M1. Comfort pack** | C5a first (done, 750cef0), then P6b (done, 79c9ad8), P1a (done, 090eea6), P11, P1b, M18, CH1, P11b, H19a, M5b, M19, P3, P10a, P10b, P5a, P5b, M11a; gap fillers T0c (done, 012164a), I2, L3a, L2a, H20 | about 4 weeks | The comfort features; 1.42 GB of disk back; the display-list question answered | Sessions A and B |
| **M2. The picture right, then 60 fps** | C5b, C5c, H17a, H17b, (H9), H18 by class | 3 to 4 weeks | Effects drawn as the console layers them (C5a confirmed the cause); 60 images a second where the CPU keeps up, the frame repeated where it cannot | Look C, session D |
| **M3. Your own disc, one copy** | I1, I3 (I5a only if the implementation session agrees to it, C3) | about 1 week (+2 if you want the store) | Runs from your ISO; wrong disc refused; replays need no disc | One yes/no (D-5) |
| **M4. Portability groundwork** | M4a: L2, L4a, L4b, L8, L3b, L1. M4b (L6, L7, L9) after the gate by default (D-10). L5 rides the next planned retranslation (C7) | 2 to 3 weeks (M4a); about 1.5 more for M4b | clang-cl building the same frames, CI on Linux, ARM and ThreadSanitizer, the Deck question answered by Wine | Two yes/no answers (D-13, D-14) |
| **M5. The GPU spike, then the gate** | V0, V1, V2, V3a, V3b, V4a, V4b, then gate G1 | 3 to 4 weeks | Your GPU decision, with measured numbers and four pictures | The gate sitting |
| After the gate | Branch on G1: the GPU build (V5+), or H15d/H16 resume; M4b if G1 or G2 points off Windows; then gameplay milestone 2 | — | — | A choice of which first |

**The contract, at every slice.** With the slice's feature off, these must hold, whatever the
specs call them:
- `python tools/scenario.py replay --threads 1,2,3,8` matches `config/fifo_manifest.tsv`;
- `$env:SOA_SELFTEST='1'; gen\soa.exe extracted` passes;
- `python tools/scenario.py run title --check` passes;
- `python tools/decomp.py` is unchanged;
- `python -m pytest tools/tests/test_memguard.py tools/tests/test_mods.py` passes.

After C5c the manifest's hashes are the re-blessed ones (M2), so this contract names the manifest, not
"the 23 hashes".

**The exit check for every milestone.** A milestone is done when:
- each of its slices landed as its own commit, with its spec's Done lines run and named in the
  commit;
- the contract and CLAUDE.md's pre-push list pass on HEAD;
- each owner session of the milestone has a FINDINGS entry saying what was seen;
- the tables here mark each slice done with its commit.

A check that compares two live runs never counts (PLAN-GAMEPLAY-MODS rule 7).

### C1. M1: the comfort pack (gameplay milestone 1)

**What you get.** Every item is off until you switch it on in `soa.ini`:
- encounters off, half, normal or double, and "hold B to avoid";
- a pinned random seed;
- dialogue that advances itself, and holding LB to skip;
- rumble;
- borderless fullscreen and a resizable window;
- port shortcuts on the pad's spare buttons;
- a double-click start that finds your saves;
- a clock that ignores sleep;
- Dolphin saves in and out;
- a second pad for co-op battles;
- gamma, colour-blind, flash-limiter, sharp and CRT options, and deflicker off;
- battle turbo up to 2×.

From the gap fillers you also get 1.42 GB of disk back, and clang builds working again.

**Order and slices.** [specs/comfort-pack.md](specs/comfort-pack.md) §6 has each slice's files and Done
lines. The order is the spec's, with C5a first (below says why) and the gap fillers placed where they
cost least.

| # | Slice | Size | Rebuild | Needs first | Owner |
|---|---|---|---|---|---|
| 1 | **C5a** confirm the recorded-display-list chain, `SOA_GX_DLLOG` ([specs/gpu-backend.md](specs/gpu-backend.md) §6). **Done, 750cef0:** the chain is confirmed (FINDINGS "Recorded display lists (C5a)") | hours | `--link` (gx.c, a log only) | — | — |
| 2 | **P6b** P6's three additions: the `[seed] pin:` line, 640- and 1024-byte config buffers with a "cut at" line, `test_seed.py`'s log check (comfort 3.3 and its P6b slice). **Done, 79c9ad8** (FINDINGS "P6, followed up") | hours | `--link` | P6 (24d9235) | — |
| 3 | **P1a** encounter slider and hold-B with restore; per-mod write counts; `--link` builds `mods/*/mod.c`; `encounters-off` moved to `examples/`. **Done, 090eea6** | a day | none for the DLL, `--link` for the rest | P6b | — |
| 4 | **P11** dialogue auto-advance. **Done, 664f005** | hours | none, `--link` for its key | P1a | — |
| 5 | **T0c** (gap) card images under any name. **Done, 012164a**, wider than specified: saves under any name too, every suffix in a name, and history read for content | hours | none | — | — |
| 6 | **I2** (gap) one copy on disk: the tools read the image; `--prune-loose`. **Done, 12077d1**, but for the owner's prune | hours to a day | none | — | **Owner** runs the prune in session A |
| 7 | **P1b** the encounter contrast (long runs at `SOA_SPEED=3`). **Done 2026-10-21** but for the sky run (FINDINGS "P1b") | a day to several days | `--link` | P1a; a card and walk in a rate-20 zone where the step counter counts (Q-I5: `card-saved`'s a101b spot is zone 0, and the counter stayed 0) | — |
| 8 | **M18** rumble. **Done, 3d08479**, but for the owner's check | hours | `--link` | P6 | **Owner** (A) |
| 9 | **CH1** chords and host buttons (the chord arms log "not built yet"). **Done, d1000af**, but for the owner's check | a day | `--link` | — | **Owner** (A) |
| 10 | **P11b** hold-to-skip. **Done, 4c698f5** (only while autotext is on) | hours | none | P11, CH1 | — |
| 11 | **H19a** fullscreen, DPI, resize, letterbox, `present_interval` in `picture.c`. **Done, 63661a0**, but for the owner's check | a day to several days | `--link` | D-2 (defaults otherwise) | **Owner** (A) |
| 12 | **M5b** a first run without a terminal. **Done, 9642613**, but for the owner's check | a day | `--link` | D-3 | **Owner** (A) |
| 13 | **M19** a clock that survives sleep. **Done, fe7e48f**, but for the owner's check | several days | `--link` | — | **Owner** (A) |
| — | **Owner session A** (C8) | — | — | 8, 9, 11, 12, 13 landed | **Owner** |
| 14 | **P3** `.gci` import and export. **Done, 1d4bb73**, but for the owner's check | a day | none | — | **Owner** (B) |
| 15 | **P10a** pad 2 in the runtime. **Done, ca5bfa0** | a day | `--link` | — | — |
| 16 | **P10b** couch co-op (its one-hour spike first). **Done, f740207**, but for the owner's check | hours to a day | none, `--link` for its key | P10a, P1a | **Owner** (B) |
| 17 | **P5a** picture options. **Native filters done, 5237e2e**; `sharp`/`crt` and the presenter budget moved to specs/display.md | a day | `--link` | H19a for `sharp`/`crt` | — |
| 18 | **P5b** deflicker off for the display copy. **Done, 19fe931** | hours | `--link` (gxr.c) | gxr.c free, which it is | — |
| 19 | **M11a** turbo up to 2×. **Done, 79bec43**, but for the owner's check; its measurement asked for M11a-skip. Measure first; M11a-skip is specified only if the battle drawn every frame misses 60 at p95 | a day | `--link` | P6b; CH1 (the chord arm); H19a (`present_interval`) | **Owner** (B) |
| — | **Owner session B** (C8) | — | — | 14, 16, 19 landed | **Owner** |
| gap | **L3a** toolchain profiles and `--cc` (`tools/` only; clang output goes to `gen/clang`). **Done, 8bd7c79**; its review ran (cee8a5b, seventeen findings fixed) | hours | none | — | — |
| gap | **L2a** the SIMD blend behind an x86-64 guard, with `perfbench --exe`. **Done, 5af18b3** | hours | `--link` (gxr_tev.c) | D-12 "yes" (recommended) | — |
| gap | **H20** a power line in every run report. **Done 2026-10-21** but for a battery run, the owner's (FINDINGS "H20", [specs/power-line.md](specs/power-line.md)) | hours | `--link` | its Done written first (planning session) | — |

**Why C5a went first, before P6b and P1a.** It is cheap: hours, and a log that changes nothing drawn.
And if the defect is real, it sits under two things everything after it relies on:
- **the replay oracle:** 8 of the 23 pinned frames have pinned a mask effect with no casters since the
  manifest was first blessed ([specs/gpu-backend.md](specs/gpu-backend.md) 2.8), and every renderer
  check since has defended that picture;
- **H17:** H10's pair matching keys on display-list addresses, so the match rates H17a builds on move
  once the lists are recorded.

So its answer decides what M2 captures, blesses and measures, and it should not wait behind the comfort
pack. The implementation session's order put it first: C5a, then P6b, then P1a. It landed as 750cef0:
the chain is confirmed, and its FINDINGS entry names two things C5b must handle (C2).

**Why the gap fillers sit here:**
- **I2** is tools only and gives the disk space back at once.
- **L2a** fixes a breakage live since b377b1f: clang cannot compile `gxr_tev.c`, and G4's candidate
  compilers silently drop the SIMD path. It also brings `perfbench --exe`, which H17a's and later
  renderer A/Bs want.
- **H20** automates the power-mode note every measured run is supposed to carry.

**Written by the planning session during M1:**
- the H17a spec (C2);
- C5b's bracket mechanism, (a) a hook or (b) a `--link`-only test, settled with `tools/disasm.py` (specs/gpu-backend.md C5b);
- H20's Done;
- M11a-skip's spec, if M11a's measurement asks for it.

Each is reviewed before its slice starts.

**Answered by this order** (comfort Q-I4): gxr.c is free now. P5b is late in M1, and M11a-skip is
built only if measured.

### C2. M2: the picture right, then 60 fps

**What you get:**
- **As C5a confirmed** (750cef0), the game's layered effects drawn in the order the console draws them
  (probably character shadows that neither renderer draws today), and a corpus of reference frames
  re-captured and looked at.
- **60 images a second** where the CPU renderer keeps up: the field scenes meet the budget, and the
  ship and sky scenes do not yet. Elsewhere the port repeats the frame, as H17b's design says.
- **A list of what interpolation gets wrong,** fixed one class at a time.

| # | Slice | Size | Rebuild | Needs first | Owner | Spec |
|---|---|---|---|---|---|---|
| 1 | **C5b** record display lists into guest memory; `[gx] display lists` report; H10's pair matching re-measured on re-captured pairs, with 99% of 3D area the limit. **Done** (FINDINGS "C5b"): 3D area 100.00% in all five pairs | a day to several days | `--link` (gx.c) | C5a confirmed | — | gpu-backend §6 |
| 2 | **C5c** re-capture the corpus, open every changed frame, bless: **a first bless**. **Done** 2026-10-01 (FINDINGS "C5c"): frames matched to their old moments from windows of captures, no draw removed, the owner looked at all 16 changed frames | a day | none | C5b | **Owner** look C | gpu-backend §6 |
| 3 | **H17a** interpolation, headless, off by default. A second EFB routed per command by `DrawCmd.efb`, from `g_target` in `claim_slot`. It measures the images a second each scene reaches, the input to A2 (b) and A3. **Done** 2026-10-22 (FINDINGS "H17a"): the live stream is H10's midpoint byte for byte; 32 to 43 images a second, the workers short, not the guest | several days | `--link` | C5b's re-measure (or C5a refuted); the H17a spec reviewed | — | PLAN-60FPS-MODS H17a + the H17a spec |
| 4 | **H17b** interpolation, live: H8's presenter, cut detector, repeat when over budget, a `soa.ini` key off by default. **Built** 2026-10-22 (FINDINGS "H17b"): the game keeps its pace with it on; this CPU has room for few in-between images; the pacing and the look wait for session D | several days | `--link` | H17a; D-2 (display at 60 or 120 Hz) | **Owner** session D | PLAN-60FPS-MODS H17b |
| 5 | **H9** VI locked to vblank, **only** if session A or D shows judder | several days | `--link` | its Done restated (PLAN-GAMEPLAY-MODS F) | **Owner** | PLAN-60FPS-MODS H9 |
| 6 | **H18a-e**, only the classes on your session D list, most visible first | a day to several days each | `--link` | H17b | — | PLAN-60FPS-MODS H18 |

**The H17a spec** (the planning session's, written in M1) has to fix four things:
- **the Done, restated as same-run checks.** Off: the contract. On: in one `SOA_INTERP=1` run, each
  real frame's `g_screen` hash is equal before and after its in-between pass, and the mutation that
  lets the pass write `g_screen` makes them differ. The in-between PNGs of a field, a battle, a ship
  battle and a cutscene are opened;
- **the `DrawCmd.efb` routing,** exactly as specs/gpu-backend.md 3.1 words it, so V2 and V12 build on it;
- **how the worker loop's changes are left** for portability L2 to convert (portability §3.10: L2
  converts what H17a added);
- **the measurement** that A2 (b) and A3 read: per scene, the images a second reachable, and whether
  the guest thread or the workers limit it.

**C5a's run bears on C5b's design** (FINDINGS "Recorded display lists (C5a)", 750cef0). Not every
redirect of the CPU FIFO is a list: from frame 1 to 385 the game draws its logo screen from a buffer it
never calls as a list, so a C5b that records whenever the two FIFO bases differ would draw nothing there.
C5b therefore records only between `GXBeginDisplayList` and `GXEndDisplayList` (`fn_80251D80`,
`fn_80251E48`), as the implementation session proposed. And lists are recorded more often than they are
called (35,574 against 27,871), so after C5b some draws the port shows today disappear, correctly. Look C
expects removals as well as additions (specs/gpu-backend.md C5b, C5c). Whether the bracket costs a
retranslation (a hook) or only `--link` is C5b's first step.

**C5a confirmed the finding** (750cef0), so C5b and C5c stand. (Had it refuted it, C5b and C5c would have
been dropped and H17a would have followed M1 directly; the V0 and V1 rows in C5 keep that branch.)

**If C5b's re-measure falls under 99%,** H7 (draw tags from the game) is reopened in FINDINGS before
H17a, as C5b's Done says.

### C3. M3: your own disc, one copy (disc layer step 1)

**What you get:**
- `gen\soa.exe "D:\wherever\Skies.iso"` runs from your own image, with no copy;
- an image whose executable is not the one the port was built for is refused by name;
- replays and the self test need no disc;
- I2 already gave the 1.42 GB back in M1.

| # | Slice | Size | Rebuild | Needs first | Owner |
|---|---|---|---|---|---|
| 1 | **I1** one seam for the disc (`runtime/disc.c`, `sha1.c`); system files from the image; the DOL-hash refusal; `SOA_DISC_LOG`. The drive's deadline is unchanged. **Done** 2026-10-05 (FINDINGS "I1"): runs from the player's ISO; ten images refused by name; every read of a title run names its file | a day to several days | `--link` | I2; M5b (its `aram_set_data_dir`) | — |
| 2 | **I3** the executable built in (`disc_sys.c` in `--out`); `--no-embed`; the stale-link guard; guard suffixes 43 to 48. **Done** 2026-10-05 (FINDINGS "I3"): the self test and replays open no disc; an image whose table is not the build's is refused | a day | `--link` (the guard arms at the next `--compile`) | I1; **D-5** | **Owner** agrees first |
| — | **I5a**, off the default path: the deadline from the command's start, with overruns counted in guest ticks. A deliberate change to every run's disc timing; built only if agreed, then alone | hours | `--link` | I1; **the implementation session agrees** to the change (disc impl Q1). Not before | — |

**Later:**
- **The store,** only if gate G5 says to build it (its default, "when Android or the Deck is firm", holds):
  **I4** (**done** 2026-10-05, FINDINGS "I4": the importer, the checks and `disc.yml`) and **I5** (**done**
  2026-10-05 without I5a, FINDINGS "I5": the port reads the store, each block checked at first touch) (several
  days, `--link`), about 2 weeks. It adds integrity checks and one file to copy to a Deck or phone. It
  saves about 28 MB, not space.
- **I6 and I7** (T1: mods that replace, add, alias and delta disc files) land in gameplay milestone 2,
  after T9.
- **I8** lands when N2 needs it.

**M2 and M3 may interleave.** M2 edits `gx.c` and `gxr*.c`; M3 edits `disc.c`, `dvd.c`, `aram.c`,
`main.c` and the tools. Runs stay one at a time.

**I5a is a deliberate behaviour change, and off the default path.** The implementation session asked
that the disc layer keep DI completion timing identical, because scenarios and pad scripts are
frame-based. I1 and I3 do: they change no timing. I5a would change it on purpose, for every run: today
the host's read time is counted twice (specs/disc-layer.md §3.4), and I5a removes the second count.
So:
- it needs its own agreement, from the implementation session (disc implementation question 1);
- until then it is not built, and M3 is I1 and I3 alone;
- if agreed, it lands alone, as its own commit, so a timing change cannot hide inside another slice.

I5 depends on I5a, so if the implementation session declines I5a, I5 is re-specified with the double
count kept before it starts.

### C4. M4: portability groundwork

**What you get:**
- a clang-cl build that must draw the same frames as MSVC's, bit for bit;
- CI that catches breakage under clang, on Linux and on ARM processors;
- the render queue proved correct on any processor (ThreadSanitizer);
- the native string routines' silent 64-bit-`long` bug found and fixed;
- an answer to "does it run on a Steam Deck?" from Wine on this PC.

**M4a pays on Windows whatever the gate decides:**

| # | Slice | Size | Rebuild | Needs first | Owner |
|---|---|---|---|---|---|
| — | **L3a** and **L2a**, if they did not land in M1. **Both landed in M1** (8bd7c79, 5af18b3) | hours each | none / `--link` | — | — |
| 1 | **L2** `plat.h`: the queue's ordering completed (seq_cst on the four Dekker re-checks, the grep test), then the renderer builds anywhere (the POSIX pool). **Done** 2026-10-02 in two commits (FINDINGS "L2, step 1", "L2, step 2"): the NDK check is 0 errors over the runtime and the generated code | a day to several days, two commits | `--link` | L2a | — |
| 2 | **L4a** CI: the clang-cl leg, with the reverted-guard mutation shown red. **Done, 1192647** | hours | none | L2a, L3a | — |
| 3 | **L4b** CI: the Linux leg; `types.h` and the five native units fixed for LP64; `dc_check` to twelve routines; `render_check --threads N`. **Done** 2026-10-02 (FINDINGS "L4b"): green on `l4b-linux`, the mutations red on `l4b-mutation` | several days | `--link`, `decomp.py` | L2, L3a | — |
| 4 | **L8** CI on ARM64 and ThreadSanitizer, after fixing the `g_notex` and `WARN_ONCE` races. **Done** 2026-10-02 (FINDINGS "L8"): TSAN clean with no suppression after a third race it found was fixed; ARM64 Linux green; the Windows-on-ARM leg dropped, per §0 | several days | `--link` | L2, L4b | — |
| 5 | **L3b** the clang-cl game build: self test, replay and `title --check` against the MSVC manifest; speed measured. **Done** 2026-10-02 (FINDINGS "clang-cl"): 23/23 against the MSVC manifest; Q3 answered: the owner plays the clang build, MSVC stays the reference (D-15) | a day to several days | one retranslation into `gen/clang` (MSVC's build untouched) | L2a, L3a; **D-14** (LLVM); the machine free | — |
| 6 | **L1** Wine smoke test in a container (checkout and `extracted/` mounted read-only, a scratch volume over `build/`). **Done** 2026-10-02 (FINDINGS "Wine"): Wine 10.0, the self test, replay 23/23 and `title --check` all pass | hours | none | **D-13**; the machine free | optional Proton session on a Deck |

**M4b pays only once a non-Windows build is a goal:**
- **L6:** renderer determinism, `plat_f2i`, and CORE-MATH `exp2f`/`log2f`. It changes Windows
  arithmetic too. **Done** 2026-10-02 (FINDINGS "L6"): every leg draws the pinned frame and prints
  the pinned libm hashes on `l6-determinism`; the mutations red on `l6-mutation`.
- **L7:** the POSIX layer's first part. **Done** 2026-10-02 (FINDINGS "L7"): green on
  `l7-posix`, the mutation red on `l7-mutation`.
- **L9:** its second part, after M1's and M3's files have settled. **Done** 2026-10-05 (FINDINGS
  "L9"): mods load as `mod.so`, `SOA_WAV` writes, and `soa.ini` is found, under gcc on Linux.
- **L10:** native Linux with SDL3. **Done** 2026-10-05 but the owner's windowed session (FINDINGS
  "L10"): gcc builds the port in a container on this PC; the self test, replay 23/23 at 1-8 threads
  and `title --check` pass; and the SDL3 window, pads and sound run under Xvfb.
- **L12:** specified 2026-10-05 in [specs/android.md](specs/android.md), with R5, as L12a to L12g, and
  reviewed once against the code. The first four slices need no phone: Linux in a container, then the
  emulator installed here. **The owner's answers of 2026-10-05:**
  - **the devices:** a Galaxy Z Fold 8 and an AYN Thor (D-30);
  - **the player's compiler for the game library:** llvm-mingw plus this repository's own Android
    sysroot (D-31);
  - **the floor:** Android 13 (D-32);
  - **the app's package name and release key:** the owner asked for an explanation first (D-33).
  **L12a is done** (FINDINGS "L12a"): a split build loads the game through one table on Linux, and the
  self test, replay 23/23 and `title --check` pass on it. **L12b is done** (FINDINGS "L12b"):
  `recompile.py --cc android-arm64` builds and checks the phone's game library in about a minute, the same
  bytes twice. **L12c is done** (FINDINGS "L12c"): the APK runs the port on the x86-64 emulator; the self
  test, the replay 23/23 at 1-8 threads, the title from a script and from the keyboard, Home and back,
  and the MEM1 guard under ART pass, and five faults no desktop had shown were found and fixed there.
  **L12d is done** (FINDINGS "L12d"): on the emulator the first run imports the game library and the disc
  through the app's own picker, each refusal in the player's words, the disc read in place through its
  descriptor; since its stop box, a run the disc layer stops mid-play (exit 9) says why on the screen. **Next: L12's Done on the
  Thor,** which needs the owner; without the owner, R5's own Android sysroot, as the owner answered (§0):
  R5-0, R5a and R5b are done, and R5c is built but for its run on the owner's PC and the first bless of its words
  ([specs/android-sysroot.md](specs/android-sysroot.md)).

The portability spec orders them straight after M4a, and does not tie them to the GPU decision. **This
plan runs them after the gate by default** (D-10), for two reasons:
- **L6 is a risk with no payoff yet.** It changes the Windows renderer's arithmetic for a benefit that
  exists only once a replay runs off Windows.
- **L7 and L9 are only exercised by the Linux CI leg** until L10 exists, and L10 waits for G2.

Run after the gate, they land when G1 and G2 say whether Linux or Android is coming, and the gate comes
about 1.5 weeks sooner. If you would rather follow the portability spec's order exactly, answer D-10
"M4b before M5".

**Gated, not scheduled:**
- **L10**, native Linux: gate G2 (SDL3). **Done** 2026-10-05 but the owner's windowed session (FINDINGS "L10").
- **L11**, ARM64 on a device: hardware you name.
- **L12**, Android: gate G1 answering A, gate G3, and Android as a goal (all three since 2026-10-03), and G3's builder. **Specified** 2026-10-05 in specs/android.md.

**The order question the portability spec asked (its Q8).**
- **(a) L2a in M1:** recommended here (D-12).
- **(b) L2 before H17a:** not recommended by default. It would put portability work ahead of the disc
  layer and delay 60 fps by 2 to 5 evenings. It is a preference, not a dependency: L2 converts what
  H17a added.

### C5. M5: the GPU spike, then the gate

**What you get:** a decision taken on measurements. For each captured frame:
- whether a GPU renderer's picture agrees with the CPU one's, under a checker frozen and proven able to
  fail before any GPU picture exists;
- whether the game's hard features (logic ops, copies of the picture into game memory) are exact on
  the GPU;
- GPU milliseconds a frame on your Z1 Extreme's GPU;
- four side-by-side pictures for you.

**Before it starts, four answers** (section D1):
- whether Android is a firm goal (D-17): that picks Vulkan or Direct3D 11;
- whether the build may fetch Vulkan's headers and a shader compiler (D-18);
- whether a GPU picture judged by a tolerance is acceptable (D-19);
- whether three to four weeks of evenings may go to it (D-20).

| # | Slice | Size | Rebuild | Needs first | Owner |
|---|---|---|---|---|---|
| 1 | **V0** the frame oracle (`tools/imgdiff.py`), thresholds frozen by mutations; the benchmark references opened. **Done** 2026-10-02 (FINDINGS "V0"): 3.12's metric plus a filter test, which a shift and a second blur needed | a day | none | C5c, or C5a refuted (the references are the corpus as it will stay) | — |
| 2 | **V1** the captures the corpus lacks: menus, scene-to-texture, a mask effect with casters, kept as consecutive frames. **Done** 2026-10-02 (FINDINGS "V1"): a battle's start and its 30 chained frames, and a mask frame; it found the copy-stride defect | a day | none (live runs, one at a time) | V0; C5b, or C5a refuted (then no mask capture with casters) | — |
| 3 | **V2** the seam: `gxr_cmd.h`, a reachable zero-worker path (`SOA_GXR_INLINE`), the passthrough backend, copy clears as their own commands, `tex_gen`. **Done** 2026-10-03 (FINDINGS "V2") | a day to several days | `--link` | L2; H17a (which added `DrawCmd.efb`; V2 moves it into the header and does not redo it) | — |
| 4 | **V3a** headless Vulkan harness: fetch, build, the EFB pass with CPU clipping, geometry self test. **Done** 2026-10-03 (FINDINGS "V3"): 15 scenes, coverage exact away from edges on the Z1 Extreme's GPU, thirteen mutations red | several days | none | V2; D-17 "yes" or unanswered | — |
| 5 | **V3b** the exact differentials: `tevdiff`, `copydiff`. **Done** 2026-10-03 (FINDINGS "V3"): 100,000 TEV cases and 25,600 copies, 0 mismatches; every EFB copy is now the compute copy | several days | none | V3a | — |
| 6 | **V4a** the spike on the 21 captures with no texture copies: draws, textures, depth, fog, blend, screen copy. **Done** 2026-10-03 (FINDINGS "V4"): 21 of 21 pass V0 on the first run; one LOD blind spot (the sky pair) and the alpha mutation short of five, both listed | several days to week-plus | none | V0, V3b | — |
| 7 | **V4b** copies and logic ops, with poison and chain; V1's captures; the gate memo. **Done** 2026-10-03 (FINDINGS "V4"): 65 of 67 captures pass V0, 2 by design; logic ops exact three ways; every copy's RAM difference traced to the EFB; the battle transition chains; the owner's look judged right 2026-10-03 | several days | none | V4a, V1 | **Owner**: four side-by-sides |
| — | **Gate G1**. **Answered 2026-10-03: A, Vulkan** (§0) | — | — | V4b | **Owner** |

If D-17 is "no" before V3a starts, V3-V4 are built on Direct3D 11 (V3′/V4′), with the same Done
lines.

**The time box is three to four weeks of evenings.** If V4a has run past week-plus, stop, and take the
gate with V4a's numbers and a list of what V4b would have added.

**This order differs from the GPU spec's own recommendation.** specs/gpu-backend.md §8 proposed V2-V4 right
after the comfort pack. The pivot puts M2, M3 and M4a first, so the gate lands about 6 to 8 weeks later
than that spec suggested. D-10 offers moving M5 up: it needs only L2a, L2 and H17a first.

### C6. After the gate

| G1's answer | Next |
|---|---|
| **A. Vulkan** | V5 (**done** 2026-10-03, FINDINGS "V5": `SOA_GPU=vulkan` in `soa.exe`), V6a (**done** 2026-10-03, FINDINGS "V6a": the GPU on its own thread, 1.1 cores against 4.8), V6b (**done** 2026-10-03 but the owner's fifteen windowed minutes, FINDINGS "V6b"), V7 (**done** 2026-10-04 but the budget on a first launch, FINDINGS "V7, first" to "V7, fourth": the pipeline cache on disk, pipelines specialised by TEV shape, copy images and the landed count; the soak's second launch takes every pipeline from the cache, its first stalled 26-30 ms four times on states the driver never compiled; with cull, topology and depth as dynamic state, FINDINGS "V7, fifth", once), V8 (**done** 2026-10-04 but M8's overlay, H8's pacing at 60 or 120 Hz and the owner's session: the GPU presents to the window, FINDINGS "V8, first", P5a's filters a GPU pass at the size it draws, FINDINGS "V8b"), V10 (**done** 2026-10-04, FINDINGS "V10": logic ops routed by draw where the device lacks `logicOp`, the interlock for a draw that may overlap itself), V12 (**done** 2026-10-22 but the owner's look at 60 or 120 Hz, FINDINGS "V12": H17's in-between images drawn and shown by the GPU, the game at full speed with them), V9a (**done** 2026-10-04 but the owner's look, FINDINGS "V9a": `SOA_GPU_SCALE` 2 and 3, each 3x centre sample held to V0 on 65 of 67 captures with the by-design pair the same; V9b, the wide EFB, waits for M10): about 4 to 6 weeks to a live GPU renderer at native resolution. Then V8 (present from the GPU), V9 (2×/3×, widescreen), V10 (logic ops without `logicOp`) and V12 (H17 on the GPU), about 4 to 6 more, as D-26 allows. L10-L12 per G2, G3 and Android |
| **B. Direct3D 11** | The same on D3D11 (porting the spike first, week-plus, if it was built on Vulkan); no Android |
| **C. Not now** | H15d resumes at its next step, then H16 (A3). The oracle and the seam stay |
| **D. Not ever** | As C, and PLAN.md says so |

**M4b (L6, L7, L9) runs after the gate** when G1 or G2 points off Windows: Android, native Linux or
ARM. If neither does, it stays parked with L10-L12.

**Whatever the answer, a second choice follows:** the GPU build first, or gameplay milestone 2 first
(PLAN-GAMEPLAY-MODS §E). Gameplay milestone 2 opens with M8 and M7a/b (the overlay and the in-game
actions, which many later slices need), then T9, T1 (disc-layer I6/I7) and R0, then retranslation batch
A.

### C7. The parking lot: planned elsewhere, not scheduled here

These stay in their plans with their text intact. Naming them here means nobody takes silence for
cancellation. Each returns on the condition shown.

| Item | Returns when |
|---|---|
| H9 | owner session A or D shows judder |
| H11's guest half | H20 shows its battery cost, or with M19 (A5) |
| H13's rest, H13c | A2's condition |
| H15d, H16 | A3's condition |
| M6, M7a/b, M8, M9, M10, M12-M17, M3d | gameplay milestone 2 onward, M8 and M7a/b first |
| F4-F7 | a mod needs a function changed inside |
| S4b, S5-S9 | nights are free for soaks; S6 needs you for Task Scheduler |
| Gameplay milestones 2 to 7; K3, K5, K10, P8, P13, P14, T7, T12, R7, R9, X9 | after the gate (C6) |
| PLAN.md tracks B, D, E, F; G3-G7 | G3's answer for G4; otherwise as before |
| Disc I4/I5 | G5; I6-I8 with gameplay milestone 2 |
| Portability M4b (L6, L7, L9) and L10-L12 | after the gate, when G1 or G2 points off Windows (D-10, C6) |
| L5 (one `SOA_FMA` macro) | the next planned retranslation (an H13 reopen, or gameplay batch A). No slice in M1-M5 is planned to retranslate `gen/` (L3b's retranslation is into `gen/clang`); if C5b's restated rule needs a hook, L5 can ride that |
| GPU V5-V12, V11 | G1 |

### C8. Owner time, batched

| Sitting | When | About | What happens |
|---|---|---|---|
| **Decision sitting 1** | Now, early in M1 (C5a, P6b and P1a need no answer) | 30 to 45 min, no play | Eight questions, most of them yes or no: **D-1** (approve this order) and **D-10** (or take the GPU answer sooner); **D-2** (the handheld and its refresh rate; then set the display to 60 or 120 Hz); **D-5** (`soa.exe` holding your executable); **D-12** (L2a early); **D-13** (Docker or WSL for Wine); **D-14** (install LLVM); **D-17** (is Android a firm goal?). Everything else defaults (D6), and you can overrule a default at any later sitting |
| **Session A** | Mid-M1, after M18, CH1, H19a, M5b and M19 | 60 to 90 min on the handheld | **H8**: 15 minutes windowed, and your verdict. **M5**: a setting on and off without a terminal. **M5b**: double-click start; `unfocused = mute`. **H19a**: F11, Alt+Enter and the chord; resize; Escape in fullscreen. **CH1**: the pad in slot 1 or 2. **M18**: rumble in a battle with the game's Vibration on and off. **M19**: sleep a minute in the field. **I2**: run `extract.py --prune-loose --dry-run`, then for real (D-28). Optionally play with P1 and P11 on, and keep the log (D-25) |
| **Session B** | End of M1 | about 60 min, with Dolphin at hand | **P10b**: two pads, one battle (Parsec optional). **M11a**: turbo feel and music pitch. **P3**: import a Dolphin save, and export one back to Dolphin. **C5 (optional)**: the same scene in Dolphin and the port, a character in sunlight and a menu over a field (D-29), which feeds C5b/C5c. P5a at a glance |
| **Look C** | M2, after C5b | about 20 min, no play | **C5c**: open each changed frame beside the old one; the bless commit says you did. **Done 2026-10-01:** all 16 judged right |
| **Session D** | M2, after H17b | about 30 min windowed, at 60 or 120 Hz | **H17b**: does 60 look right? A list of anything wrong, which is H18's input. Judder here reopens H9 |
| **Gate sitting** | After V4b | about 30 min | Four side-by-sides; **G1**; then D-26 (2×/3×) and, if the answer is A with Android or Linux, G2 and G3. **Done 2026-10-03:** five side-by-sides judged right; G1 A; D-26 and D-27 answered (§0) |

**Optional, not a gate:** the Proton session on a Deck, if you have one (L1).

**While you use the machine** for any of these, the implementation session runs nothing.

---

## D. Decision gates

### D1. G1: the GPU backend

| | |
|---|---|
| **When** | After V4b (end of M5). Four questions come first: D-17 before V3a (it picks the API); D-18, D-19 and D-20 before M5 starts |
| **You see** | V0's per-capture verdicts, with each failure classified as by-design or defect. V3b's exactness counts. Whether the logic-op fallbacks match native. GPU and CPU milliseconds a frame, interleaved in one session. Energy per drawn frame, if H20 has landed. Four side-by-sides |
| **Choices** | **A** Vulkan; **B** Direct3D 11; **C** not now; **D** not ever (specs/gpu-backend.md §8) |
| **It decides** | V5+; whether H15d and H16 return (A3); whether L12 can ever be playable; V8/V9 (2×, 3×, unsqueezed widescreen) |
| **If unanswered** | C: nothing new is built, the oracle and the seam stay, and H15d/H16 stay deferred until you answer |
| **Answered** | 2026-10-03: **A** (§0) |

### D2. G2: SDL3 (gameplay Q6 = portability Q6)

| | |
|---|---|
| **When** | Before L10. Nothing in M1-M5 needs it |
| **Choices** | SDL3 (fetched and hash-pinned at build time, never in `vendor/`) behind the existing window, pad and audio seams for Linux and Android, and possibly Windows; or Windows.Gaming.Input or Steam Input for non-XInput pads; or no |
| **It decides** | L10 (native Linux), L12's input and audio, and non-XInput pads on Windows |
| **If unanswered** | No SDL3. Linux stays headless in CI, and Windows stays Win32 |

### D3. G3: distribution (gameplay Q3, PLAN G4)

| | |
|---|---|
| **When** | Before anyone else gets a build, and before L12 |
| **Choices** | Source only, built on each player's machine (today); a runtime-only APK that loads a player-built game library (android-and-native.md §4); prebuilt binaries, which conflict with SPEC §2 rule 2 |
| **It bears on** | I3 (after it, `soa.exe` holds your copy of the executable verbatim, so never share it); portability Q3 (the default compiler); L12 |
| **If unanswered** | Source only |
| **Answered** | 2026-10-03, on the owner's instruction to take the easiest path for all players: a prebuilt runtime that builds the game from the player's disc on their machine, and a runtime-only APK (§0; research/distribution.md) |

### D4. G4: the handheld and its refresh rate (gameplay Q1 = comfort Q-O4)

| | |
|---|---|
| **When** | Now, at sitting 1 |
| **Why now** | H8 found your display running at **85 Hz**, where 30 fps cannot be paced evenly (FINDINGS "H8"). H19a's run (63661a0) found it is a **3440×1440 ultrawide**, so the question is also whether you play on that monitor, on the handheld's own screen, or on both. H8's verdict, H17b's pacing target and M11a's presenter all assume 60 or 120 Hz, and H19a's default window size depends on the screen. A ROG Ally or Ally X (7 inch, 1920×1080, 120 Hz) and a Legion Go (8.8 inch, 2560×1600, 144 Hz) need different defaults, and at 144 Hz the game paces unevenly until H9 |
| **It decides** | H19a's defaults, the display for sessions A and D, whether H9 is needed, and M11a's presenter table |
| **If unanswered** | H19a picks the largest whole multiple of 640×480 that fits, and the sessions run at 60 Hz, which you set before session A |

### D5. G5: the disc store format (disc Q1, Q2, Q4, Q7)

| | |
|---|---|
| **When** | After M3 |
| **Choices** | Stop after I3: `disc.iso` stays and a mismatch is refused. Or build the store as shipped: I4 and I5, about 2 weeks, giving integrity checks and one file to copy to another device, and saving about 28 MB, not space. Or build it recompressed, which needs a third-party decoder: the same kind of question as SDL3. Also: a per-file hash list in `config/` or not, and whether scrubbed dumps are accepted |
| **If unanswered** | Stop after I3. Build the store when Android or the Deck is firm |

### D6. The decision register: every open owner question, merged

The specs ask about forty questions between them, and several are the same question under two
numbers. **Only the questions in bold are asked at sitting 1;** every other row's default applies
until you say otherwise.

| Id | Question | Source ids | Needed by | Default if unanswered |
|---|---|---|---|---|
| **D-1** | Approve this order | pivot; android §7 | now | this order |
| **D-2** | Which handheld; which refresh rate you play at | gameplay Q1, comfort Q-O4 | H8's check, H19a, H17b | D4's default |
| D-3 | Relative paths and the default card mean "inside the SOA folder" | comfort Q-O1 | M5b | yes |
| D-4 | Escape in fullscreen leaves fullscreen; should quitting need confirming? | comfort Q-O3 | H19a | leaves fullscreen; no confirmation |
| **D-5** | `soa.exe` may hold your copy of the executable (never shared) | disc Q5 | I3 | **answered 2026-10-05: yes** (§0); I3 may start |
| D-6 | Chord layout: View+LB fullscreen, View+RS turbo, LB to skip text | comfort Q-O5 | CH1 | as proposed |
| D-7 | Rumble on by default, at strength 100? | comfort Q-O2 | M18 | 100, with the game's option deciding |
| D-8 | Auto-advance delay | comfort Q-O6 | P11 | 1.5 s |
| D-9 | Turbo: battles only or sailing too; from the settings file or the chord only | comfort Q-O7 | M11a | battles; both switches |
| **D-10** | Where M5 goes. (a) After M4a, with M4b after the gate. (b) Sooner: right after M2 (only L2a and L2 first), with M3 and M4 after the gate. (c) The portability spec's order exactly: M4b before M5 | GPU §8 and portability §6 against the pivot | M2's end | (a), recommended (C4) |
| D-11 | Picture options: which matter; co-op's default slot | comfort Q-O8, Q-O9 | P5a, P10b | flash limiter and sharp first; slot 1 (the second party member) |
| **D-12** | L2a (hours) in M1 | portability Q8(a) | M1 gap | yes (recommended here) |
| **D-13** | Docker Desktop or a WSL distro for the Wine test | portability Q1 | L1 | **answered 2026-10-02: Docker Desktop** |
| **D-14** | Install LLVM for the clang-cl build | portability Q2 | L3b | **answered 2026-10-02: no install; L3b used the NDK's clang-cl 19.0.1** |
| D-15 | clang-cl as the default compiler, if it is exact and faster | portability Q3 | after L3b | **answered 2026-10-02: the owner plays `gen/clang/soa.exe`; MSVC stays the tools' default and the build that pins the hashes** |
| D-16 | ARM hardware that matters | portability Q4 | L11 | none |
| **D-17** | Is Android a firm goal? | portability Q7 = GPU Q-V1 | V3a (the API); L12 | Vulkan for the spike (gpu-backend V3a's rule); L12 stays gated |
| D-18 | The build may fetch Vulkan headers and glslang into `vendor/` | GPU Q-V3 | V3a | **settled by §0 (2026-09-30): Vulkan and a build-time shader compiler are allowed, fetched, never committed** |
| D-19 | Accept a GPU picture judged by a tolerance, with the CPU renderer as reference | GPU Q-V4 | V0 | **answered 2026-10-02: yes** |
| D-20 | Three to four weeks of evenings for the spike | GPU Q-V5 | M5 | **answered 2026-10-02: yes, start M5** |
| D-21 | CPU floor: keep x86-64 with SSE4.1 checked at run time, or require AVX2 | portability Q5 | an H13 reopen, L5 | keep today's floor |
| D-22 | Store format, per-file hashes, scrubbed dumps | disc Q1, Q2, Q4, Q7 | G5 | D5's default |
| D-23 | Text deltas for disc files | disc Q3 | I7 (gameplay milestone 2) | yes, as specified |
| D-24 | H18 follows H17b and is not held by the GPU gate (A4) | this plan | M2 | yes |
| D-25 | Keep a long play log, to count guest threads | portability Q9 | any time | yes, please |
| D-26 | 2×/3× resolution and unsqueezed widescreen wanted | GPU Q-V2 | V8/V9 | **answered 2026-10-03: 2×, 3×, 16:9 and 21:9** (§0) |
| D-27 | GPU build or gameplay milestone 2 first, after the gate | this plan | C6 | **answered 2026-10-03: the GPU build first** |
| D-28 | Delete the loose tree (I2), and later `disc.iso` and your original dump (I5) | disc Q6 | session A; I5 | nothing is deleted without you; the commands check first |
| D-29 | A Dolphin comparison for C5 | GPU Q-V6 | session B | **answered 2026-10-01: not before C5c's bless.** The shadow C5b seemed to lose is drawn (FINDINGS "The shadows were drawn out of order") |
| D-30 | The Android device for L12's Done | android Q-A1 | L12's Done | **answered 2026-10-05: a Galaxy Z Fold 8 and an AYN Thor**; the Thor, the target's floor, first |
| D-31 | How a player's PC compiles the game library for Android | android Q-A2 | R5's packaging | **answered 2026-10-05: llvm-mingw plus this repository's own Android sysroot** |
| D-32 | Android 13 or newer (`minSdk 33`) | android Q-A3 | L12c | **answered 2026-10-05: yes** |
| D-33 | The app's package name and release key | android Q-A4 | before anyone else installs the APK | a working name and the SDK's debug key; the owner asked for an explanation first (android.md §6) |
| D-34 | How R5's Android sysroot is made and shipped | R5 | R5 | **answered 2026-10-07: built where it is used**, from pinned sources, by the script every machine runs; the stub libraries from `config/seam.txt` at each link. Not published as a release asset. *Read as every machine that uses it, the player's PC included:* the package carries bionic's 44 pinned files, and the player's PC builds the sysroot from them, offline, in under two seconds, on its first Android build (R5b); the owner is asked whether that is what was meant |
| D-35 | The sysroot's licences: Apache-2.0, Sun's fdlibm notice, a NetBSD 4-clause text and Linux UAPI headers under GPL-2.0 WITH Linux-syscall-note, beside BSD | R5 | R5's packaging | **answered 2026-10-07: shipped, with their texts in `licenses/`** |
| D-36 | The library L12's Done runs on the Thor | R5 | L12's Done | **answered 2026-10-07: built through R5's route** (llvm-mingw and the sysroot), so the session proves both |
| D-37 | What the PC session leads with, beside the Android path | owner, 2026-10-14 | the PC track | **answered 2026-10-14: make it 100% first**: scripted runs into what no run has reached, fixing what breaks, and one owner sitting at 60 or 120 Hz; then mods, 60 fps or widescreen, the owner's choice (§0) |
| D-38 | What the cloud session takes on after R5c | owner, 2026-10-14 | the cloud track | **answered 2026-10-14: the mod framework**: the mod tests without MSVC, then M16, M17, M6 and T10, each proven on the owner's PC (§0) |
| D-39 | Whether hand decompilation goes broader | owner, 2026-10-14 | F4-F7 | **answered 2026-10-14: keep it targeted**: only what a mod must change on the inside |
| D-40 | What the PC session takes next, with the mod framework done and step 3 waiting on the owner | owner, 2026-10-21 | M8 | **answered 2026-10-21: M8, the in-game menu**, ahead of 60 fps (H17a) and widescreen (M10); built while the owner is away, its windowed Done at the next sitting |
| D-41 | What follows M8 | owner, 2026-10-22 | H17a | **answered 2026-10-22: 60 fps** ("60fps go"): H17a, interpolation headless, its spec written first; H17b's windowed Done at a sitting with the display at 60 or 120 Hz |
| D-42 | How 60 fps continues, the CPU renderer reaching 32 to 43 images a second with interpolation (FINDINGS "H17a") | owner, 2026-10-22 | H17b, V12 | **answered 2026-10-22: H17b, then V12**: the window side first (presenter, cut detector, repeat when over budget, the `soa.ini` key), which serves any renderer; then V12, the in-between images on the Vulkan backend, for a real 60. H17b's "60 images a second" Done is restated in its spec for the CPU renderer's measured reach |
| D-43 | What follows 60 fps (H17a, H17b, V12 built) | owner, 2026-10-22 | gameplay milestone 2 | **answered 2026-10-22: the gameplay core** (PLAN-GAMEPLAY-MODS milestone 2's T9, T1, R0, batch A ...), ahead of widescreen (M10, V9b) and M7a/b; T9 first, its spec written first |
| D-44 | Gameplay Q2, the save promise: X2's vanilla-safe fallback, or the honest wording | owner, 2026-10-23 | X2 | **answered 2026-10-23: the honest wording now.** Vanilla saves always load anywhere; a mod's save loads in the port with its mods and says which is missing without them. X2 builds the save-now location fallback M7a needs and pass-through; the mod-map and placeholder-gear fallback waits for the first mod that needs it (N7, N1) |
| D-45 | What follows the event track's E2, and whether 60 fps should be the game's default | owner, 2026-10-25 | 60 fps, then E3 | **answered 2026-10-25: "I want the 60fps finished next"**, ahead of E3; and, asked about the display: "Research other recomps and decomps and see how they implemented 60fps across devices not just what I have or own. 60fps should be the games new default right?" The research is [research/60fps-across-ports.md](research/60fps-across-ports.md). The session's reading, which the owner said "go" to: 60 becomes the default on the GPU renderer once four things are done (a display-rate mode for any refresh, a visible fallback, the classes session D finds, Android asking for 60), the CPU renderer staying at 30 |
| D-46 | What the PC session builds after the event track (E3, 2026-10-26), with 60 fps waiting on session D and a phone | §0, HANDOFF | the next slice | **answered 2026-10-27: "Narrow to mods"**, asked once the owner had found another recompilation of the game (github.com/ogdanimal/SkiesOfArcadiaLegends-Recomp) already playing it on their devices: play there; this repository is the mod platform, milestone 3's difficulty and boosts first; the play path in maintenance; widescreen and 60 fps polish dropped (§0). The question first prepared, before that port was weighed: Researched the night before, one brief a candidate and a synthesis: **widescreen** (D-26's 16:9 and 21:9; every player on every target screen, all wider than 4:3; a no-build test first, WS0, of the game's own aspect word at `0x80345894`, which the translated code shows both frustum builders and the cull reading; about 1-2 weeks for both renderers if it holds, the GPU's sharp wide picture (V9b) week-plus more, the plan's hook route about 4-6 weeks if it does not [I]); **milestone 3** (difficulty, boosts, battle information, the Captain's Log, a rebalance: about 4-6 weeks [I], no slice specified, needing a way for mods to draw and a route for edited enemy files, and no Android player until L12g); **I7** (text deltas: a day to several days, finishing milestone 2's list, which named T1's I6 and I7, though no mod needs a delta yet); **R2** (new statuses and AI by thunk, after X1: week-plus, for mod authors). The session's recommendation, by the owner's rule: **widescreen**, WS0 first; milestone 3 the runner-up. **WS0's first look, the same night** (FINDINGS "WS0, first look", no build): the value is 1.1 at 4:3 and nothing rewrites it once set; 0.825 gives 16:9 with shapes kept to the pixel (the community code's 0.75 is 9% too narrow), and the view widens with nothing cut off at the old edges; the page is `build/ws0/index.html` |
| D-47 | Whether to use the other developer's CC0 decompilation and continue decompiling | owner, 2026-10-27 | the next slices | **answered 2026-10-27: "Import their names + notes"**, after being told a decompilation never removes the need for the disc: their function names and research notes into this repository, credited; decompilation stays targeted (D-39); matched code goes back to their CC0 decomp if it grows (§0) |
| D-48 | Resuming active PC + Android parity alongside custom content expansion | owner, 2026-12-15 | `L12f`, `L12g`, `L12i`, content track | **answered 2026-12-15:** resume active **Native PC + Android parity** (physical **AYN Thor** bring-up, `L12g` Android mods, `L12f` SDL3/Android Vulkan, and **`L12i` AYN Thor Dual-Screen Companion** in [specs/android-dual-screen.md](specs/android-dual-screen.md)) in parallel with the **Cross-Platform Custom Content Expansion track** (`X4` cap lifts, dynamic map warp, `I7` deltas, `T2+` content claims, `T4` `.sct` assembler, `T5` `.evp`/`.enp` compiler, vertical-slice content pack, and `T8` geometry pipeline), keeping all `guard.py` zero-game-data rules and MIT clean-room separation from GPL-3.0 `SkiesOfArcadiaLegends-Recomp` (§0) |
| — | Gameplay Q4, Q5, Q7-Q11 (licences, game-data boundaries, bounty, name, NG+, companion, "Encore") | gameplay G | gameplay milestone 2 onward | ask when that milestone starts |

**Questions for the implementation session,** collected so they are answered once:

| Question | Where it is asked | This plan's proposed answer |
|---|---|---|
| Q-I5: a card and walk for P1b | comfort | partly answered by the implementation session: `card-saved`'s a101b spot is zone 0 (the u16 at `0x8034740E`), and the step counter `0x80346D28` stayed 0 over 1,700 frames of scripted walking though Vyse walked. P1b needs another card and route in a rate-20 zone, for example the part-G card at 116a, where M1 fought. P1a's live Done peeks only the byte and does not depend on it |
| Q-I6: P10b's spike | comfort | first thing in P10b |
| Accept I5a's timing change? | disc impl 1 | open; until answered, "no": I5a stays off the default path and is not built (C3) |
| A mod refused after its files are placed | disc impl 2 | open |
| The built-in symbols in `test_memguard` and `test_profiler` | disc impl 3 | open |
| Block digests | disc impl 4 | open |
| I1 also finishes D2's disc-read list? | disc impl 5 | open |
| `SOA_DISC_LOG` as D2's default output? | disc impl 6 | open |
| Which of M5b and I1 lands first | disc impl 7 | M5b, in M1; I1 in M3 reuses its `aram_set_data_dir` |
| Who owns the on-device ISO importer | disc impl 8 | open |
| B1: `g_screen`'s single buffer | portability | **closed** 2026-10-22 by H17b's screen ring (FINDINGS "H17b") |
| B3: which retranslation L5 rides | portability | the first planned one |
| B4: the windows-11-arm image | portability | moot: Windows on ARM is outside §0's targets, so L8 has no such leg |
| B5: CORE-MATH or hand-written | portability | **answered 2026-10-02: CORE-MATH if MSVC builds it cleanly**, else hand-written (§0) |
| B6: `scenario.py --wrap` or a separate script | portability | taken in L1: `--wrap` on `run` and `replay` (FINDINGS "Wine") |
| B7: measuring clang-cl's call cost | portability | in L3b |
| B8: one seq_cst load | portability | open |
| B9: the self test's thread count | portability | open |
| Is C5a's log the cheapest confirmation? | GPU | answered: C5a as specified, first in M1, landed as 750cef0 |
| What else assumes `g_workers > 0` | GPU | answered in V2 |
| `gxr_cmd.h` acceptable before H17a? | GPU | no: after H17a, as here |
| H17a's routing through `DrawCmd.efb` | GPU | yes, in the H17a spec |
| Pad recipes for the camp menu and a battle transition | GPU | answered in V1 |
| Why the mask copies read 0x00 in some captures | GPU | answered at C5b |
| CI and glslang's 14 MB | GPU | open |

---

## E. Coordination between the two sessions

1. **Who does what.**
   - **The planning session** writes documents only: `docs/PLAN-NEXT.md`, `docs/specs/*.md` and
     their review logs. It never runs `gen\soa.exe`, `tools/scenario.py`, `tools/soak.py` or pytest. Its
     compile and web probes run in a scratch directory at idle priority, and never while the
     implementation session is timing.
   - **The implementation session** does all code, every run, every push, every status line in the
     plans, and FINDINGS.
2. **One `soa.exe` at a time on this machine** (CLAUDE.md). That includes:
   - Wine and Docker runs (L1);
   - clang builds' runs (L3b);
   - your play sessions, because the build machine is your handheld.
3. **One editor for `runtime/gxr*.c` and `runtime/gx.c`:** the implementation session. The planning
   session proposes through a spec and never edits them.
4. **Specs reviewed before work starts.**
   - Each slice starts from a reviewed spec. The four specs had two reviews each, then a consistency
     check with this file. New ones are written
     by the planning session and reviewed before the slice begins: the H17a spec, H20's Done, and
     M11a-skip's if it is needed.
   - At a slice's start, the implementation session re-reads its spec against HEAD. Drift (moved
     lines, landed prerequisites, a design the code overtook) becomes a one-line entry in that spec's
     review log, in the slice's commit.
5. **Git, on one shared working tree.**
   - `git pull --rebase` before every commit.
   - Commit only your own paths (`git add <path> ...`, never `git add -A`): the other session's
     in-flight edits sit in the same tree.
   - After any documentation edit, `git diff --numstat` (the CRLF trap, HANDOFF).
   - The planning session's commits are documentation only and are not pushed unless the owner asks.
     The implementation session pushes after CLAUDE.md's full pre-push list.
6. **Status in the same commit.** A slice's commit marks it done in the document that specifies it
   and in this file's tables, and fixes every copy of any count it moved.
7. **Hand-over notes.** At the end of a sitting each session names its commits to the other. The
   planning session re-bases its specs on the named commits before the next slice they describe
   starts.
8. **The spec conventions the implementation session asked for**, which every slice keeps:
   - every Done line names the command that checks it;
   - a performance claim comes from an interleaved A/B against a saved base exe, because the machine
     drifts about 15% within a day;
   - any new baseline says in its commit how it was inspected;
   - one commit per slice, with its tests;
   - no completion check compares two live runs (rule 7).
9. **Deviations are allowed and written down.** The implementation session may depart from a spec
   when the code says otherwise. The commit and FINDINGS say why, and the planning session folds it
   back into the spec.
10. **The cloud session and the PC session (2026-10-14, D-37 to D-39).**
    - **The cloud session** runs in Anthropic's cloud with the repository alone: no disc, captures, cards,
      Windows or MSVC. It pushes to its own branch, never to `main`, so CI runs there only when started by
      hand (`workflow_dispatch`). It builds and tests what needs no game data, and Windows programs under
      Wine. It writes FINDINGS for what it ran, and says in the same entry what waits for this PC.
    - **The PC session** merges the cloud branch into `main` at its start (a merge commit, never a rebase of
      the cloud's commits), reads CI on the merge, and runs whatever the cloud's FINDINGS left for this PC
      before calling a slice done. It keeps every rule above, and CLAUDE.md's.
    - **Before each push, the cloud session merges `main` into its branch**, so the PC's merge stays a fast
      one. Both append to FINDINGS, HANDOFF and this file, and a conflict there keeps both sides' text.
    - **One file, one session:** `runtime/`, `src/`, `config/` and `tools/scenario.py` are the PC session's
      while it works on them. The cloud session's mod-framework slices touch `runtime/mod.c` and
      `soa_mod.h`, so each starts by saying so in HANDOFF; the other session leaves those files alone until
      it lands.

---

## F. Concerns, stated plainly

**Your time is the scarcest thing in this plan.**
- **What is already waiting on you.** Two pieces of work are built and waiting for your check: H8's
  presenter, which also needs the display off 85 Hz, and M5's settings file. The comfort pack adds
  eight more checks that only you can do: M18, CH1, H19a, M5b, M19, P3, P10b and M11a (the device,
  two pads, a Dolphin save, a sleep, turbo feel).
- **The questions pile up.** The four specs and the gameplay plan ask about forty questions between
  them, some twice under different numbers.
- **What this plan does about it.** It asks eight questions now and gives every other one a default
  (D6). It batches your checks into two play sessions, one short look, one windowed session and the
  gate (C8).
- **If a session slips,** the slices it checks stay "done but for the owner's check", the way M5 is.
  The next milestone does not wait for it, except H17b (it needs the display rate) and I3 (it needs
  D-5).

**Plan sprawl.**
- **The count.** There are now nine planning documents, with over 8,000 lines of specs and plans
  between them.
- **Ids collide.**
  - "Q3" is distribution in the gameplay plan and the default compiler in the portability spec.
  - "Q1" is the handheld in one and Wine in the other.
  - The same slice goes by several names: M5b is PLAN-GAMEPLAY-MODS's "M5 amendment", T1 is I6-I8,
    and L0 is N4.
- **The mitigation.** This file is the only place that orders things. D6 gives every owner question
  one id, B1 says which document owns which slice, and B3's pointer edits close the old "what next"
  lines.
- **The risk that remains is drift.** A slice can land without its status line: P6 landed without
  the spec's three additions, a live example (they followed as P6b, 79c9ad8). Hence E6's same-commit rule.

**Baselines drift across compilers, and one baseline is about to move on purpose.**
- **The pinned hashes are MSVC's.** The 23 pinned hashes are MSVC `/fp:strict /O2` output of the CPU
  renderer. clang-cl (L3b), Wine (L1), Linux and ARM (L10, L11) must reproduce them bit for bit and
  may never bless them. L3a makes `--bless` refuse any exe but `gen/soa.exe`.
- **L6 changes Windows arithmetic.** Its own `exp2f`/`log2f` change 74,154 and 313,550 raw outputs,
  predicted to move no hash; a moved hash is opened, not re-blessed.
- **Every bless commit records the compiler version,** which L3b's `[boot]` line provides from then
  on. A Visual Studio update that moves a hash is a question to answer, not a new baseline.
- **C5c re-blesses the corpus itself, as a first bless.** Every spec's contract then means the new
  manifest. Done lines that name specific captures must be re-read after C5c: V0's perfset-copy line and
  the distinct-frame counts in gpu-backend 2.2, V4a, V4b and V10, and V4b's list of 8 mask-effect
  captures. (P5b's "all 23 move" runs in M1, before C5c.)
- **The GPU frames are never pinned.** V0 freezes its thresholds before any GPU frame exists.
- **More new baselines,** each a first bless whose commit must say how it was inspected:
  `config/libm.tsv` and the synthetic frame hash in `render_driver.c` (L6); `config/GEAE8P/disc.yml`
  (I4); V0's frozen thresholds and opened benchmark references; V1's gpuset references.
- **Speed figures are per compiler and per day.** MSVC's figures in FINDINGS and clang-cl's are
  comparable only when taken interleaved in one session.

**Two sessions editing the same files.** Only the implementation session edits code, so the conflict is
between its own slices and the specs that describe them, as those slices move lines under the specs.
The hot files in M1-M5:

| File | Touched by |
|---|---|
| `runtime/main.c` | P6b, P1a, M18, CH1, H19a, M5b, M19, P5a, M11a, I1, I3, L3b, L7, V5 |
| `runtime/settings.c` | nearly every comfort slice (a key each), M5b, L9 |
| `runtime/si.c` | P6b, CH1, M18, M5b, P10a |
| `runtime/window.c` | H19a, M18, M5b, M19, CH1, P10a, P5a, M11a, then V8 |
| `runtime/mod.c`, `soa_mod.h` | P1a, CH1, P10a, I1 (the SHA-1 move), I6, L9 |
| `runtime/gxr.c`, `gxr_tev.c`, `gx.c` | C5a, P5b, (M11a-skip), L2a, C5b, H17a, L2, L6, L8, V2 |
| `runtime/dvd.c`, `aram.c` | M5b, I1, I5a (only if agreed), L2 |
| `tools/guard.py`, `ci.yml` | T0c, I3, I4, I7, L4a, L4b, L8 |
| the count copies in README, TESTING, HANDOFF, PLAN, ARCHITECTURE and SKILL | almost every slice |

Specs cite line numbers at b071949 or c8274db, and the first `gxr.c` edit moves them. Specs also cite
functions by name, and E4's re-read at slice start is the check.

**Deferred work goes stale.**
- **What is deferred.** H15d stopped mid-way, H16 never started, H13's rest, H9, H11's guest half,
  M8, gameplay milestones 2 to 7, the disc store, L9-L12 and V5-V12 all wait months.
- **Why that is a hazard.** Their numbers age in the meantime:
  - the corpus changes at C5c;
  - H17 changes the guest thread's load;
  - the machine drifts 15% a day.
- **The rule this plan adds.** A deferred slice reopens only on its named condition (C7, A2, A3).
  When it does, its FINDINGS figures are re-measured first, interleaved, and its spec is re-read
  against HEAD before any code.
- **A risk to close cheaply now.** H15d's SIMD guard is the kind of thing that rots silently: clang
  has been unable to build `gxr_tev.c` since b377b1f, and nothing noticed, because no CI leg uses
  clang. L2a and L4a close that, and both have landed (5af18b3, 1192647).

**Scope creep.**
- **The pack has already grown.** The comfort pack grew from the gameplay plan's twelve milestone-1
  items to seventeen slices (P6b now standing for P6's remainder):
  - four items split in two: P1, P5, P10, and P11 with hold-to-skip;
  - M11a and T0c added.

  It is now about 4 weeks instead of 3. The disc layer has nine slices, and portability sixteen.
- **The rules that hold the line:**
  - each milestone's slice list is fixed here, and a new idea goes to the parking lot (C7), not into
    the milestone;
  - the GPU spike has a time box (C5);
  - H18 builds only the classes you list;
  - a slice that outgrows its size is split, not stretched;
  - the optional parts (the store, M4b, H9) are built only when their gate says so.
- **What to cut first if time is short:** M4b, H18 beyond its first class, P5a's CRT and
  colour-blind modes, and P1b's sky run.

**Other things you should know:**
- **The GPU decision is three to four months out** under the order you asked for. Android and 2×/3×
  resolution wait for it. D-10 is the way to have it sooner.
- **60 fps moves back by the comfort pack's length,** about 4 weeks, plus C5b and C5c if C5a
  confirms. If 60 fps matters more to you than the comfort pack, H17a can go first: nothing in M1
  blocks it.
- **C5 may show a visible defect the port has always had.** 8 of the 23 pinned frames would then
  have pinned it since the manifest was first blessed (specs/gpu-backend.md 2.8). That is exactly the
  "first bless" trap CLAUDE.md warns about, and it is why C5a runs first and C5c needs your eyes.
- **After I3, `soa.exe` contains the game's whole executable, verbatim.** It was never shareable,
  since it holds a translation of the code, but now it is a complete copy. Never attach it to an
  issue or send it to anyone.
- **The store (G5) is not a space saving.** I2 alone, in M1, gives the 1.42 GB back.

---

## G. Open questions about this plan itself

- **For the owner:** D-1, D-10 and D-24 are about this plan's own choices: the order, taking the GPU
  answer sooner, and H18's placement. The rest of D6 is the specs' questions, merged.
- **For the implementation session:**
  - Does A2's reopen condition (b) measure what it needs? The guest thread's time per real frame,
    plus the in-between build, against worker busy time.
  - Are A3's proposed thresholds reasonable for "too slow on a named target"?
  - Is H18's reading in A4 agreed?
  - The table in D6 lists the specs' own questions for you. The ones this order answers are marked
    there.

*Review: a consistency review across this file and the four specs was applied on 2026-09-25 at 012164a;
the specs' review logs list its changes. This file is also reviewed by the implementation session before
it lands as `docs/PLAN-NEXT.md`. Disagreements go in a review log at its end, not into silent edits.*
