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
declared in `nivuus-package.yaml` (`apt:`). `nivuus update` installs it since
nivuus/installer#124; before that, a desk adopted by hand never got it, and every
session logged `TURN allocation impossible … no TURN allocation obtained within
2s`. Without TURN, only browsers on the LAN can connect at all. See
"The TURN relay, host side" below.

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

## The TURN relay, host side

The relay is the Debian `coturn` package (4.6.1-2 on trixie), run by its own
`coturn.service` as user `turnserver`. desk only configures it:

| What | Who | Missing or wrong, it looks like | Check (on the host) |
| --- | --- | --- | --- |
| `coturn` installed | `apt: [coturn]`, installed by the engine and by `nivuus update` before the hooks | `install` refuses: `group 'turnserver' is absent from /etc/group` | `dpkg-query -W coturn` |
| `/etc/turnserver.conf` `root:turnserver 0640` | `install` (`installed_files.relay_group_gid`) — the override coturn's postinst registers | coturn logs `Cannot find config file` and runs on its DEFAULTS: every interface, no peer restriction | `stat -c '%U:%G %a' /etc/turnserver.conf` |
| coturn running on the file just laid | `activate` restarts `coturn.service` | the relay keeps an older secret or address: allocations get `401` | `systemctl is-active coturn`; `journalctl -u coturn -b \| grep 'Listener address'` |
| The guest reaches the relay | the host firewall, by hand — on the reference host the zone `internal` carries `rule family="ipv4" source address="192.168.3.0/24" accept`, which covers it | the agent logs `TURN allocation impossible` every session | `firewall-cmd --zone=internal --list-rich-rules`, or `--query-port=3478/udp` |
| Off-LAN browsers reach the relay | **nobody** — host firewall, by hand | sessions from outside the LAN never connect | `firewall-cmd --zone=external --list-ports` shows `3478/udp 49160-49200/udp` |

**One relay address, the public one.** coturn listens and relays on the
address of the default route (`listening-ip`/`relay-ip`), and every peer —
browser and agent alike — is handed `TURN_URL=turn:<that address>:3478`. The
guest reaches it by hairpin: its packets to the host's own public address are
delivered locally, through the firewalld zone of the interface they arrive on
(`internalBridge`, zone `internal`). That zone must accept `3478/udp` from the
guest, or the agent never gets an allocation. ⚠️ Inferred from the ruleset
(2026-12-01), not yet observed: it is confirmed when, with coturn running,
`C:\nivuus\agent.log` stops logging `TURN allocation impossible`. Before that
date nothing listened on the public address at all — the stray
`docker-compose.coturn.yml` containers were bound to `192.168.3.1` only, while
`TURN_URL` named the public address. A second listener on `192.168.3.1` would not
avoid that rule (same interface, same zone) and would need a second URL for the
agent. `49160-49200/udp` on `internal` is only needed for the pair "browser's
relayed candidate ↔ agent's host candidate"; the pair "agent's relayed
candidate ↔ browser" works without it.

**Nothing refreshes the address when the WAN's DHCP lease changes it.** It is
written into `desk.env` (`TURN_URL`) and `turnserver.conf` by `install`, and
read again only at the next `nivuus update` of desk. After a change, coturn
cannot bind (it retries for about a minute and exits 255, measured), and every
session is LAN-only until desk is laid again. `activate` fails on it loudly
(`coturn.service could not be restarted`). Drift check:
`grep -c "^listening-ip=$(ip -4 -o addr show dev "$(ip -4 route show default | awk '{print $5; exit}')" | awk '{split($4,a,"/"); print a[1]}')$" /etc/turnserver.conf`
→ `1` when current, `0` when stale.
