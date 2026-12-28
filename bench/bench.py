# /// script
# requires-python = ">=3.11,<3.14"
# dependencies = ["libtorrent"]
# ///
"""Compares bloodorrent with libtorrent, the engine behind qBittorrent and Deluge.

Both download the same 2 GiB of random data over TCP on this machine, from the same seeder.
That measures the clients themselves, not the internet.

    blood build -o bloodorrent && uv run bench/bench.py
"""
import os, pathlib, shutil, subprocess, sys, tempfile, time

ROOT = pathlib.Path(__file__).resolve().parent.parent
RUNS = 3
SIZE_MIB = 2048


def libtorrent_client(mode, port, folder, torrent, peer=None):
    import libtorrent as lt

    session = lt.session({
        "listen_interfaces": f"127.0.0.1:{port}", "allow_multiple_connections_per_ip": True,
        # uTP is much slower than TCP between programs on one machine.
        "enable_outgoing_utp": False, "enable_incoming_utp": False,
        "enable_dht": False, "enable_lsd": False, "enable_upnp": False, "enable_natpmp": False,
    })
    params = lt.add_torrent_params()
    params.ti, params.save_path = lt.torrent_info(torrent), folder
    handle = session.add_torrent(params)
    checking = (lt.torrent_status.checking_files, lt.torrent_status.checking_resume_data)
    while handle.status().state in checking:
        time.sleep(0.01)
    if mode == "seed":
        print("ready", flush=True)
        time.sleep(3600)
    handle.connect_peer(("127.0.0.1", int(peer)))
    while not handle.status().is_seeding:
        time.sleep(0.02)


def make_torrent(work):
    import libtorrent as lt

    (work / "seed").mkdir()
    with open(work / "seed/data.bin", "wb") as f:
        for _ in range(SIZE_MIB // 64):
            f.write(os.urandom(64 << 20))
    files = lt.file_storage()
    files.add_file("data.bin", SIZE_MIB << 20)
    torrent = lt.create_torrent(files, 1 << 20, lt.create_torrent.v1_only)
    lt.set_piece_hashes(torrent, str(work / "seed"))
    (work / "data.torrent").write_bytes(lt.bencode(torrent.generate()))


def main():
    binary = ROOT / "bloodorrent"
    if not binary.exists():
        sys.exit("build it first: blood build -o bloodorrent")
    with tempfile.TemporaryDirectory(prefix="bloodorrent-bench") as name:
        work = pathlib.Path(name)
        make_torrent(work)
        torrent, me = str(work / "data.torrent"), [sys.executable, "-W", "ignore", __file__]

        def ours(*args, state):
            env = {**os.environ, "XDG_STATE_HOME": str(work / state)}
            return [str(binary), "--no-dht", *args, torrent], env

        def measure(command, env):
            for d in ("out", "state"):
                shutil.rmtree(work / d, ignore_errors=True)
            (work / "out").mkdir()
            start = time.time()
            process = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL)
            _, status, usage = os.wait4(process.pid, 0)
            took = time.time() - start
            if status or subprocess.run(["cmp", "-s", work / "seed/data.bin", work / "out/data.bin"]).returncode:
                sys.exit("the download failed or differs")
            return SIZE_MIB / took, usage.ru_maxrss // 1024

        print("| Client | Seeder | Speed | Peak memory |\n|---|---|---|---|")
        for seeder in ("libtorrent", "bloodorrent"):
            if seeder == "libtorrent":
                port = "7001"
                seed = subprocess.Popen(me + ["seed", port, str(work / "seed"), torrent], stdout=subprocess.PIPE)
                seed.stdout.readline()
            else:
                port = "6900"
                command, env = ours("-s", "-o", str(work / "seed"), "-p", port, state="seed-state")
                seed = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL)
                time.sleep(3)
            get, env = ours("-o", str(work / "out"), "-p", "6950", "--peer", f"127.0.0.1:{port}", state="state")
            other = me + ["get", "7002", str(work / "out"), torrent, port]
            for client, command, e in (("bloodorrent", get, env), ("libtorrent", other, None)):
                results = [measure(command, e) for _ in range(RUNS)]
                speed = sum(r[0] for r in results) / RUNS
                print(f"| {client} | {seeder} | {speed:.0f} MiB/s | {max(r[1] for r in results)} MiB |", flush=True)
            seed.terminate()
            seed.wait()


if __name__ == "__main__":
    libtorrent_client(*sys.argv[1:]) if len(sys.argv) > 1 else main()
