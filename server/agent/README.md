# Forge agent — let a render box dial home

One file. Put it on any machine that has a ComfyUI and a GPU, and that machine
joins the Forge as a render box.

It makes **one outbound connection** to the Forge and keeps it open. That means
the box needs:

- no open port
- no port forwarding
- no SSH
- no fixed address

It works from behind a home router, a phone hotspot, a corporate NAT, anywhere
the box can reach the internet.

## Is it encrypted?

Yes, and you pick which kind:

| You dial…                        | Encrypted by | Needs |
|----------------------------------|--------------|-------|
| `https://sf.example.com`         | TLS, real certificate | a public https address for the Forge (a Cloudflare tunnel gives you one) |
| `http://my-pc.your-tailnet.ts.net` | WireGuard (Tailscale) | the box joined to your tailnet |

Both are real end-to-end encryption over the public internet. Tailscale is not
the weaker choice — it is the one that exposes nothing at all.

On top of the transport, the agent proves who it is with a token. It gets that
token once, by redeeming a **one-shot pairing code** you make in the Vault.
The token is stored hashed on the server, so a stolen `agents.json` cannot be
replayed as a render box.

## Setting a box up

On the box:

```bash
pip install requests websocket-client
```

In the Forge: **The Vault ▸ The Outposts ▸ Dial-in boxes ▸ Forge a pairing code**.
It shows you the exact command. It looks like this:

```bash
python forge_agent.py pair --server https://sf.example.com --code ABCD-EFGH-JKLM --name box2
```

Then:

```bash
python forge_agent.py run
```

The box appears in every picker in the Forge within a second, with its real GPU
name and VRAM. Renders, previews, model lists and finished files all travel
through that one connection.

Check what a box thinks it is:

```bash
python forge_agent.py status
```

## Options

| Flag | What it does |
|------|--------------|
| `--comfy URL` | where the local ComfyUI is (default `http://127.0.0.1:8188`) |
| `--models PATH` | this box's ComfyUI models folder, so the Forge can send it models |
| `--features images,video` | limit what this box is offered (default: everything) |
| `--insecure` | skip TLS checking — only for a self-signed test server |

Config lives in `forge-agent.json` beside the script, or wherever
`FORGE_AGENT_CONFIG` points. It holds the token, so it is written `0600`.

## Keeping it running

**Linux (systemd, per user):** run `./install-linux.sh`. It writes a
`forge-agent` user service, enables lingering so it starts at boot without a
login, and starts it.

```bash
systemctl --user status forge-agent
journalctl --user -u forge-agent -f
```

**Windows:** run `install-windows.ps1`. It registers a Scheduled Task that
starts at logon and restarts the agent if it stops.

## Models

The Forge can send models to a dial-in box. **No SSH is involved** — the agent
fetches the file itself, over its own connection, with resume, retries and a
disk-space check. It works on a Windows box exactly the same as on Linux.

Tell the agent where its ComfyUI keeps models:

```bash
python forge_agent.py pair --server https://sf.example.com --code ABCD-EFGH-JKLM \
    --name box2 --models ~/ComfyUI/models
```

If you leave `--models` out, the agent looks in the usual places and tells you
what it found. If it finds nothing, the box can still render — it just cannot
be sent models until you set the folder. The Vault card says so plainly.

Then use **The Vault ▸ The Grimoire ▸ Summoning Circle** as normal and pick the
box from the dropdown. Progress, pause and cancel all work.

Tick **all boxes** to send one model everywhere in one click — this PC and
every connected box. A copy already on this PC does not stop the others, and
any box that already has the file is skipped, so pressing it twice is safe.

What the agent guarantees about a fetch:

- a broken transfer **resumes** instead of starting the file again
- the file is written as `name.part` until it is complete, so a truncated file
  is never mistaken for a model
- the size the source promised must match what landed, or it fails and keeps
  the part file for the retry
- the SHA-256 is recorded
- it refuses to start if the disk has less than the file plus 1 GB
- your CivitAI / HuggingFace token travels inside the encrypted link and is
  never written to the box's disk, shell history or process list

## What it does NOT do

- It does not queue or schedule work. The Forge decides what runs where; the
  agent only carries the traffic.
- It never runs shell commands sent from the server. There is no "run this"
  verb in the protocol at all. The only things it does are: talk to the
  ComfyUI address you gave it, and fetch files into the models folder you
  named. Nothing can write outside that folder — a name containing `..` is
  refused.

## When something is wrong

| What you see | What it means |
|---|---|
| `this box is not paired any more` | the box was un-paired in the Vault, or its token was replaced. Pair it again with a new code. |
| `pairing failed (403)` | the code was already used, expired, or mistyped. Codes last 24 hours and work once. |
| `cannot reach the Forge` | the address is wrong, or the box has no route to it. Try opening the same address in a browser on that box. |
| box shows in the Vault but not in a picker | the "may render" tick is off, or the feature list excludes that tab. |
| renders fail with "model not found" | that box does not have the model. Send it one from the Summoning Circle. |
| `no models folder set` on the card | pair again with `--models`, or edit `models_root` in `forge-agent.json` and restart the agent. |
| `downloaded, but the engine does not list it` | the file landed, but that ComfyUI does not look in that folder. Point `models_root` at the folder ComfyUI actually reads. |
