# Sky Sanctum (`examples/mods/sky-sanctum`)

Phase 3 vertical-slice expansion mod demonstrating the `I7` build-time content
pipeline (`tools/soa/content_build.py` + `tools/mod.py stage`):

- **100% text sources** in git (`mod.ini`, `content.json`, JSON deltas, `.txt`
  field scripts, `mod.c`). Zero binary game assets are committed.
- **Overworld Sky Island** (`fldName` id `4099` + custom 3D vertex-colored crystal
  spire `fldIsland` id `499` compiled from `meshes/sanctum_spire.mesh.json` at
  `(750.0, 0.0, 2650.0)` near Sailors' Island `4002` across all 16 world phases
  `field/a099a..q.mld` excluding `099n`) + `M04099` injected into all 16 world
  script phases (`field/me099a..q.sct` excluding `099n`).
- **3-Room Custom Dungeon**:
  - `360a` (**Sanctum Antechamber**, built on `a101b.mld`): custom triggers
    (`3001` Ancient Reliquary, `6001` exit to `099a`, `6002` portal to `360b`)
    and custom random encounters (`field/a360a_ep.enp` + `field/a360a.ect`).
  - `360b` (**Sanctum Core**, built on `a028f.mld`): Restoration Crystal
    (`3001`), return portal (`6001`), Boss Altar (`6002` -> Event Battle `250`),
    and Pinnacle portal (`6003` -> `360c`, unlocked after defeating the Warden).
  - `360c` (**Aether Pinnacle**, 100% from-scratch via `T8` `mld_build` with zero base
    `.mld` from `meshes/aether_pinnacle.mesh.json` + `maps/a360c_build.json`): custom
    walkable `GRND` octagonal deck (`y = 0`), stone parapet & crystal pillars,
    Aether Monolith (`3001` Warden's Moon Blessing), and return portal (`6001`).
- **Multi-Phase Boss ("Aether Warden", Boss ID `247`, Event Battle `250`)**:
  - Uses `MG119.MLD` / `mg119.std` with validated 64-slot AI and custom stats
    (`18,000` HP, level `55`).
  - `mod.c` shifts the boss's 6 Moon Stone elemental multipliers (`actor +40..+51`)
    across 3 HP phases (100–60% Silver/Blue shield, 60–25% Red/Yellow overdrive,
    <25% rotating prismatic phase) and renders a top-screen M20 HUD banner.

## Staging

```powershell
python tools/mod.py stage examples/mods/sky-sanctum --data extracted --out build/staged-mods --target host,android-arm64
```
