# What the Windows guest must have for desk to work

desk does not provision the guest: `console` (repository `nivuus/installer`,
`console/guest/provision/*.ps1`) builds it, and a rebuild starts from nothing.
Anything the agent needs that is not listed here and enforced there is lost at
the next rebuild — that is how the guest rebuilt on 2026-11-30 (provision B5)
came back with every desk window black. Read this before concluding anything
from a guest that "worked before".

| Prerequisite | Who puts it there | Missing, it looks like | Check (in the guest) |
| --- | --- | --- | --- |
| Inbound UDP firewall rule for the agent | installer stage `40-agent.ps1`, re-verified by `99-marker.ps1` — **once nivuus/installer#123 is merged** (provision B6); until then, nobody: create it by hand | **black window**, see below | `Get-NetFirewallRule -Name nivuus-desk-agent-udp-in` → Enabled True, Action Allow |
| `Client-ProjFS` optional feature | declared in `guest-requirements.json`, applied by console's `nivuus-guest-requirements.timer` (every 5 min while the guest runs) | the file bridge exits 1 in a loop: `chargement de ProjectedFSLib.dll` | `Get-WindowsOptionalFeature -Online -FeatureName Client-ProjFS` → Enabled |
| SudoVDA (virtual display driver) | installer stage `25-apollo.ps1` (Apollo's bundle), verified by `99-marker.ps1` | no virtual output can be created | `Get-PnpDevice -Class Display` lists `SudoMaker Virtual Display Adapter`, Status OK |
| Agent in the interactive session | installer stage `40-agent.ps1`, scheduled task `guacamole-agent` (AtLogOn, Interactive) | capture and input fail | `Get-Process agent` → SessionId of the console session (`quser`) |
| VB-Audio cable (microphone) | **nobody** — optional, see below | `mic unavailable … no render device matches « VB-Audio »`; the session goes on, the browser shows no mic button | — |

Host side, for completeness: the TURN relay is the Debian `coturn` package,
declared in `nivuus-package.yaml` (`apt:`). `nivuus update` installs it once
nivuus/installer#124 is merged; before that, a desk adopted by hand never got it, and every
session logged `TURN allocation impossible … no TURN allocation obtained within
2s`. Without TURN, only browsers on the LAN can connect at all.

## The black window, and how to read it

The agent opens one WebRTC peer connection per window on an **ephemeral UDP
port** of the guest (192.168.3.2). A LAN browser announces its host candidate
as an mDNS `.local` name the agent cannot resolve, so the connectivity checks
must come **in** from the browser. The rebuilt guest has the Windows Firewall
on, its NIC in the **Public** category, default inbound = block — so without
the rule above, those checks are dropped. ⚠️ On 2026-12-01 this was inferred
from the configuration (drop logging off, candidates not logged); it is
confirmed only when adding the rule makes `ICE state` reach `Connected`.

What the agent log (`C:\nivuus\agent.log`) then shows, and why it misleads:

- `ICE state state=Checking …`, then about 15 s later `the client
  disconnected`, and **never** `state=Connected`. This is the discriminating
  line: grep for it first.
- `sensor cadence … images=0 endormie=true cadence="0.0"` every 10 s. A window
  is born **asleep** and only wakes when its client announces it is visible
  (`agent/src/capteur/fenetre.rs`), which needs a connected peer. So zero
  frames here is a **consequence**, not a capture or DXGI fault — the outputs
  were created, designated and attached normally.
- Nothing is logged as an error.

The rule's scope is `192.168.0.0/16` (LAN and VM bridges). A relay that
forwards from the host's **public** address (native coturn's `relay-ip`)
reaches the agent's host candidate from outside that range; ICE can still pair
the agent's own relayed candidate, which is outbound from the guest.

## VB-Audio is optional by licence, not by oversight

The wizard question `vb_audio` (default `false`) arms it, and `resolve`
refuses `vb_audio: true` because no payload exists: the VB-Audio licence is
personal only, so nothing ships or downloads it. With it absent the agent
falls back by design — no render thread, `mic: false` in `ready`, no
microphone button — and never routes the user's voice to the guest's
speakers. Installing it is the owner's call, by hand.
