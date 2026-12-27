Shared props for the Gamespice games: models, their textures, the shared map textures and the sounds of props. One copy
here, instead of one in every maps repository. Asset page: <https://moddingcommunity.com/a/zee-common-props>

> **Quality note:** assets are collected and converted by tools. No pack has been published from this repository yet, and
> no game reads from it yet.

## Layout

| Path | Holds |
| --- | --- |
| `model-library/` | Prop models and their textures |
| `pbr-library/<set>/<tier>/` | Shared PBR texture sets |
| `sounds/toys/`, `sounds/map/` | Prop sounds and map stand-in sounds |
| `catalogue.tsv` | Every asset with licence, author, source, file count and size |
| `licence.json`, `CREDITS.md` | Licence of every file, and the CC-BY credits |
| `games/<game>.json` | What each game's maps use |
| `excluded.tsv` | What the games use that is **not** here, and why |
| `tools/packs.py` | Builds the packs |

## Licences

| Kind | Licence |
| --- | --- |
| Textures, sounds, most models | CC0-1.0 |
| 86 models | CC-BY-4.0, credit required (see [CREDITS.md](CREDITS.md)) |
| `tools/` | MIT |

Nothing from Valve or any other game's files. An asset whose licence cannot be established does not go in.

## Pack sizes

Source bytes, before import and compression (`packs.py sizes`).

| Pack | Files | MB | Of full |
| --- | ---: | ---: | ---: |
| airdrift | 4043 | 1398 | 42% |
| fatal-contact | 5978 | 2666 | 80% |
| hide-n-seek | 1185 | 384 | 12% |
| lam | 2115 | 753 | 23% |
| mg-wipeout | 1282 | 405 | 12% |
| playlot | 3733 | 1184 | 36% |
| zombie-zone | 4841 | 1556 | 47% |
| full | 7539 | 3321 | 100% |

## Building packs

Needs [gs-map-convert](https://github.com/gamespice-platform/map-convert) checked out beside this repository (or `--converter DIR`). Nothing is
published by these commands.

```sh
python3 tools/packs.py sizes
python3 tools/packs.py build --game zombie-zone --dry-run
python3 tools/packs.py build --game zombie-zone --out /path/outside/the/repo --import --godot godot
python3 tools/packs.py build --full --out /path/outside/the/repo --import --godot godot
python3 tools/packs.py scan --family /path/to/the/repos   # refresh games/*.json from the map manifests
```

## Texture tiers

| Setting (value) | Folder | Size | Stored here |
| --- | --- | --- | --- |
| Low (0) | `512` | 512 px | yes |
| Medium (1) | `1k` | 1024 px | yes |
| High (2) | `2k` | 2048 px | yes |
| Very High (4) | `4k` | 4096 px | no, build it |
| Ultra (3) | `8k` | 8192 px | no, build it |

- A surface tier is `pbr-library/<set>/<folder>/`. A model tier is `<stem>.<folder>.gltf` beside `<stem>.gltf` (the 1k).
- A tier exists only where the source has a native file at least that large; nothing is upscaled.
- `python3 tools/tiers.py build --out DIR` (surfaces) and `models --out DIR` (Poly Haven models) fetch and build;
  `verify --out DIR` checks real detail. Downloads are pinned in `tools/tiers.lock.tsv`.

### Generated props (own, dotmap)

| What | How |
| --- | --- |
| 512, 1k, 2k (committed) | `python3 tools/rebake.py build`, then `rebake.py verify` and `rebake.py catalogue` |
| 4k, 8k (not committed) | `tiers.py build --tiers 4k --out DIR`, then `rebake.py build --tiers 4k --out DIR2 --pbr DIR` |
| Neutral white paint set | `python3 tools/tiers.py derive` writes `gs_paint_white` (PaintedPlaster017, brightened) |
| Built 4k output | staging02: `~/cp-tiers/out/<set>/4k` (surface sets), `~/cp-tiers/rebake4k` (own, dotmap) |

- `rebake.py` draws every opaque material with a CC0 set from `pbr-library`, tinted to its old colour; geometry is unchanged.
- Re-running keeps the sets already chosen. After changing its rules, restore `model-library/{own,dotmap}` first.
- The gs-map-convert generator writes the old flat materials: rebake after regenerating.
- `packs.py` does not yet carry the `pbr-library` textures the 512 and 2k files point to.

## How a game should load them

1. Try its own pack (`--game <name>`): only what its maps use.
2. If that pack is unavailable, ask the full pack for the download group `game-<name>` only:
   `ensure(full_id, version, ["game-<name>"])`. It fetches that game's files and the few ungrouped ones, not everything.
3. Resolve paths against whichever pack mounted; the two mount under different roots.

gs-cloud has no automatic pack-to-pack fallback, so steps 1 to 3 are code in the game or a shared addon (not written yet).
It stores objects by SHA-256, so files two packs share should download once; this has not been checked on published packs.
