#!/usr/bin/env python3
"""Texture tiers for the generated props (model-library/own and /dotmap), from the CC0 sets in pbr-library.

A material that already draws a library set keeps it. Any other opaque material (flat colour or a tiny noise
image) gets the set its name asks for (RULES), tinted to its old overall colour, with box-projected UVs at one
texture per metre; the geometry is unchanged. Glass, lights, screens and water stay as they are.

  rebake.py build [--only ID,..]       <id>.glb (1k, embedded) where it changes, <id>.512.gltf, <id>.2k.gltf, <id>.bin
  rebake.py build --tiers 4k --out DIR --pbr DIR   4k/8k .gltf outside the repository (textures from tiers.py build)
  rebake.py verify [--tiers 512,2k] [--out DIR]

A tint can only darken, so a colour brighter than its set gets a brighter set (pick). gs-map-convert rewrites a
generated glb that lacks its generator mark (modelmap._stale), so `build` stamps the mark on every own/ glb; verify
fails on an own/ glb the generator would rewrite, on a .glb that lost its sets (a regenerated or re-exported prop:
run build again), on a tier that differs in colour from the original and on a pack that misses a referenced file.

The sets' native files are pinned (URL + sha256) in tools/tiers.lock.tsv; tiers.py makes their tiers.
"""
import argparse, hashlib, io, json, os, re, struct, sys
import numpy as np
from PIL import Image

import packs
from tiers import LIB, ROOT, SIDES, catalogue_rows

MODELS = os.path.join(ROOT, "model-library")
SOURCES = ("own", "dotmap")
TILE = 1.0  # metres per texture repeat, as gs-map-convert's modelmap
KEEP = r"glass|glow|_lit$|lamp_glow|led|screen|lens|headlight|taillight|sirenb|sirenr|water|liquid|bulb|troffer_lens|photo"
# (name pattern, sets from the preferred one on; a later one is used when the colour is too bright for it)
RULES = (
    (r"leaf|hedge|moss", ("Moss002",)),
    (r"log|bark|trunk", ("bark_brown_02", "Wood096")),
    (r"rust|bin_bits", ("PaintedMetal014", "PaintedMetal010")),
    (r"brick", ("red_bricks_04", "Plaster007")),
    (r"conc|_cs_|cs_conc|dust|screed|_stain|cp_ins|rh_conc|rb_conc", ("Concrete034", "Plaster002")),
    (r"stone|rock|gravel|ballast|soot|grave", ("Rock022", "Concrete034", "Plaster002")),
    (r"wood|plank|crate|batten|pallet|fs_pal|shelf|timber|sleeper|_oak|deck|post$|_post|stair|db_", ("Wood049", "Wood096", "Plaster002")),
    (r"card|paper|carton|label|_print|sign|stencil|book|bp_|note|cash|wrap|litter|_tape|box_|board", ("Plaster002", "gs_paint_white")),
    (r"blanket|sheet$|bed_sheet|cloth|towel|fabric|uni$|dress|bag|shade$|awning.*(blue)|tent|strap|rope|lace|leather|boot|hair",
     ("Fabric036", "Fabric048")),
    (r"china|ceramic|basin|mug|porcelain|toilet", ("Plaster002", "gs_paint_white")),
    (r"apple|melon|orange|potato|banana|aubergine|green$|yellow$|meat|cheese|bun|skin|face|insul|insulator|pumpkin",
     ("Plaster007", "Plaster002", "gs_paint_white")),
    (r"rubber|tyre|plastic|wire|hose|cable|key", ("Concrete034", "Plaster002")),
    (r"steel|iron|brass|chrome|alu|zinc|tin|metal|copper|lead|chain|rail|grille|duct|pipe|blade|drain", ("Metal009", "Metal001", "PaintedPlaster017", "white_stucco", "gs_paint_white")),
)
PAINT = ("PaintedPlaster017", "white_stucco", "gs_paint_white")  # painted or unnamed: the generator's own choice, brighter as needed


SLACK = 4  # sRGB levels of 255 a material may come out darker than before


def srgb(c):
    c = np.asarray(c, float)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.maximum(c, 0.0031308) ** (1 / 2.4) - 0.055) * 255


def lin(c):
    c = np.asarray(c, float)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


_means = {}


def mean(sid, part, tier="1k", lib=LIB):
    key = sid, part, tier, lib
    if key not in _means:
        a = np.asarray(Image.open(os.path.join(lib, sid, tier, part + ".webp")).convert("RGB"), float) / 255
        _means[key] = lin(a).reshape(-1, 3).mean(0) if part == "albedo" else a.reshape(-1, 3).mean(0)
    return _means[key]


def darker(colour, got):
    """How many sRGB levels `got` falls short of `colour` (linear), or exceeds it, in the worst channel."""
    return float(np.max(np.abs(srgb(colour) - srgb(got))))


def clipped(sid, colour):
    return darker(colour, np.minimum(colour, mean(sid, "albedo")))


def pick(name, colour, metal):
    """The set for a material: by its name; an unnamed one by colour, as modelmap.own_set does."""
    for pattern, sets in RULES:
        if name and re.search(pattern, name.lower()):
            break
    else:
        r, g, b = colour
        warm = r > g * 1.15 and g > b * 1.15 and metal < 0.3
        sets = ("Wood096", "Plaster002") if warm and not name else PAINT
    for sid in sets:
        if np.max(colour / mean(sid, "albedo")) <= 1.08:
            break
    else:
        sid = max(sets, key=lambda s: mean(s, "albedo").mean())
    if clipped(sid, colour) > SLACK:
        for sid in ("gs_moss_light",) if sid == "Moss002" else ("gs_paint_white", "gs_paint_bright"):
            if clipped(sid, colour) <= SLACK:
                break
    return sid


def read_glb(path):
    with open(path, "rb") as f:
        data = f.read()
    n = struct.unpack("<I", data[12:16])[0]
    return json.loads(data[20:20 + n]), data[28 + n:]


def view_bytes(doc, blob, i):
    v = doc["bufferViews"][i]
    return blob[v.get("byteOffset", 0):v.get("byteOffset", 0) + v["byteLength"]]


TYPES = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def array(doc, blob, i):
    a = doc["accessors"][i]
    v = doc["bufferViews"][a["bufferView"]]
    t, w = np.dtype(TYPES[a["componentType"]]), WIDTH[a["type"]]
    size, step = t.itemsize * w, v.get("byteStride") or t.itemsize * w
    start = v.get("byteOffset", 0) + a.get("byteOffset", 0)
    raw = np.frombuffer(blob, np.uint8, step * (a["count"] - 1) + size, start)
    rows = np.lib.stride_tricks.as_strided(raw, (a["count"], size), (step, 1))
    return np.frombuffer(rows.tobytes(), t).reshape(a["count"], w)


class Buffer:
    def __init__(self):
        self.data, self.views, self.accessors = bytearray(), [], []

    def view(self, raw, target=None):
        self.data += b"\0" * (-len(self.data) % 4)
        v = {"buffer": 0, "byteOffset": len(self.data), "byteLength": len(raw)}
        if target:
            v["target"] = target
        self.views.append(v)
        self.data += raw
        return len(self.views) - 1

    def add(self, arr, kind, comp, target=34962, bounds=False):
        arr = np.ascontiguousarray(arr, TYPES[comp])
        a = {"bufferView": self.view(arr.tobytes(), target), "componentType": comp, "count": len(arr), "type": kind}
        if bounds:
            a["min"], a["max"] = arr.min(0).tolist(), arr.max(0).tolist()
        self.accessors.append(a)
        return len(self.accessors) - 1


def scales(doc):
    """mesh index -> the scale it is drawn at, so a tile stays one metre."""
    out = {}

    def walk(i, s):
        n = doc["nodes"][i]
        if "matrix" in n:
            own = np.linalg.norm(np.array(n["matrix"]).reshape(4, 4).T[:3, :3], axis=0)
        else:
            own = np.abs(n.get("scale", [1, 1, 1]))
        s = s * own
        if "mesh" in n:
            out.setdefault(n["mesh"], s)
        for c in n.get("children", []):
            walk(c, s)

    kids = {c for n in doc.get("nodes", []) for c in n.get("children", [])}
    for i in range(len(doc.get("nodes", []))):
        if i not in kids:
            walk(i, np.ones(3))
    return out


def project(pos, nrm, idx, scale):
    """Box projection: each triangle takes the two axes it faces least, the longer of the mesh's as V (the grain).
    Returns (source vertex per new vertex, uv, indices, normals)."""
    tri = idx.reshape(-1, 3)
    p = pos * scale
    face = np.cross(p[tri[:, 1]] - p[tri[:, 0]], p[tri[:, 2]] - p[tri[:, 0]])
    axis = np.argmax(np.abs(face), axis=1)
    extent = p.max(0) - p.min(0)
    planes = []
    for a in range(3):
        u, v = [x for x in range(3) if x != a]
        planes.append((u, v) if extent[v] >= extent[u] else (v, u))
    if nrm is None:  # flat shading: a vertex per corner
        src = tri.reshape(-1)
        key_axis = np.repeat(axis, 3)
        new_idx = np.arange(len(src))
        unit = face / np.maximum(np.linalg.norm(face, axis=1, keepdims=True), 1e-12) / scale
        unit /= np.maximum(np.linalg.norm(unit, axis=1, keepdims=True), 1e-12)
        normals = np.repeat(unit, 3, axis=0)
    else:
        keys = tri.reshape(-1).astype(np.int64) * 3 + np.repeat(axis, 3)
        uniq, new_idx = np.unique(keys, return_inverse=True)
        src, key_axis = uniq // 3, uniq % 3
        normals = nrm[src]
    uv = np.zeros((len(src), 2))
    for a, (u, v) in enumerate(planes):
        m = key_axis == a
        uv[m, 0], uv[m, 1] = p[src[m], u] / TILE, -p[src[m], v] / TILE
    return src, uv, new_idx.reshape(-1), normals


def plan(doc, blob):
    """(set per material or None when it stays, colour error of the worst tinted one, whether anything is rebaked)."""
    sets, flat, worst, changed = [], {}, 0.0, False
    for m in doc.get("materials", []):
        p = m.get("pbrMetallicRoughness", {})
        name = re.sub(r"\.\d+$", "", m.get("name", ""))
        known = m.get("extras", {}).get("gs_set") or (name if os.path.isdir(os.path.join(LIB, name)) else "")
        if known and "baseColorTexture" in p:
            sets.append((known, None))
            continue
        colour = np.array(p.get("baseColorFactor", [1, 1, 1, 1])[:3], float)
        if "baseColorTexture" in p:
            t = doc["textures"][p["baseColorTexture"]["index"]]
            img = doc["images"][t.get("source", t.get("extensions", {}).get("EXT_texture_webp", {}).get("source"))]
            raw = view_bytes(doc, blob, img["bufferView"])
            src = Image.open(io.BytesIO(raw))
            a = np.asarray(src.convert("RGB"), float) / 255
            # Godot has no sRGB view of a one-channel image: a grey one is sampled as linear, and that is the colour seen
            colour = colour * (a if src.mode in ("L", "LA") else lin(a)).reshape(-1, 3).mean(0)
        if m.get("alphaMode", "OPAQUE") != "OPAQUE" or "emissiveFactor" in m or re.search(KEEP, name.lower()):
            sets.append(None)
            if "baseColorTexture" in p or "normalTexture" in m:
                flat[len(sets) - 1] = colour
                changed = True
            continue
        sid = pick(name, colour, p.get("metallicFactor", 1.0))
        factor = colour / mean(sid, "albedo")
        worst = max(worst, clipped(sid, colour))
        sets.append((sid, (colour, np.minimum(factor, 1))))
        changed = True
    return sets, flat, worst, changed


def rebuild(doc, blob):
    """(document without images, its geometry buffer, set per material, colour error, rebaked)."""
    sets, flat, worst, changed = plan(doc, blob)
    buf = Buffer()
    scale = scales(doc)
    out = json.loads(json.dumps(doc))
    for i, colour in flat.items():  # a kept material's noise image folds into its flat colour
        m = out["materials"][i]
        p = m["pbrMetallicRoughness"]
        p["baseColorFactor"] = [round(float(x), 4) for x in colour] + p.get("baseColorFactor", [1, 1, 1, 1])[3:]
        for holder, key in ((p, "baseColorTexture"), (p, "metallicRoughnessTexture"), (m, "normalTexture")):
            holder.pop(key, None)
    for mi, mesh in enumerate(out.get("meshes", [])):
        for prim in mesh["primitives"]:
            if prim.get("targets") or "extensions" in prim:
                raise ValueError("morph targets or primitive extensions")
            attrs = {k: array(doc, blob, v) for k, v in prim["attributes"].items()}
            kinds = {k: (doc["accessors"][v]["type"], doc["accessors"][v]["componentType"], doc["accessors"][v].get("normalized"))
                     for k, v in prim["attributes"].items()}
            idx = array(doc, blob, prim["indices"]).reshape(-1) if "indices" in prim else np.arange(len(attrs["POSITION"]))
            m = prim.get("material")
            if m is not None and sets[m] and sets[m][1] and prim.get("mode", 4) == 4:
                src, uv, idx, nrm = project(attrs["POSITION"].astype(float), attrs.get("NORMAL"), idx.astype(np.int64),
                                            scale.get(mi, np.ones(3)))
                attrs = {k: v[src] for k, v in attrs.items() if k not in ("NORMAL", "TANGENT", "TEXCOORD_0")}
                w, h = Image.open(os.path.join(LIB, sets[m][0], "1k", "albedo.webp")).size
                uv[:, 1] *= w / h  # a 2:1 set keeps square texels
                attrs["NORMAL"], attrs["TEXCOORD_0"] = nrm, uv
                kinds.update(NORMAL=("VEC3", 5126, None), TEXCOORD_0=("VEC2", 5126, None))
            prim["attributes"] = {}
            for k, v in attrs.items():
                t, comp, norm = kinds[k]
                prim["attributes"][k] = buf.add(v, t, comp, bounds=k == "POSITION")
                if norm:
                    buf.accessors[-1]["normalized"] = True
            comp = 5123 if int(idx.max()) < 65535 else 5125
            prim["indices"] = buf.add(idx.reshape(-1, 1), "SCALAR", comp, 34963)
    if doc.get("skins") or doc.get("animations"):
        raise ValueError("skins or animations")
    out["accessors"], out["bufferViews"] = buf.accessors, buf.views
    for k in ("images", "textures", "samplers", "extensionsUsed", "extensionsRequired"):
        out.pop(k, None)
    return out, buf.data, sets, worst, changed


def textured(doc, sets, uri):
    """`doc` with each material drawing its set; `uri(set, part)` adds the image and returns its glTF image entry."""
    doc = json.loads(json.dumps(doc))
    images, index = [], {}

    def tex(sid, part):
        if (sid, part) not in index:
            index[sid, part] = len(images)
            images.append(uri(sid, part))
        return {"index": index[sid, part]}

    for m, chosen in zip(doc.get("materials", []), sets):
        p = m.setdefault("pbrMetallicRoughness", {})
        if chosen is None:
            continue
        sid, tint = chosen
        if tint is not None:
            colour, factor = tint
            rough = float(mean(sid, "roughness")[1])
            m.setdefault("extras", {}).update(gs_set=sid, gs_colour=[round(float(x), 4) for x in colour])
            p["baseColorFactor"] = [round(float(x), 4) for x in factor] + p.get("baseColorFactor", [1, 1, 1, 1])[3:]
            # the roughness image is grey and drives both channels, so both factors are divided by its mean
            p["roughnessFactor"] = round(min(1.0, p.get("roughnessFactor", 1.0) / rough), 4)
            p["metallicFactor"] = round(min(1.0, p.get("metallicFactor", 1.0) / rough), 4)
        p["baseColorTexture"] = tex(sid, "albedo")
        p["metallicRoughnessTexture"] = tex(sid, "roughness")
        m["normalTexture"] = tex(sid, "normal")
    doc["images"] = images
    doc["textures"] = [{"sampler": 0, "extensions": {"EXT_texture_webp": {"source": i}}} for i in range(len(images))]
    doc["samplers"] = [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}]
    doc["extensionsUsed"] = doc["extensionsRequired"] = ["EXT_texture_webp"]
    return doc


def glb(doc, geometry, sets):
    """The self-contained 1k .glb."""
    buf = Buffer()
    buf.data, buf.views = bytearray(geometry), list(doc["bufferViews"])

    def embed(sid, part):
        with open(os.path.join(LIB, sid, "1k", part + ".webp"), "rb") as f:
            return {"name": "%s_%s" % (sid, part), "mimeType": "image/webp", "bufferView": buf.view(f.read())}

    out = textured(doc, sets, embed)
    out["bufferViews"] = buf.views
    buf.data += b"\0" * (-len(buf.data) % 4)
    out["buffers"] = [{"byteLength": len(buf.data)}]
    text = json.dumps(out, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    return b"".join([struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(buf.data)),
                     struct.pack("<I4s", len(text), b"JSON"), text, struct.pack("<I4s", len(buf.data), b"BIN\0"), bytes(buf.data)])


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "wb") as f:
        f.write(data)
    os.replace(path + ".tmp", path)


def stamp(path, mark):
    """Sets the glb's asset.generator, which the generator reads to tell its own current output from a stale one."""
    with open(path, "rb") as f:
        data = f.read()
    n = struct.unpack("<I", data[12:16])[0]
    doc = json.loads(data[20:20 + n])
    if mark in doc["asset"].get("generator", ""):
        return 0
    doc["asset"]["generator"] = mark + ", textured by common-props tools/rebake.py"
    text = json.dumps(doc, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    rest = data[20 + n:]
    write(path, struct.pack("<4sIII4s", b"glTF", 2, 20 + len(text) + len(rest), len(text), b"JSON") + text + rest)
    return 1


def material_sets(doc):
    return [m.get("extras", {}).get("gs_set") for m in doc.get("materials", [])]


def props(only):
    for source in SOURCES:
        for name in sorted(os.listdir(os.path.join(MODELS, source))):
            d = os.path.join(MODELS, source, name)
            if os.path.isdir(d) and (not only or name in only):
                for f in sorted(os.listdir(d)):
                    if f.endswith(".glb"):
                        yield source, name, f[:-4]


def build(args, tiers):
    counts, used, stamped = {}, {}, 0
    modelmap = None if args.out else generator(args)
    for source, name, stem in props(args.only):
        src = os.path.join(MODELS, source, name, stem + ".glb")
        try:
            doc, blob = read_glb(src)
            out, geometry, sets, worst, changed = rebuild(doc, blob)
            if modelmap and source == "own":
                mark = modelmap.OWN_GEN
                out["asset"]["generator"] = mark + ", textured by common-props tools/rebake.py"
                if not changed:
                    stamped += stamp(src, mark)
            if not any(sets):
                counts["%s: no surface to texture" % source] = counts.get("%s: no surface to texture" % source, 0) + 1
                print("rebake: %s/%s: nothing to texture" % (source, stem))
                continue
            dest = os.path.join(args.out, "model-library", source, name) if args.out else os.path.dirname(src)
            if not args.out and changed:
                write(src, glb(out, geometry, sets))
            write(os.path.join(dest, stem + ".bin"), bytes(geometry))
            for t in tiers:
                lib = args.pbr or LIB

                def ref(sid, part):
                    p = os.path.join(lib, sid, t, part + ".webp")
                    if not os.path.isfile(p):
                        raise ValueError("no %s" % p)
                    # as from the repository, whatever --out and --pbr are: packs.py --extra reads it in that layout
                    here = os.path.join(ROOT, "model-library", source, name)
                    return {"uri": os.path.relpath(os.path.join(LIB, sid, t, part + ".webp"), here), "mimeType": "image/webp"}

                g = textured(out, sets, ref)
                g["buffers"] = [{"uri": stem + ".bin", "byteLength": len(geometry)}]
                write(os.path.join(dest, "%s.%s.gltf" % (stem, t)), json.dumps(g, separators=(",", ":")).encode())
            key = "%s: %s" % (source, "rebaked" if changed else "library set")
            counts[key] = counts.get(key, 0) + 1
            for s in {s[0] for s in sets if s}:
                used[s] = used.get(s, 0) + 1
            if worst > SLACK:
                print("rebake: %s/%s: a colour is %d levels darker than before" % (source, stem, worst))
        except Exception as e:
            counts["errors"] = counts.get("errors", 0) + 1
            print("rebake: %s/%s: ERROR %s: %s" % (source, stem, type(e).__name__, e))
    print("rebake: " + ", ".join("%s %d" % kv for kv in sorted(counts.items())))
    print("rebake: %d more glbs stamped as generated" % stamped)
    print("rebake: sets " + " ".join("%s=%d" % kv for kv in sorted(used.items())))
    sys.exit(1 if "errors" in counts else 0)


def generator(args):
    """gs-map-convert's modelmap, which owns the generator mark."""
    packs.converter(args.converter)
    from gsbsp import modelmap
    return modelmap


def verify(args, tiers):
    ok, bad, far = 0, [], 0.0
    modelmap = None if args.out else generator(args)
    for source, name, stem in props(args.only):
        here = os.path.join(MODELS, source, name)
        dest = os.path.join(args.out, "model-library", source, name) if args.out else here
        src = os.path.join(here, stem + ".glb")
        if modelmap and source == "own" and modelmap._stale(src, True):
            bad.append("%s/%s: the generator would rewrite this glb" % (source, stem))
        doc = read_glb(src)[0]
        for t in tiers:
            path = os.path.join(dest, "%s.%s.gltf" % (stem, t))
            try:
                with open(path, encoding="utf-8") as f:
                    g = json.load(f)
                size = os.path.getsize(os.path.join(dest, g["buffers"][0]["uri"]))
                if size != g["buffers"][0]["byteLength"]:
                    raise ValueError("the .bin is %d bytes" % size)
                for i in g["images"]:
                    u = i["uri"]
                    p = os.path.join(args.pbr, u.split("pbr-library/", 1)[1]) if args.pbr and "pbr-library/" in u else os.path.join(dest, u)
                    with Image.open(p) as img:
                        if max(img.size) != SIDES[t]:
                            raise ValueError("%s is %s" % (i["uri"], img.size))
                if not g["images"]:
                    raise ValueError("no images")
                if material_sets(g) != material_sets(doc):
                    raise ValueError("the .glb draws other sets than this tier: run build")
                for m in g["materials"]:
                    x = m.get("extras", {})
                    if "gs_colour" in x:
                        factor = np.array(m["pbrMetallicRoughness"]["baseColorFactor"][:3])
                        lib = args.pbr or LIB
                        d = darker(x["gs_colour"], factor * mean(x["gs_set"], "albedo", t, lib))
                        far = max(far, d)
                        if d > SLACK + 2:  # a resized tier's mean moves a level or two
                            raise ValueError("%s is %d levels off its colour" % (m.get("name"), d))
                ok += 1
            except Exception as e:
                bad.append("%s/%s %s: %s" % (source, stem, t, e))
    for line in bad[:20]:
        print("rebake: " + line)
    print("rebake verify: %d tier files ok, %d bad, colour within %.1f levels" % (ok, len(bad), far))
    if not args.out and not args.only:
        packs.converter(args.converter)
        bad += packs.check()
    sys.exit(1 if bad else 0)


def catalogue(_args, _tiers):
    """The `bytes` column of the rows whose .glb was rebaked."""
    header, rows = catalogue_rows()
    n = 0
    for r in rows:
        if r["path"].startswith(tuple("model-library/%s/" % s for s in SOURCES)) and r["path"].endswith(".glb"):
            size = str(os.path.getsize(os.path.join(ROOT, r["path"])))
            n += r["bytes"] != size
            r["bytes"] = size
    with open(os.path.join(ROOT, "catalogue.tsv"), "w", encoding="utf-8") as f:
        f.write("\t".join(header) + "\n" + "".join("\t".join(r[h] for h in header) + "\n" for r in rows))
    print("rebake: %d catalogue rows resized" % n)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["build", "verify", "catalogue"])
    ap.add_argument("--tiers", default="512,2k")
    ap.add_argument("--only")
    ap.add_argument("--out", help="write outside the repository (4k, 8k)")
    ap.add_argument("--converter", default=os.path.join(ROOT, "..", "gs-map-convert"))
    ap.add_argument("--pbr", help="folder with <set>/<tier>/*.webp (tiers.py build --out)")
    args = ap.parse_args()
    tiers = args.tiers.split(",")
    args.only = set(args.only.split(",")) if args.only else None
    args.out = os.path.abspath(args.out) if args.out else None
    args.pbr = os.path.abspath(args.pbr) if args.pbr else None
    if args.command == "build" and [t for t in tiers if t in ("4k", "8k")] and not (args.out and args.pbr):
        sys.exit("rebake: 4k and 8k need --out (outside the repository) and --pbr")
    if args.out and (args.out + os.sep).startswith(ROOT + os.sep):
        sys.exit("rebake: --out must be outside the repository")
    {"build": build, "verify": verify, "catalogue": catalogue}[args.command](args, tiers)


if __name__ == "__main__":
    main()
