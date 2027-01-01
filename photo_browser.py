#!/usr/bin/env python3
"""Photo Browser: view folders of photos and videos in your web browser.

Read-only: it never changes, moves or deletes your photos. It runs only on this
computer (127.0.0.1). Needs Python 3.8+ and nothing else; on a Mac it uses the
built-in tools sips, qlmanage and mdls for HEIC, video thumbnails and metadata.
Folders to show are kept in config.json, which the Settings screen writes.
"""
import csv, datetime, getpass, hashlib, json, mimetypes, os, re, shutil, struct, subprocess, sys
import tempfile, threading, time, uuid, webbrowser, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

HERE = os.path.dirname(os.path.abspath(__file__))
VERSION = "1.6.0"
UPDATE_URL = os.environ.get("PB_UPDATE_URL", "https://raw.githubusercontent.com/yinlitao/photo-browser/main/")
UPDATE_FILES = ("photo_browser.py", "index.html", "Photo Browser.command", "README.txt")
CONFIG = os.path.join(HERE, "config.json")
ME = os.path.join(HERE, "me.json")
PENDING = os.path.join(HERE, "update-pending")
BAD = os.path.join(HERE, "update-skipped")
PREVIOUS = os.path.join(HERE, "previous")
ICLOUD = "~/Library/Mobile Documents/com~apple~CloudDocs/"
CACHE = os.path.join(HERE, "cache")
PORT = int(os.environ.get("PB_PORT", 8765))
THUMB = 400
NATIVE = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
CONVERT = {".heic", ".heif", ".tif", ".tiff", ".dng", ".nef", ".cr2", ".cr3", ".arw", ".bmp"}
VIDEO = {".mov", ".mp4", ".m4v"}
try:
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = None
except ImportError:
    Image = None

PACKS = ".photo-browser"  # hidden folder of small pictures inside a shared photo folder
roots, items, details = [], [], {}
busy = threading.Semaphore(4)
locks, locks_guard = {}, threading.Lock()


def read_config():
    try:
        with open(CONFIG, encoding="utf-8") as f:
            return [{"name": str(r["name"]), "path": str(r["path"]), "share": bool(r.get("share"))}
                    for r in json.load(f)["folders"]]
    except FileNotFoundError:
        return []
    except (ValueError, KeyError, TypeError) as e:
        print("config.json could not be read:", e)
        return []


def write_config(folders, comments=""):
    comments = str(comments or "").strip()
    if comments and not os.path.isdir(os.path.expanduser(comments)):
        raise ValueError("Folder not found: " + comments)
    clean, names = [], set()
    for r in folders:
        path = str(r["path"]).strip()
        name = str(r.get("name") or "").strip() or os.path.basename(path.rstrip("/")) or path
        if not path or not os.path.isdir(os.path.expanduser(path)):
            raise ValueError("Folder not found: " + path)
        base, n = name, 2
        while re.sub(r"[^\w\-]+", "_", name).lower() in names:
            name = "%s %d" % (base, n); n += 1
        names.add(re.sub(r"[^\w\-]+", "_", name).lower())
        clean.append({"name": name, "path": path, "share": bool(r.get("share"))})
    tmp = CONFIG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"folders": clean, "comments": comments}, f, indent=2, ensure_ascii=False)
    os.replace(tmp, CONFIG)


def suggestions():
    """Folders in iCloud Drive that a new person probably wants."""
    have = {os.path.realpath(os.path.expanduser(r["path"])) for r in read_config()}
    found = []
    for name in ("Flickr", "Litao Phone"):
        p = ICLOUD + name
        if os.path.isdir(os.path.expanduser(p)) and os.path.realpath(os.path.expanduser(p)) not in have:
            found.append({"name": name, "path": p})
    return found


def first_setup():
    """With no settings yet, use the shared photo folders found in iCloud Drive."""
    if not os.path.exists(CONFIG):
        found = suggestions()
        if found:
            write_config(found)
            print("Found in iCloud Drive:", ", ".join(f["name"] for f in found))


def choose_folder():
    if sys.platform != "darwin":
        return None
    out = run(["osascript", "-e", "activate", "-e",
               'POSIX path of (choose folder with prompt "Choose a folder of photos")'], 600)
    p = out.stdout.decode("utf-8", "replace").strip()
    return p.rstrip("/") or None


# ---------- updates ----------
def ver(v):
    return tuple(int(x) for x in str(v).split("."))


def fetch(name, seconds=6):
    """curl comes with macOS and uses the system's certificates."""
    out = run(["curl", "-fsSL", "--proto", "=https,http" if UPDATE_URL.startswith("http://127.") else "=https",
               "--max-time", str(seconds), UPDATE_URL + name.replace(" ", "%20")], seconds + 5)
    if out.returncode:
        raise OSError("could not reach the update page")
    return out.stdout


def latest():
    m = json.loads(fetch("version.json").decode("utf-8"))
    ver(m["version"])
    return m


def update():
    """Install a newer published version. Returns its number, or None."""
    m = latest()
    try:
        with open(BAD) as f:
            skipped = f.read().strip()
    except OSError:
        skipped = ""
    if ver(m["version"]) <= ver(VERSION) or m["version"] == skipped:
        return None
    print("Updating to version", m["version"], "...")
    new = {}
    for name in UPDATE_FILES:
        data = fetch(name, 30)
        if hashlib.sha256(data).hexdigest() != m["files"][name]:
            raise OSError("the new files are not complete yet")
        new[name] = data
    compile(new["photo_browser.py"], "photo_browser.py", "exec")
    os.makedirs(PREVIOUS, exist_ok=True)
    for name in UPDATE_FILES:
        old = os.path.join(HERE, name)
        if os.path.exists(old):
            shutil.copy2(old, os.path.join(PREVIOUS, name))
    # If this version fails to start, the launcher puts the previous one back.
    with open(PENDING, "w") as f:
        f.write(m["version"])
    for name, data in new.items():
        p = os.path.join(HERE, name)
        with open(p + ".new", "wb") as f:
            f.write(data)
        os.chmod(p + ".new", 0o755 if name.endswith(".command") else 0o644)
        os.replace(p + ".new", p)
    return m["version"]


def load():
    roots.clear(); items.clear(); details.clear()
    for r in read_config():
        path = os.path.expanduser(r["path"])
        ri = len(roots)
        roots.append({"name": r["name"], "path": path, "ok": os.path.isdir(path), "share": r["share"]})
        if not roots[ri]["ok"]:
            continue
        read_index(ri, path)
        for d, dirs, files in os.walk(path):
            dirs[:] = sorted(x for x in dirs if not x.startswith("."))
            for name in files:
                ext = os.path.splitext(name)[1].lower()
                if name.startswith(".") or ext not in NATIVE | CONVERT | VIDEO:
                    continue
                rel = os.path.relpath(os.path.join(d, name), path).replace(os.sep, "/")
                m = re.match(r"((?:19|20)\d\d)(\d\d)(\d\d)(?!\d)", name)
                if m:
                    day = "-".join(m.groups())
                else:
                    try:
                        t = os.stat(os.path.join(d, name)).st_mtime
                        day = datetime.date.fromtimestamp(t).isoformat()
                    except OSError:
                        day = "0000-00-00"
                try:
                    size = os.path.getsize(os.path.join(d, name))
                except OSError:
                    size = 0
                items.append([ri, rel, day, 1 if ext in VIDEO else 0,
                              details.get((ri, rel), {}).get("title", ""), size])
    items.sort(key=lambda x: (x[2], x[1]))
    start_packing()


def read_index(ri, path):
    """index.csv, when present, holds original titles, albums and tags."""
    try:
        with open(os.path.join(path, "index.csv"), newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                rel = row.get("new_path") or row.get("path")
                if rel:
                    details[(ri, rel)] = {
                        "title": row.get("title") or row.get("original_name") or "",
                        "albums": row.get("albums") or "", "tags": row.get("tags") or "",
                        "taken": row.get("date_taken") or "", "flickr": row.get("flickr_id") or ""}
    except (OSError, csv.Error, UnicodeError) as e:
        if not isinstance(e, FileNotFoundError):
            print("Could not read index.csv in", path, "-", e)


def resolve(i):
    ri, rel = items[i][0], items[i][1]
    return ri, rel, os.path.join(roots[ri]["path"], rel)


def run(cmd, timeout=120):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout)


def sips(src, dst, size):
    run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "75", "-Z", str(size), src, "--out", dst])
    return os.path.exists(dst) and os.path.getsize(dst) > 0


def render(src, dst, size, video):
    """Write a JPEG no larger than size. Returns True when it worked."""
    ext = os.path.splitext(src)[1].lower()
    if video:
        if shutil.which("qlmanage"):
            with tempfile.TemporaryDirectory() as t:
                run(["qlmanage", "-t", "-s", str(size), "-o", t, src], 60)
                made = os.listdir(t)
                if made and sips(os.path.join(t, made[0]), dst, size):
                    return True
        if shutil.which("ffmpeg"):
            run(["ffmpeg", "-y", "-i", src, "-frames:v", "1", "-vf",
                 "scale=%d:%d:force_original_aspect_ratio=decrease" % (size, size), "-f", "mjpeg", dst])
            return os.path.exists(dst) and os.path.getsize(dst) > 0
        return False
    if Image and ext in NATIVE:
        try:
            with Image.open(src) as im:
                icc = im.info.get("icc_profile")
                im.draft("RGB", (size, size))
                im = ImageOps.exif_transpose(im).convert("RGB")
                im.thumbnail((size, size), Image.LANCZOS)
                im.save(dst, "JPEG", quality=75, **({"icc_profile": icc} if icc else {}))
            return True
        except Exception:
            pass
    return bool(shutil.which("sips")) and sips(src, dst, size)


def cached(i, kind, size):
    ri, rel, src = resolve(i)
    dst = os.path.join(CACHE, kind, re.sub(r"[^\w\-]+", "_", roots[ri]["name"]), rel + ".jpg")
    with locks_guard:
        lock = locks.setdefault(dst, threading.Lock())
    try:
        with lock:
            if os.path.exists(dst) and os.path.getsize(dst):
                return dst
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            tmp = dst + ".part.jpg"
            with busy:
                ok = render(src, tmp, size, items[i][3])
            if ok:
                os.replace(tmp, dst)
                return dst
            if os.path.exists(tmp):
                os.remove(tmp)
            return None
    except (OSError, subprocess.SubprocessError) as e:
        print("Could not make a picture for", rel, "-", e)
        return None
    finally:
        with locks_guard:
            locks.pop(dst, None)


# ---------- small pictures shared through iCloud ----------
# The owner's Mac stores small pictures in zip files, one per folder and month, in a
# hidden folder next to the photos. Other Macs read those, so looking through a folder
# never downloads the full photos.
fetching, fetch_guard, fetch_slots = {}, threading.Lock(), threading.Semaphore(4)
opened, progress, generation = {}, {}, [0]


def cloud_only(path):
    """True when macOS keeps this file in iCloud and reading it would download it."""
    try:
        return bool(getattr(os.stat(path), "st_flags", 0) & 0x40000000)
    except OSError:
        return False


def pack_name(rel, day):
    return "/".join(x for x in (PACKS, os.path.dirname(rel), day[:7] + ".zip") if x)


def pack_copy(ri, name):
    """Local copy of a pack: a path, "wait" while it is on its way, or None if there is none."""
    src = os.path.join(roots[ri]["path"], name)
    try:
        st = os.stat(src)
    except OSError:
        return None
    dst = os.path.join(CACHE, "packs", re.sub(r"[^\w\-]+", "_", roots[ri]["name"]),
                       "%s.%d.%d.zip" % (name, st.st_size, int(st.st_mtime)))
    if os.path.exists(dst):
        return dst

    def get():
        try:
            with fetch_slots:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copyfile(src, dst + ".part")  # downloads it from iCloud when needed
                with zipfile.ZipFile(dst + ".part") as z:
                    z.getinfo("index.json")
                os.replace(dst + ".part", dst)
                stem = os.path.basename(name) + "."
                for old in os.listdir(os.path.dirname(dst)):
                    if old.startswith(stem) and old != os.path.basename(dst):
                        os.remove(os.path.join(os.path.dirname(dst), old))
            done[1] = True
        except (OSError, KeyError, zipfile.BadZipFile) as e:
            print("Small pictures not ready:", name, "-", e)
            done[2] = time.time() + 20
        done[0].set()

    with fetch_guard:
        done = fetching.get(dst)
        if done and done[2] and time.time() > done[2]:
            done = None
        if not done:
            done = fetching[dst] = [threading.Event(), False, 0]
            threading.Thread(target=get, daemon=True).start()
    done[0].wait(1.5)  # never hold up the page for long
    return dst if done[1] else "wait"


def read_pack(path):
    """The pack's list of files and their sizes."""
    with zipfile.ZipFile(path) as z:
        return json.loads(z.read("index.json").decode("utf-8"))


def small(i):
    """A path, picture bytes, "wait", "cloud", or None."""
    ri, rel, src = resolve(i)
    mine = os.path.join(CACHE, "thumbs", re.sub(r"[^\w\-]+", "_", roots[ri]["name"]), rel + ".jpg")
    if os.path.exists(mine):
        return mine
    p = pack_copy(ri, pack_name(rel, items[i][2]))
    if p == "wait":
        return p
    if p:
        try:
            if p not in opened:
                opened[p] = read_pack(p)
            name = os.path.basename(rel)
            if opened[p].get(name) == os.path.getsize(src):
                with zipfile.ZipFile(p) as z:
                    if name + ".jpg" in z.namelist():
                        return z.read(name + ".jpg")
        except (OSError, KeyError, ValueError, zipfile.BadZipFile) as e:
            print("Could not read", p, "-", e)
    if cloud_only(src):
        return "cloud"
    return cached(i, "thumbs", THUMB)


def start_packing():
    generation[0] += 1
    progress.clear()
    if any(r["share"] and r["ok"] for r in roots):
        threading.Thread(target=pack_all, args=(generation[0], list(items), [dict(r) for r in roots]),
                         daemon=True).start()


def pack_all(gen, snapshot, folders):
    """Keep the shared small pictures up to date for the folders this Mac looks after."""
    groups = {}
    for i, x in enumerate(snapshot):
        if folders[x[0]]["share"]:
            groups.setdefault((x[0], pack_name(x[1], x[2])), []).append(i)
    for ri, r in enumerate(folders):
        if r["share"]:
            progress[ri] = [0, sum(1 for k in groups if k[0] == ri)]
    made = 0
    for (ri, name), ids in sorted(groups.items(), key=lambda g: g[0][1], reverse=True):
        try:
            if pack_one(gen, folders[ri]["path"], name, ids, snapshot):
                made += 1
        except (OSError, ValueError, zipfile.BadZipFile) as e:
            print("Could not save small pictures for", name, "-", e)
            continue
        if gen != generation[0]:
            return
        progress[ri][0] += 1
    for ri, r in enumerate(folders):  # packs for months that no longer have photos
        if r["share"]:
            for d, _, files in os.walk(os.path.join(r["path"], PACKS)):
                for f in files:
                    rel = os.path.relpath(os.path.join(d, f), r["path"]).replace(os.sep, "/")
                    if re.match(r"\d{4}-\d\d\.zip$", f) and (ri, rel) not in groups:
                        os.remove(os.path.join(d, f))
    if made:
        print("Small pictures for sharing are up to date (%d months changed)." % made)


def pack_one(gen, root, name, ids, snapshot):
    want = {}
    for i in ids:
        try:
            want[os.path.basename(snapshot[i][1])] = os.path.getsize(os.path.join(root, snapshot[i][1]))
        except OSError:
            pass
    dst = os.path.join(root, name)
    if os.path.exists(dst):
        try:
            if read_pack(dst) == want:
                return False
        except (KeyError, ValueError, zipfile.BadZipFile):
            pass
    os.makedirs(CACHE, exist_ok=True)
    tmp = os.path.join(CACHE, "pack-%d-%d.tmp" % (os.getpid(), gen))
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
        for i in ids:
            if gen != generation[0]:
                return False
            p = cached(i, "thumbs", THUMB)
            if p:
                z.write(p, os.path.basename(snapshot[i][1]) + ".jpg")
        z.writestr("index.json", json.dumps(want, ensure_ascii=False))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    part = os.path.join(os.path.dirname(dst), ".new-" + os.path.basename(dst))
    shutil.copyfile(tmp, part)
    os.replace(part, dst)
    os.remove(tmp)
    return True


# ---------- ratings and comments ----------
# Everyone writes only their own file in a shared folder, so two people can never
# overwrite each other. This program reads all the files and combines them.
class Talk:
    def __init__(self):
        self.lock = threading.RLock()
        self.files, self.rev, self.view = {}, 0, {"ratings": {}, "comments": {}}

    def folder(self):
        """The family's Photo Comments folder always wins, so nobody can pick a wrong one."""
        p = os.path.expanduser(ICLOUD + "Photo Comments")
        if os.path.isdir(p):
            return p
        try:
            with open(CONFIG, encoding="utf-8") as f:
                p = os.path.expanduser(json.load(f).get("comments") or "")
        except (OSError, ValueError, AttributeError):
            return None
        return p if p and os.path.isdir(p) else None

    def me(self):
        try:
            with open(ME, encoding="utf-8") as f:
                m = json.load(f)
            return {"id": re.sub(r"\W", "", str(m["id"]))[:40], "name": str(m["name"])[:40]}
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def set_name(self, name):
        name = " ".join(str(name).split())[:40]
        m = self.me()
        if not name or (m and m["name"] == name):
            return
        m = {"id": m["id"] if m else uuid.uuid4().hex, "name": name}
        with open(ME + ".tmp", "w", encoding="utf-8") as f:
            json.dump(m, f, ensure_ascii=False)
        os.replace(ME + ".tmp", ME)
        with self.lock:
            d = self.folder()
            if d and os.path.exists(os.path.join(d, m["id"] + ".json")):
                self.change(lambda mine: None)

    @staticmethod
    def parse(raw):
        """Other people's files are only data: keep what has the right shape."""
        d = json.loads(raw.decode("utf-8"))
        out = {"name": str(d["name"])[:40], "ratings": {}, "comments": []}
        for k, v in dict(d.get("ratings") or {}).items():
            if isinstance(v, list) and len(v) == 2 and v[0] in (0, 1, 2, 3, 4, 5):
                out["ratings"][str(k)] = [int(v[0]), str(v[1])[:30]]
        for c in list(d.get("comments") or []):
            if isinstance(c, dict) and all(isinstance(c.get(k), str) for k in ("id", "photo", "text", "at")):
                out["comments"].append({"id": c["id"][:40], "photo": c["photo"], "text": c["text"][:2000], "at": c["at"][:30]})
        return out

    def refresh(self):
        d = self.folder()
        found, changed = {}, False
        try:
            names = [n for n in os.listdir(d) if n.endswith(".json") and not n.startswith(".")] if d else []
        except OSError:
            names = []
        for n in names:
            p = os.path.join(d, n)
            old = self.files.get(p)
            try:
                st = os.stat(p)
                sig = (st.st_size, st.st_mtime)
                if old and old[0] == sig:
                    found[p] = old
                elif st.st_size < 50000000:
                    with open(p, "rb") as f:
                        found[p] = (sig, self.parse(f.read()))
                    changed = True
            except (OSError, ValueError, KeyError, TypeError):
                if old:
                    found[p] = old  # still arriving from iCloud: keep the last good copy
        with self.lock:
            if changed or set(found) != set(self.files):
                self.files = found
                self.combine()

    def combine(self):
        ratings, comments, seen = {}, {}, set()
        mine = self.me()
        for p, (_, d) in sorted(self.files.items()):
            own = bool(mine) and os.path.basename(p) == mine["id"] + ".json"
            for k, (n, at) in d["ratings"].items():
                who = ratings.setdefault(k, {})
                key = d["name"].lower()  # the same person on two Macs counts once
                if key not in who or who[key][2] < at:
                    who[key] = [d["name"], n, at]
            for c in d["comments"]:
                if c["id"] not in seen:
                    seen.add(c["id"])
                    comments.setdefault(c["photo"], []).append(
                        {"id": c["id"], "name": d["name"], "text": c["text"], "at": c["at"], "mine": own})
        for v in comments.values():
            v.sort(key=lambda c: c["at"])
        rated = {k: [x[:2] for x in v.values() if x[1]] for k, v in ratings.items()}
        self.view = {"ratings": {k: v for k, v in rated.items() if v}, "comments": comments}
        self.rev += 1

    def change(self, edit):
        """Change this person's own file, and nobody else's."""
        d, m = self.folder(), self.me()
        if not d:
            raise ValueError("The Photo Comments folder isn't set up yet. Open Settings.")
        if not m:  # start with the name on this Mac; it can be changed in Settings
            self.set_name(full_name())
            m = self.me()
        with self.lock:
            p = os.path.join(d, m["id"] + ".json")
            mine = {"name": m["name"], "ratings": {}, "comments": []}
            if os.path.exists(p):
                try:
                    with open(p, "rb") as f:
                        mine = self.parse(f.read())
                except (ValueError, KeyError, TypeError):
                    raise ValueError("Your ratings file could not be read, so nothing was changed.")
            mine["name"] = m["name"]
            edit(mine)
            tmp = os.path.join(d, "." + m["id"] + ".tmp")
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(mine, f, ensure_ascii=False)
                os.replace(tmp, p)
            except OSError:
                raise ValueError("Couldn't save. Ask the folder's owner to give you \"Can make changes\" on Photo Comments.")
            st = os.stat(p)
            self.files[p] = ((st.st_size, st.st_mtime), mine)
            self.combine()

    def watch(self):
        while True:
            try:
                self.refresh()
            except Exception as e:
                print("Could not read ratings and comments:", e)
            time.sleep(10)


talk = Talk()
MY_NAME = ""


def photo_key(i):
    """Names a photo the same way on every Mac: its file name and size."""
    return "%s|%d" % (os.path.basename(items[i][1]).lower(), items[i][5])


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def full_name():
    if sys.platform == "darwin":
        n = run(["id", "-F"], 5).stdout.decode("utf-8", "replace").strip()
        if n:
            return n
    return getpass.getuser()


# ---------- metadata ----------
TAGS = {0x10F: "make", 0x110: "model", 0x132: "modified", 0x131: "software", 0x112: "orientation",
        0x829A: "exposure", 0x829D: "fnumber", 0x8827: "iso", 0x9003: "taken", 0x920A: "focal",
        0xA434: "lens", 0xA405: "focal35"}
SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}


def jpeg_info(path):
    """Pixel size and EXIF from a JPEG header, without any extra libraries."""
    out = {}
    with open(path, "rb") as f:
        if f.read(2) != b"\xff\xd8":
            return out
        while True:
            b = f.read(4)
            if len(b) < 4 or b[0] != 0xFF:
                return out
            n = struct.unpack(">H", b[2:])[0] - 2
            if b[1] == 0xDA:
                return out
            data = f.read(n)
            if b[1] == 0xE1 and data[:6] == b"Exif\0\0" and "taken" not in out:
                try:
                    exif(data[6:], out)
                except (struct.error, IndexError, ValueError):
                    pass
            elif 0xC0 <= b[1] <= 0xCF and b[1] not in (0xC4, 0xC8, 0xCC):
                h, w = struct.unpack(">HH", data[1:5])
                if out.get("orientation", 1) in (5, 6, 7, 8):
                    w, h = h, w
                out["width"], out["height"] = w, h
                return out


def exif(d, out):
    e = "<" if d[:2] == b"II" else ">"

    def ifd(off):
        res = {}
        for k in range(struct.unpack_from(e + "H", d, off)[0]):
            tag, typ, cnt, raw = struct.unpack_from(e + "HHI4s", d, off + 2 + 12 * k)
            size = SIZES.get(typ, 0) * cnt
            if not size or size > 65536:
                continue
            p = off + 10 + 12 * k if size <= 4 else struct.unpack(e + "I", raw)[0]
            try:
                if typ == 2:
                    v = d[p:p + cnt].split(b"\0")[0].decode("utf-8", "replace").strip()
                elif typ in (5, 10):
                    f = e + ("II" if typ == 5 else "ii")
                    q = [struct.unpack_from(f, d, p + 8 * j) for j in range(cnt)]
                    v = [a / b if b else 0 for a, b in q]
                    v = v[0] if cnt == 1 else v
                elif typ in (3, 4, 9):
                    v = struct.unpack_from(e + {3: "H", 4: "I", 9: "i"}[typ], d, p)[0]
                else:
                    continue
            except struct.error:
                continue
            res[tag] = v
        return res

    main = ifd(struct.unpack_from(e + "I", d, 4)[0])
    sub = ifd(main[0x8769]) if 0x8769 in main else {}
    gps = ifd(main[0x8825]) if 0x8825 in main else {}
    for src in (main, sub):
        for t, v in src.items():
            if t in TAGS and v not in ("", None):
                out[TAGS[t]] = v
    if isinstance(gps.get(2), list) and isinstance(gps.get(4), list) and len(gps[2]) == len(gps[4]) == 3:
        lat, lon = (v[0] + v[1] / 60 + v[2] / 3600 for v in (gps[2], gps[4]))
        if lat or lon:
            out["lat"] = round(-lat if gps.get(1) == "S" else lat, 6)
            out["lon"] = round(-lon if gps.get(3) == "W" else lon, 6)


MD = {"kMDItemPixelWidth": "width", "kMDItemPixelHeight": "height", "kMDItemAcquisitionMake": "make",
      "kMDItemAcquisitionModel": "model", "kMDItemLensModel": "lens", "kMDItemFNumber": "fnumber",
      "kMDItemExposureTimeSeconds": "exposure", "kMDItemISOSpeed": "iso", "kMDItemFocalLength": "focal",
      "kMDItemLatitude": "lat", "kMDItemLongitude": "lon", "kMDItemDurationSeconds": "duration",
      "kMDItemContentCreationDate": "taken"}


def spotlight(path):
    out = {}
    if not shutil.which("mdls"):
        return out
    args = ["mdls"]
    for k in MD:
        args += ["-name", k]
    for line in run(args + [path], 20).stdout.decode("utf-8", "replace").splitlines():
        k, _, v = line.partition("=")
        k, v = k.strip(), v.strip().strip('"')
        if k in MD and v not in ("(null)", ""):
            try:
                out[MD[k]] = v if MD[k] in ("make", "model", "lens", "taken") else float(v)
            except ValueError:
                pass
    return out


def info(i):
    ri, rel, path = resolve(i)
    st = os.stat(path)
    m = {}
    if rel.lower().endswith((".jpg", ".jpeg")):
        m = jpeg_info(path)
    if not m.get("width"):
        m = dict(spotlight(path), **m)
    d = details.get((ri, rel), {})
    rows = []

    def add(label, value):
        if value not in (None, ""):
            rows.append([label, str(value)])
    taken = str(d.get("taken") or m.get("taken") or "")
    add("Date taken", re.sub(r"^(\d{4}):(\d\d):", r"\1-\2-", taken) or items[i][2])
    add("Title", d.get("title"))
    add("Albums", (d.get("albums") or "").replace(";", ", "))
    add("Tags", (d.get("tags") or "").replace(";", ", "))
    if m.get("width"):
        w, h = int(m["width"]), int(m["height"])
        add("Dimensions", "%d × %d (%.1f MP)" % (w, h, w * h / 1e6) if not items[i][3] else "%d × %d" % (w, h))
    if m.get("duration"):
        add("Length", "%d:%02d" % divmod(int(round(m["duration"])), 60))
    mk, md = str(m.get("make", "")), str(m.get("model", ""))
    add("Camera", md if md.lower().startswith(mk.lower().split(" ")[0]) else (mk + " " + md).strip())
    add("Lens", m.get("lens"))
    x = []
    if m.get("focal"):
        x.append("%g mm" % round(m["focal"], 1))
    if m.get("fnumber"):
        x.append("f/%g" % round(m["fnumber"], 1))
    if m.get("exposure"):
        s = m["exposure"]
        x.append("1/%d s" % round(1 / s) if s < 0.5 else "%g s" % round(s, 1))
    if m.get("iso"):
        x.append("ISO %d" % m["iso"])
    add("Settings", ", ".join(x))
    add("File", os.path.basename(rel))
    add("Folder", roots[ri]["name"] + ("/" + os.path.dirname(rel) if os.path.dirname(rel) else ""))
    add("File size", "%.1f MB" % (st.st_size / 1e6) if st.st_size > 1e6 else "%d KB" % (st.st_size / 1e3))
    add("Flickr ID", d.get("flickr"))
    return {"rows": rows, "lat": m.get("lat"), "lon": m.get("lon")}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, *a):
        pass

    def allowed(self):
        """Only this computer's own page may talk to the program."""
        if self.headers.get("Host") in ("127.0.0.1:%d" % PORT, "localhost:%d" % PORT):
            return True
        self.reply(403, b"Not allowed", "text/plain")
        return False

    def reply(self, code, body, ctype="application/json", cache="no-store"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_file(self, path, ctype):
        size = os.path.getsize(path)
        a, b, code = 0, size - 1, 200
        m = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", ""))
        if m and (m.group(1) or m.group(2)) and size:
            if m.group(1):
                a = int(m.group(1)); b = min(int(m.group(2) or b), b)
            else:
                a = max(0, size - int(m.group(2)))
            code = 206
            if a > b:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        with open(path, "rb") as f:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(b - a + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "private, max-age=86400")
            if code == 206:
                self.send_header("Content-Range", "bytes %d-%d/%d" % (a, b, size))
            self.end_headers()
            if self.command == "HEAD":
                return
            f.seek(a)
            left = b - a + 1
            while left:
                buf = f.read(min(1 << 18, left))
                if not buf:
                    self.close_connection = True
                    break
                self.wfile.write(buf)
                left -= len(buf)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self.allowed():
            return
        u = urlsplit(self.path)
        try:
            if u.path == "/":
                with open(os.path.join(HERE, "index.html"), "rb") as f:
                    return self.reply(200, f.read(), "text/html; charset=utf-8")
            if u.path == "/ping":
                return self.reply(200, {"app": "photo-browser"})
            if u.path == "/items":
                return self.reply(200, {"roots": [{"name": r["name"], "ok": r["ok"]} for r in roots],
                                        "items": items, "version": VERSION})
            if u.path == "/talk":
                q = parse_qs(u.query)
                if q.get("rev", [""])[0] == str(talk.rev):
                    return self.reply(200, {"same": True})
                m = talk.me()
                with talk.lock:
                    return self.reply(200, dict(talk.view, rev=talk.rev, on=bool(talk.folder()), me=m["name"] if m else MY_NAME))
            if u.path == "/settings":
                m = talk.me()
                return self.reply(200, {"me": m["name"] if m else "", "guess": "" if m else MY_NAME, "auto": os.path.isdir(os.path.expanduser(ICLOUD + "Photo Comments")),
                                        "comments": talk.folder() or "", "folders": read_config(), "suggest": suggestions(), "version": VERSION,
                                        "picker": sys.platform == "darwin",
                                        "progress": {roots[k]["path"]: v for k, v in list(progress.items()) if k < len(roots)}})
            # The file name travels with the number, so a stale page can't show the wrong picture.
            q = parse_qs(u.query)
            i = int(q.get("i", ["-1"])[0])
            if not 0 <= i < len(items) or q.get("f", [""])[0] != items[i][1]:
                return self.reply(404, {"error": "not found"})
            path = resolve(i)[2]
            ext = os.path.splitext(path)[1].lower()
            if u.path == "/info":
                return self.reply(200, info(i))
            if u.path == "/thumb":
                p = small(i)
                if isinstance(p, bytes):
                    return self.reply(200, p, "image/jpeg", "private, max-age=86400")
                if p == "wait":
                    return self.reply(202, {"state": "wait"})
                if p == "cloud":
                    return self.reply(404, {"state": "cloud"})
                if p:
                    return self.send_file(p, "image/jpeg")
                if ext in NATIVE:
                    return self.send_file(path, mimetypes.guess_type(path)[0])
                return self.reply(404, {"error": "no thumbnail"})
            if u.path == "/full":
                if q.get("ahead") and cloud_only(path):
                    return self.reply(404, {"state": "cloud"})  # only download what is opened
                if ext in CONVERT:
                    p = cached(i, "converted", 3200)
                    return self.send_file(p, "image/jpeg") if p else self.reply(404, {"error": "cannot open"})
                return self.send_file(path, "video/mp4" if ext in VIDEO else mimetypes.guess_type(path)[0])
            self.reply(404, {"error": "not found"})
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except FileNotFoundError:
            self.reply(404, {"error": "file is missing"})
        except Exception as e:
            print("Problem with", u.path, "-", e)
            self.close_connection = True

    def do_POST(self):
        if not self.allowed():
            return
        if self.headers.get("X-Photo-Browser") != "1":
            return self.reply(403, {"error": "not allowed"})
        u = urlsplit(self.path)
        if u.path == "/reveal":
            q = parse_qs(u.query)
            i = int(q.get("i", ["-1"])[0])
            if 0 <= i < len(items) and q.get("f", [""])[0] == items[i][1] and sys.platform == "darwin":
                subprocess.Popen(["open", "-R", resolve(i)[2]])
                return self.reply(200, {"ok": True})
        elif u.path == "/choose":
            return self.reply(200, {"path": choose_folder()})
        elif u.path == "/settings":
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if not 0 < n < 100000:
                    raise ValueError("Nothing to save")
                d = json.loads(self.rfile.read(n).decode("utf-8"))
                write_config(d["folders"], d.get("comments"))
                talk.set_name(d.get("me") or "")
                talk.refresh()
                with talk.lock:
                    talk.combine()
                load()
                return self.reply(200, {"ok": True})
            except (ValueError, KeyError, TypeError, OSError) as e:
                return self.reply(400, {"error": str(e)})
        elif u.path in ("/rate", "/comment", "/uncomment"):
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if not 0 < n < 20000:
                    raise ValueError("That comment is too long.")
                d = json.loads(self.rfile.read(n).decode("utf-8"))
                if u.path == "/uncomment":
                    gone = str(d["id"])
                    talk.change(lambda m: m.update(comments=[c for c in m["comments"] if c["id"] != gone]))
                    return self.reply(200, {"ok": True})
                i = int(d["i"])
                if not 0 <= i < len(items) or d["f"] != items[i][1]:
                    raise ValueError("That photo has moved. Reload the page.")
                key = photo_key(i)
                if u.path == "/rate":
                    stars = d["stars"]
                    if type(stars) is not int or not 0 <= stars <= 5:
                        raise ValueError("A rating is 0 to 5.")
                    talk.change(lambda m: m["ratings"].__setitem__(key, [stars, now()]))
                else:
                    text = str(d["text"]).strip()
                    if not text or len(text) > 2000:
                        raise ValueError("A comment can be up to 2,000 characters.")
                    talk.change(lambda m: m["comments"].append(
                        {"id": uuid.uuid4().hex, "photo": key, "text": text, "at": now()}))
                return self.reply(200, {"ok": True})
            except (ValueError, KeyError, TypeError) as e:
                return self.reply(400, {"error": str(e)})
        elif u.path == "/check":
            try:
                m = latest()
                return self.reply(200, {"version": m["version"], "newer": ver(m["version"]) > ver(VERSION),
                                        "notes": str(m.get("notes", ""))})
            except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                return self.reply(200, {"error": "Couldn't check. Are you online?"})
        elif u.path == "/quit":
            self.reply(200, {"ok": True})
            threading.Thread(target=self.server.shutdown).start()
            return
        self.reply(404, {"error": "not found"})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], ConnectionError):  # a closed browser tab is normal
            super().handle_error(request, client_address)


def main():
    url = "http://127.0.0.1:%d/" % PORT
    show = "--no-open" not in sys.argv
    try:
        srv = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        try:
            if json.load(urlopen(url + "ping", timeout=3)).get("app") == "photo-browser":
                print("Photo Browser is already running. Opening it.")
                webbrowser.open(url)
                return
        except Exception:
            pass
        sys.exit("Port %d is in use by another program." % PORT)
    print("Photo Browser", VERSION)
    if "--no-update" not in sys.argv:
        try:
            if update():
                srv.server_close()
                sys.stdout.flush()
                os.execv(sys.executable, [sys.executable, os.path.join(HERE, "photo_browser.py"), "--no-update"]
                         + [a for a in sys.argv[1:] if a != "--no-update"])
        except Exception as e:
            print("No update this time:", e)
    print("Reading your folders...")
    global MY_NAME
    MY_NAME = full_name()
    first_setup()
    load()
    for r in roots:
        if not r["ok"]:
            print("Folder not found:", r["path"])
    print("%d photos and videos. Photo Browser is at %s" % (len(items), url))
    print("Keep this window open while you browse. Close it to stop.")
    for f in (PENDING, os.path.join(HERE, "update-tried")):
        if os.path.exists(f):
            os.remove(f)
    threading.Thread(target=talk.watch, daemon=True).start()
    if show:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    print("Stopped.")


if __name__ == "__main__":
    main()
