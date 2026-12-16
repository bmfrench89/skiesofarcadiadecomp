# Sky Sanctum (`examples/mods/sky-sanctum`)

Phase 3 vertical-slice expansion mod demonstrating the `I7` build-time content
pipeline (`tools/soa/content_build.py` + `tools/mod.py stage`):

- **100% text sources** in git (`mod.ini`, `content.json`, JSON deltas, `.txt`
  field scripts, `mod.c`). Zero binary game assets are committed.
- **Overworld Sky Island** (`fldName` id `4099` at `(750.0, 0.0, 2650.0)` near
  Sailors' Island `4002` in `field/a099a.mld`) + `M04099` injected into all 16
  world script phases (`field/me099a..q.sct` excluding `099n`).
- **2-Room Custom Dungeon**:
  - `360a` (**Sanctum Antechamber**, built on `a101b.mld`): custom triggers
    (`3001` Ancient Reliquary, `6001` exit to `099a`, `6002` portal to `360b`)
    and custom random encounters (`field/a360a_ep.enp` + `field/a360a.ect`).
  - `360b` (**Sanctum Core**, built on `a028f.mld`): Restoration Crystal
    (`3001`), return portal (`6001`), and Boss Altar (`6002` -> Event Battle `250`).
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
