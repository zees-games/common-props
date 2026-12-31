Shared props for the Gamespice games: models, their textures, the shared map textures and the sounds of props. One copy
here, instead of one in every maps repository. Asset page: <https://moddingcommunity.com/a/zee-common-props>

Requires Godot 4.7+.

> **Quality note:** assets are collected and converted by tools. Four tier packs are published
> (1.0.1); games use them only when a player has them installed.

![A sample of the prop models](docs/props.jpg)

A sample of 40 models. Authors of the CC-BY ones are in [CREDITS.md](CREDITS.md).

## What is in it

| Kind | Count in `catalogue.tsv` |
| --- | ---: |
| Models | 1872 |
| Shared texture files (PBR) | 2317 |
| Sounds | 48 |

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

Source bytes, before import and compression (`packs.py sizes [--tier T]`). Files and share are the default (1k) pack.

| Pack | Files | 1k MB | Of full | 512 MB | 2k MB |
| --- | ---: | ---: | ---: | ---: | ---: |
| airdrift | 4066 | 1484 | 41% | 1703 | 3981 |
| fatal-contact | 6002 | 2822 | 79% | 3121 | 5964 |
| hide-n-seek | 1220 | 410 | 11% | 478 | 1339 |
| lam | 2134 | 799 | 22% | 942 | 2797 |
| mg-wipeout | 1373 | 451 | 13% | 507 | 1323 |
| playlot | 3756 | 1326 | 37% | 1537 | 4182 |
| zombie-zone | 4896 | 1777 | 49% | 2046 | 5406 |
| full | 7539 | 3593 | 100% | 3955 | 7262 |

## Published packs

One raw-file pack per tier, members of the `zee-common-props` collection. Each holds every prop, split into download
groups `game-<name>`. Nothing is downloaded by default.

| Pack | Version | Files | Size |
| --- | --- | ---: | ---: |
| `gamemann/common-props-512` | 1.0.1 | 14923 | 3.7 GiB |
| `gamemann/common-props-1k` | 1.0.1 | 7542 | 3.3 GiB |
| `gamemann/common-props-2k` | 1.0.1 | 13325 | 6.8 GiB |
| `gamemann/common-props-4k` | 1.0.1 | 14802 | 20.3 GiB |

`packs.py build --full --raw --tier T` builds the source folder; gs-cloud `publish_pack.sh publish --raw --no-import
--kind pack` uploads it. Imported packs are about 5.7 times larger, so textures are decoded at run time.

Check a published pack before and after uploading it: fetch it with gs-cloud `tools/pack_fetch.py`, then
`tools/packs.py load --pack DIR --godot BIN` loads every glTF and GLB with the pack mounted and fails on any image
error. 1.0.0 left the JPEG images of the Sketchfab glTFs untyped, so Godot read them as PNG; 1.0.1 names the type.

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

### Sketchfab models

- `python3 tools/tiers.py sketchfab --out DIR --originals DIR2 --token-file F` downloads each original and writes
  `model.<tier>.gltf`, `model.mesh.bin` and `tex/` beside `model.glb` (the 1k). 512 and 2k are committed, 4k is not.
- 69 of 87 originals have textures larger than the glb's: 65 have a 2k tier, 21 a 4k tier. The rest stay at one level.

### Generated props (own, dotmap)

| What | How |
| --- | --- |
| Tiered packs | `python3 tools/packs.py build --game NAME --tier 512\|1k\|2k --out DIR`; `packs.py verify` checks every reference |
| 512, 1k, 2k (committed) | `python3 tools/rebake.py build`, then `rebake.py verify` and `rebake.py catalogue` |
| 4k, 8k (not committed) | `tiers.py build --tiers 4k --out DIR`, then `rebake.py build --tiers 4k --out DIR2 --pbr DIR` |
| Brighter derived sets | `python3 tools/tiers.py derive` writes `gs_paint_white`, `gs_paint_bright` and `gs_moss_light` |
| Built 4k output | staging02: `~/cp-tiers/out/<set>/4k` (surface sets), `~/cp-tiers/rebake4k` (own, dotmap) |

- `rebake.py` draws every opaque material with a CC0 set from `pbr-library`, tinted to its old colour; geometry is unchanged.
- Re-running keeps the sets already chosen. After changing its rules, restore `model-library/{own,dotmap}` first.
- A tint can only darken, so a colour brighter than its set takes a brighter derived set. `verify` compares every
  tier with the original colour (sRGB levels).
- `build` marks every `own/` glb with the gs-map-convert generator's version, so the generator leaves it alone. After
  that version changes, run `build` again: `verify` fails on a glb the generator would rewrite or did rewrite.
- A tiered pack stores `pbr-library/` as `pbr/` and rewrites the glTF paths.
- 4k is packed with `packs.py --extra DIR build ... --tier 4k`, where DIR holds the uncommitted 4k files laid out as
  this repository. 8k is not packed.

## How a game loads them

`GSMapStore` (gs-map) mounts the tier that matches `texture_quality` for the game's group:

```gdscript
GSMapStore.tier_pack = {"id": "gamemann/common-props-{tier}", "version": "1.0.1", "group": "game-<name>"}
```

With `tier_download` false (the default) a tier is used only when all of its group is already on disk. Ultra uses 4k.
