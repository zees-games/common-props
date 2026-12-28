#!/usr/bin/env python3
"""Build the Low..Ultra texture tiers of the shared PBR sets from their native originals. Nothing is ever upscaled.

  tiers.py build --out DIR [--tiers 512,2k] [--only ID,...] [--jobs N] [--keep-sources]
  tiers.py models --out DIR [--tiers 512,2k] [--only NAME,...]    the same tiers of the Poly Haven models
  tiers.py sketchfab --out DIR --originals DIR [--token-file F] [--tiers 512,2k] [--only UID,...]    the Sketchfab models
  tiers.py verify --out DIR [--models] [--tier 4k] [--jobs N]     native size and new detail against an upscale of the tier below
  tiers.py derive                                      the repository tiers of the DERIVED sets
  tiers.py catalogue                                   add catalogue.tsv rows for tiers found in pbr-library/

Low 512, Medium 1k, High 2k, Very High 4k, Ultra 8k. DIR must be outside the repository. `build` resumes: a set's tier
whose files are all there is skipped. Every download is pinned in tools/tiers.lock.tsv (URL and SHA-256); a source
that no longer matches its pin is an error. Sources: ambientCG and Poly Haven (both CC0). 512 and 1k are downscaled
from the repository's own 2k, or from the native 2k when it has none.

A model tier is `<name>.<tier>.gltf` beside `<name>.gltf` (the 1k): the same .bin, the images of that size. `models`
writes them under DIR/models/<name>/, laid out as in model-library/polyhaven/<name>/.

`sketchfab` swaps the textures of a model's `model.glb` (the 1k) for larger or smaller ones: `model.<tier>.gltf`, the
geometry and materials of the glb in `model.mesh.bin`, the images under `tex/`, written to DIR/model-library/sketchfab/<uid>/.
Larger images come from the author's original upload (`--originals DIR/<uid>/gltf.zip`, downloaded with the token when
missing), only after the model's current page still has the catalogue's licence. An image is never made larger than its
original; a tier with no new detail over the one below is not written.
"""
import argparse, csv, hashlib, io, json, os, sys, time, urllib.request, zipfile
from concurrent.futures import ProcessPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(ROOT, "pbr-library")
LOCK = os.path.join(ROOT, "tools", "tiers.lock.tsv")
SIDES = {"512": 512, "1k": 1024, "2k": 2048, "4k": 4096, "8k": 8192}
MAPS = ("albedo", "normal", "roughness", "ao")
ACG = {"albedo": "Color", "normal": "NormalGL", "roughness": "Roughness", "ao": "AmbientOcclusion"}
PH = {"albedo": "Diffuse", "normal": "nor_gl", "roughness": "Rough", "ao": "AO"}
QUALITY = 92
# Sets made here from a pinned one: {set: (source set, linear gain on the albedo)}. A white with surface detail,
# which no CC0 original is (the snow sets read as marble on a prop). Normal and roughness are the source's.
# id: (source set, gain of the albedo's linear light per channel, then how far it is lifted towards white, 0-1)
DERIVED = {"gs_paint_white": ("PaintedPlaster017", (1.65, 1.65, 1.65), 0.0),
           "gs_paint_bright": ("PaintedPlaster017", (1.65, 1.65, 1.65), 0.76),  # for colours up to 250 of 255
           "gs_moss_light": ("Moss002", (2.2, 4.2, 7.0), 0.0)}
# A tier is flagged "weak" when neither albedo nor normal carries detail an upscale of the tier below would not have.
MIN_RESIDUAL = 1.0  # mean absolute difference from the upscale, of 255
MIN_SHARPER = 1.3   # high-pass energy of the tier over that of the upscale


def catalogue_rows():
    with open(os.path.join(ROOT, "catalogue.tsv"), encoding="utf-8") as f:
        head = f.readline().rstrip("\n").split("\t")
        return head, [dict(zip(head, line.rstrip("\n").split("\t"))) for line in f]


def sets():
    """{set id: source} of every PBR set that has a native source to fetch."""
    return {r["id"].split(":")[1]: r["source"] for r in catalogue_rows()[1]
            if r["kind"] == "pbr" and r["source"] in ("ambientCG", "polyhaven", "derived")}


def parts(sid):
    """The maps the set has in the repository; a new tier has the same ones."""
    have = set()
    for tier in os.listdir(os.path.join(LIB, sid)):
        have |= {n[:-5] for n in os.listdir(os.path.join(LIB, sid, tier)) if n.endswith(".webp")}
    return [m for m in MAPS if m in have]


def read_lock(path):
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return {(r["set"], r["res"], r["map"]): r for r in csv.DictReader(f, delimiter="\t")}


def write_lock(path, rows):
    cols = ("set", "res", "map", "url", "sha256", "bytes")
    with open(path + ".tmp", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, cols, delimiter="\t", lineterminator="\n")
        w.writeheader()
        for k in sorted(rows):
            w.writerow(rows[k])
    os.replace(path + ".tmp", path)


def http(url):
    for attempt in range(5):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "texture-fetch"})
            with urllib.request.urlopen(req, timeout=900) as r:
                return r.read()
        except Exception:
            if attempt == 4:
                raise
            time.sleep(5 * (attempt + 1))


def fetch(sid, res, name, url, pins, got, cache):
    """The bytes of one pinned download, from the cache when it is there."""
    pin = pins.get((sid, res, name))
    path = os.path.join(cache, "%s-%s-%s" % (sid, res, name)) if cache else ""
    if path and os.path.isfile(path):
        with open(path, "rb") as f:
            data = f.read()
    else:
        data = http(pin["url"] if pin else url)
    digest = hashlib.sha256(data).hexdigest()
    if pin and pin["sha256"] != digest:
        raise ValueError("%s %s %s: source changed, sha256 %s, pinned %s" % (sid, res, name, digest, pin["sha256"]))
    got[(sid, res, name)] = pin or {"set": sid, "res": res, "map": name, "url": url, "sha256": digest,
                                    "bytes": len(data)}
    if path:
        with open(path, "wb") as f:
            f.write(data)
    return data


def native(sid, source, res, wanted, pins, got, cache):
    """{map: image} of the set's native files at `res`; a map the source does not have at that size is left out."""
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    out = {}
    if source == "ambientCG":
        url = "https://ambientcg.com/get?file=%s_%sK-JPG.zip" % (sid, res[:-1])
        z = zipfile.ZipFile(io.BytesIO(fetch(sid, res, "zip", url, pins, got, cache)))
        for m in wanted:
            found = [x for x in z.namelist() if x.endswith("_%s.jpg" % ACG[m])]
            if found:
                out[m] = Image.open(io.BytesIO(z.read(found[0])))
    else:
        files = None
        for m in wanted:
            url = ""
            if (sid, res, m) not in pins:
                if files is None:
                    files = json.loads(http("https://api.polyhaven.com/files/%s" % sid))
                entry = files.get(PH[m], {}).get(res, {}).get("jpg")
                if not entry:
                    continue
                url = entry["url"]
            out[m] = Image.open(io.BytesIO(fetch(sid, res, m, url, pins, got, cache)))
    for im in out.values():
        im.load()
    return out


def scaled(img, name, side):
    """`img` with its longest side at `side`, which must not be larger than it has: never an upscale."""
    from PIL import Image
    longest = max(img.size)
    if longest < side:
        raise ValueError("refusing to upscale %d to %d" % (longest, side))
    img = img.convert("RGBA" if img.mode == "RGBA" else "RGB")
    if longest == side:
        return img
    s = side / longest
    img = img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))), Image.LANCZOS)
    if name == "normal":
        import numpy as np
        v = np.asarray(img, dtype=np.float32) / 127.5 - 1.0
        v /= np.maximum(np.linalg.norm(v, axis=2, keepdims=True), 1e-6)
        img = Image.fromarray(np.clip((v + 1.0) * 127.5 + 0.5, 0, 255).astype(np.uint8))
    return img


def brighten(img, gain, lift=0.0):
    """sRGB image with its linear light multiplied by `gain` (per channel) and then lifted towards white."""
    lut = []
    for g in gain:
        for v in range(256):
            c = v / 255
            c = min(1.0, (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4) * g)
            c = lift + (1 - lift) * c
            lut.append(round(255 * (c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055)))
    return img.convert("RGB").point(lut)


def derive(_args):
    """The repository tiers of the derived sets, from those of their source set."""
    from PIL import Image
    for sid, (base, gain, lift) in DERIVED.items():
        for tier in sorted(os.listdir(os.path.join(LIB, base)), key=SIDES.get):
            for name in sorted(os.listdir(os.path.join(LIB, base, tier))):
                src, d = os.path.join(LIB, base, tier, name), os.path.join(LIB, sid, tier)
                os.makedirs(d, exist_ok=True)
                if name == "albedo.webp":
                    save(brighten(Image.open(src), gain, lift), LIB, sid, tier, "albedo")
                else:
                    with open(src, "rb") as f, open(os.path.join(d, name), "wb") as g:
                        g.write(f.read())
        print("tiers: %s from %s" % (sid, base))


def done(out, sid, tier, wanted):
    return all(os.path.isfile(os.path.join(out, sid, tier, m + ".webp")) for m in wanted)


def save(img, out, sid, tier, name):
    d = os.path.join(out, sid, tier)
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, name + ".webp")
    img.save(p + ".tmp", "WEBP", quality=QUALITY, method=4)
    if os.path.getsize(p + ".tmp") >= 100_000_000:
        os.remove(p + ".tmp")
        raise ValueError("%s is 100 MB or more" % p)
    os.replace(p + ".tmp", p)


def build_set(job):
    """One set: every wanted tier that is missing. Returns (set, new pins, notes)."""
    sid, source, tiers, out, pins, keep = job
    from PIL import Image, ImageChops, ImageStat
    got, notes = {}, []
    try:
        wanted = parts(sid)
        have = [t for t in os.listdir(os.path.join(LIB, sid))]
        todo = [t for t in tiers if t not in have and not done(out, sid, t, wanted)]
        cache = os.path.join(out, ".cache") if keep else ""
        if cache:
            os.makedirs(cache, exist_ok=True)
        # which tiers come out of which source size
        groups = {}
        for t in todo:
            groups.setdefault(t if SIDES[t] >= 2048 else "2k", []).append(t)
        for res, ts in sorted(groups.items(), key=lambda g: SIDES[g[0]]):
            if res == "2k" and "2k" in have:
                images = {m: Image.open(os.path.join(LIB, sid, "2k", m + ".webp")) for m in wanted}
            else:
                base, gain, lift = DERIVED.get(sid, (sid, None, 0.0))
                images = native(base, "ambientCG" if sid in DERIVED else source, res, wanted, pins, got, cache)
                if sid in DERIVED and "albedo" in images:
                    images["albedo"] = brighten(images["albedo"], gain, lift)
            lost = [m for m in wanted if m not in images or max(images[m].size) < SIDES[res]]
            if lost:
                notes.append("%s\tno native %s: %s" % (sid, res, ",".join(lost)))
                continue
            for t in ts:
                for m in wanted:
                    save(scaled(images[m], m, SIDES[t]), out, sid, t, m)
            # the source must still be the picture the repository's 1k came from
            old = os.path.join(LIB, sid, "1k", "albedo.webp")
            if res == "2k" and "2k" not in have and os.path.isfile(old):
                a = Image.open(old).convert("RGB")
                d = ImageStat.Stat(ImageChops.difference(a, images["albedo"].convert("RGB").resize(a.size, Image.LANCZOS))).mean
                if sum(d) / 3 > 8:
                    notes.append("%s\tsource differs from the repository's 1k by %.1f/255" % (sid, sum(d) / 3))
    except Exception as e:
        notes.append("%s\tERROR %s: %s" % (sid, type(e).__name__, e))
    return sid, got, notes


def build(args):
    out = os.path.abspath(args.out)
    if out == ROOT or out.startswith(ROOT + os.sep):
        sys.exit("tiers: --out must be outside the repository")
    tiers = args.tiers.split(",")
    if [t for t in tiers if t not in SIDES]:
        sys.exit("tiers: tiers are %s" % ",".join(SIDES))
    every = sets()
    only = args.only.split(",") if args.only else sorted(every)
    pins = read_lock(args.lock)
    jobs = [(s, every[s], tiers, out, {k: v for k, v in pins.items() if k[0] == DERIVED.get(s, (s,))[0]}, args.keep_sources) for s in only]
    notes, n = [], 0
    with ProcessPoolExecutor(args.jobs) as pool:
        for f in as_completed([pool.submit(build_set, j) for j in jobs]):
            sid, got, said = f.result()
            n += 1
            pins.update(got)
            notes += said
            if got:
                write_lock(args.lock, pins)
            for line in said:
                print(line, flush=True)
            if n % 25 == 0 or n == len(jobs):
                print("tiers: %d/%d sets" % (n, len(jobs)), flush=True)
    errors = [x for x in notes if "\tERROR " in x]
    print("tiers: %d sets, %d notes, %d errors" % (len(jobs), len(notes), len(errors)))
    sys.exit(1 if errors else 0)


MODELS = os.path.join(ROOT, "model-library", "polyhaven")


def base_gltfs(name):
    """The 1k .gltf files of a model directory: most hold one named after it, a few hold several."""
    tiered = tuple(".%s.gltf" % t for t in SIDES)
    return sorted(f for f in os.listdir(os.path.join(MODELS, name)) if f.endswith(".gltf") and not f.endswith(tiered))


def asset_ids():
    """model directory -> Poly Haven asset id, from the catalogue's url column (the directory name is not always it)."""
    out = {}
    for r in catalogue_rows()[1]:
        if r["path"].startswith("model-library/polyhaven/"):
            out[r["path"].split("/")[2]] = r["url"].rstrip("/").rsplit("/", 1)[-1]
    return out


def diffa_sources(api, asset, filename, t):
    """(colour url, alpha url or "") of `<asset>[_<part>]_diffa_<t>.png`, which is Poly Haven's two maps in one image."""
    part = filename.split("_diffa_")[0][len(asset):].lstrip("_")
    colour = api.get(part + "_diff" if part else "Diffuse") or api.get("Diffuse") or {}
    alpha = api.get(part + "_alpha" if part else "Alpha") or ({} if part else api.get("Alpha")) or {}
    url = lambda m, f: m.get(t, {}).get(f, {}).get("url", "")
    if url(alpha, "png"):
        return url(colour, "jpg") or url(colour, "png"), url(alpha, "png")
    return url(colour, "png"), ""


def diffa(colour, alpha):
    """RGBA PNG bytes of the colour image with the alpha map (or its own alpha) as its fourth channel."""
    from PIL import Image
    img = Image.open(io.BytesIO(colour))
    if alpha:
        a = Image.open(io.BytesIO(alpha))
        if a.mode.startswith("I"):
            a = a.point(lambda v: v / 256)
        img = img.convert("RGB")
        img.putalpha(a.convert("L"))
    elif img.mode != "RGBA":
        raise ValueError("no alpha map for a diffa texture")
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def model_build(job):
    """One Poly Haven model directory: `<stem>.<tier>.gltf` beside each `<stem>.gltf`, the same .bin, images of that size."""
    name, asset, tiers, out, pins, keep = job
    got, notes = {}, []
    try:
        from PIL import Image
        src = os.path.join(MODELS, name)
        texts = {}
        for g in base_gltfs(name):
            with open(os.path.join(src, g), encoding="utf-8") as f:
                texts[g] = f.read()
        cache = os.path.join(out, ".cache") if keep else ""
        if cache:
            os.makedirs(cache, exist_ok=True)
        key, api = "model-" + name, None
        for gltf_1k, text in texts.items():
            # an image list may name one file twice (a glTF with two materials over one texture)
            uris = sorted({i["uri"] for i in json.loads(text).get("images", []) if "uri" in i})
            if not uris or [u for u in uris if "_1k." not in u]:
                notes.append("model/%s\t%s: its images are not all _1k files" % (name, gltf_1k))
                continue
            for t in tiers:
                d = os.path.join(out, "models", name)
                gltf = "%s.%s.gltf" % (gltf_1k[:-len(".gltf")], t)
                if t == "1k" or os.path.isfile(os.path.join(src, gltf)) or os.path.isfile(os.path.join(d, gltf)):
                    continue
                files = {}
                for u in uris:
                    new = u.replace("_1k.", "_%s." % t)
                    if SIDES[t] < 1024:
                        img = Image.open(os.path.join(src, u))
                        files[new] = scaled(img, "normal" if "_nor_" in u else "", SIDES[t])
                        continue
                    if "_diffa_" in new:
                        stem = os.path.basename(new)[:-len(".png")]
                        names = [stem + ".colour", stem + ".alpha"]
                        urls = ["", ""]
                        if (key, t, names[0]) not in pins:
                            if api is None:
                                api = json.loads(http("https://api.polyhaven.com/files/%s" % asset))
                            urls = list(diffa_sources(api, asset, os.path.basename(new), t))
                            if not urls[0]:
                                notes.append("model/%s\tno native %s of %s" % (name, t, u))
                                break
                        data = [fetch(key, t, n, url, pins, got, cache) if url or (key, t, n) in pins else b""
                                for n, url in zip(names, urls)]
                        if min(max(Image.open(io.BytesIO(d)).size) for d in data if d) < SIDES[t]:
                            notes.append("model/%s\t%s is smaller than %s" % (name, new, t))
                            break
                        files[new] = diffa(*data)
                        continue
                    pin = pins.get((key, t, os.path.basename(new)))
                    url = ""
                    if not pin:
                        if api is None:
                            api = json.loads(http("https://api.polyhaven.com/files/%s" % asset))
                        entry = api.get("gltf", {}).get(t, {}).get("gltf", {}).get("include", {}).get(new)
                        if not entry:
                            notes.append("model/%s\tno native %s of %s" % (name, t, u))
                            break
                        url = entry["url"]
                    data = fetch(key, t, os.path.basename(new), url, pins, got, cache)
                    if max(Image.open(io.BytesIO(data)).size) < SIDES[t]:
                        notes.append("model/%s\t%s is smaller than %s" % (name, new, t))
                        break
                    files[new] = data
                if len(files) != len(uris):
                    continue
                os.makedirs(os.path.join(d, "textures"), exist_ok=True)
                for new, v in files.items():
                    p = os.path.join(d, new)
                    if isinstance(v, bytes):
                        with open(p, "wb") as f:
                            f.write(v)
                    elif p.endswith(".png"):
                        v.save(p)
                    else:
                        v.save(p, "JPEG", quality=QUALITY)
                body = text
                for u in uris:
                    body = body.replace('"%s"' % u, '"%s"' % u.replace("_1k.", "_%s." % t))
                with open(os.path.join(d, gltf), "w", encoding="utf-8") as f:
                    f.write(body)
    except Exception as e:
        notes.append("model/%s\tERROR %s: %s" % (name, type(e).__name__, e))
    return name, got, notes


def models(args):
    out = os.path.abspath(args.out)
    if out == ROOT or out.startswith(ROOT + os.sep):
        sys.exit("tiers: --out must be outside the repository")
    tiers = args.tiers.split(",")
    if [t for t in tiers if t not in SIDES]:
        sys.exit("tiers: tiers are %s" % ",".join(SIDES))
    only = args.only.split(",") if args.only else sorted(os.listdir(MODELS))
    pins = read_lock(args.lock)
    ids = asset_ids()
    jobs = [(n, ids.get(n, n), tiers, out, {k: v for k, v in pins.items() if k[0] == "model-" + n}, args.keep_sources) for n in only]
    notes, count = [], 0
    with ProcessPoolExecutor(args.jobs) as pool:
        for f in as_completed([pool.submit(model_build, j) for j in jobs]):
            _, got, said = f.result()
            count += 1
            pins.update(got)
            notes += said
            if got:
                write_lock(args.lock, pins)
            for line in said:
                print(line, flush=True)
            if count % 25 == 0 or count == len(jobs):
                print("tiers: %d/%d models" % (count, len(jobs)), flush=True)
    errors = [x for x in notes if "\tERROR " in x]
    print("tiers: %d models, %d notes, %d errors" % (len(jobs), len(notes), len(errors)))
    sys.exit(1 if errors else 0)


def model_verify(job):
    """One model tier: every image at its size, and at least one with detail an upscale of the tier below lacks."""
    name, tier, below, out = job
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    row = {"model": name, "tier": tier, "status": "ok", "residual": 0.0, "sharper": 0.0}

    def path(rel):
        p = os.path.join(out, "models", name, rel)
        return p if os.path.isfile(p) else os.path.join(MODELS, name, rel)

    uris = set()
    for g in base_gltfs(name):
        gltf = path("%s.%s.gltf" % (g[:-len(".gltf")], tier))
        if not os.path.isfile(gltf):
            row["status"] = "missing"
            return row
        with open(gltf, encoding="utf-8") as f:
            uris.update(i["uri"] for i in json.load(f).get("images", []) if "uri" in i)
    real = False
    for u in sorted(uris):
        high = Image.open(path(u))
        if max(high.size) < SIDES[tier]:
            row["status"] = "small"
            return row
        low = path(u.replace("_%s." % tier, "_%s." % below))
        if os.path.isfile(low):
            r, s = detail(high, Image.open(low))
            if r > row["residual"]:
                row["residual"], row["sharper"] = round(r, 2), round(s, 2)
            real = real or (r >= MIN_RESIDUAL and s >= MIN_SHARPER)
    if not real:
        row["status"] = "weak"
    return row


SKETCHFAB = os.path.join(ROOT, "model-library", "sketchfab")
SLUGS = {"CC0-1.0": "cc0", "CC-BY-4.0": "by"}  # catalogue licence -> the licence slug of Sketchfab's API
MATCH = 8.0  # largest mean difference (of 255, at 64 px) for an original image to be the source of one in the glb


def sketchfab_rows():
    return {r["path"].split("/")[2]: r for r in catalogue_rows()[1] if r["path"].startswith("model-library/sketchfab/")}


def sketchfab_original(uid, licence, originals, token):
    """The path of a model's original glTF zip, downloaded when missing; "" with the reason when it may not be."""
    import urllib.error
    path = os.path.join(originals, uid, "gltf.zip")
    if os.path.isfile(path):
        return path, ""
    if not token:
        return "", "no original and no --token-file"

    def get(url, auth):
        for attempt in range(8):
            try:
                head = {"User-Agent": "texture-fetch"}
                if auth:
                    head["Authorization"] = "Token " + token
                with urllib.request.urlopen(urllib.request.Request(url, headers=head), timeout=900) as r:
                    return r.read()
            except urllib.error.HTTPError as e:
                if e.code != 429 or attempt == 7:
                    raise
                time.sleep(60)

    api = "https://api.sketchfab.com/v3/models/%s" % uid
    now = (json.loads(get(api, False)).get("license") or {}).get("slug")
    if now != SLUGS.get(licence):
        return "", "licence on the page is %s, catalogue says %s" % (now, licence)
    info = json.loads(get(api + "/download", True)).get("gltf")
    if not info:
        return "", "no glTF download"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "wb") as f:
        f.write(get(info["url"], False))
    os.replace(path + ".tmp", path)
    return path, ""


def glb_parts(path):
    """(document, binary chunk) of a .glb."""
    with open(path, "rb") as f:
        b = f.read()
    n = int.from_bytes(b[12:16], "little")
    return json.loads(b[20:20 + n]), b[28 + n:]


def without_images(doc, blob):
    """The glb's buffer without its image views, and the document's views renumbered to match."""
    gone = {i["bufferView"] for i in doc.get("images", []) if "bufferView" in i}
    out, views, moved = bytearray(), [], {}
    for i, v in enumerate(doc.get("bufferViews", [])):
        if i in gone:
            continue
        out += b"\0" * (-len(out) % 4)
        start = v.get("byteOffset", 0)
        moved[i] = len(views)
        views.append(dict(v, byteOffset=len(out)))
        out += blob[start:start + v["byteLength"]]

    def walk(x):
        if isinstance(x, dict):
            return {k: moved[v] if k == "bufferView" else walk(v) for k, v in x.items()}
        return [walk(v) for v in x] if isinstance(x, list) else x

    doc = walk({k: v for k, v in doc.items() if k not in ("images", "bufferViews", "buffers")})
    doc["bufferViews"] = views
    doc["buffers"] = [{"uri": "model.mesh.bin", "byteLength": len(out)}]
    return doc, bytes(out)


def thumb(img):
    import numpy as np
    from PIL import Image
    # all four channels, each shrunk on its own: white grey+alpha maps differ only in alpha
    return np.stack([np.asarray(band.resize((64, 64), Image.BOX), np.float32) for band in img.convert("RGBA").split()], 2)


def original_of(current, originals):
    """Index of the original that `current` is a copy of, or None. Thumbnails only shortlist: flat normal maps of
    different parts look alike at 64 px, so the choice is made at the copy's own size, and the winner must explain it."""
    import numpy as np
    from PIL import Image

    def rgba(x):
        x = x.convert("RGBA")
        if x.size != current.size:
            x = Image.merge("RGBA", [band.resize(current.size, Image.BOX) for band in x.split()])
        return np.asarray(x, np.float32)

    t = thumb(current)
    near = [k for k, (a, img) in enumerate(originals)
            if abs(img.width * current.height - img.height * current.width) <= current.width
            and float(np.abs(t - a).mean()) <= MATCH]
    if not near:
        return None
    mine = rgba(current)
    off, _, k = min((float(np.abs(mine - rgba(originals[k][1])).mean()), -max(originals[k][1].size), k) for k in near)
    return k if off <= max(1.5, 0.6 * float(np.abs(mine - mine.mean((0, 1))).mean())) else None


def sketchfab_build(job):
    """One Sketchfab model: `model.<tier>.gltf` for every tier whose images differ from the 1k with real detail."""
    uid, licence, tiers, out, originals, token = job
    got, notes = {}, []
    try:
        import numpy as np
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = None
        doc, blob = glb_parts(os.path.join(SKETCHFAB, uid, "model.glb"))
        current = []
        for im in doc.get("images", []):
            v = doc["bufferViews"][im["bufferView"]]
            start = v.get("byteOffset", 0)
            current.append(Image.open(io.BytesIO(blob[start:start + v["byteLength"]])))
        if not current:
            return uid, got, ["sketchfab/%s\tno textures" % uid]
        sources = [None] * len(current)
        if any(SIDES[t] > 1024 for t in tiers):
            path, why = sketchfab_original(uid, licence, originals, token)
            if not path:
                notes.append("sketchfab/%s\t%s" % (uid, why))
            else:
                with open(path, "rb") as f:
                    data = f.read()
                got[("sketchfab-" + uid, "source", "gltf.zip")] = {
                    "set": "sketchfab-" + uid, "res": "source", "map": "gltf.zip", "bytes": len(data),
                    "url": "https://api.sketchfab.com/v3/models/%s/download" % uid,
                    "sha256": hashlib.sha256(data).hexdigest()}
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    named = [n for n in z.namelist() if n.lower().endswith((".png", ".jpg", ".jpeg", ".tga", ".webp"))]
                    orig = []
                    for n in named:
                        img = Image.open(io.BytesIO(z.read(n)))
                        img.load()
                        orig.append((thumb(img), img))
                for i, c in enumerate(current):
                    k = original_of(c, orig)
                    if k is None:
                        notes.append("sketchfab/%s\timage %d has no original" % (uid, i))
                    else:
                        sources[i] = orig[k][1]
        mesh_doc, mesh = without_images(doc, blob)
        folder = os.path.join(out, "model-library", "sketchfab", uid)
        below = {}  # image index -> the image of the last tier written
        for t in sorted(tiers, key=SIDES.get):
            side, images, real = SIDES[t], [], False
            for i, c in enumerate(current):
                src = sources[i] if side > 1024 and sources[i] is not None else c
                k = min(1.0, side / max(src.size))
                size = (max(1, round(src.width * k)), max(1, round(src.height * k)))
                if side > 1024 and max(size) <= max(c.size):
                    src, size = c, c.size
                mode = "RGBA" if src.mode in ("RGBA", "LA", "PA", "P") else "RGB"
                img = src.convert(mode)
                if mode == "RGBA" and img.getextrema()[3][0] == 255:
                    img = img.convert("RGB")
                if img.size != size:
                    # band by band: a plain RGBA resize weights colour by alpha and blacks out texels whose alpha is data
                    img = Image.merge(img.mode, [band.resize(size, Image.LANCZOS) for band in img.split()])
                images.append(img)
                low = max(below.get(i, c), c, key=lambda x: max(x.size))  # a tier must beat the 1k copy, not the 512
                if side > 1024 and max(img.size) > max(low.size):
                    r, sharp = detail(img, low)
                    real = real or (r >= MIN_RESIDUAL and sharp >= MIN_SHARPER)
            if side < 1024 and all(x.size == c.size for x, c in zip(images, current)):
                continue
            if side > 1024 and not real:
                continue
            below = dict(enumerate(images))
            os.makedirs(os.path.join(folder, "tex"), exist_ok=True)
            with open(os.path.join(folder, "model.mesh.bin"), "wb") as f:
                f.write(mesh)
            named = []
            for i, img in enumerate(images):
                png = img.mode == "RGBA"
                uri = "tex/image%d.%s.%s" % (i, t, "png" if png else "jpg")
                # 4:4:4: half-size chroma ruins maps whose channels are data (normals, packed roughness)
                img.save(os.path.join(folder, uri), **({} if png else {"quality": QUALITY, "subsampling": 0}))
                # without a mimeType Godot tries a .jpg as PNG first and logs two errors for every image
                named.append(dict({k: v for k, v in doc["images"][i].items() if k != "bufferView"},
                                  uri=uri, mimeType="image/png" if png else "image/jpeg"))
            with open(os.path.join(folder, "model.%s.gltf" % t), "w", encoding="utf-8") as f:
                json.dump(dict(mesh_doc, images=named), f, separators=(",", ":"))
    except Exception as e:
        notes.append("sketchfab/%s\tERROR %s: %s" % (uid, type(e).__name__, e))
    return uid, got, notes


def sketchfab(args):
    out = os.path.abspath(args.out)
    if out == ROOT or out.startswith(ROOT + os.sep):
        sys.exit("tiers: --out must be outside the repository")
    token = ""
    if args.token_file:
        with open(args.token_file) as f:
            token = f.read().strip()
    rows, pins = sketchfab_rows(), read_lock(args.lock)
    tiers = args.tiers.split(",")
    if [t for t in tiers if t not in ("512", "2k", "4k")]:
        sys.exit("tiers: sketchfab tiers are 512,2k,4k")
    only = args.only.split(",") if args.only else sorted(rows)
    jobs = [(u, rows[u]["licence"], tiers, out, os.path.abspath(args.originals), token) for u in only]
    notes = []
    with ProcessPoolExecutor(args.jobs) as pool:
        for f in as_completed([pool.submit(sketchfab_build, j) for j in jobs]):
            _, got, said = f.result()
            for key, row in got.items():
                pin = pins.get(key)
                if pin and pin["sha256"] != row["sha256"]:
                    said.append("%s\tERROR original changed, sha256 %s, pinned %s" % (key[0], row["sha256"], pin["sha256"]))
                pins.setdefault(key, row)
            notes += said
            for line in said:
                print(line, flush=True)
    write_lock(args.lock, pins)
    have = {t: sum(os.path.isfile(os.path.join(out, "model-library", "sketchfab", u, "model.%s.gltf" % t)) for u in only)
            for t in tiers}
    errors = [x for x in notes if "\tERROR " in x]
    print("tiers: sketchfab: %d models, %s; %d notes, %d errors" % (
        len(only), " ".join("%s=%d" % i for i in have.items()), len(notes), len(errors)))
    sys.exit(1 if errors else 0)


def detail(high, low):
    """(mean difference of `high` from `low` upscaled to it, high-pass energy of `high` over that of the upscale)."""
    import numpy as np
    from PIL import Image
    a = np.asarray(high.convert("RGB"), dtype=np.float32)
    b = np.asarray(low.convert("RGB").resize(high.size, Image.BICUBIC), dtype=np.float32)

    def highpass(x):
        return float(np.abs(4 * x[1:-1, 1:-1] - x[:-2, 1:-1] - x[2:, 1:-1] - x[1:-1, :-2] - x[1:-1, 2:]).mean())

    return float(np.abs(a - b).mean()), highpass(a) / max(highpass(b), 1e-6)


def verify_set(job):
    sid, tier, below, out = job
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None

    def path(t, m):
        p = os.path.join(out, sid, t, m + ".webp")
        return p if os.path.isfile(p) else os.path.join(LIB, sid, t, m + ".webp")

    row = {"set": sid, "tier": tier, "side": 0, "status": "ok"}
    for m in ("albedo", "normal"):
        row[m + "_residual"] = row[m + "_sharper"] = 0.0
    wanted = parts(sid)
    if not all(os.path.isfile(path(tier, m)) for m in wanted):
        row["status"] = "missing"
        return row
    row["side"] = min(max(Image.open(path(tier, m)).size) for m in wanted)
    if row["side"] < SIDES[tier]:
        row["status"] = "small"
        return row
    real = False
    for m in ("albedo", "normal"):
        if m not in wanted or not os.path.isfile(path(below, m)):
            continue
        r, s = detail(Image.open(path(tier, m)), Image.open(path(below, m)))
        row[m + "_residual"], row[m + "_sharper"] = round(r, 2), round(s, 2)
        real = real or (r >= MIN_RESIDUAL and s >= MIN_SHARPER)
    if not real:
        row["status"] = "weak"
    return row


def verify(args):
    below = list(SIDES)[list(SIDES).index(args.tier) - 1]
    only = args.only.split(",") if args.only else sorted(sets())
    out = os.path.abspath(args.out)
    if args.models:
        only = args.only.split(",") if args.only else sorted(os.listdir(MODELS))
    with ProcessPoolExecutor(args.jobs) as pool:
        rows = list(pool.map(model_verify if args.models else verify_set, [(s, args.tier, below, out) for s in only]))
    report = os.path.join(out, "verify-%s%s.tsv" % ("models-" if args.models else "", args.tier))
    with open(report, "w", newline="") as f:
        w = csv.DictWriter(f, list(rows[0]), delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    count = {}
    for r in rows:
        count[r["status"]] = count.get(r["status"], 0) + 1
    dirs = [os.path.join(out, "models", r["model"]) if args.models else os.path.join(out, r["set"], args.tier) for r in rows]
    size = sum(os.path.getsize(os.path.join(d, f)) for top in dirs for d, _, fs in os.walk(top) for f in fs
               if not args.models or "_%s." % args.tier in f)
    print("tiers: %s: %s; %.0f MB in --out; %s" % (args.tier, " ".join("%s=%d" % i for i in sorted(count.items())),
                                                   size / 1e6, report))


def add_catalogue(_args):
    head, rows = catalogue_rows()
    known = {r["id"] for r in rows}
    out, added = [], 0
    for i, r in enumerate(rows):
        out.append(r)
        if r["kind"] != "pbr":
            continue
        sid = r["id"].split(":")[1]
        if i + 1 < len(rows) and rows[i + 1]["id"].startswith("pbr:%s:" % sid):
            continue
        for tier in sorted(os.listdir(os.path.join(LIB, sid)), key=SIDES.get):
            rid = "pbr:%s:%s" % (sid, tier)
            if rid in known:
                continue
            d = os.path.join(LIB, sid, tier)
            out.append(dict(r, id=rid, path="pbr-library/%s/%s/" % (sid, tier), files=str(len(os.listdir(d))),
                            bytes=str(sum(os.path.getsize(os.path.join(d, n)) for n in os.listdir(d)))))
            added += 1
    with open(os.path.join(ROOT, "catalogue.tsv"), "w", encoding="utf-8", newline="") as f:
        f.write("\t".join(head) + "\n")
        for r in out:
            f.write("\t".join(r[h] for h in head) + "\n")
    print("tiers: %d catalogue rows added" % added)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--tiers", default="512,2k")
    b.add_argument("--keep-sources", action="store_true")
    b.add_argument("--lock", default=LOCK)
    m = sub.add_parser("models")
    m.add_argument("--tiers", default="512,2k")
    m.add_argument("--keep-sources", action="store_true")
    m.add_argument("--lock", default=LOCK)
    k = sub.add_parser("sketchfab")
    k.add_argument("--tiers", default="512,2k")
    k.add_argument("--originals", required=True)
    k.add_argument("--token-file", default="")
    k.add_argument("--lock", default=LOCK)
    v = sub.add_parser("verify")
    v.add_argument("--models", action="store_true")
    v.add_argument("--tier", default="4k", choices=["1k", "2k", "4k", "8k"])
    for s in (b, m, k, v):
        s.add_argument("--out", required=True)
        s.add_argument("--only")
        s.add_argument("--jobs", type=int, default=4)
    sub.add_parser("catalogue")
    sub.add_parser("derive")
    args = p.parse_args()
    {"build": build, "models": models, "sketchfab": sketchfab, "verify": verify, "catalogue": add_catalogue, "derive": derive}[args.cmd](args)


if __name__ == "__main__":
    main()
