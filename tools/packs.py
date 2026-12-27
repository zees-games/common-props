#!/usr/bin/env python3
"""Per-game packs from this repository.

  packs.py sizes                      size of every game's pack against the whole set
  packs.py build --game NAME --out DIR [--dry-run] [--import]
  packs.py build --full --out DIR [--dry-run] [--import]
  packs.py scan --family DIR          refresh games/*.json from the *-maps repositories under DIR

`build` makes a Godot project folder per pack (files laid out as GSMapStore reads them: pbr/, models/, sounds/) with
VRAM-compressed import markers, licence.json and credits.json. The full pack also gets groups.json with one download
group `game-<name>` per game. Nothing is published. The slicing and licence code is gs-map-convert's (gsbsp.storepack).
"""
import argparse, json, os, shutil, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GAMES = {"airdrift": ["airdrift-maps"], "fatal-contact": ["fc-dm-maps", "fc-surf-dm-maps"], "playlot": ["playlot-maps"],
         "zombie-zone": ["zombie-zone-maps"], "mg-wipeout": ["mg-wipeout-maps"], "hide-n-seek": ["hide-n-seek-maps"],
         "lam": ["lam-maps"]}
SCAN_SKIP = {".git", ".stores", "model-library", "pbr-library", "dist", ".godot", "textures", "screenshots", "node_modules"}
sp = None


def converter(path):
    global sp
    if not os.path.isfile(os.path.join(path, "gsbsp", "storepack.py")):
        sys.exit("packs: no gs-map-convert at %s (clone it beside this repository or pass --converter)" % path)
    sys.path.insert(0, os.path.abspath(path))
    sys.dont_write_bytecode = True
    from gsbsp import storepack
    sp = storepack


def catalogue():
    out = {}
    with open(os.path.join(ROOT, "catalogue.tsv"), encoding="utf-8") as f:
        head = f.readline().rstrip("\n").split("\t")
        for line in f:
            row = dict(zip(head, line.rstrip("\n").split("\t")))
            out[row["id"]] = row
    return out


def item_id(item):
    return "pbr:%s:%s" % (item[1], item[2]) if item[0] == "p" else "model:" + item[1]


def games():
    out = {}
    for name in sorted(os.listdir(os.path.join(ROOT, "games"))):
        with open(os.path.join(ROOT, "games", name), encoding="utf-8") as f:
            out[name[:-len(".json")]] = json.load(f)
    return out


def item_files(item):
    """[(path in this repository, path in the pack)] of one item."""
    if item[0] == "p":
        base = os.path.join(ROOT, "pbr-library", item[1], item[2])
        return [("pbr-library/%s/%s/%s" % (item[1], item[2], n), "pbr/%s/%s/%s" % (item[1], item[2], n))
                for n in sorted(os.listdir(base))]
    return [("model-library/" + f, "models/" + f) for f in sp._model_files(os.path.join(ROOT, "model-library"), item[1])]


def listing(spec):
    """{pack path: repository path} of one game's list."""
    out = {}
    for item in spec["items"]:
        for src, dst in item_files(tuple(item)):
            out[dst] = src
    for s in spec["sounds"]:
        out[s] = s
    return out


def size(paths):
    return sum(os.path.getsize(os.path.join(ROOT, p)) for p in set(paths))


def union(specs):
    out = {}
    for spec in specs:
        out.update(listing(spec))
    for d, _, fs in os.walk(os.path.join(ROOT, "sounds")):
        for f in fs:
            if f.endswith(".ogg"):
                rel = os.path.relpath(os.path.join(d, f), ROOT)
                out[rel] = rel
    return out


def sizes():
    every = games()
    full = union(every.values())
    total = size(full.values())
    print("%-14s %6s %9s %7s" % ("pack", "files", "MB", "of full"))
    for name, spec in every.items():
        files = listing(spec)
        n = size(files.values())
        print("%-14s %6d %9.1f %6.0f%%" % (name, len(files), n / 1e6, 100.0 * n / total))
    print("%-14s %6d %9.1f %6.0f%%" % ("full", len(full), total / 1e6, 100))


def build(args):
    every = games()
    if args.full:
        name, files = "full", union(every.values())
    else:
        if args.game not in every:
            sys.exit("packs: unknown game %r (have %s)" % (args.game, ", ".join(every)))
        name, files = args.game, listing(every[args.game])
    print("packs: %s: %d files, %.1f MB source" % (name, len(files), size(files.values()) / 1e6))
    if args.dry_run:
        return
    out = os.path.abspath(args.out)
    if out == ROOT or out.startswith(ROOT + os.sep):
        sys.exit("packs: --out must be outside the repository")
    dest = os.path.join(out, "slice")
    if os.path.isdir(dest) and os.listdir(dest):
        sys.exit("packs: %s is not empty" % dest)
    cat = catalogue()
    used = set()
    for spec in (every.values() if args.full else [every[args.game]]):
        used |= {tuple(i) for i in spec["items"]}
    doc = {"licence": {"textures": [], "model_stand_ins": []}}
    for item in sorted(used):
        row = {k: cat[item_id(item)][k] for k in ("licence", "author", "url")}
        if item[0] == "p":
            doc["licence"]["textures"].append(dict(row, kind="pbr", file="pbr/" + item[1], tier=item[2]))
        else:
            doc["licence"]["model_stand_ins"].append(dict(row, store_file=item[1]))
    owners = {}
    out_files = sp.slice_for([doc], os.path.join(ROOT, "pbr-library"), os.path.join(ROOT, "model-library"), dest,
                             credits=False, owners=owners)
    rows = sp.rows_of([doc])
    for rel in sorted(p for p in files if p.startswith("sounds/")):
        os.makedirs(os.path.dirname(os.path.join(dest, rel)), exist_ok=True)
        shutil.copyfile(os.path.join(ROOT, rel), os.path.join(dest, rel))
        row = cat["sound:" + rel]
        owners[rel] = ("s", rel)
        rows[("s", rel)] = {k: row[k] for k in ("licence", "author", "url")}
        out_files.append(rel)
    assert set(out_files) == set(files), "slice differs from the listing: %s" % sorted(set(out_files) ^ set(files))[:5]
    with open(os.path.join(dest, "credits.json"), "w") as f:
        works = {(r["author"], r["url"], r["licence"]) for r in rows.values()}
        json.dump({"works": [{"author": a, "url": u, "licence": l} for a, u, l in sorted(works)]}, f, indent=1)
    out_files.append("credits.json")
    if args.full:
        with open(os.path.join(dest, "groups.json"), "w") as f:
            json.dump({"game-" + g: sorted(listing(s)) for g, s in every.items()}, f, indent=1)
        out_files.append("groups.json")
        owners["groups.json"] = ("s", "groups.json")
        rows[("s", "groups.json")] = sp.TOOL_ENTRY | {"url": "https://github.com/zees-games/common-props"}
    with open(os.path.join(out, "project.godot"), "w") as f:
        f.write(sp.PROJECT)
    if args.imp:
        subprocess.run([args.godot, "--headless", "--path", out, "--import"], check=True, timeout=3600,
                       stdout=subprocess.DEVNULL)
    sp.write_licence(dest, out_files, owners, rows)
    out_files.append("licence.json")
    version = sp.version_of(dest, sorted(out_files))
    print("packs: built %s version %s" % (dest, version))


def scan(args):
    cat = catalogue()
    every = games()
    for game, repos in GAMES.items():
        items, sounds, unknown, seen = set(), set(), set(), False
        for repo in repos:
            top = os.path.join(args.family, repo)
            for d, ds, fs in os.walk(top):
                ds[:] = [x for x in ds if x not in SCAN_SKIP]
                for f in fs:
                    if not f.endswith(".json"):
                        continue
                    try:
                        with open(os.path.join(d, f), encoding="utf-8") as fh:
                            doc = json.load(fh)
                        block = doc["licence"]
                        block.get("textures")
                    except (ValueError, KeyError, TypeError, AttributeError, UnicodeDecodeError):
                        continue
                    if "textures" not in block and "model_stand_ins" not in block:
                        continue
                    seen = True
                    for item in sp.items_of(doc):
                        (items if item_id(item) in cat else unknown).add(item)
                    for row in block.get("sounds", []):
                        rel = "sounds/map/%s.ogg" % row.get("stand_in")
                        if "sound:" + rel in cat:
                            sounds.add(rel)
        if not seen:
            print("scan: %s: no map manifests under %s, list left as it was" % (game, args.family))
            continue
        old = every.get(game, {})
        sounds |= {s for s in old.get("sounds", []) if not s.startswith("sounds/map/")}
        spec = {"items": [list(i) for i in sorted(items)], "sounds": sorted(sounds),
                "not_in_repo": [list(i) for i in sorted(unknown)]}
        with open(os.path.join(ROOT, "games", game + ".json"), "w", encoding="utf-8") as f:
            json.dump(spec, f, separators=(",", ":"))
            f.write("\n")
        print("scan: %s: %d items, %d sounds, %d not in this repository" % (game, len(items), len(sounds), len(unknown)))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--converter", default=os.path.join(ROOT, "..", "gs-map-convert"))
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("sizes")
    b = sub.add_parser("build")
    which = b.add_mutually_exclusive_group(required=True)
    which.add_argument("--game")
    which.add_argument("--full", action="store_true")
    b.add_argument("--out")
    b.add_argument("--dry-run", action="store_true")
    b.add_argument("--import", dest="imp", action="store_true")
    b.add_argument("--godot", default="godot")
    s = sub.add_parser("scan")
    s.add_argument("--family", required=True)
    args = p.parse_args()
    if args.cmd == "build" and not args.dry_run and not args.out:
        p.error("build needs --out (or --dry-run)")
    converter(args.converter)
    {"sizes": lambda: sizes(), "build": lambda: build(args), "scan": lambda: scan(args)}[args.cmd]()


if __name__ == "__main__":
    main()
