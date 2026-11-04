# OldPhoneDeck: current state of features

Map of what exists today, as the base for planning. Each feature lists what it does, how it works, and the limits found. References are `file:line` in `Sources/oldphonedeck/`. Snapshot: 2026-11-04.

Method: the output format of [REA (Reverse Engineer Anything)](https://github.com/morluto/rea), which separates evidence types and backs every conclusion with its source. The REA tool itself was not used. It targets software without source, and the full source here was read line by line.

**Evidence types:**

- **Observed:** seen live on this Mac on 2026-11-04.
- **Code:** read from the source; behaviour follows directly from the cited lines.
- **Inferred:** a conclusion drawn from the code that was not run. Each is marked *(inferred)*.

**Observed live:** the app started from `~/Applications/OldPhoneDeck.app`. `/` served the page (45 KB). `/info` and HTTPS `:8047` returned 200. `/stats` returned the MacBook battery, network history and the current Spotify track. The menu bar menu listed every item, and **Copy Phone Link** copied the deck link. Everything else below is **Code** unless marked.

## Architecture in one paragraph

One Swift process (`main.swift`) with no dependencies. It serves one ES5 page (`web/index.html`) over plain HTTP on `:8045` and HTTPS on `:8047`, and takes camera and mic from the phone over a secure WebSocket on `:8048`. The phone polls `/stats` every 2 s and posts actions. Every route except `/` and the certificate profile needs the token `?k=` (`main.swift:93`). The HTTP server is hand-written on `Network.framework`. It handles one request per connection and closes the socket after each response (`HTTPServer.swift`).

## Feature inventory

### 1. Menu bar app (new)

- **Does:** runs as `OldPhoneDeck.app` with a menu bar icon and no Dock icon (`LSUIElement`). The menu copies the phone link, secure link, profile link and OBS link. It also opens `~/.oldphonedeck`, toggles **Open at Login** (`SMAppService`) and quits (`StatusMenu.swift`).
- **Build:** `scripts/build-app.sh` builds the binary, copies it and `web/` into the bundle, ad-hoc signs it, and installs it in `~/Applications`.
- **Startup errors** show an alert instead of failing silently. An example is "Port 8045 is in use" (`StatusMenu.swift` `fail`, `HTTPServer.swift`).
- **Limits:**
  - The ad-hoc signature means macOS may ask again for Accessibility and Automation after each rebuild.
  - The app has no icon of its own, so Finder shows the generic one.
  - The menu does not show whether a phone is connected.

### 2. App keys (7 slots)

- **Does:** tap a key and the app opens on the Mac. Hold a key to open the editor. The editor lists every `.app` in `/Applications`, `/Applications/Utilities`, `/System/Applications(/Utilities)` and `~/Applications` (`Control.swift:17`).
- **Storage:** `~/.oldphonedeck/launcher.json`, on the Mac, so Safari and the home-screen web app share one list (`Control.swift:72`).
- **Safety:** you can only launch or render paths that are in the scanned list (`Apps.isKnown`).
- **Limits:**
  - The slot count is fixed at 7 (`APP_SLOTS`, `index.html:262`). Keys can only open apps. They cannot run Shortcuts, scripts, URLs or keystrokes.
  - To reorder keys you tap ▲, one step at a time. There is no drag.
  - `isKnown` scans all five folders again on every `/icon` and `/launch` request. Rendering the editor sends one `/icon` request per installed app.
  - Apps in nested folders (for example `/Applications/Adobe X/…app`) are not found.

### 3. Take note → new Claude chat

- **Does:** opens a sheet on the phone. On a modern iPhone over HTTPS, Web Speech listens at once and the chat starts when you stop talking. On an old iPhone, the text field gets focus for keyboard dictation (`index.html:484`).
- **Mac side:** opens `claude://claude.ai/new?q=Note: <text>`. After a **fixed 2 s delay** it presses Return, but only if Claude is the frontmost app (`Control.swift:102`).
- **Hold the key:** this focuses Claude without sending text.
- **Limits:**
  - If Claude takes more than 2 s to load (cold start), the note is left unsent *(inferred)*.
  - The `Note: ` prefix and auto-send are hard-coded. The user cannot pick plain text or edit before sending.
  - Return needs Accessibility. The app asks for it at every launch until you grant it (`main.swift`).

### 4. Now playing

- **Does:** shows title, artist, artwork and progress, with previous, play/pause and next. Tap the track text to bring the player to the front (`Music.swift`).
- **How:** `osascript` runs every **2 s, forever**, whether or not a phone is connected. It does not launch a player that is closed (`is running` check). Spotify artwork comes from its URL. Apple Music artwork goes through a temporary file.
- **Limits:**
  - Only Spotify and Music are supported. Browser audio, Podcasts and YouTube are not.
  - There is no seek and no volume control.
  - A new `osascript` process every 2 s is a steady background cost. This matters now that the app can run at login.

### 5. Internet widget

- **Does:** shows download, upload and ping from `/usr/bin/networkQuality -c`, plus a 60 s throughput sparkline from the `en*` byte counters (`Stats.swift`). Tap the widget to test again.
- **Limits:**
  - **A speed test runs automatically 5 s after every launch** (`Stats.swift:24`). It moves a large amount of data *(inferred; see open question 2)*. With Open at Login, every login costs a test.
  - The 32-bit counter wrap is skipped (the sample reads 0), not corrected.
  - The phone shows when the last test ran only in an invisible `title` tooltip (`index.html:621`).

### 6. Batteries widget

- **Does:**
  - MacBook battery from IOKit.
  - Magic Keyboard, Mouse and Trackpad from `ioreg BatteryPercent`.
  - AirPods from `system_profiler SPBluetoothDataType`: the lower bud's level, plus the case.
  - Refreshes every 60 s (`Stats.swift:113`).
- **Limits:**
  - The phone's own battery uses `navigator.getBattery`, which Safari does not support. That code path is dead on every iPhone *(inferred: from Safari's API support, not tested on a device)* (`index.html:579`).
  - Only the MacBook reports charging state. Accessories always show `charging: false`.
  - The widget shows a capped number of chips and hides the rest. Device names exist only as a `title` tooltip, which you cannot see on a touch screen.

### 7. Layouts

- 480×320 landscape stage for old phones. On modern phones the width scales up to 760, and portrait is 360 wide (`index.html:300`).
- The clock updates every 10 s, so the minute can change up to 10 s late (`index.html:395`).

### 8. Phone tab: camera and mic (modern iPhones, HTTPS only)

- **Camera:** 960 px JPEG, quality 0.6, 15 fps over WSS. The Mac serves the frames as `/camera.mjpg` for an OBS Media Source. Frames are dropped under back-pressure on both sides.
- **Mic:** 16 kHz mono PCM through a `ScriptProcessorNode` into an `AVAudioEngine` that plays to BlackHole (`PhoneMedia.swift`).
- **Limits:**
  - BlackHole is looked up **only at startup**. If you install it later, restart the app.
  - `ScriptProcessorNode` is deprecated. The page sends no audio while the screen is locked or Safari is in the background.
  - Without a virtual-camera plugin, the camera only reaches apps through OBS.
  - The header comment in `PhoneMedia.swift:5` still describes an old "PhoneCam iOS app on port+1" protocol. It is stale.

### 9. HTTPS and certificates

- A local CA, valid 10 years, plus a server certificate, valid 800 days. Both are made with `/usr/bin/openssl` and served as a `.mobileconfig` profile. The server certificate is issued again when the LAN IP changes (`TLS.swift`).
- **Limit:** the LAN IP is read **once at startup** (`main.swift` `lanAddress`). A new IP from DHCP or a network change leaves the links and the certificate wrong until you restart the app. This matters more for a login item.

### 10. Security

- The token has 12 characters from a 31-symbol alphabet (about 59 bits). It is stored with mode 0600 (`main.swift:37`).
- **Defects:**
  - **The body is buffered before the token check, up to 512 MB** (`HTTPServer.swift`, `maxBody`). Any device on the Wi-Fi can make the Mac allocate that much memory without the token.
  - The token travels in clear text over HTTP on the LAN. The phone link is HTTP by default.
  - `server.key` is written with the default umask, not 0600. Only `ca.key` is locked down.

## Tests

- Before this change there were none. There are now 3 XCTest cases (`Tests/oldphonedeckTests`): the link format and the form parsing.
- The page, AppleScript, IOKit and the WebSocket path have no automated tests.

## Open questions (not answerable from the code)

1. Does the phone stay connected through Mac sleep and wake, and through Wi-Fi roaming? Not tested.
2. How much data does one `networkQuality` run use on this connection? Not measured.
3. How much CPU does the 2 s `osascript` poll cost over a day? Not measured.
4. Do the Take note, camera and mic paths work on a real iPhone 4S and on a current iPhone today? Not exercised in this session; the README photos are the only evidence.
