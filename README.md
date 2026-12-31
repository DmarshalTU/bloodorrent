<div align="center">

<img src="docs/logo.svg" alt="bloodorrent" width="560">

**A fast BitTorrent client for the terminal, written in [Blood](https://github.com/anomalyco/blood).**

[![CI](https://github.com/DmarshalTU/bloodorrent/actions/workflows/ci.yml/badge.svg)](https://github.com/DmarshalTU/bloodorrent/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-dc2440)](LICENSE)
[![Written in Blood](https://img.shields.io/badge/written%20in-Blood-dc2440)](https://github.com/anomalyco/blood)

<img src="docs/demo.gif" alt="Four torrents downloading in the full-screen view" width="820">

</div>

## Features

- **Fast**: as much as a fast connection can take, and thousands of MiB/s on your own network
- **Several torrents at once** in a full-screen view that uses your terminal's own colours, with speed graphs, peers, sources and files
- **Runs in the background** if you like, and can be used from a browser or a phone
- **Magnet links and `.torrent` files**, v1 and v2, with peers from trackers, the DHT, your local network and other peers, over TCP and uTP, IPv4 and IPv6, and with data from web servers too
- **Encrypted connections**, and it asks your router to let others connect
- **Picks up where it stopped**, including half-finished pieces
- **Choose files** and which come first, limit speeds, or download in order to start watching early
- **Takes care of itself**: watches a folder for new torrents, moves what's complete, tells you or runs a command, and stops seeding when it's been enough
- **Checks every piece**, and drops peers that send bad data
- **Makes torrents** from your own files
- **One program** of a few megabytes that needs nothing else

<img src="docs/browser.png" alt="The browser page with four torrents and the details of one" width="820">

## Install

Download the file for your system from the [latest release](https://github.com/DmarshalTU/bloodorrent/releases/latest) and unpack it. It's one program that needs nothing else.

| System | File ends in |
|---|---|
| Linux, any distribution | `linux-x64.tar.gz` or `linux-arm64.tar.gz` |
| macOS 15 or newer | `macos-arm64.tar.gz` (Apple silicon) or `macos-x64.tar.gz` (Intel) |
| Windows 10 or 11 | `windows-x64.zip` |

The x64 files need a processor with AVX2, which most have had since about 2013. The programs aren't signed, so macOS and Windows may block one that you downloaded with a browser:

- **macOS:** run `xattr -d com.apple.quarantine bloodorrent` once.
- **Windows:** choose *More info*, then *Run anyway*.

<details>
<summary><b>Build it yourself</b></summary>

On Linux or macOS, with Clang 16 or newer and [Blood](https://github.com/anomalyco/blood#get-started):

```sh
curl -fsSL https://blood-lang.org/install.sh | sh
export PATH="$HOME/.blood/bin:$PATH"

git clone https://github.com/DmarshalTU/bloodorrent && cd bloodorrent
blood pkg fetch
mkdir -p ~/.local/bin && blood build -o ~/.local/bin/bloodorrent
```

</details>

## Use

```sh
bloodorrent                                   # open the full-screen view
bloodorrent -o ~/Downloads debian.torrent     # download one torrent, without the view
bloodorrent -o ~/Downloads "magnet:?xt=..."   # quote magnet links
```

In the view, paste a magnet link or the path of a `.torrent` file to add it, or drop the file on the terminal. The list is kept between runs. Press <kbd>?</kbd> for all keys; these are the ones to start with. The mouse works too.

| Key | |
|---|---|
| <kbd>a</kbd> | Add a torrent, and choose where it goes |
| <kbd>enter</kbd> | Details: speed, peers, sources and files |
| <kbd>space</kbd> | Pause or go on |
| <kbd>f</kbd> | Choose files, and which come first |
| <kbd>s</kbd> | Keep uploading once it's complete |
| <kbd>/</kbd> <kbd>v</kbd> <kbd>t</kbd> | Search, show one kind, sort |
| <kbd>J</kbd> <kbd>K</kbd> | Change the order |
| <kbd>l</kbd> | Limit speeds |
| <kbd>m</kbd> | Move the files to another folder |
| <kbd>d</kbd> | Remove, with or without the files |
| <kbd>b</kbd> | Keep running in the background |
| <kbd>q</kbd> | Quit |

### In the background, and in a browser

```sh
bloodorrent -b             # start in the background; more torrents can follow
bloodorrent                # look at it in the terminal
bloodorrent --link         # where a browser finds it
bloodorrent --stop
```

The page only answers on your own computer. To use it from your phone, set `remote = "0.0.0.0:6880"` in the settings, and open the link with your computer's address in place of `localhost`. The part of the link after `#` is the key to it, so keep it to yourself. The connection isn't encrypted: only do this in a network you trust, and use a VPN or an SSH tunnel from elsewhere.

### Settings

`bloodorrent --settings` makes a settings file, if there's none, and says where it is. Every setting is in it with an explanation. Some examples:

```toml
dir = "~/Downloads"
done_dir = "~/Films"         # move what's complete
watch = "~/Torrents"         # add the .torrent files that appear here
seed = true
ratio = 2.0                  # stop uploading after twice the size
on_done = "echo $TORRENT_NAME is in $TORRENT_DIR >> ~/done.txt"
```

<details>
<summary><b>More for a single torrent</b></summary>

```sh
bloodorrent -l file.torrent                   # list its files
bloodorrent -f 1,3-5 file.torrent             # download only these
bloodorrent --down 2M --up 500K file.torrent  # limit speeds
bloodorrent --in-order file.torrent           # from start to end
bloodorrent -s --ratio 2.0 file.torrent       # keep uploading until twice the size is sent
bloodorrent --recheck file.torrent            # look for damage
```

`bloodorrent --help` lists everything.

</details>

<details>
<summary><b>Make a torrent</b></summary>

```sh
bloodorrent --create ~/my-film --tracker udp://tracker.example:1337/announce
bloodorrent -s -o ~ my-film.torrent           # share it: -o is the folder that it's in
```

It also prints a magnet link. Without a tracker, others find you through the DHT. `--format hybrid` makes one for BitTorrent v1 and v2.

</details>

## Speed

Downloading 2 GiB on one machine, next to [libtorrent](https://libtorrent.org), the engine behind qBittorrent and Deluge:

| Client | From a libtorrent seeder | From a bloodorrent seeder |
|---|---|---|
| **bloodorrent** | **1605 MiB/s** | **3484 MiB/s** |
| libtorrent | 1074 MiB/s | 1263 MiB/s |

Averages of 3 runs over TCP on a Ryzen 7 7800X3D, with libtorrent 2.1 mostly on its default settings. This compares the clients, not the internet: on real torrents, peers and your connection usually set the pace. To run it yourself with [uv](https://docs.astral.sh/uv/):

```sh
blood build -o bloodorrent && uv run bench/bench.py
```

## How it works

```mermaid
flowchart LR
    V[Terminal view] <--> E
    B[Browser page] <--> E[Engine<br>the list]
    E --> S
    F[Trackers, DHT,<br>local network] --> S
    P[Peers] <--> S[Swarm<br>one thread per torrent]
    S -- full pieces --> W[Workers<br>hashes, disk]
    W -- verdicts --> S
    H[Web servers] --> S
```

Each torrent has one thread that owns all of its connections and state, so nothing in it needs a lock. Hashing and disk writes happen on other threads, so they never hold up the network. The engine runs in the same program as the view, or on its own in the background; both views only send it commands and show what it says.

| File in `src/` | |
|---|---|
| `swarm.blood` | The peer loop: connections, requests, uploads |
| `pieces.blood` | Which piece to ask for next, and from whom |
| `utp.blood`, `mse.blood`, `web.blood` | uTP, encryption and web servers |
| `wire.blood`, `bencode.blood`, `metainfo.blood`, `merkle.blood` | The protocol and file formats, v1 and v2 |
| `tracker.blood`, `dht.blood`, `lan.blood` | Finding peers |
| `node.blood`, `ports.blood` | Answering others in the DHT, and opening ports in the router |
| `storage.blood`, `files.blood`, `saved.blood` | Files on disk, and what's kept between runs |
| `session.blood` | One torrent from start to end |
| `engine.blood`, `list.blood`, `api.blood` | All torrents, and what views can ask for |
| `view.blood`, `screen.blood` | The full-screen view |
| `background.blood`, `remote.blood`, `page.blood` | The engine in the background, and the browser page |
| `create.blood` | Making torrents |

## Develop

```sh
blood check   # types and ownership
blood test    # includes whole downloads over real sockets

# Every feature of a finished program against libtorrent, on Linux:
blood build -o bloodorrent && uv run --with libtorrent true
unshare -rmn uv run --offline bench/features.py bloodorrent
```

## Good to know

- Blood is pre-alpha, its Windows support is experimental, and its TLS, which `https://` trackers and web servers use, hasn't been audited.
- That TLS is version 1.3 only, so trackers and web servers that stop at 1.2, such as Ubuntu's tracker, don't work. The DHT finds peers for those torrents.
- Encrypted connections hide what you do from simple filters. They don't hide it from someone who looks closely, and they don't hide your address: that takes a VPN.
- Each running torrent takes a port of its own, from 6881 upwards.
- A hybrid torrent runs as v1.

## License

[MIT](LICENSE). The films in the demo are [Blender's open movies](https://studio.blender.org/films/). Please only share what you have the right to.
