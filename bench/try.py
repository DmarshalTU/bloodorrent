#!/usr/bin/env python3
"""Uses a finished bloodorrent like a person would: seeds a torrent, downloads it through a tracker, stops, goes on and
opens the full-screen view. Works on Linux, macOS and Windows, where the view needs `pip install pywinpty`.
usage: try.py PROGRAM"""
import hashlib, http.server, os, pathlib, random, re, shutil, subprocess, sys, tempfile, threading, time

WINDOWS = os.name == "nt"
PIECE = 1 << 18
# As the torrent has it, and as Windows can have it.
FILES = [("big file.bin", "big file.bin", 40 << 20), ("sub/empty", "sub/empty", 0), ("sub/what: this?.txt", "sub/what_ this_.txt", 70_001)]


def bencode(x):
    if isinstance(x, int):
        return b"i%de" % x
    if isinstance(x, (str, bytes)):
        x = x.encode() if isinstance(x, str) else x
        return b"%d:%s" % (len(x), x)
    if isinstance(x, list):
        return b"l" + b"".join(map(bencode, x)) + b"e"
    return b"d" + b"".join(bencode(k) + bencode(x[k]) for k in sorted(x)) + b"e"


def tracker(seeder):
    class Answer(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = bencode({"interval": 60, "peers": bytes([127, 0, 0, 1]) + seeder.to_bytes(2, "big")})
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Answer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_port


def view(program, env):
    """What the full-screen view shows, and how it ends after q."""
    if WINDOWS:
        import winpty

        p = winpty.PtyProcess.spawn([program], env=env, dimensions=(24, 100))
        read, write, code = (lambda: p.read(4096)), p.write, p.wait
    else:
        import pty

        pid, fd = pty.fork()
        if pid == 0:
            os.execve(program, [program], env)
        read = lambda: os.read(fd, 4096).decode(errors="replace")
        write = lambda t: os.write(fd, t.encode())
        code = lambda: os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    seen = []

    def collect():
        try:
            while text := read():
                seen.append(text)
        except (OSError, EOFError):
            pass

    threading.Thread(target=collect, daemon=True).start()
    end = time.time() + 15
    while "No torrents yet" not in "".join(seen) and time.time() < end:
        time.sleep(0.1)
    shown = "".join(seen)
    write("q")
    done = []
    waiting = threading.Thread(target=lambda: done.append(code()), daemon=True)
    waiting.start()
    waiting.join(10)
    return shown, done[0] if done else "it doesn't quit"


def main():
    program = str(pathlib.Path(sys.argv[1]).resolve())
    here = pathlib.Path(__file__).resolve().parent.parent
    wanted = re.search(r'version: "(.*?)"', (here / "package.blood").read_text())[1]
    version = subprocess.run([program, "--version"], capture_output=True, text=True, timeout=20)
    assert wanted in version.stdout, version
    print("ok version", wanted)

    work = pathlib.Path(tempfile.mkdtemp(prefix="bloodorrent-"))
    data = b""
    for name, on_windows, size in FILES:
        path = work / "seed" / "try" / (on_windows if WINDOWS else name)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = random.Random(size).randbytes(size)
        path.write_bytes(part)
        data += part
    seeder = random.randrange(20000, 30000)
    info = {
        "name": "try", "piece length": PIECE,
        "files": [{"length": size, "path": name.split("/")} for name, _, size in FILES],
        "pieces": b"".join(hashlib.sha1(data[i:i + PIECE]).digest() for i in range(0, len(data), PIECE)),
    }
    torrent = work / "try.torrent"
    torrent.write_bytes(bencode({"announce": f"http://localhost:{tracker(seeder)}/announce", "info": info}))

    def env(who):
        folder = work / who
        folder.mkdir(exist_ok=True)
        return {**os.environ, "TERM": "xterm-256color", "XDG_STATE_HOME": str(folder), "LOCALAPPDATA": str(folder)}

    seed = subprocess.Popen(
        [program, "--no-dht", "-s", "-o", str(work / "seed"), "-p", str(seeder), str(torrent)],
        env=env("seeder"), stdout=subprocess.DEVNULL)
    try:
        get = [program, "--no-dht", "-o", str(work / "out"), "-p", str(seeder + 1), str(torrent)]
        (work / "out").mkdir()
        first = subprocess.Popen([*get, "--down", "8M"], env=env("leecher"), stdout=subprocess.DEVNULL)
        time.sleep(3)
        assert first.poll() is None, f"a limit of 8 MiB/s wasn't kept, or it failed: {first.returncode}"
        first.kill()
        first.wait()
        rest = subprocess.run(get, env=env("leecher"), capture_output=True, text=True, timeout=60)
        assert rest.returncode == 0, rest
        for name, on_windows, _ in FILES:
            name = on_windows if WINDOWS else name
            assert (work / "out/try" / name).read_bytes() == (work / "seed/try" / name).read_bytes(), name
        print("ok download, speed limit and going on after being killed:", rest.stdout.strip().splitlines()[-1])
        assert any((work / "leecher" / "bloodorrent").iterdir())
    finally:
        seed.kill()
        seed.wait()

    # GitHub isn't a tracker, but that it answers at all shows that the secure connection works.
    torrent.write_bytes(bencode({"announce": "https://github.com/bloodorrent-try/announce", "info": info}))
    alone = subprocess.Popen(
        [program, "--no-dht", "-o", str(work / "alone"), "-p", str(seeder + 2), str(torrent)],
        env=env("alone"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    # Outside a terminal, the program says something every 10 s.
    time.sleep(14)
    alone.kill()
    said = alone.communicate()[0].decode(errors="replace")
    assert "HTTP status 4" in said, said
    print("ok https tracker")

    shown, code = view(program, env("view"))
    assert "No torrents yet" in shown and code == 0, (shown[-1500:], code)
    print("ok full-screen view")
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        # GitHub shows this next to the run.
        if os.environ.get("GITHUB_ACTIONS"):
            print(f"::error::{type(e).__name__}: {str(e)[:1500]!r}")
        raise
