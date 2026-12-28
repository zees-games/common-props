#!/usr/bin/env python3
"""Per-game packs from this repository.

  packs.py --extra DIR ...            also read DIR, laid out like the repository: the tiers kept outside it (4k)
  packs.py sizes [--tier T]           size of every game's pack against the whole set
  packs.py build --game NAME --out DIR [--tier T] [--dry-run] [--import | --raw]
  packs.py build --full --out DIR [--tier T] [--dry-run] [--import | --raw]
  packs.py verify                     every file a packed model refers to is in its pack, per game and tier
  packs.py load --pack DIR            load every model of a published pack (a publisher's dist/ or pack_fetch.py's OUT) in Godot;
                                      any engine error or warning fails
  packs.py scan --family DIR          refresh games/*.json from the *-maps repositories under DIR

`build` makes a Godot project folder per pack (files laid out as GSMapStore reads them: pbr/, models/, sounds/) with
VRAM-compressed import markers (--raw: none, for a source-bytes publish), licence.json and credits.json. The full pack also gets groups.json with one download
group `game-<name>` per game. Nothing is published.

A tier (512, 1k, 2k, or 4k with --extra; default 1k) pack holds what the maps name (the 1k models and the listed sets) and, for another
tier, each model's `<stem>.<tier>.gltf` with what it draws and the listed sets at that tier. Other tiers stay out.
In the pack `pbr-library/` is `pbr/`, so the tier glTFs' image paths are rewritten. The slicing and licence code is gs-map-convert's (gsbsp.storepack).
"""
import argparse, json, os, posixpath, re, shutil, struct, subprocess, sys, tempfile
from urllib.parse import unquote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GAMES = {"airdrift": ["airdrift-maps"], "fatal-contact": ["fc-dm-maps", "fc-surf-dm-maps"], "playlot": ["playlot-maps"],
         "zombie-zone": ["zombie-zone-maps"], "mg-wipeout": ["mg-wipeout-maps"], "hide-n-seek": ["hide-n-seek-maps"],
         "lam": ["lam-maps"]}
TIERS = ("512", "1k", "2k", "4k")  # 4k is built outside the repository (tiers.py, rebake.py) and read through --extra
EXTRA = ""
VARIANT = re.compile(r"[._](512|2k|4k)\.(gltf|jpg|jpeg|png|webp)$")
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


def real(rel):
    """Where a repository path is read from: the --extra folder when it holds it."""
    p = os.path.join(EXTRA, rel)
    return p if EXTRA and os.path.exists(p) else os.path.join(ROOT, rel)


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


def gltf_json(path):
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] == b"glTF":
        data = data[20:20 + struct.unpack_from("<I", data, 12)[0]]
    return json.loads(data)


def refs(path):
    """The files a .gltf or .glb refers to, as written."""
    g = gltf_json(path)
    return [unquote(x["uri"]) for x in g.get("buffers", []) + g.get("images", []) if not x.get("uri", "data:").startswith("data:")]


def untyped(path):
    """The images a .gltf or .glb points to that Godot would decode wrongly: it takes one with no mimeType for a PNG."""
    want = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
    return [x["uri"] for x in gltf_json(path).get("images", [])
            if not x.get("uri", "data:").startswith("data:")
            and x.get("mimeType", "image/png") != want.get(posixpath.splitext(x["uri"])[1].lower())]


def packed(uri):
    return uri.replace("pbr-library/", "pbr/")


def set_files(sid, tier):
    base = real("pbr-library/%s/%s" % (sid, tier))
    return [("pbr-library/%s/%s/%s" % (sid, tier, n), "pbr/%s/%s/%s" % (sid, tier, n)) for n in sorted(os.listdir(base))]


def chain(tier):
    """The tiers to try for [param tier], best first: a file with no 4k of its own gives its 2k."""
    return ["4k", "2k"] if tier == "4k" else [tier]


def item_files(item, tier="1k"):
    """[(path in this repository, path in the pack)] of one item at a tier."""
    if item[0] == "p":
        out = set_files(item[1], item[2])
        best = next((t for t in chain(tier) if os.path.isdir(real("pbr-library/%s/%s" % (item[1], t)))), "")
        if best and best != item[2]:
            out += set_files(item[1], best)
        return out
    store = os.path.join(ROOT, "model-library")
    out = []
    stem = os.path.splitext(item[1])[0]
    tier = next((t for t in chain(tier) if os.path.isfile(real("model-library/%s.%s.gltf" % (stem, t)))), "1k")
    for f in sp._model_files(store, item[1]):
        v = VARIANT.search(f)
        if not v or v.group(1) == tier:
            out.append(("model-library/" + f, "models/" + f))
    variant = "%s.%s.gltf" % (os.path.splitext(item[1])[0], tier)
    if tier != "1k" and os.path.isfile(real("model-library/" + variant)):
        for u in [posixpath.basename(variant)] + refs(real("model-library/" + variant)):
            src = posixpath.normpath(posixpath.join("model-library", posixpath.dirname(variant), u))
            out.append((src, packed(src) if src.startswith("pbr-library/") else "models/" + src[len("model-library/"):]))
    return out


def listing(spec, tier="1k"):
    """{pack path: repository path} of one game's list."""
    out = {}
    for item in spec["items"]:
        for src, dst in item_files(tuple(item), tier):
            out[dst] = src
    for s in spec["sounds"]:
        out[s] = s
    return out


def missing(files):
    """What the models of a pack listing refer to that the pack does not hold."""
    out = []
    for dst, src in sorted(files.items()):
        if dst.endswith((".gltf", ".glb")):
            for u in refs(real(src)):
                if posixpath.normpath(posixpath.join(posixpath.dirname(dst), packed(u))) not in files:
                    out.append("%s: %s is not in the pack" % (dst, u))
    return out


def check():
    """Every pack at every tier; returns the missing references."""
    every, bad = games(), []
    for tier in [t for t in TIERS if EXTRA or t != "4k"]:
        specs = [("full", union(every.values(), tier))] + [(n, listing(s, tier)) for n, s in every.items()]
        found = []
        for name, files in specs:
            found += ["%s %s: %s" % (name, tier, m) for m in missing(files)]
        full = specs[0][1]
        print("packs verify: %s: %d packs, full %d files (%d tier glTFs), %d references missing"
              % (tier, len(specs), len(full), sum(d.endswith(".%s.gltf" % tier) for d in full), len(found)))
        found = ["%s: %s has no mimeType for %s" % (tier, d, u) for d, s in sorted(full.items())
                 if d.endswith((".gltf", ".glb")) for u in untyped(real(s))[:1]]
        print("packs verify: %s: %d glTFs with an untyped image" % (tier, len(found)))
        bad += found
    for line in bad[:10]:
        print("packs: " + line)
    return bad


def size(paths):
    return sum(os.path.getsize(real(p)) for p in set(paths))


def union(specs, tier="1k"):
    out = {}
    for spec in specs:
        out.update(listing(spec, tier))
    for d, _, fs in os.walk(os.path.join(ROOT, "sounds")):
        for f in fs:
            if f.endswith(".ogg"):
                rel = os.path.relpath(os.path.join(d, f), ROOT)
                out[rel] = rel
    return out


def sizes(tier="1k"):
    every = games()
    full = union(every.values(), tier)
    total = size(full.values())
    print("%-14s %6s %9s %7s" % ("pack", "files", "MB", "of full"))
    for name, spec in every.items():
        files = listing(spec, tier)
        n = size(files.values())
        print("%-14s %6d %9.1f %6.0f%%" % (name, len(files), n / 1e6, 100.0 * n / total))
    print("%-14s %6d %9.1f %6.0f%%" % ("full", len(full), total / 1e6, 100))


def pbr_library(out, sets):
    """The folder the slicer reads sets from: the repository's, or one of links when some tiers come from --extra."""
    if not EXTRA:
        return os.path.join(ROOT, "pbr-library")
    lib = os.path.join(out, "lib")
    for sid, tier in sets:
        os.makedirs(os.path.join(lib, sid), exist_ok=True)
        if not os.path.islink(os.path.join(lib, sid, tier)):
            os.symlink(real("pbr-library/%s/%s" % (sid, tier)), os.path.join(lib, sid, tier))
    return lib


def load(args):
    """Lays the pack's files out as a mount holds them and loads every model (check_pack_images.gd)."""
    pack = os.path.abspath(args.pack)
    with open(os.path.join(pack, "manifest.json"), encoding="utf-8") as f:
        files = json.load(f)["files"]
    with tempfile.TemporaryDirectory(dir=os.path.dirname(pack), prefix="load-") as tmp:
        for row in files:
            to = os.path.join(tmp, "mount", row["path"])
            os.makedirs(os.path.dirname(to), exist_ok=True)
            os.link(os.path.join(pack, "objects", row["sha256"][:2], row["sha256"]), to)
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "check_pack_images.gd")
        run = subprocess.run([args.godot, "--headless", "--path", tmp, "--script", script, "--", os.path.join(tmp, "mount")],
                             timeout=7200)
    sys.exit(run.returncode)


def build(args):
    every = games()
    if args.full:
        name, files = "full", union(every.values(), args.tier)
    else:
        if args.game not in every:
            sys.exit("packs: unknown game %r (have %s)" % (args.game, ", ".join(every)))
        name, files = args.game, listing(every[args.game], args.tier)
    print("packs: %s %s: %d files, %.1f MB source" % (name, args.tier, len(files), size(files.values()) / 1e6))
    bad = missing(files)
    if bad:
        sys.exit("packs: %d references missing, e.g. %s" % (len(bad), bad[0]))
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
    # the tier's own files: sets go through the slicer, models' glTFs and buffers are copied after it
    sets = {(x["file"][4:], x["tier"]) for x in doc["licence"]["textures"]}
    for p in files:
        if p.startswith("pbr/"):
            sid, tier = p.split("/")[1:3]
            if (sid, tier) not in sets:
                sets.add((sid, tier))
                row = next(cat[k] for k in ("pbr:%s:%s" % (sid, t) for t in (tier, "1k", "2k", "512")) if k in cat)  # a set's tiers share their licence
                doc["licence"]["textures"].append(dict({k: row[k] for k in ("licence", "author", "url")},
                                                       kind="pbr", file="pbr/" + sid, tier=tier))
    owners = {}
    out_files = sp.slice_for([doc], pbr_library(out, sets), os.path.join(ROOT, "model-library"), dest,
                             credits=False, owners=owners)
    rows = sp.rows_of([doc])
    for rel in sorted(set(out_files) - set(files)):  # other tiers the slicer took with a model's folder
        os.remove(os.path.join(dest, rel))
        if os.path.isfile(os.path.join(dest, rel + ".import")):
            os.remove(os.path.join(dest, rel + ".import"))
        owners.pop(rel, None)
    out_files = [p for p in dict.fromkeys(out_files) if p in files]
    model_of = {dst: tuple(i)[1] for i in used if i[0] == "m" for _, dst in item_files(tuple(i), args.tier)}
    for rel in sorted(set(files) - set(out_files)):
        if not rel.startswith("models/"):
            continue
        to = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(to), exist_ok=True)
        shutil.copyfile(real(files[rel]), to)
        if rel.endswith(".gltf"):
            with open(to, encoding="utf-8") as f:
                text = packed(f.read())
            with open(to, "w", encoding="utf-8") as f:
                f.write(text)
            sp._write_marker(to, sp.IMPORT_MODEL)
        elif rel.lower().endswith(sp.TEXTURE_EXT):
            sp.write_import(to)
        owners[rel] = ("m", model_of[rel])
        out_files.append(rel)
    gone = [p for p in out_files if p.endswith((".gltf", ".glb"))
            for u in refs(os.path.join(dest, p)) if not os.path.isfile(os.path.join(dest, posixpath.dirname(p), u))]
    assert not gone, "built pack misses what these refer to: %s" % gone[:5]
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
            json.dump({"game-" + g: sorted(listing(s, args.tier)) for g, s in every.items()}, f, indent=1)
        out_files.append("groups.json")
        owners["groups.json"] = ("s", "groups.json")
        rows[("s", "groups.json")] = sp.TOOL_ENTRY | {"url": "https://github.com/zees-games/common-props"}
    if args.raw:  # published byte for byte (publisher --raw): a marker without its import would make load() fail first
        for d, _, fs in os.walk(dest):
            for f in fs:
                if f.endswith(".import"):
                    os.remove(os.path.join(d, f))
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
    p.add_argument("--extra", default="", help="folder laid out like the repository with tiers kept outside it (4k)")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    which = b.add_mutually_exclusive_group(required=True)
    which.add_argument("--game")
    which.add_argument("--full", action="store_true")
    b.add_argument("--out")
    b.add_argument("--dry-run", action="store_true")
    how = b.add_mutually_exclusive_group()
    how.add_argument("--import", dest="imp", action="store_true")
    how.add_argument("--raw", action="store_true", help="source files only, for a publisher run with --raw")
    b.add_argument("--godot", default="godot")
    b.add_argument("--tier", default="1k", choices=TIERS)
    sub.add_parser("sizes").add_argument("--tier", default="1k", choices=TIERS)
    sub.add_parser("verify")
    c = sub.add_parser("load")
    c.add_argument("--pack", required=True)
    c.add_argument("--godot", default="godot")
    s = sub.add_parser("scan")
    s.add_argument("--family", required=True)
    args = p.parse_args()
    if args.cmd == "build" and not args.dry_run and not args.out:
        p.error("build needs --out (or --dry-run)")
    global EXTRA
    EXTRA = os.path.abspath(args.extra) if args.extra else ""
    if getattr(args, "tier", "") == "4k" and not EXTRA:
        p.error("4k needs --extra")
    if args.cmd != "load":
        converter(args.converter)
    {"sizes": lambda: sizes(args.tier), "build": lambda: build(args), "scan": lambda: scan(args),
     "verify": lambda: sys.exit(1 if check() else 0), "load": lambda: load(args)}[args.cmd]()


if __name__ == "__main__":
    main()
