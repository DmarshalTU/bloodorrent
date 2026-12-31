#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11,<3.14"
# dependencies = ["libtorrent"]
# ///
"""Checks each feature of a finished bloodorrent against libtorrent and small servers. Linux only.
usage: unshare -rn uv run --offline bench/features.py PROGRAM [NAME...]    (without a network: nothing leaves the computer)"""
import base64, contextlib, hashlib, http.server, json, os, pathlib, random, re, shutil, signal, socket, subprocess, sys, tempfile, threading, time, traceback, urllib.error, urllib.request

import libtorrent as lt

PROGRAM = str(pathlib.Path(sys.argv[1]).resolve())
PIECE = 1 << 16
WORK = pathlib.Path(tempfile.mkdtemp(prefix="bt-features-"))
FILES = {"a.bin": 3_000_001, "sub/b.bin": 2_500_000, "sub/deep/c.txt": 70_001, "empty": 0}
ports = iter(range(21000, 29000, 60))


def port():
    return next(ports)


def make(folder, files=FILES, name="data", **extra):
    """Writes files and returns the path of their .torrent file."""
    root = folder / name
    for path, size in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(random.Random(path).randbytes(size))
    fs = lt.file_storage()
    lt.add_files(fs, str(root))
    t = lt.create_torrent(fs, PIECE, flags=extra.pop("flags", lt.create_torrent.v1_only))
    for url in extra.pop("web", []):
        t.add_url_seed(url)
    t.set_priv(extra.pop("private", False))
    lt.set_piece_hashes(t, str(folder))
    out = folder / f"{name}.torrent"
    out.write_bytes(lt.bencode(t.generate()))
    return out


def same(a, b, files=FILES):
    for path in files:
        x, y = a / path, b / path
        assert y.exists(), f"{path} is missing"
        assert x.read_bytes() == y.read_bytes(), f"{path} is different"


def env(folder):
    folder.mkdir(parents=True, exist_ok=True)
    return {**os.environ, "XDG_STATE_HOME": str(folder / "state"), "XDG_CONFIG_HOME": str(folder / "config"), "HOME": str(folder)}


def run(folder, *args, timeout=40, ok=True):
    r = subprocess.run([PROGRAM, *map(str, args)], env=env(folder), capture_output=True, text=True, timeout=timeout)
    assert (r.returncode == 0) == ok, r
    return r.stdout + r.stderr


@contextlib.contextmanager
def process(folder, *args):
    log = open(folder / "log", "ab") if folder.exists() else subprocess.DEVNULL
    p = subprocess.Popen([PROGRAM, *map(str, args)], env=env(folder), stdout=log, stderr=log)
    try:
        yield p
    finally:
        p.send_signal(signal.SIGINT)
        try:
            p.wait(15)
        except subprocess.TimeoutExpired:
            p.kill()
            raise AssertionError("it didn't stop within 15 s")


@contextlib.contextmanager
def other(torrent, folder, listen, seed=False, peers=(), **settings):
    """A libtorrent client. With `seed`, `folder` has the files."""
    folder.mkdir(parents=True, exist_ok=True)
    s = lt.session({"listen_interfaces": f"0.0.0.0:{listen},[::]:{listen}", "enable_dht": False, "enable_lsd": False, "enable_upnp": False, "enable_natpmp": False, "allow_multiple_connections_per_ip": True, **settings})
    p = lt.parse_magnet_uri(torrent) if isinstance(torrent, str) else lt.add_torrent_params()
    if not isinstance(torrent, str):
        p.ti = lt.torrent_info(str(torrent))
    p.save_path = str(folder)
    p.flags &= ~(lt.torrent_flags.auto_managed | lt.torrent_flags.paused)
    h = s.add_torrent(p)
    while "check" in str(h.status().state):
        time.sleep(0.02)
    if seed:
        assert h.status().is_seeding, "the other side doesn't have it all"
    for a in peers:
        h.connect_peer(a)
    try:
        yield h
    finally:
        s.remove_torrent(h)
        s.pause()


def wait(test, seconds=30, what="it"):
    end = time.time() + seconds
    while time.time() < end:
        if x := test():
            return x
        time.sleep(0.05)
    raise AssertionError(f"{what} didn't happen within {seconds} s")


class Engine:
    """An engine in the background, and its API."""

    def __init__(self, folder, *args):
        self.folder = folder
        self.at = port()
        config = folder / "config/bloodorrent"
        config.mkdir(parents=True, exist_ok=True)
        text = (config / "settings.toml").read_text() if (config / "settings.toml").exists() else ""
        text = re.sub(r"\n(remote|port|notify) = .*", "", text)
        (config / "settings.toml").write_text(text + f'\nremote = "127.0.0.1:{self.at}"\nport = {port()}\nnotify = false\n')
        run(folder, "-b", "-o", folder / "out", *args)
        place = json.loads((folder / "state/bloodorrent/remote/engine.json").read_text())
        self.url, self.token = f"http://{place['address']}", place["token"]

    def ask(self, path, data=None):
        r = urllib.request.Request(self.url + path, data, {"Authorization": f"Bearer {self.token}"})
        with urllib.request.urlopen(r, timeout=10) as f:
            return f.read()

    def state(self, id=None):
        return json.loads(self.ask("/api/state" + ("" if id is None else f"?id={id}")))

    def do(self, command, **fields):
        self.ask("/api/command", json.dumps({command: fields} if fields else command).encode())

    def one(self):
        t = self.state()["torrents"]
        return t[0] if t else None

    def add(self, torrent):
        self.do("Add", source=str(torrent), dir="")
        return wait(self.one, 5, "adding")

    def stop(self):
        run(self.folder, "--stop")


@contextlib.contextmanager
def engine(folder, *args):
    e = Engine(folder, *args)
    try:
        yield e
    finally:
        e.stop()


# The features


def encryption(w):
    t = make(w)
    for i, (ours, theirs) in enumerate([("require", 0), ("allow", 0), ("allow", 2), ("require", 1)]):
        s = port()
        forced = {"out_enc_policy": theirs, "in_enc_policy": theirs, "allowed_enc_level": 2 if theirs == 0 else 3, "prefer_rc4": True}
        with other(t, w, s, seed=True, enable_incoming_utp=False, enable_outgoing_utp=False, **forced):
            run(w / f"d{i}", t, "-o", w / f"d{i}", "--no-dht", "-p", port(), "--peer", f"127.0.0.1:{s}", "--encryption", ours)
            same(w / "data", w / f"d{i}/data")
        s = port()
        with process(w / "seed", t, "-s", "-o", w, "--no-dht", "-p", s, "--encryption", ours):
            with other(t, w / f"e{i}", port(), peers=[("127.0.0.1", s)], enable_incoming_utp=False, enable_outgoing_utp=False, **forced) as h:
                wait(lambda: h.status().is_seeding, 20, f"their download with {ours}/{theirs}")


def utp(w):
    t = make(w, {"big": 60_000_000})
    only = {"enable_incoming_tcp": False, "enable_outgoing_tcp": False}
    for i, mode in enumerate(["allow", "require"]):
        s = port()
        with other(t, w, s, seed=True, **only):
            run(w / f"d{i}", t, "-o", w / f"d{i}", "--no-dht", "-p", port(), "--peer", f"127.0.0.1:{s}", "--encryption", mode)
            same(w / "data", w / f"d{i}/data", ["big"])
        s = port()
        with process(w / "seed", t, "-s", "-o", w, "--no-dht", "-p", s, "--encryption", mode):
            with other(t, w / f"e{i}", port(), peers=[("127.0.0.1", s)], **only) as h:
                wait(lambda: h.status().is_seeding, 30, "their download over uTP")


def ipv6(w):
    t = make(w)
    s = port()
    with process(w / "seed", t, "-s", "-o", w, "--no-dht", "-p", s):
        time.sleep(1)
        run(w / "d", t, "-o", w / "d", "--no-dht", "-p", port(), "--peer", f"[::1]:{s}")
        same(w / "data", w / "d/data")
        with other(t, w / "e", port(), peers=[("::1", s)]) as h:
            wait(lambda: h.status().is_seeding, 20, "their download over IPv6")


@contextlib.contextmanager
def web_server(root, broken=False):
    asked = []

    class Files(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            asked.append(self.path)
            path = root / urllib.request.url2pathname(self.path.lstrip("/"))
            if not path.is_file():
                self.send_response(404)
                self.send_header("Content-Length", "0")
                return self.end_headers()
            data = path.read_bytes()
            a, b = re.match(r"bytes=(\d+)-(\d+)", self.headers["Range"]).groups()
            part = data[int(a):int(b) + 1]
            if broken:
                part = bytes(len(part))
            self.send_response(206)
            self.send_header("Content-Length", str(len(part)))
            self.end_headers()
            self.wfile.write(part)

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Files)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/", asked
    finally:
        server.shutdown()


def web_seeds(w):
    files = {**FILES, "with space & ü.bin": 900_000}
    with web_server(w) as (url, asked), web_server(w, broken=True) as (bad, _), web_server(w / "nothing") as (none, _):
        t = make(w, files, web=[bad, none, url])
        run(w / "d", t, "-o", w / "d", "--no-dht", "-p", port())
        same(w / "data", w / "d/data", files)
        assert asked
        # Next to a peer that has all of it, too.
        s = port()
        with other(t, w, s, seed=True):
            run(w / "e", t, "-o", w / "e", "--no-dht", "-p", port(), "--peer", f"127.0.0.1:{s}")
            same(w / "data", w / "e/data", files)


def local_network(w):
    t = make(w)
    with process(w / "seed", t, "-s", "-o", w, "--no-dht", "-p", port()):
        time.sleep(1)
        run(w / "d", t, "-o", w / "d", "--no-dht", "-p", port(), "-s", "--seed-time", "1s")
        same(w / "data", w / "d/data")


def router(w):
    """A router that speaks UPnP."""
    mapped, calls = {}, []

    class Router(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.answer('<root xmlns="urn:schemas-upnp-org:device-1-0"><device><serviceList><service><serviceType>urn:schemas-upnp-org:service:WANIPConnection:1</serviceType><controlURL>/ctl</controlURL></service></serviceList></device></root>')

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"])).decode()
            action = self.headers["SOAPAction"].strip('"').split("#")[1]
            field = lambda n: re.search(f"<{n}>(.*?)</{n}>", body)[1]
            calls.append(action)
            if action == "AddPortMapping":
                mapped[field("NewProtocol"), int(field("NewExternalPort"))] = field("NewInternalClient")
            if action == "DeletePortMapping":
                mapped.pop((field("NewProtocol"), int(field("NewExternalPort"))), None)
            self.answer(f'<s:Envelope><s:Body><u:{action}Response><NewExternalIPAddress>203.0.113.7</NewExternalIPAddress></u:{action}Response></s:Body></s:Envelope>')

        def answer(self, text):
            self.send_response(200)
            self.send_header("Content-Length", str(len(text)))
            self.end_headers()
            self.wfile.write(text.encode())

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("10.9.0.1", 0), Router)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("", 1900))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton("239.255.255.250") + socket.inet_aton("10.9.0.1"))

    def announce():
        with contextlib.suppress(OSError):
            while True:
                d, who = s.recvfrom(2048)
                if b"WANIPConnection:1" in d:
                    s.sendto(f"HTTP/1.1 200 OK\r\nST: urn:schemas-upnp-org:service:WANIPConnection:1\r\nLOCATION: http://10.9.0.1:{server.server_port}/d.xml\r\n\r\n".encode(), who)

    threading.Thread(target=announce, daemon=True).start()
    t = make(w)
    p = port()
    with process(w / "seed", t, "-s", "-o", w, "--no-dht", "-p", p):
        wait(lambda: ("TCP", p) in mapped and ("UDP", p) in mapped, 15, "opening the ports")
        time.sleep(2)
    assert not mapped, f"left open: {mapped} after {calls}"
    server.shutdown()
    s.close()


def disk_space(w):
    small = w / "small"
    small.mkdir()
    subprocess.run(["mount", "-t", "tmpfs", "-o", "size=2M", "tmpfs", small], check=True)
    try:
        t = make(w)
        s = port()
        with other(t, w, s, seed=True):
            said = run(w / "d", t, "-o", small, "--no-dht", "-p", port(), "--peer", f"127.0.0.1:{s}", ok=False)
            assert "not enough space" in said and "5.3 MiB to go" in said, said
    finally:
        subprocess.run(["umount", small])


def recheck(w):
    t = make(w)
    s = port()
    with other(t, w, s, seed=True):
        get = lambda *more: run(w / "d", t, "-o", w / "d", "--no-dht", "-p", port(), "--peer", f"127.0.0.1:{s}", *more)
        get()
        file = w / "d/data/a.bin"
        kept = file.stat().st_mtime_ns
        whole = file.read_bytes()
        # A change that leaves no trace is only found by looking at everything.
        with open(file, "r+b") as f:
            f.seek(100_000)
            f.write(b"wrong")
        os.utime(file, ns=(kept, kept))
        assert "already complete" in get() and file.read_bytes() != whole
        assert "downloaded 64" in get("--recheck") and file.read_bytes() == whole
        # Any other change is noticed without being asked.
        file.write_bytes(whole[:-1] + b"?" if whole[-1:] != b"?" else whole[:-1] + b"!")
        get()
        assert file.read_bytes() == whole


def seeding_goals(w):
    t = make(w)
    s = port()
    began = time.time()
    run(w / "seed", t, "-o", w, "--no-dht", "-p", s, "--seed-time", "3s")
    assert 2 < time.time() - began < 9, time.time() - began
    with process(w / "seed", t, "-o", w, "--no-dht", "-p", s, "--ratio", "1.0") as p:
        time.sleep(1)
        assert p.poll() is None
        with other(t, w / "e", port(), peers=[("127.0.0.1", s)]) as h:
            wait(lambda: h.status().is_seeding, 20)
            wait(lambda: p.poll() == 0, 10, "stopping at the ratio")


def stopping(w):
    """Ctrl-C and SIGTERM end it properly, so that nothing is fetched twice."""
    t = make(w, {"big": 20_000_000})
    s = port()
    with other(t, w, s, seed=True):
        args = [PROGRAM, str(t), "-o", str(w / "d"), "--no-dht", "-p", str(port()), "--peer", f"127.0.0.1:{s}"]
        p = subprocess.Popen([*args, "--down", "2M"], env=env(w / "d"), stdout=subprocess.PIPE, text=True)
        time.sleep(3)
        p.send_signal(signal.SIGINT)
        assert "stopped" in p.communicate(timeout=10)[0] and p.returncode == 130, p.returncode
        again = subprocess.run(args, env=env(w / "d"), capture_output=True, text=True, timeout=20).stdout
        assert float(re.search(r"downloaded ([\d.]+) MiB", again)[1]) < 16, again
        same(w / "data", w / "d/data", ["big"])
    with contextlib.suppress(AssertionError):
        with engine(w / "e") as e:
            e.add(t)
            pid = json.loads((w / "e/state/bloodorrent/remote/engine.json").read_text())["pid"]
            os.kill(pid, signal.SIGTERM)
            wait(lambda: not (w / "e/state/bloodorrent/remote/engine.json").exists(), 10, "ending")
    assert "data" in (w / "e/state/bloodorrent/list.json").read_text()


def move_when_done(w):
    t = make(w)
    s = port()
    films = w / "films"
    (w / "d/config/bloodorrent").mkdir(parents=True)
    note = w / "note"
    (w / "d/config/bloodorrent/settings.toml").write_text(f'done_dir = "{films}"\nseed = true\non_done = \'printf "%s|%s" "$TORRENT_NAME" "$TORRENT_DIR" > {note}\'\n')
    with other(t, w, s, seed=True) as h, engine(w / "d") as e:
        e.add(t)
        h.connect_peer(("127.0.0.1", listening(e)))
        wait(lambda: (x := e.one()) and x["dir"] == str(films) and x["kind"] == "Seeding", 30, "moving")
        same(w / "data", films / "data")
        assert not (w / "d/out/data").exists()
        wait(note.exists, 5, "the command")
        time.sleep(0.2)
        assert note.read_text() == f"data|{films}", note.read_text()
        # By hand, and to another disk.
        disk = w / "disk"
        disk.mkdir()
        subprocess.run(["mount", "-t", "tmpfs", "-o", "size=40M", "tmpfs", disk], check=True)
        try:
            e.do("Move", id=e.one()["id"], dir=str(disk))
            wait(lambda: e.one()["dir"] == str(disk) and e.one()["kind"] == "Seeding", 20, "moving by hand")
            same(w / "data", disk / "data")
            assert not (films / "data").exists()
        finally:
            e.do("Remove", id=e.one()["id"], files=True)
            wait(lambda: not e.state()["torrents"], 10)
            wait(lambda: not (disk / "data").exists(), 5, "deleting")
            subprocess.run(["umount", disk], check=True)


def listening(e):
    """The TCP port that the engine's first torrent listens on."""
    first = int(re.search(r"\nport = (\d+)", (e.folder / "config/bloodorrent/settings.toml").read_text())[1])

    def find():
        for p in range(first, first + 20):
            with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", p), 0.2):
                return p

    return wait(find, 10, "listening")


def priorities(w):
    files = {f"f{i}": 1_500_000 for i in range(8)}
    t = make(w, files)
    s = port()
    with other(t, w, s, seed=True), engine(w / "d", "--down", "3M") as e:
        e.add(w / "data.torrent")
        id = e.one()["id"]
        names = [f["path"] for f in e.state(id)["details"]["files"]]
        e.do("Files", id=id, skip=[1, 2], high=[7])
        wait(lambda: e.state(id)["details"]["files"][6]["high"], 5)
        assert [f["wanted"] for f in e.state(id)["details"]["files"]] == [False, False] + [True] * 6
        connect(e, t)
        seen = wait(lambda: (d := e.state(id)["details"]["files"]) and d[6]["left"] == 0 and d, 20, "the file that comes first")
        assert all(f["left"] > 0 for f in seen[2:6]), seen
        wait(lambda: e.one()["kind"] == "Done", 30)
        same(w / "data", w / "d/out/data", names[2:])
        # Only the end of it, which shares a piece with the next file.
        assert (w / "d/out/data" / names[0]).read_bytes().count(0) > 1_400_000


def connect(e, torrent):
    """Has a libtorrent seeder call the engine."""
    s = lt.session({"listen_interfaces": f"127.0.0.1:{port()}", "enable_dht": False, "enable_lsd": False, "allow_multiple_connections_per_ip": True})
    p = lt.add_torrent_params()
    p.ti = lt.torrent_info(str(torrent))
    p.save_path = str(pathlib.Path(torrent).parent)
    p.flags &= ~(lt.torrent_flags.auto_managed | lt.torrent_flags.paused)
    h = s.add_torrent(p)
    wait(lambda: h.status().is_seeding, 20)
    h.connect_peer(("127.0.0.1", listening(e)))
    keep.append(s)
    return h


keep = []


def watched_folder(w):
    t = make(w)
    watch = w / "watch"
    watch.mkdir()
    (w / "d/config/bloodorrent").mkdir(parents=True)
    (w / "d/config/bloodorrent/settings.toml").write_text(f'watch = "{watch}"\n')
    with engine(w / "d") as e:
        shutil.copy(t, watch / "x.torrent")
        wait(e.one, 10, "adding from the folder")
        assert [p.name for p in watch.iterdir()] == ["x.torrent.added"]


def background(w):
    t = make(w)
    d = w / "d"
    with engine(d, t) as e:
        wait(e.one, 5)
        assert e.url in run(d, "--link")
        with contextlib.suppress(urllib.error.HTTPError):
            urllib.request.urlopen(e.url + "/api/state")
            raise AssertionError("it answers without the token")
        connect(e, t)
        wait(lambda: e.one()["left"] == 0, 20)
        id = e.one()["id"]
        assert e.state(id)["details"]["down_history"]
        e.do("Pause", id=id, on=True)
        wait(lambda: e.one()["kind"] == "Paused", 10)
        # A torrent file from the browser, and one that isn't.
        make(w, {"z": 10}, name="second")
        e.ask("/api/torrent", (w / "second.torrent").read_bytes())
        wait(lambda: len(e.state()["torrents"]) == 2, 5)
        e.do("Order", id=1, up=True)
        wait(lambda: e.one()["name"] == "second", 5)
        before = e.state()["message_id"]
        e.ask("/api/torrent", b"d3:fooe")
        wait(lambda: e.state()["message_id"] > before, 5, "a message")
    # It's all there the next time.
    with engine(d) as e:
        assert [x["name"] for x in e.state()["torrents"]] == ["second", "data"]
        assert e.state()["torrents"][1]["paused"]
        e.do("Pause", id=1, on=False)
        wait(lambda: e.state()["torrents"][1]["kind"] == "Done", 10)


def create(w):
    make(w)
    for form, flag in [("v1", lt.create_torrent.v1_only), ("v2", lt.create_torrent.v2_only), ("hybrid", None)]:
        out = w / f"{form}.torrent"
        said = run(w / "d", "--create", w / "data", "-o", out, "--format", form, "--tracker", "http://t/a", "--web-seed", "http://w/", "--comment", "hi")
        ti = lt.torrent_info(str(out))
        assert ti.comment() == "hi" and [x.url for x in ti.trackers()] == ["http://t/a"] and ti.num_files() >= 4
        assert ti.info_hashes().has_v1() == (form != "v2") and ti.info_hashes().has_v2() == (form != "v1")
        with other(out, w, port(), seed=True):
            pass
        again = lt.parse_magnet_uri(said.split("magnet:")[1].strip().join(["magnet:", ""]))
        assert again.info_hashes == ti.info_hashes() or form == "hybrid"


def version_2(w):
    for i, flags in enumerate([lt.create_torrent.v2_only, 0]):
        t = make(w, name=f"n{i}", flags=flags)
        s = port()
        with other(t, w, s, seed=True):
            get = lambda what, d: run(w / d, what, "-o", w / d, "--no-dht", "-p", port(), "--peer", f"127.0.0.1:{s}")
            get(t, f"d{i}")
            same(w / f"n{i}", w / f"d{i}/n{i}")
            assert not list((w / f"d{i}").rglob(".pad")), "padding on disk"
            get(lt.make_magnet_uri(lt.torrent_info(str(t))), f"m{i}")
            same(w / f"n{i}", w / f"m{i}/n{i}")
        s = port()
        with process(w / "seed", t, "-s", "-o", w, "--no-dht", "-p", s):
            for what in (t, lt.make_magnet_uri(lt.torrent_info(str(t)))):
                e = w / f"e{i}{isinstance(what, str)}"
                with other(what, e, port(), peers=[("127.0.0.1", s)]) as h:
                    wait(lambda: h.status().is_seeding, 20, "their download of a v2 torrent")


def peer_exchange(w):
    """A knows B, and C only knows A: C finds B through A."""
    t = make(w, {"big": 30_000_000})
    a, b = port(), port()
    with process(w / "b", t, "-s", "-o", w, "--no-dht", "-p", b):
        time.sleep(1)
        with process(w / "a", t, "-s", "-o", w / "a", "--no-dht", "-p", a, "--peer", f"127.0.0.1:{b}", "--down", "200K"):
            with other(t, w / "c", port(), peers=[("127.0.0.1", a)], download_rate_limit=100_000) as h:
                wait(lambda: any(p.ip[1] == b for p in h.get_peer_info()), 90, "finding the other peer")


def afterwards(w):
    """What follows the download of a single torrent, without the list."""
    t = make(w)
    s = port()
    films, note = w / "films", w / "note"
    (w / "d/config/bloodorrent").mkdir(parents=True)
    (w / "d/config/bloodorrent/settings.toml").write_text(f'notify = false\ndone_dir = "{films}"\non_done = \'printf "%s" "$TORRENT_DIR" > {note}\'\n')
    with other(t, w, s, seed=True):
        run(w / "d", t, "-o", w / "d", "--no-dht", "-p", port(), "--peer", f"127.0.0.1:{s}")
    same(w / "data", films / "data")
    assert not (w / "d/data").exists()
    wait(lambda: note.exists() and note.read_text() == str(films), 5, "the command")


def own_files(w):
    """Files that were there first are never written over or lost."""
    t = make(w, {"a": 100_000, "b": 50_000})
    s = port()
    mine = w / "d/data/a"
    mine.parent.mkdir(parents=True)
    mine.write_bytes(b"mine")
    with other(t, w, s, seed=True) as h:
        said = run(w / "d", t, "-o", w / "d", "--no-dht", "-p", port(), "--peer", f"127.0.0.1:{s}", ok=False)
        assert "already exists" in said and mine.read_bytes() == b"mine", said
        # A move that would write over something is called off, and the torrent goes on where it is.
        films = w / "films"
        (films / "data").mkdir(parents=True)
        (films / "data/b").write_bytes(b"mine too")
        with engine(w / "e") as e:
            e.add(t)
            h.connect_peer(("127.0.0.1", listening(e)))
            wait(lambda: e.one()["kind"] == "Done", 20, "the download")
            i = e.one()["id"]
            e.do("Move", id=i, dir=str(films))
            wait(lambda: "can't move" in e.state()["message"], 10, "the refusal")
            assert (films / "data/b").read_bytes() == b"mine too" and not (films / "data/a").exists()
            wait(lambda: e.one()["kind"] == "Done", 10, "going on")
            same(w / "data", w / "e/out/data", ["a", "b"])
            e.do("Remove", id=i, files=True)
            wait(lambda: not e.state()["torrents"], 10)
            assert not (w / "e/out/data").exists() and (films / "data/b").exists()


def damage(w):
    """A finished torrent that's damaged is downloaded again after a recheck."""
    t = make(w)
    with engine(w / "d") as e:
        e.add(t)

        def fetch():
            # A new one each time, as it doesn't call peers that it remembers as complete.
            with other(t, w, port(), seed=True) as h:
                wait(lambda: e.one()["kind"] == "Done" or h.connect_peer(("127.0.0.1", listening(e))), 30, "the download")
            same(w / "data", w / "d/out/data")

        fetch()
        a = next(f for f in sorted((w / "d/out/data").rglob("*")) if f.is_file())
        a.write_bytes(bytes(a.stat().st_size))
        e.do("Recheck", id=e.one()["id"])
        wait(lambda: e.one()["left"] > 0 and e.one()["kind"] == "Downloading", 10, "finding the damage")
        fetch()


def strangers(w):
    """Nothing that a link, a website or a peer sends ends the engine."""
    t = make(w)
    with engine(w / "d") as e:
        for chosen in ("18446744073709551614", "18446744073709551000-18446744073709551614", ",".join(["0-99999"] * 500)):
            e.do("Add", source=f"magnet:?xt=urn:btih:{len(chosen):040x}&so={chosen}", dir="")
        e.do("Add", source=str(t), dir="films")
        wait(lambda: "full path" in e.state()["message"], 5, "refusing a relative folder")
        host, at = e.url[7:].split(":")
        for head in ("Authorization: Bearer\u00e9", "Authorization: \u00e9", "Authorization: Bearer", "Host: \u00e9"):
            with socket.create_connection((host, int(at)), 5) as c:
                c.sendall(f"GET /api/state HTTP/1.1\r\nHost: localhost:{at}\r\n{head}\r\nConnection: close\r\n\r\n".encode())
                c.settimeout(5)
                with contextlib.suppress(OSError):
                    assert b" 200 " not in c.recv(4096)
        for i in {x["id"] for x in e.state()["torrents"]}:
            e.do("Remove", id=i, files=True)
        wait(lambda: not e.state()["torrents"], 10, "removing")
        # A peer that says a lot, asks a lot and reads nothing.
        e.do("Add", source=str(t), dir="")
        wait(lambda: e.one() and e.one()["kind"] == "Downloading", 5, "starting")
        time.sleep(1)
        info = bytes.fromhex(e.one()["hash"])
        for junk in (b"\0\0\0\1\x0e" * 50_000, b"\0\0\0\x1b\x14\1d8:msg_typei0e5:piecei0eee" * 200_000, b"\xff" * 100_000):
            with socket.create_connection(("127.0.0.1", listening(e)), 5) as c:
                c.sendall(b"\x13BitTorrent protocol" + bytes([0, 0, 0, 0, 0, 0x10, 0, 5]) + info + b"-XX0000-" + os.urandom(12))
                c.sendall(b"\0\0\0\x1a\x14\0d1:md11:ut_metadatai1eee")
                c.settimeout(5)
                with contextlib.suppress(OSError):
                    c.sendall(junk)
        began = time.time()
        assert e.one()["kind"] == "Downloading" and time.time() - began < 1
        pid = json.loads((w / "d/state/bloodorrent/remote/engine.json").read_text()).get("pid")
        if pid:
            used = int(re.search(r"VmRSS:\s+(\d+)", pathlib.Path(f"/proc/{pid}/status").read_text())[1])
            assert used < 200_000, f"{used} KB of memory"


FEATURES = [encryption, utp, ipv6, web_seeds, local_network, router, disk_space, recheck, seeding_goals, stopping, move_when_done, priorities, watched_folder, background, create, version_2, peer_exchange, afterwards, own_files, damage, strangers]


def main():
    subprocess.run("ip link set lo up; ip link add rt type dummy; ip addr add 10.9.0.1/24 dev rt; ip link set rt up multicast on; ip route add 224.0.0.0/4 dev rt", shell=True)
    failed = []
    for f in FEATURES:
        name = f.__name__.replace("_", " ")
        if sys.argv[2:] and f.__name__ not in sys.argv[2:]:
            continue
        w = WORK / f.__name__
        w.mkdir()
        began = time.time()
        try:
            f(w)
            print(f"ok   {name}  {time.time() - began:.1f} s", flush=True)
            shutil.rmtree(w, ignore_errors=True)
        except Exception as e:
            failed.append(name)
            line = traceback.extract_tb(e.__traceback__)
            print(f"FAIL {name}: {type(e).__name__}: {str(e)[:700]}  at {[x.lineno for x in line]}  in {w}", flush=True)
    os._exit(1 if failed else 0)


if __name__ == "__main__":
    main()
