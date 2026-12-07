# ds5bridge — user guide

**Your DualSense over Bluetooth, but games see a wired one.**

Some PC games only give you the good DualSense features — adaptive triggers, HD
haptics, the speaker, the touchpad, the light bar — when the controller is
plugged in with a USB cable. Over Bluetooth they fall back to a plain gamepad,
or ignore it entirely.

`ds5bridge` fixes that without a cable. It reads your controller over Bluetooth
and shows Windows a **wired DualSense that does not physically exist**. Games
see the wired device and turn everything on. You stay on the sofa.

Verified on *Spider-Man: Miles Morales* (Sony's PC port): every DualSense
feature worked immediately, with no configuration.

---

## What you need

| | |
|---|---|
| Windows | 10 or 11, 64-bit |
| A DualSense | PS5 controller, paired to this PC over Bluetooth |
| usbip-win2 | a free, Microsoft-signed driver — the installer puts it there |
| HidHide | optional, also free and signed — only "hide the Bluetooth pad while bridged" needs it; the installer includes it |
| Charge | keep the controller above ~20 %. Below 15 % it gets unreliable in ways that look like software bugs. |

You do **not** need to turn on test signing or disable Secure Boot, and
normally no reboot after the install either: the installer attaches HidHide
to the controllers that are connected, and the tray (which runs as
administrator for exactly this) does the same for a pad it bridges. Only the
uninstaller needs a reboot, to unload the drivers — and it asks for one.

---

## Install

### The installer (recommended)

1. Download **`ds5bridge-setup-<version>-bundled.exe`** from the
   [releases page](https://github.com/Macle57/ds5-virtual-cable/releases/latest).
   It is the only file there besides its checksum. Everything is inside it —
   the app, usbip-win2 0.9.7.7 and HidHide 1.5.230 — so nothing is downloaded
   during the install and it works offline.
2. Run it. Windows will probably show **"Windows protected your PC"**. That is
   SmartScreen reacting to a program it has never seen, not a virus warning —
   nothing here is code-signed yet. Click **More info → Run anyway**.
3. One UAC prompt (the drivers need it). Leave every box ticked. It creates a
   System Restore point, installs usbip-win2 (**your USB 3.0 devices blink out
   and come back** — do not run it while something is writing to a USB
   drive), installs HidHide and attaches it to any controller that is
   connected right now (the controller's device restarts for a moment),
   installs ds5bridge to `%LOCALAPPDATA%\ds5bridge` with a Start Menu
   shortcut, and ends on an *Installation check* page listing what it
   verified — including `HidHide filter -- attached to N DualSense
   device(s), no reboot needed`.
4. Tick **Start ds5bridge now** on the last page, or start it from the Start
   Menu later. The tray runs as administrator (it needs to be able to restart
   a controller's device), so a manual start is one UAC prompt; **Start at
   login** in its menu registers a scheduled task that starts it without one.

You only need a reboot if the check page says so (a `[reboot]` line, for a
controller whose device could not be restarted). Everything else works
immediately. Re-running the installer on a machine that already has it all
only refreshes the app. What each checkbox does, the silent switches and the
uninstaller's options are in [docs/installer.md](installer.md).

### Or: one line of PowerShell

The same installer, fetched and started for you. Open **PowerShell** (Start
menu, type "powershell", Enter) and paste:

```powershell
irm https://raw.githubusercontent.com/Macle57/ds5-virtual-cable/main/scripts/install.ps1 | iex
```

It looks up the latest release, downloads
`ds5bridge-setup-<version>-bundled.exe`, refuses to run it unless its SHA-256
matches the release's `SHA256SUMS`, and then runs it — the same wizard as
above, with the same single UAC prompt. The script itself never needs
administrator rights and installs nothing on its own.

To see what it would do without changing anything:

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/Macle57/ds5-virtual-cable/main/scripts/install.ps1))) -DryRun
```

Other switches, same pattern: `-Silent` (no wizard; it prints the installer's
own check list when done), `-NoHidHide` / `-NoUsbip` (untick a driver),
`-NoRestorePoint`, `-Autostart` (tick start-at-login — the tray menu has the
same switch), `-AppVersion v0.5.0` (a particular release).

If you have `usbipd` installed for WSL, the installer will mention it and move
on: it owns port 3240, ds5bridge deliberately uses 3241, and nothing conflicts.

### Or: by hand

The installer's steps are exactly the manual procedure: usbip-win2 0.9.7.7
from https://github.com/vadimgrn/usbip-win2/releases/tag/v.0.9.7.7 (create a
restore point first; do **not** use 0.9.7.8), optionally HidHide
(`winget install Nefarius.HidHide`), then the app — which is only published
inside the installer; run it with usbip-win2 and HidHide unticked, or build
the app yourself (`app\packaging\build.ps1`, see `app/README.md`).

### What is in the ds5bridge folder

| file | what it is |
|---|---|
| `ds5bridge.exe` | the command-line version — a window with a live status line |
| `ds5bridge-tray.exe` | the same thing as an icon next to the clock |

Windows will probably show **"Windows protected your PC"** the first time.
That is SmartScreen reacting to a program it has never seen, not a virus
warning — this build is not code-signed. Click **More info → Run anyway** if you
trust where you got it from. (If you would rather not, run it from source
instead — see `emulator/README.md`.)

Check your setup before anything else:

```
ds5bridge.exe doctor
```

```
[ok]   usbip.exe  C:\Program Files\USBip\usbip.exe
       version    0.9.7.7
[ok]   nothing attached
[ok]   TCP 3241 free
[ok]   controller d42f4ba1485d  battery 70%

no problems found
```

---

## Pair the controller (if you have not already)

1. Controller **off**. Hold **CREATE** (the little button left of the touchpad)
   and **PS** together until the light bar flashes twice a second.
2. On the PC: **Settings → Bluetooth & devices → Add device → Bluetooth**.
3. Pick **Wireless Controller**.

**Take the USB cable out.** A DualSense on a cable switches its Bluetooth radio
off. It still shows up in the paired-device list, which is exactly why
`ds5bridge devices` marks it — see the troubleshooting table.

---

## Using it

### The simple way

Double-click **`ds5bridge.exe`**. That is the whole thing:

```
  ds5bridge -- a Bluetooth DualSense, presented to Windows as a wired one

  -  usbip 0.9.7.7 at C:\Program Files\USBip\usbip.exe
  -  controller d42f4ba1485d  battery 70% (discharging), firmware Sep 18 2025 13:15:28
  -  battery 70%
  -  attaching the virtual controller ...
  *  virtual wired DualSense attached (controller d42f4ba1485d)

  Windows now sees a wired DualSense. Start your game.
  Press Ctrl+C here to stop and put everything back.

  running  d42f4ba1485d  battery 70%  250 reports/s  up 30s
```

Start your game. It sees a wired DualSense.

**To stop: press Ctrl+C in that window, or just close it.** Either one tears
everything down properly. So does the tray's Quit, and so does the PC shutting
down. Leave it running as long as you like.

### The tray way

Double-click **`ds5bridge-tray.exe`**. An icon appears next to the clock:

| colour | meaning |
|---|---|
| grey | stopped |
| blue | starting |
| green | running — a game will see the controller |
| amber | the controller went away; the virtual one is still there, waiting |
| red | something failed — hover for the reason |

The little bar across the bottom of the icon is the battery, and it turns red
below 20 %. Hover for the per-controller detail. A second dot in the corner
means more than one controller is bridged.

**You do not have to click anything.** The tray bridges every controller that is
switched on, and picks up ones you turn on later — so the normal routine is
"turn the controller on, start the game".

Right-click for the menu:

| item | what it does |
|---|---|
| **Open dashboard** | opens the status dashboard in your browser |
| **Bridging enabled** | the master switch. Unticking it stops every bridge |
| **Controllers >** | one row per controller — tick to bridge it, untick to leave it alone |
| **Microphone >** | what the pads' microphones remove, for every controller at once: **Voice chat**, **Pad only** or **Studio** — see below |
| **Hide Bluetooth pads while bridged** | optional, off by default — sets *every* controller at once; see below |
| **Hide per controller >** | the same choice, one pad at a time |
| **Rescan for controllers** | look again now instead of waiting for the next sweep |
| **Start with Windows (service)** / **Start at login** | whichever way the installer set up: as a Windows service (ds5bridge starts at boot, *before anyone signs in*, and keeps running across log-off/log-on — the tick switches the service between automatic and manual start) or the scheduled task `ds5bridge` at your sign-in (administrator rights, no prompt). Re-run the installer to change which. |
| **Quit** (*Quit (stops the ds5bridge service)* under the service) | stop everything and put it all back. Under the service this stops the service too — otherwise it would just start the tray again. Start it again from the Start menu (**ds5bridge**), or `ds5bridge.exe service start` |

Every one of those is remembered, in `%APPDATA%\ds5bridge\config.json` —
or, when ds5bridge runs as the service, in `%ProgramData%\ds5bridge\config.json`
(the installer copies your settings there once). The **ds5bridge dashboard**
shortcuts the installer offers (Start menu, Desktop) open the same dashboard
as the menu row. (Balloons are normal Windows notifications: with **Do not
disturb** on you will not see them.)

#### Turning it off, and why you might

Unticking a controller — or **Bridging enabled** for all of them — stops its
bridge and hands the controller straight back to Windows' own Bluetooth stack.
Nothing is uninstalled, no driver is touched, and the pad goes on working as an
ordinary Bluetooth controller.

That is the right thing to do when a game already supports a DualSense properly
over Bluetooth, or when a launcher gets confused by seeing two pads. Tick it
again when you want the wired features back.

#### Optional: keeping the controller connected while it is switched off

Normally, a few seconds after you switch a controller off (or it loses its
Bluetooth link), its virtual wired controller is unplugged too, and the game
sees the controller go. Some games then stop at a "reconnect your controller"
screen, or hand the controller a new player slot when it comes back.

If you would rather the game never noticed, open the dashboard's **Settings →
Bridging & tray** and turn on **Keep the controller connected after it
disconnects**, then pick how long to wait in **Wait for it to come back for**
(2 minutes to start with; anything from 5 seconds to an hour). While a
controller is away its virtual one stays plugged in, holding still, and the
tray and the dashboard say **waiting to reconnect** with the time left. Switch
the controller back on in time and it carries on as the same controller. If
the time runs out, it is unplugged exactly as it would have been without the
setting.

It is off by default, applies to every controller, and takes effect as soon as
you save. In `config.json` it is `"disconnect_linger": {"enabled": true,
"seconds": 120}`.

#### The microphone: what it removes, and how loud it is

The pad's microphone works like a wired pad's: in Windows it is
**Headset Microphone (DualSense Wireless Controller)**. What is removed from
it before Windows hears it is your choice, per controller in the dashboard
(**Settings → Controllers → Microphone**) or for all of them at once in the
tray's **Microphone** menu:

| mode | what is removed | use it for |
|---|---|---|
| **Voice chat** (the default) | everything this PC plays: the pad's own speaker (the controller does that itself) and any other speaker the PC drives that the pad can hear, such as a TV or desktop speakers (the bridge does that, once it has heard that speaker in the mic) | talking to friends while the game plays out loud |
| **Pad only** | only the pad's own speaker; the PC's other speakers stay in | when people should hear the music or the TV |
| **Studio** | nothing: the mic is sent exactly as the pad hears it, its own speaker included | recording, or software that does its own echo cancellation |

In every mode people and other sounds in the room are kept, and headphones
are never touched. A change applies to a running bridge within a couple of
seconds; nothing restarts. The status line (and the dashboard's sticker)
says `echo on` / `idle` in Voice chat, `echo pad` in Pad only and `echo off`
in Studio.

**Too quiet?** The mic level is the Windows one: **Settings → System → Sound →
Input → Headset Microphone (DualSense Wireless Controller) → Input volume**.
As on a wired pad it is a boost, from none at 0 % to +48 dB at 100 %; around
65 % (+15 dB) is a normal level for a pad held in your hands. If the mic was
quiet before this version, set the slider once: Windows may have kept the old
level, which now means no boost at all.

(Settings written by an older version had a switch, `echo_cancel`, instead:
on reads as Voice chat, off as Studio, and the file is rewritten with
`mic_mode` the next time anything is saved.)

#### Optional: hiding the Bluetooth pad, so games see ONE controller

While a controller is bridged, Windows has **two** DualSenses -- the real
Bluetooth one and the virtual wired one. Most games take the wired one and all
is well; that is the "The game sees TWO controllers" row in troubleshooting.
Some do not. A few assign both to player slots, so one physical pad drives two
players.

If that is happening to you, ds5bridge can hide the Bluetooth pad from
everything except itself for as long as the bridge is up. It needs one more
free, Microsoft-signed driver:

**[HidHide](https://github.com/nefarius/HidHide/releases)** -- the ds5bridge
installer includes it (re-run the installer with only the HidHide box ticked
if you skipped it), or download `HidHide_1.5.230_x64.exe` from that page and
run it.

> **HidHide only affects devices whose driver stack was built after it was
> installed.** A controller that was already paired and connected keeps its
> old stack, and hiding it does nothing -- the hide list says "hidden", every
> game still sees the pad. That used to mean "reboot, not optional". Now the
> installer restarts each connected controller's device on the spot and
> proves the filter is attached (`HidHide filter -- attached to N DualSense
> device(s)`), and the tray -- which runs as administrator for exactly this --
> does the same the first time it bridges a pad, and says **"NOT hidden yet"**
> in its balloon, in the dashboard (`hide_effective`) and in `ds5bridge
> doctor` (`[warn] filter ...`) whenever the filter is still missing. If you
> installed HidHide by hand, switch the controller off and on (or reboot).

> ### Uninstall HidHide only with its own uninstaller
>
> Settings -> Apps -> HidHide -> Uninstall. **Do not remove it from Device
> Manager.** Doing that leaves its filter entries behind and *every* HID device
> on the machine then fails to start -- no keyboard, no mouse -- which takes a
> registry edit from the Windows Recovery Environment to undo. This is HidHide's
> own documented hazard, not something ds5bridge does.

Then check it actually works before you rely on it:

```
ds5bridge doctor
```

The `HidHide` rows say whether it is installed and whether it answers. If you
have the source checkout, `python app\tools\hidhide_verify.py` goes further and
proves both halves on your real controller -- that other programs stop seeing the
pad, *and* that ds5bridge can still open it. It puts everything back when it is
done.

Then tick **Hide Bluetooth pads while bridged** for all of them at once (the
box is ticked only when *every* pad is set to hide), or the one controller
under **Hide per controller**. From that moment:

* only ds5bridge can see the Bluetooth pad; games, Steam and tools such as
  `dualsense-tester` see only the virtual wired one;
* **games that are already running are unaffected.** HidHide blocks *opening*
  the device, not devices that are already open, so hide it *before* you start
  the game;
* unticking it, unticking the controller, quitting the tray, Ctrl+C, closing the
  window -- every one of those puts the pad back immediately.

It is **off by default**, deliberately: the failure mode of this feature is a
controller you cannot see, so nothing changes unless you go and ask for it.

#### If a pad is ever left hidden

Only a hard kill or a power cut can do this -- every normal exit puts the pad
back. If it happens, the fix is one of these, in order of convenience:

| | |
|---|---|
| **Just start ds5bridge again** | any part of it -- the tray, `ds5bridge run`, `ds5bridge cleanup` -- checks on startup and puts back anything a dead run left hidden. This is usually all you need. |
| **Tray -> Hide per controller -> Unhide everything now** | stops every bridge and returns every pad. Visible whenever something is hidden, even if HidHide has been uninstalled. |
| `ds5bridge unhide` | the same, from a terminal, for when the tray will not start. |
| `ds5bridge doctor` | says whether HidHide is installed, whether it answers, and lists anything still hidden along with whether the process that hid it is still alive. |

And if you would rather not involve ds5bridge at all: HidHide ships its own
tools. `HidHideCLI.exe --cloak-off` turns the whole thing off in one command, and
`HidHideClient.exe` is a window where you can untick the device by hand. They are
in `C:\Program Files\Nefarius Software Solutions\HidHide\x64`. Your controller is
never locked behind ds5bridge being able to run.

Non-standard install location? Point at it with `--hidhide-cli`, or set
`"hidhide_cli"` in `config.json`.

### If you have two controllers

```
ds5bridge.exe devices
```

```
2 controller(s) enumerated over Bluetooth:

   d42f4ba1485d  battery 70% (discharging), firmware Sep 18 2025 13:15:28
 x a0fa9c0dd8bb  -- not responding (read error)
```

Bridge all of them at once — each gets its own virtual controller, its own
audio device and its own port:

```
ds5bridge.exe --all
```

```
a0fa9c0dd8bb  running  port 3241  battery 50%  250 reports/s  up 8s
d42f4ba1485d  running  port 3242  battery 20%  250 reports/s  up 8s
```

Or name just one. With more than one live, `ds5bridge` will not guess:

```
ds5bridge.exe --serial d42f4ba1485d
```

Use the address, never "the first one" — the order changes between sessions.

Each controller keeps the same port run after run, which is what keeps Windows
treating it as the same device rather than a new one each time.

---

## What actually happens to your controller

* **Nothing permanent.** No firmware is touched, the pairing is never rewritten,
  and no setting on the controller is changed. The program deliberately refuses
  to forward the kinds of commands that could do any of that.
* **Nothing is installed** by `ds5bridge` itself. It uses the usbip-win2 driver
  the installer set up and one local network port (3241, loopback only —
  nothing leaves your PC).
* The `usbipd` service some people have for WSL is **never touched**. It owns a
  different port.
* When you stop, the virtual device disappears and the machine is exactly as it
  was.

Battery cost: input-only bridging is cheap. Driving the speaker and haptics
continuously is not — measured at roughly **2.5 % of battery per minute** with
both actuators going flat out, so a long session with a lot of haptics will
drain faster than a cable ever would. Charge between sessions.

---

## Troubleshooting

| what you see | what it means | what to do |
|---|---|---|
| **"no DualSense found over Bluetooth"** | not paired, or the controller is off | Hold CREATE+PS until the light bar flashes, then pair it in Windows Settings. |
| **"is enumerated but not responding"**, or an `x` in `devices` | **the controller is on a USB cable.** A cabled DualSense turns its Bluetooth radio off but leaves a ghost entry behind | Unplug the cable. Then press PS to wake it over Bluetooth. |
| **"More than one Bluetooth DualSense is connected"** | two live controllers, and guessing would be wrong | `ds5bridge --all` bridges both. To pick one, run `ds5bridge devices` then `ds5bridge --serial <address>`. The tray does all of them without asking. |
| **A controller is connected but never gets bridged** | it is switched off in the tray menu, or the master switch is | `ds5bridge doctor` prints both, and the tray menu turns them back on. |
| **Random dropouts, timeouts, weird stutters** | **check the battery first.** Below ~15 % a DualSense produces failures that look exactly like software bugs | `ds5bridge devices` shows the level. Charge it. This has fooled every phase of this project at least once. |
| **"usbip-win2 is not installed"** | the driver install was skipped, or it went somewhere unusual | Re-run the install line (it only does what is missing), or install 0.9.7.7 from the link above. If it is installed somewhere odd, `ds5bridge --usbip "D:\path\to\usbip.exe"`. |
| **"TCP 3241 held by PID..."** | a previous run crashed and its server is still alive | `ds5bridge cleanup`. It kills the leftover and detaches anything stale. |
| **"left over from a previous run ... cleaning up"** | same thing, and it already fixed itself | Nothing. It is telling you, not asking. |
| **"ds5bridge is already running"** | you launched it twice | Use the one that is already running. Two would fight over one controller. |
| **The game does not see a controller** | usually the game was started first, or it is using a different input backend | Stop the game, make sure the status line says `running`, start the game again. Also check Windows **Settings → Bluetooth & devices → Devices** shows "Wireless Controller". |
| **The game sees TWO controllers** | the real Bluetooth one *and* the virtual wired one | Expected — Windows sees both. Most games take the wired one. If yours does not, unpair the Bluetooth controller from the *game's* settings, not from Windows. Or install HidHide and tick **Hide Bluetooth pads while bridged** (see "Using it"), which removes the Bluetooth one for everything but ds5bridge. |
| **My controller has vanished from Windows entirely** | a run was hard-killed while it had the Bluetooth pad hidden | Start ds5bridge again — it puts it back on startup. Or `ds5bridge unhide`. Or the tray's **Unhide everything now**. `ds5bridge doctor` shows what is still hidden. |
| **I ticked "Hide Bluetooth pad" and nothing happened** | either HidHide is not installed, or the game was already running | `ds5bridge doctor` says which. HidHide cannot hide a device from a program that already has it open — close the game, then start it again. |
| **"NOT hiding: this program is not on HidHide's whitelist"** | ds5bridge refused to hide, because it could not confirm it would still be able to read the controller itself | Deliberate, and the safe outcome: hiding a pad it cannot open would leave you with no working controller at all. Run `ds5bridge doctor` and read the `granting` row; `python app\tools\hidhide_verify.py` gives the full diagnosis. |
| **Controller works, but no haptics or triggers** | the game is using the Bluetooth device, not the virtual wired one | See the row above. |
| **No haptics in Genshin Impact (or another game on Sony's pad library), but they work after you click Test on the controller in the Sound control panel** | the game opens the controller's speaker once at start-up, and the very first open after the pad connects is too slow for it | Leave **Wake the pad's speaker after bridging** on (the default). See "Haptics need the speaker opened once" below. |
| **Your voice chat hears the game** | the microphone is in Pad only or Studio, or the bridge has not heard that speaker yet | Tray → **Microphone → Voice chat**. The bridge needs a few seconds of sound from a new speaker before it can remove it; the dashboard's status card says if its canceller is not working. |
| **Friends can barely hear you** | the Windows input level for the pad's mic is low | **Settings → System → Sound → Input**, pick **Headset Microphone (DualSense Wireless Controller)** and raise **Input volume** (about 65 % is normal, 100 % is +48 dB). |
| **Sound comes out of the controller speaker when you did not want it** | Windows picked the virtual DualSense as the default playback device | **Settings → System → Sound → Output**, choose your usual speakers. |
| **"Windows protected your PC"** | SmartScreen; the build is not code-signed | More info → Run anyway, if you trust the source. |
| **Everything looks stuck after a crash** | leftovers | `ds5bridge cleanup`. It is safe to run any time, twice, or when nothing is up. |

### If the controller switches off mid-game

The virtual wired controller **stays plugged in** and starts reporting a
completely neutral controller — sticks centred, nothing pressed — within one
second. Your game does not see a controller being unplugged, it just sees
somebody who stopped playing. Turn the controller back on and it picks up
again by itself, typically well under a second later. Nothing to click.

(That is deliberate. Making the virtual device disappear instead would drop most
games straight to a "please reconnect your controller" screen, and some of them
do not recover cleanly when it comes back.)

How long it waits is the catch: on its own, ds5bridge decides after a few
seconds that a controller which is not answering has been switched off, and
unplugs the virtual one. To have it wait longer, turn on **Keep the controller
connected after it disconnects** (see "Using it").

### Haptics need the speaker opened once

On a wired DualSense, HD haptics are audio: the game plays them into the
controller's four-channel speaker device ("Speakers (DualSense Wireless
Controller)" in the Sound control panel). Games built on Sony's own pad
library — Genshin Impact is the one that was reported — open that device
**once**, while they set the controller up, and do not try again. The first
time anything opens it after the pad connects, Windows has to wake the
virtual USB device and start its audio stream, and that takes long enough
that the game gives up and runs with no haptics at all. The second open is
quick. You could see this by hand: click **Test** on the controller's
speaker in the Sound control panel (even cancelling it straight away), then
start the game, and the haptics worked.

ds5bridge now does that click for you. A second or two after a controller is
bridged — and again every time it reconnects, because Windows builds a fresh
speaker device each time — it opens the speaker, plays under half a second of
silence and closes it. You hear and feel nothing. The tray log says
`primed the speaker endpoint 'Speakers (2- DualSense Wireless Controller)'`
when it happens.

It is on by default. To turn it off, untick **Wake the pad's speaker after
bridging** in the dashboard, or put `"audio_auto_prime": false` in your
`config.json`. A game started in the first couple of seconds after the pad
connects can still beat it; give it a moment.

---

## Commands

```
ds5bridge                      start bridging (Ctrl+C to stop)
ds5bridge --all                every connected controller, one each
ds5bridge --serial d42f4ba1485d   ...using that controller specifically
ds5bridge devices              list controllers and battery levels
ds5bridge doctor               check this machine's setup, and your settings
ds5bridge cleanup              undo a run that crashed
ds5bridge unhide               give back a pad left hidden by a crash
ds5bridge tray                 run with the tray icon
ds5bridge tray --serial <addr> ...limited to one controller, just this once
ds5bridge --version
```

Useful extras: `--status-every 5` (more frequent status lines), `--port 3242`
(if something else wants 3241), `--audio-target headphone` (route audio to the
controller's 3.5 mm jack instead of its speaker — untested),
`--hide-bluetooth` (hide the Bluetooth pad for this run; needs HidHide),
`--mic-mode voice|pad|studio` (what the mic removes, for this run; without
it the controller's setting is used and followed live), `-v` (verbose logs
when reporting a problem).

---

## Updates

The tray checks GitHub for a newer release **when it starts and once a day
after that**. The check is one small request for public release information —
nothing about you or your machine is sent, and nothing is downloaded or
installed by the check itself.

When a newer version exists you get a balloon notification and, a moment
later — by default — **a question**: a Yes/No box names the version and
reminds you that installing restarts the bridge, so every connected
controller drops out for about a minute. It is not pinned on top of whatever
you are doing: in a full-screen game it waits behind, with the taskbar
flashing, until you are ready. **Yes** downloads the new installer, verifies
it against the release's published SHA-256 checksums and runs it silently
(app only, no driver, no reboot); the tray, or the service, restarts on the
new version. **No** keeps what you have: the tray's right-click menu has a
row, **Install update x.y.z**, and the dashboard an **Install update**
button, for whenever suits you, and the question comes back the next time
ds5bridge starts (not at every check — a long session is not nagged). A
download that stalls on a slow connection is resumed where it stopped (a few
attempts, minutes apart) rather than started over, and a failed install is
tried again later without asking twice. If a download ever fails its
checksum it is deleted and nothing changes.

Prefer no question at all? Put `"update_auto_install": false` in your
`config.json` (or untick **Ask to install updates** in the dashboard): the
balloon, the menu row and the button stay, nothing installs without a click. Not interested at all? `"update_check":
false` and the tray never asks GitHub anything.
You can always update by re-running the install line — it is the same
download, and it leaves your settings alone.

(If you run from source instead of the installed app, the menu item opens the
release page rather than swapping files under your git checkout — `git pull`
is your update path.)

---

## Uninstall

**If you used the installer:** Settings → Apps → **ds5bridge** → Uninstall. A
dialog offers three boxes — *also remove usbip-win2*, *also remove HidHide*
(both ticked when the installer put them there, unticked when they were
already on the machine before it), *delete my settings too* (off) — then does
everything below. Details in [docs/installer.md](installer.md).

**Otherwise, or from a terminal:**

```powershell
irm https://raw.githubusercontent.com/Macle57/ds5-virtual-cable/main/scripts/uninstall.ps1 | iex
```

(The one-liner runs the same Settings → Apps uninstaller when it is there,
passing your switches on, so the two are one path.) Either way it quits the
tray, detaches the virtual pad, un-hides anything HidHide was hiding, removes
the app, its shortcuts and its start-with-Windows service or task — and then **removes the
two drivers too**, verifying each removal, and ends with a bold **"A RESTART
IS REQUIRED to finish removing the drivers"** followed by Windows' own
"restart now?" question. The
exception: a driver that was already on the machine before the installer put
ds5bridge there is kept (the installer remembers which was which; the script
says "kept: it was already installed before ..." and `-RemoveUsbip` /
`-RemoveHidHide` override that). Add `-KeepUsbip` and/or `-KeepHidHide` (via
the scriptblock form above) if other software uses them: DS4Windows also
uses HidHide, and usbip-win2 may be your own tool. (`usbipd` for WSL is a
different product entirely and is never touched.) It asks for administrator
rights once, for the drivers, and refuses to start while another installer
is running.

**The reboot sequence.** usbip-win2's driver cannot be unloaded while Windows
is running — it would freeze Plug and Play and blue-screen the next shutdown —
so neither uninstaller asks Windows to do it:

1. **Uninstall.** The app and HidHide go at once; usbip-win2's driver is
   disabled and its removal scheduled. "USBip" stays listed in Settings → Apps
   for now — that is expected.
2. **Reboot** (the uninstaller offers to; one reboot covers both drivers:
   HidHide's filter unloads at boot). At your next logon a one-shot task
   finishes the usbip-win2 removal (USB devices blink out and back once; its
   log is `%ProgramData%\ds5bridge\usbip-removal.txt`).
3. **Reboot again before reinstalling.** Windows keeps the two driver service
   names reserved until it boots; the installer refuses to install usbip-win2
   in between and tells you why.

Nothing reboots without asking you first. Your settings in
`%APPDATA%\ds5bridge` are kept (add `-PurgeSettings`, or tick the box, to
remove them too).

---

## Known limits

* **Not signed.** SmartScreen will warn on first run. Nothing to do about that
  without a code-signing certificate.
* **One controller at a time** per instance.
* **The headphone jack route is untested.** `--audio-target headphone` exists
  but nothing has ever been plugged in to check it.
* **Long sessions with heavy audio drain the battery fast** — see above.
* Tested on one machine, one Windows 11 build, one game. It is very likely fine
  elsewhere; it has not been *proven* fine elsewhere.

If you hit something not in the table, run with `-v`, keep the output, and
include your `ds5bridge doctor` result.
