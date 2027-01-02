# Phone Remote for Omarchy

Turn your Android phone into a remote for the computer running
[Omarchy](https://omarchy.org): media, trackpad, keyboard, clipboard, files, and
your phone's messaging notifications — all over your own Wi-Fi, with no cloud
account.

The bar widget starts a small HTTPS service on this computer and shows a pairing
QR code. The companion Android app scans it once and keeps the pairing until the
computer restarts.

- Companion app: [nixoslinuxb/omarchy-remote-android](https://github.com/nixoslinuxb/omarchy-remote-android)
- Tested on Omarchy 4.x / Quickshell on Wayland
- Everything is open source (MIT); no telemetry, no external servers
- **Türkçe:** [README.tr.md](README.tr.md)

<p align="center">
  <img src="screenshots/mirror-demo.gif" width="28%" alt="Mirror window mirroring the phone live" />
  <img src="screenshots/trackpad.jpg" width="16%" alt="Trackpad page" />
  <img src="screenshots/trackpad-keyboard.jpg" width="16%" alt="Trackpad with the phone keyboard open" />
  <img src="screenshots/shortcuts.jpg" width="16%" alt="Every Omarchy keybinding, searchable" />
  <img src="screenshots/browser-chords.jpg" width="16%" alt="Browser chords" />
  <img src="screenshots/terminal.jpg" width="16%" alt="Terminal page" />
</p>

The mirror window live on the computer (scrolling the phone's Settings, then
opening its notification shade), then the phone app: the trackpad, the trackpad
with the phone keyboard open, every Omarchy keybinding with a search box, in-app
browser chords, and the terminal page. The mirror streams the phone's screen over
the paired connection — no adb, no scrcpy.

## Features

- **Media**: play/pause, next/previous, seek, volume, mute, album art, and a
  player/tab picker. The bar widget and the phone share one service. While
  something is playing, the phone's media page can show the **live video of the
  player's window** instead of the still cover: with the media page open, the
  phone asks the computer to stream the window currently showing the selected
  player (matched by title/application against Hyprland's window list), captured
  with `gpu-screen-recorder` and remuxed by ffmpeg into H.264 + AAC for the
  phone's hardware decoder. **Nothing is captured without this computer's
  user allowing it**: a phone's request appears as an overlay card on the
  screen (it stays visible above fullscreen games and videos, where the bar
  panel is hidden) and in the bar panel, naming the phone and the video; only
  **Allow** starts
  the capture (or `omarchy-remote live-allow --device <phone>` from a terminal).
  Each subscriber is approved separately, and the approval is tied to the
  window it named — if the video changed by the time the user answers, the
  phone has to ask again. **The capture stays bound to that window**: delivery
  is gated on the compositor still showing only the approved window in the
  captured region. Hyprland's event socket pauses delivery the moment anything
  changes on the desktop (workspace switch, focus, move, fullscreen, open or
  close); the verifier then checks that the session is unlocked, that the
  approved window is still mapped, on the active workspace, with no other
  window stacked above it over its region, and with no visible layer-shell
  surface in a top or overlay layer (notification, bar popup, ...) drawn above
  the window there. The session-lock state comes from a fresh monitor query
  (Hyprland reports an active lock as `LOCK` in `solitaryBlockedBy`, the same
  evidence `omarchy-hyprland-session-locked` uses; Hyprland 0.57 sends that
  field as `null` while a fullscreen window is solitary, which is read as "no
  blockers" just like omarchy's own script, so going fullscreen keeps the
  stream rather than pausing it; a locked or unreadable state
  pauses and drops queued frames, and approval/resume needs fresh unlocked
  evidence).
  If the window is still visible (a fullscreen toggle, a move or a resize) the
  capture restarts at that same window's new region and the phones resume with
  a fresh stream; if it is hidden, covered or on another workspace the capture
  is stopped so nothing unrelated is encoded or sent, and it resumes when the
  window is visible again. Layer evidence is fail-closed: a nonzero exit,
  empty output, invalid JSON, a missing or malformed entry for the capture
  monitor, or a malformed surface keeps the capture paused. The phone shows
  "Live view paused" meanwhile. Application audio is only included while the approved window is
  the application's only visible window. **Several phones
  can watch at the same time**: the window is captured once and fanned out to
  each approved phone through its own queues, with SPS/PPS repeated before
  every keyframe so a phone joining late starts within one keyframe interval.
  Leaving the media page or backgrounding the app removes that phone; the
  capture stops when the last one leaves. If nothing is playing, the approval
  is denied or expires, or the player window is not visible on screen the phone
  keeps showing the artwork.
- **Mirror**: shows the phone's screen in its own window and drives it with this
  computer's mouse and keyboard — click to tap, hold to **long press**, drag to
  swipe, type to type. No USB, no adb and no scrcpy: the phone captures its own
  screen with its hardware H.265 encoder, sends it over the same paired TLS
  connection, and applies the computer's input through its accessibility
  service. The window decodes on the GPU when ffmpeg has one (cuda or vaapi).
  Inside the window: **audio** plays with the picture (Android 10+, when the app
  allows capture); the round button or **Ctrl+R** **records** to
  `~/Videos/Phone Mirror/` as one MP4 with video and audio; the ⇄ button
  switches between the phone's **screen** and its **camera**; **Screen off** (or
  **Ctrl+O**) turns the phone's display panel off while the mirror keeps
  running, like scrcpy's turn-screen-off; **dropping files** on the window
  queues them for the phone through the same outbox the Nautilus item uses.
  Right click is **Back** and middle click is **Home**; the keyboard also sends
  arrow keys, Tab, Delete, Home/End, Page Up/Down, and Ctrl+C/X/V/A (copy, cut,
  paste, select all) to the focused text field, with Shift extending a
  selection. A double tap is two quick taps and the phone recognizes it itself.
  While a mirror is open the **clipboard syncs both ways** (clips marked
  sensitive are skipped; `OMARCHY_MIRROR_CLIPBOARD=0` turns it off).
- **Mirror latency**: the stream is tuned for the shortest path — TCP_NODELAY
  on the service, a short server-side queue (12 chunks, well under 100 ms)
  that back-pressures the phone instead of buffering seconds, ~16 KiB upload
  batches, an encoder chosen for its low-latency feature with realtime/operating
  rate hints and no B-frames, and a bounded phone-side queue that **never blocks
  the encoder**: when the link falls behind it drops the backlog, asks the
  encoder for a keyframe and resumes from that IDR (P-frames after a gap are
  discarded rather than freezing the picture). The viewer requests a keyframe
  on connect and after decoder errors, keeps only the newest decoded frame, and
  draws on the compositor's frame clock (vsync) instead of a polling timer. A
  small HUD in the corner shows the displayed frame rate and the measured
  input-to-picture latency; runs of typed characters and relative mouse moves
  are coalesced into one event so neither waits for a round trip per key or
  pointer motion.
- **Mirror adaptive quality and codec**: the requested fps/bitrate is a
  ceiling. When the link cannot keep up (the phone-side frame queue overflows
  three times inside 10 s) the phone steps down by a third, rebuilds its
  encoder and restarts the stream header with the lower rate; after 30 s of
  calm it steps back up. `omarchy-mirror --codec auto|hevc|h264|av1` picks the
  video codec (auto prefers HEVC, then AV1, then H.264, hardware first).
- **Mirror fast input (optional, needs adb)**: accessibility input is absolute
  taps and a limited keyboard. With the **Fast** button in the mirror window
  (or `omarchy-mirror --fast-input`) the computer starts a tiny helper on the
  phone over adb — `tools/UhidServer.java`, compiled on this computer with
  `javac` and the Android SDK `d8` into a cached dex (no prebuilt binary is
  shipped, so the code that runs on the phone is the reviewed source in this
  repository), run as the shell user — which
  creates a **virtual HID mouse and keyboard** through `/dev/uhid` and listens
  on the phone's loopback with a one-time token. The phone app connects to it
  and then the mirror window sends **relative mouse motion, all five buttons,
  hover, wheel and real HID key codes** (modifiers, key repeat, shortcuts,
  games) instead of screen-fraction taps; the cursor is warped back to the
  window centre at the border so long moves keep going. This needs **wireless
  debugging** (or USB adb) and the phone matched by model in `adb devices -l`
  (`OMARCHY_ADB_SERIAL` overrides); without adb the button reports why and the
  accessibility path stays in use. Building the dex needs a JDK (`javac`) and an
  Android SDK (`platforms/android-*/android.jar` + `build-tools/*/d8`, found
  via `ANDROID_HOME`, `~/sdk`, …); without them the button says so. The helper
  is stopped when fast input is turned off or the mirror ends, and only runs
  while the mirror is open.
- **Mirror camera flip**: in camera mode the **Flip** button (or
  `omarchy-mirror --flip`) switches between the back and front camera; the new
  header carries the front camera's rotation and mirroring. The video decoder
  uses default probing (a tiny probesize with the CUDA decoder made a stream
  starting on a fresh keyframe — the front camera right after a flip — decode
  one frame and stall), and the server hands a chunk that arrives while a
  stream is being replaced back to the queue instead of writing it into the
  dying connection, so the new decoder always joins on its keyframe.
- **Mirror latency measurement**: `omarchy-mirror --bench SECONDS` asks the
  mirror window over its local control socket to send harmless probe events
  every 250 ms and samples the measured input-to-picture latency (HUD, written
  to `$XDG_RUNTIME_DIR/omarchy-remote/mirror-metrics.json`), printing median,
  average, p95 and minimum; `omarchy-mirror --stats` prints the current state,
  codec, fps and latency.
- **Shortcuts and typing**: the phone lists every Omarchy binding and runs it
  on this computer, and can also send in-app chords such as Ctrl+W or Ctrl+Tab
  to the focused window with `wtype`.
- **Trackpad**: the phone moves this computer's pointer one-to-one and sends
  left / middle / right clicks. Holding one finger on the pad and dragging a
  second one up or down scrolls, through a virtual mouse wheel.
- **Notification relay**: the phone's messaging notifications appear as cards at
  the top right, with **Reply** and **Mark read** only when that notification
  really exposes the matching action. Calendar reminders and other
  non-conversation cards show no buttons. The bell icon silences the relay.
- **Clipboard, both ways**: paste into this computer's Wayland clipboard, and
  publish this computer's clipboard for the phone. The paste icon turns into a
  check mark once the hand-off succeeded, and returns to its normal state the
  next time the panel is opened.
- **Files and folders**: phone uploads land in `~/Documents/omarchy-remote/`;
  chosen folders (several at once) keep their folder tree below it. The
  optional Folio submenu **Share → Send to Phone → <phone>**, the Nautilus
  item or `omarchy-remote send` queue files **or whole folders** for the phone
  you pick; the phone saves them under `Downloads/OmarchyRemote/` with the
  same folder structure. No size limit in either direction. The tray reports
  both ends of the transfer: a toast when files are queued, and **File
  delivered to phone** when the phone acknowledges that it wrote the file to
  its storage. The phone shows a matching Android notification, so a finished
  transfer is still visible when the app is in the background.
- **Multi-phone**: each phone gets its own token when it pairs, so several
  phones can be paired at once and each one only sees its own clipboard, file
  queue and notification cards. The bar lists who is paired and who is online.
  A device id alone is never enough to read or replace another phone's token:
  a presented token identifies its own device, whoever's id was claimed, and a
  request without one gets a fresh id of its own. A phone that drops back to the
  QR screen and scans again therefore keeps its identity instead of appearing as
  a duplicate.
- **Sharing between phones**: from a phone you can hand your clipboard, files
  or folders to another paired phone. When more than one phone is online,
  **Send clipboard**, **Send files** and **Send folders** ask which device the
  share goes to — the computer itself or one of the connected phones. Two
  paths exist: the computer can relay the share, or the sender can tap the
  bolt on a phone's row to send **directly** to that phone (P2P) once both
  phones have the listener up; the computer only introduces them (address,
  certificate pin and a single-use token) and never carries the bytes. The
  token is consumed atomically on verification, both phones must still be
  paired at that moment, and unpairing either phone drops its endpoint and
  every outstanding introduction that names it. Shared
  clipboard text is an **offer**: the target phone shows who sent it and only
  writes it to its clipboard when accepted, so a paired sender cannot replace
  someone's clipboard silently. A shared file waits in the target's outbox
  (relay) or streams straight into its `Downloads/OmarchyRemote/` (direct).
  Relayed phone-to-phone transfers are bounded (at most 1 GiB per file,
  2 GiB / 200 files queued per recipient), while files the computer itself
  sends stay unlimited. A phone only ever sees its own clipboard, file queue
  and notification cards.
- **Phones as mounted folders**: every paired phone also appears under
  **Phones** in Folio's sidebar (and in the file manager as `~/Phones/<phone>`).
  Opening one mounts the phone's shared storage read-only over FUSE
  (`omarchy-phone-fuse`, started by `omarchy-remote phone-mount --device
  <phone>`, or the plugin's `open` command), so its folders can be browsed,
  previewed and copied to the computer like any mounted drive — a file or a
  whole folder tree with `cp -r`, drag-and-drop or Folio's own copy. Copying a
  file or folder **from the computer into the phone folder you are viewing**
  works too: paste/drop it in Folio or `cp` it onto the mount and it lands in
  that folder on the phone (the phone writes to a hidden temporary file and
  moves it into place, so an interrupted copy never leaves a half file).
  Deleting, renaming and creating folders on the mount act on the phone's
  storage. The mount talks to the phone's TLS listener over the pinned
  certificate and unmounts when the phone is unpaired, the service stops, or
  the session ends. Folders Android reserves (`Android/data`, …) show as
  permission denied and cannot be written. Needs `fuse3` (already present on
  Omarchy).
- **Phone files**: each online phone's row in the bar has a **files** button
  (and `omarchy-remote files --device <phone>` does the same from a terminal).
  It opens a window that browses the phone's shared storage — folders and files
  with size and date — and copies what you pick to this computer under
  `~/Downloads/Phone Files/<phone>/` keeping the same folder path. A single
  file or a whole folder can be saved with one click, or tick several rows and
  **Save selected**; the destination can be changed with **Change…**. The
  phone's `DCIM`, `Download`, `Documents` and other shared folders appear at
  the top level; hidden names are skipped and a folder list is capped at 2000
  entries (long folder copies stop after 20000 folders). The
  browse traffic goes straight to the phone's own TLS listener, pinned to the
  certificate this computer issued; the desktop app gets a short-lived browse
  token that only the local client can request and that is revoked when the
  phone is unpaired. The window's header has two more buttons: **copy files
  here** and **copy a folder here**, which copy from this computer into the
  phone folder currently shown. On the phone, sharing files needs Android's
  **all files access** grant, turned on from the app's **Share phone files**
  card; until then the phone refuses with a permission error and shows a
  notification. Only the paired computer can use the file endpoints (phone to
  phone sharing keeps to its clipboard and Downloads delivery routes).
- **Battery and finding the phone**: the bar shows each online phone's battery
  (with a charging mark) and has a **ring** button per phone; `omarchy-remote
  ring --device <phone>` does the same from a terminal. The phone rings and
  vibrates for up to a minute, with a Stop action in its notification.
- **Game second screen**: when a fullscreen game starts (Steam, Epic/Heroic,
  native games — any fullscreen window on the active workspace except browsers,
  video players, terminals and launchers), the phone switches to a second
  screen by itself: live **FPS**, **CPU / GPU / RAM / disk** usage with
  temperatures (hwmon + `nvidia-smi`), and the computer's volume slider whose
  icons mute on long-press. `GET /api/state` exposes the running game and
  `GET /api/game` the live stats. FPS is read from **rusthud**'s shared frame
  ring (`fps-<pid>.bin` under `$XDG_RUNTIME_DIR/rusthud`, or
  `~/.cache/rusthud` for games in containers that do not share `/run/user` like
  Steam Linux Runtime / umu). rusthud is a small Rust game overlay: its Vulkan
  implicit layer (`~/.local/share/rusthud/libvulkan_rusthud.so`, manifest
  `rusthud.x86_64.json` / `rusthud.x86.json` for 32-bit, also
  `/usr/share/vulkan/implicit_layer.d`) and OpenGL shim
  (`librusthud_gl.so`, loaded by `rusthud run` or `LD_PRELOAD`) count presents
  in the game's own process. The FPS setup is
  **opt-in**: `omarchy-remote fps on` turns it on (stored in
  `~/.local/state/omarchy-remote/settings.json`) and the service then writes a
  marked block to `~/.config/hypr/autostart.lua` (atomically, via a temporary
  file), `~/.config/environment.d/90-omarchy-remote-fps.conf` and exports
  `RUSTHUD=1` to the running session (`systemctl --user set-environment`).
  `omarchy-remote fps off` (or removing rusthud) removes exactly those
  markers again, so nothing enables rusthud behind your back. The hidden
  per-user MangoHud logger an earlier version of this plugin installed is
  cleaned up by removing only files that carry this plugin's own marker; a
  user's own MangoHud install, its `~/.local/share/MangoHud` data directory
  and any system MangoHud package are left alone. Vulkan games (including every Steam/Proton
  title) then need no launch option; OpenGL-only games are started with
  `rusthud run -- %command%` (or `RUSTHUD=1 LD_PRELOAD=~/.local/share/rusthud/librusthud_gl.so`).
  Without the opt-in the FPS card still works for a game you start yourself
  with `rusthud %command%` or `RUSTHUD=1`; only the session-wide setup waits
  for `omarchy-remote fps on`.
  Only the frame ring of the game window's own process tree is read, so a
  browser or video player cannot be reported as the game. Without rusthud the
  FPS card shows `—`.
- **Bar widgets on the phone**: the phone's **Bar** page (the grid button on
  the remote page) shows the widgets sitting on this computer's Omarchy bar in
  bar order — Weather, System stats, World clocks, Clock, Workspaces, Audio,
  Network, Bluetooth, Power, Monitors, Keyboard layout and Updates — each as a
  native, animated, SVG-iconed page backed by `GET /api/bar` (list with a live
  summary), `GET /api/bar/<id>` (widget detail) and `POST /api/bar/<id>/action`
  (switch workspace, change volume, Bluetooth connect/disconnect and radio,
  wired/wireless connection choice, Wi-Fi join, default audio output, start
  the Omarchy update). The layout and settings come from
  `~/.config/omarchy/shell.json`; only widgets this plugin understands are
  listed. Nothing on the computer's screen is streamed: the phone draws its
  own pages from JSON. Inside the pages: **Workspaces** switches the computer
  (numbered tabs 1, 2, 3 …, previous/next; the page also lists the open
  windows with their app icons and lets one be dragged onto a workspace
  number to move the window there via `POST /api/bar/omarchy.workspaces/action`
  `{"action":"move","address":…,"workspace":N}`, icons from
  `GET /api/bar/omarchy.workspaces/icon?class=…`), **Audio** lists the output devices and lets you
  choose the default sink, **Bluetooth** toggles the radio and
  connects/disconnects paired devices, **Network** shows download/upload rates
  and the ping to the gateway, the saved wired/wireless connections (tap to
  activate), connected devices and nearby Wi-Fi networks (tap to join, with a
  password field for secured ones; the password travels to NetworkManager over
  D-Bus, never in a process argument list), and **Updates** starts `omarchy-update` in
  a floating terminal on the computer or re-checks. **Monitors** sets the
  brightness, scale, refresh rate and the desktop text size (shell, GTK apps
  and terminals) through Omarchy's own tools (`omarchy-brightness-display`,
  `omarchy-hyprland-monitor-scaling`, `omarchy-hyprland-monitor-resolution`,
  `omarchy-display-text-size`). **Agents** shows the AI agent usage Omarchy
  collects (`~/.local/state/omarchy/agents/usage`: ready agents, today's
  prompts and tokens, rate-limit bars with reset times, top models).
  **Apps** lists the desktop entries in `~/.local/share/applications` and
  `/usr/share/applications` with their own icons (`GET
  /api/bar/omarchy.menu/icon?id=<app>` resolves the entry's `Icon=` in the
  icon themes, rasterising SVG via `rsvg-convert` when available) and opens
  one on the computer with `gtk-launch`;
  **Indicators** and **Tray** are read-only status pages (state files under
  `~/.local/state/omarchy/indicators`, StatusNotifier items on the session
  bus); **Shure MV7+** shows `omarchy-audio-mv7plus --json` when the
  microphone is connected. Further controls: power-profile chips
  (`omarchy-powerprofiles-set`), monitor rotation
  (`omarchy-hyprland-monitor-rotate`), Bluetooth scan/pair/forget
  (`omarchy-bluetooth`), Weather °C/°F (`unit`, written through the Omarchy
  shell's own settings mutator over `omarchy-shell shell setBarWidget` so a
  concurrent shell edit to `shell.json` is never overwritten) and location
  (`omarchy-weather-location --set/--clear`), input devices
  (`pactl set-default-source`) and the top processes in System. The Weather page fetches
  forecasts through this computer only after the local opt-in
  `omarchy-remote weather on` (off by default) and only while the Weather
  widget is on the bar; the reply is read with a byte cap and a total
  deadline enforced over the whole request (a timer shuts the socket down so a
  hanging read is interrupted at the budget). Icon replies are read from one
  descriptor with a 512 KiB cap and must be real image data (PNG/SVG/XPM),
  resolved inside the icon directories only. Wi-Fi profile activation checks
  `nmcli`'s exit status and confirms the connection became active. The FPS setup edits `autostart.lua` atomically through exclusive
  temporary files and follows a symlinked file to its target, so a
  dotfile-managed configuration stays linked.
- **OBS Studio control**: the OBS icon in the remote header opens a native
  **OBS Studio** page backed by OBS's own `obs-websocket` v5 server on
  `127.0.0.1:4455` (loopback only; the password is read from OBS's
  `obs-websocket/config.json`, with an optional `obs` override in the plugin
  settings). OBS control is **opt-in**: run `omarchy-remote obs on` on this
  computer (turns the WebSocket server on in OBS's config, creating a password
  if it has none — restart OBS to pick it up) and grant the phone
  `omarchy-remote perms <phone> allow obs_control` (off by default). The page
  shows live/recording badges with elapsed time (and paused state), start/stop
  stream and recording (stopping asks for confirmation on the phone and the
  computer refuses an unconfirmed stop), pause recording, virtual camera,
  replay buffer save/start, studio mode with program/preview scenes and
  transition trigger, scene switching (long-press previews in studio mode),
  source visibility in the current program scene, the screen capture's cursor
  toggle and a **picker** button. `omarchy-remote obs on` points
  xdg-desktop-portal-hyprland's source picker at `omarchy-obs-picker` (in this
  plugin directory): the picker asks the phone, so the OBS page shows a native
  **Choose what to capture** panel with the computer's screens, open windows and
  workspaces; the chosen screen or window becomes the capture source right away,
  and **Region on computer** hands that one request to the computer's GTK picker.
  The phone panel appears only while the OBS page is polling, and falls back to
  the computer picker if no phone answers. Picking a source restarts OBS (it is
  refused while streaming or recording) so no stale portal session blocks the
  picker, and the saved restore token is cleared so OBS asks again. Audio input
  mute and volume, scene transitions and duration, and OBS FPS/CPU/skipped-frame stats. While a
  game is running the second screen shows a **LIVE/REC** chip with elapsed
  time that opens the same page. If OBS is not running, its WebSocket server is
  disabled, or the phone lacks `obs_control`, the page explains what to do.
  `omarchy-remote obs status` prints the live state from a terminal.
- **Lock and presentation**: the phone's **present** button (the screen icon in
  the action row) opens a page with **Lock computer** (locks this session the
  way Omarchy does: `omarchy-system-lock`, falling back to `loginctl
  lock-session` / `hyprlock`), **presentation mode**, **previous / next slide**
  (Right / Left keys sent to the focused window with `wtype`), **black screen**
  and a **laser pointer**. In presentation mode the shell draws a black
  overlay or a red dot that follows the mouse on the computer
  (`PresentOverlay.qml`, overlay layer, input-transparent); the phone only
  toggles it via `POST /api/present`.
- **Desktop notifications and calls on the phone**: notifications shown on this
  computer (the shell's notification history: `live.json` while visible and
  `history.json` afterwards, respecting Do Not Disturb and the bell mute) are
  forwarded to paired phones and listed under **COMPUTER** on the remote page,
  where each card can be dismissed. The service's own notifications are never
  echoed back. An incoming call on the phone is forwarded as a call card with
  the phone's own **Answer / Decline** buttons (taken from the call
  notification's actions), so a call can be answered or rejected from the
  computer's bar; other phone notifications keep the message-only filter.
- **Instant game clips and FPS history**: while a fullscreen game runs and
  `gpu-screen-recorder` is installed, the service keeps a 30-second replay
  buffer (RAM) and the second screen shows a **clip** button that saves it to
  `~/Videos/Game Clips/` (`POST /api/game/clip`). The FPS card also draws a
  rolling ~90-second FPS graph from the samples returned by `GET /api/game`
  (`history`). The clip starts with the game and stops when it ends.
- **Screenshots from the phone**: the phone's screenshot button (on the remote
  page and on the game second screen) calls `POST /api/screenshot`: the service
  captures this computer's screen with `grim` (whole desktop, falling back to
  `gpu-screen-recorder`'s monitor screenshot), saves it to
  `~/Pictures/Screenshots/Screenshot_YYYY-MM-DD_HH-MM-SS.png`
  (`$XDG_PICTURES_DIR` respected; the folder is 0700 and the PNG 0600,
  owner-only, because it is a picture of the whole desktop), and queues the
  same PNG for the phone that asked, so it arrives in `Downloads/OmarchyRemote/`
  with the usual "File received" notification. The phone shows "Screenshot saved: …" in its notice
  bar (the game second screen shows it at the bottom).
- **Resumable transfers**: a file queued for a phone downloads into a hidden
  pending entry in `Downloads/OmarchyRemote/` and resumes from the byte it
  reached (`Range: bytes=<offset>-` on `/api/outbox`) after a dropped
  connection, retrying with a growing delay while the file is still queued;
  the phone shows a "paused — retrying" notification with the percentage saved
  and only reveals the file once it is complete. In the **Phone Files** window
  the Pause / Resume button pauses the current copy (downloads resume with
  `Range`, uploads pause between files and retry a failed file), and the phone
  serves `Range` on `/p2p/fs/get` for that. Downloads are bounded: the bytes
  written to a `.part` file may never exceed the size the phone's listing
  promised (cumulatively across resumes) or the free space on this computer
  minus a 512 MiB reserve; a phone that sends more than it listed, or a
  transfer that would fill the disk, is aborted and the partial file removed.
- **Choosing a phone**: with one phone, *Send to phone*, the paste icon and the
  mirror icon act immediately. With several, Nautilus shows a device submenu,
  the paste icon opens a short list under the panel, and the mirror icon asks
  which phone to mirror — one session belongs to one phone for its whole life,
  so a second phone can neither join another phone's stream nor watch it.
- **Pairing**: the QR code carries a one-time pairing key (never an API token),
  and each phone trades it for a token of its own. The key is regenerated on
  every start, so only a fresh QR can enrol a new phone — a phone that is
  already paired keeps working across restarts. The phone pins the service
  certificate by SHA-256.

## Requirements

- Omarchy on Wayland (`/usr/share/omarchy` and `WAYLAND_DISPLAY` are required;
  the service refuses to start otherwise)
- `python3` with `python-gobject` (already present on Omarchy)
- `openssl`, `qrencode`, `wl-clipboard`, PipeWire (`wpctl`)
- `fuse3` (`fusermount3`, `libfuse3`) for mounted phone folders
- `ffmpeg` for **Mirror**. It decodes the phone's H.265 (HEVC) stream and uses
  the GPU where ffmpeg can: `cuda` (NVIDIA), `vaapi` (AMD/Intel) or, failing
  both, the CPU. Check with `ffmpeg -hwaccels`.
- Optional: `nautilus-python` for **Send to phone**
- The Android app on a phone running Android 16 (API 36)
- Both devices on the same network

## Install

```bash
omarchy plugin add https://github.com/nixoslinuxb/omarchy-remote-plugin.git --yes
omarchy plugin enable yhcramo.remote --section right
```

1. Click the new bar icon, then **Start** (play icon). A QR code appears.
2. Install the companion app and scan that QR code. Once the phone connects the
   panel shows status instead of the code; the small QR button brings it back
   when pairing another device.
3. Open port **8765/tcp** for your LAN, or the phone will pair but every request
   will fail. With `ufw`, replacing the subnet with yours:

   ```bash
   sudo ufw allow from 192.168.1.0/24 to any port 8765 proto tcp
   ```

The plugin directory contains the service itself, so nothing is copied into
`~/.local/bin`.

### Optional: Send to phone

**Folio** (Omarchy's file manager):

```bash
./folio-install.sh
```

It installs a Folio plugin under `~/.local/share/folio/plugins/omarchy-remote/`
that lists the paired phones as items. Select files, then **Share → Send to
Phone → <phone>**; the phone downloads them on its next poll. With several
phones the submenu is the choice, so nothing is sent to a phone you weren't
looking at. Reload plugins with F5 in Folio.

**Nautilus**, if you use it instead:

```bash
./install.sh
nautilus -q
```

`install.sh` copies `nautilus/send-to-phone.py` into
`~/.local/share/nautilus-python/extensions/`. Right-click one or more files and
choose **Send to phone**; with several phones that is a submenu as well.

**Command line**, for anything else (a script, a launcher, a keybind):

```bash
omarchy-remote send --device M2101K6G file.pdf   # by name or device id
omarchy-remote send file.pdf                     # asks which phone
```

Without `--device` and with more than one phone paired, it opens Omarchy's
menu so you pick there.

## Stop, restart, and removal

- **Stop / start**: the two icon buttons in the popup. Stopping also stops the
  pointer daemon and clears queued cards.
- **Removal**:

  ```bash
  omarchy plugin remove yhcramo.remote
  rm -rf ~/.local/state/omarchy-remote        # outbox and mirror address
  rm -f ~/.local/share/nautilus-python/extensions/send-to-phone.py
  rm -rf ~/.local/share/folio/plugins/omarchy-remote
  sudo ufw delete allow from 192.168.1.0/24 to any port 8765 proto tcp
  ```

  Game FPS setup can be removed by hand as well: delete the marked
  `-- >>> omarchy-remote fps` block in `~/.config/hypr/autostart.lua`, remove
  `~/.config/environment.d/90-omarchy-remote-fps.conf`, run
  `systemctl --user unset-environment RUSTHUD` (and `systemctl --user
  daemon-reload`), and remove the rusthud files if you do not want it any more
  (`~/.local/share/rusthud`, `~/.local/share/vulkan/implicit_layer.d/rusthud.*.json`,
  `~/.local/bin/rusthud`). The plugin also removes the hidden MangoHud wrapper,
  layer manifest and `~/.local/state/omarchy-remote/mangohud` logs that an
  earlier version installed; it never removes a system MangoHud package.

  The plugin never edits your shell or Omarchy configuration. Apart from the
  marked env block and env file above, the files it creates are the runtime
  directory under `$XDG_RUNTIME_DIR` (tmpfs, removed at logout), the state
  directory under `$XDG_STATE_HOME` (outbox, mirror address, TLS identity), the
  FUSE mount directory under `~/Phones`, and uploaded files in
  `~/Documents/omarchy-remote/`.

## Security and permissions

- The service binds **only the LAN address**, not every interface, and serves
  HTTPS with a self-signed certificate generated once and kept in the state
  directory (like an SSH host key). Paired phones pin its SHA-256 fingerprint,
  so service restarts and reboots keep them paired; the pairing key that
  enrols a new phone still rotates on every start.
- Pairing uses a one-time key inside the QR code, regenerated on every start, so
  only a fresh QR can enrol a new phone. The key is traded for a **per-device
  token**; that token survives restarts, so phones stay paired.
- All API calls need the token in an `X-Token` header. The token is never accepted
  from the query string, so it cannot leak into logs. Every endpoint that reads
  or writes one phone's data is scoped to that token's device; the bar's own
  client is a separate local device and cannot be unpaired by a phone.
- A mirrored screen belongs to the phone it was opened for: video and audio
  uploads are refused from any other device, and only the viewer on this
  computer can read the stream or inject input.
- The phone pins the certificate fingerprint from the QR code; a wrong pin fails
  during the TLS handshake.
- **Clipboard while mirroring**: with a mirror open, the phone's accessibility
  service shares clipboard changes with the mirror window and the window sends
  computer clipboard changes to the phone. Clips flagged sensitive (passwords,
  OTPs) are not mirrored. Set `OMARCHY_MIRROR_CLIPBOARD=0` to disable clipboard
  sync entirely.
- **Notification access** is granted to the companion app on the phone, not to
  this plugin. Only message-like notifications (or the SMS app's own cards) are
  forwarded; OTPs, bank alerts, and other app notifications are not.
- **Reply / Mark read** use the notification's own remote-input and
  mark-as-read actions. The service refuses an action the notification did not
  advertise.
- The pointer daemon writes to `/dev/uinput`, which is what makes real clicks and
  drags possible. It is stopped with the service.
- **Per-phone permissions**: the actions that can run commands or change the
  system are separate capabilities stored per phone in `devices.json`. They are
  **off by default** for every phone and granted on the computer with
  `omarchy-remote perms <phone> allow <permission>` (and `deny` to take it
  back; `omarchy-remote perms` lists every phone and capability):
  - `terminal` — the phone's terminal page may open a terminal on this computer
    and run a command you type (`POST /api/terminal`);
  - `system_update` — the Updates page may start `omarchy-update` on this
    computer;
  - `bluetooth_forget` — the Bluetooth page may remove a paired device from
    this computer (connect/disconnect and scanning stay available);
  - `apps_launch` — the Apps page may open an application from this computer's
    launcher (allowed by default, can be denied);
  - `obs_control` — the OBS page may control OBS Studio through obs-websocket
    (switch scenes, toggle sources, mute/change volume, start/stop stream and
    recording; off by default).
  The phone sees its own capabilities in `/api/state`; a refused action answers
  HTTP 403 `permission required: <name>` and the phone shows a notice instead
  of doing it. Only the computer's own bar client can change permissions
  (`POST /api/device/permissions`), so a paired phone cannot widen its own.
- **Confirmation on the phone**: removing the pairing, starting a system
  update, forgetting a Bluetooth device, and stopping an OBS stream or
  recording each ask "are you sure?" on the phone before anything happens on
  the computer.
- **Threat model, in short**: this plugin gives a paired phone the same trust
  as someone at the keyboard for control (pointer, keyboard, media, clipboard,
  notifications, files, mirroring, presentation) and an explicit, revocable
  capability for the actions above. The pairing key only lives in the QR code
  and rotates on every start; each phone holds its own token; the certificate
  is pinned, so another machine on the LAN cannot pretend to be the computer
  (and a changed certificate shows "scan the QR again" instead of silently
  re-trusting). A phone that loses its token or is unpaired stops working at
  once and its P2P grants, outbox, clipboard queue and notifications are
  dropped. A stolen paired phone can still do anything its capabilities allow
  until you unpair it from the bar — unpair phones you no longer have.

## Development tests

The service helpers have unit tests under `tests/` (standard library
`unittest`, plus PyGObject which the service imports), including an
in-process HTTP integration suite that drives the real request handler on a
local port: authentication, the 403 permission gates and immediate revocation,
pairing key exchange and attempt rate limiting, bad JSON, oversized bodies and
closed unauthenticated connections. Run them with the
system Python:

```bash
python3 -m unittest discover -s tests -v
```

GitHub Actions runs the same tests (`.github/workflows/ci.yml`).

Plugins run unsandboxed in the Omarchy shell. Read the code before enabling any
third-party plugin, including this one.

## How it works

| Piece | Role |
|---|---|
| `BarWidget.qml` | Bar icon, popup, QR, start/stop, clipboard/mute/mirror actions |
| `NotifyOverlay.qml` | Message cards and the inline reply box |
| `omarchy-remote` | HTTPS service, MPRIS/PipeWire bridge, uploads, outbox |
| `omarchy-remote-pointer` | `/dev/uinput` buttons and Hyprland cursor warping |
| `omarchy-mirror` | Opens, closes or inspects the mirror window |
| `omarchy-mirror-view` | Mirror window: decodes the phone stream, sends input back |
| `nautilus/send-to-phone.py` | Nautilus context-menu item that fills the outbox |

Runtime state lives in `$XDG_RUNTIME_DIR/omarchy-remote/` (`state.json`,
`token`, `cert.pem`, `service.log`, notification files). The log rotates at
2 MB.

## License

MIT — see [LICENSE](LICENSE).
