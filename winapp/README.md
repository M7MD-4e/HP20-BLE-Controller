# Windows Bluetooth controller for the HP20 heating plate

A Windows desktop controller for the ALIENTEK HP20 heating plate: Python 3.12 + [bleak](https://github.com/hbldh/bleak) + Tkinter.
It has a built-in **in-process simulated device**, so the whole flow runs without hardware; the simulated device's parameters and reply shapes match measurements on the real device.

Sources: the A1 reverse-engineering output (`protocol/hp20_commands.json` + `docs/hp20_protocol.md`)
+ **real-device calibration** (2026-10-17, HP20 / AA:BB:CC:DD:EE:FF). **Where the two conflict, the measurements win**;
the documented values are kept in constants/comments for traceability. `test_commands.py` compares the JSON byte for byte, and `test_real_frames.py` pins down real-device captures.

## Interface language

The interface is **English by default**. All interface text lives in `i18n.py`, with an English and a Chinese entry for every string:

```powershell
python atk_hp20.py --lang zh        # Chinese interface (also applies to --help, --probe, --selftest output)
$env:HP20_LANG = "zh"               # or set the default language through the environment
```

To add or change wording, edit `i18n.py` (`STRINGS[key] = {"en": ..., "zh": ...}`); `test_i18n.py` checks that every key has both languages with the same `{placeholders}` and that the English text has no Chinese.
Protocol bytes and anything the device sends or expects are never translated.

## Files and roles

| File | Role |
|---|---|
| `atk_hp20.py` | main entry point: command line, Tkinter interface, `--selftest`/`--smoke`/`--scan-only`/`--probe` |
| `i18n.py` | interface text in English and Chinese, `t(key)`, `set_lang()` |
| `transport.py` | transport abstraction + real BLE (bleak) + `AsyncRunner` (asyncio in its own thread) |
| `connection.py` | connect/reconnect state machine: **three-stage connect** (cached address → direct → scan), backoff retries, automatic reconnect after drops, event log |
| `framing.py` | frame building, LRC, **length-driven** streaming parser (device-independent, no model constants) |
| `hp20_commands.py` | single source of protocol facts: device header / 11 commands / timing constants / status bit-field decoding |
| `hp20_device.py` | device layer: identification, one command in flight, throttled writes, pause-while-writing polling, timeouts, start/stop heating, parameter re-reads |
| `chart.py` | chart geometry and hover point picking (pure functions): layout, ticks, coordinate ↔ data point conversion |
| `sim_device.py` | simulated device: measured command set + real-device defaults + thermal model + disconnect simulation |
| `logs.py` | frame log (ring buffer + file) and temperature/power CSV |
| `test_*.py` | standard-library `unittest` |
| `run_sim.bat` / `run_real.bat` | double-click to start (prefers the bundled Python) |

## Install and run

```powershell
# Requirements: Python >= 3.10 (verified 3.12.14) + bleak (verified 3.0.2); tkinter is in the standard library
& 'C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe' -m pip install bleak
```

```powershell
python atk_hp20.py --sim            # simulated device: the whole flow without hardware
python atk_hp20.py --scan-only      # scan only (the address is in the first column, ready for --address)
python atk_hp20.py                  # real BLE: scan → select → connect
python atk_hp20.py --address AA:BB:CC:DD:EE:FF   # connect directly to a known address (recommended; see connection troubleshooting)
python atk_hp20.py --name HP20                   # find by advertised name
python atk_hp20.py --probe AA:BB:CC:DD:EE:FF   # read-only check of a real device without the GUI (never writes; 0/1/2)
python atk_hp20.py --selftest       # non-GUI end-to-end self-test (simulated device), exit code 0 = pass
python atk_hp20.py --sim --smoke 5  # open the window, run 5 seconds, close and print a verdict
python atk_hp20.py --lang zh        # Chinese interface
```

Options: `--timeout` (command reply timeout, default **2.0s**), `--connect-retries` (connect backoff retries, default 4),
`--gap` (write gap 0.015), `--poll` (poll 0.125), `--retries` (retries after a command timeout, default 0),
`--dev-id`/`--family` (0x09/0x02), `--csv`, `--log`, `--lang` (en/zh).

## Diagnostics panel (read-only)

"Device → Diagnostics" is a read-only snapshot for bug reports/reproduction; **sent and received frames each get their own section and never overwrite each other** (each keeps its last frame +
its own timestamp `TX→device` / `RX←device`; a section with no data yet shows a placeholder):

1. **Byte strip**: an index row + a byte row, **32 bytes per row** (the longest real HP20 frame is 26 bytes, so always one row; it only wraps beyond 32),
   with monospace column alignment (CJK characters count as 2 cells); it is not computed from the window width, so the copied text can be compared character by character;
2. **Field decode table**: `Offset | Length | Field | Type | Raw bytes | Decoded`, one field per row,
   naturally supporting multi-byte fields. The schema is chosen by command: header `SOF/device header/cmd/len`, trailer `LRC` (`ok` or
   `Wrong (expected 0x??)`); `0x00` model, `0x03` set temperature (index + temperature), `0x04` four presets, `0x05` channel,
   `0x06/0x07` the 8 reflow fields, `0x08/0x09` Bluetooth name, `0x0A` status (temperature/supply/input voltage/output state/
   output power/W1 target-channel-mode/W2 base-64 timer), `0x0B/0x0C` the 8 repair fields; **unknown commands only get the byte strip +
   "Unknown command 0x??"; the payload is never force-decoded**;
3. **Counters**: TX/RX, timeouts, retries, busy rejects, empty acks, dropped frames, reconnects (ok/attempts).

**Third section: pin a selected frame** (phase T): in the "Raw frame console", click a frame line (one click selects the whole line,
or drag-select within one line), then click **`Decode selected frame`** (double-clicking the line does the same); an extra section
`Selected frame (from the raw frame console  direction  time)` appears at the top of the panel, also rendered by `framediag` (byte strip + field table);
it **only changes through user action**: polling refreshes, `Auto refresh` and `Clear` (which clears the latest TX/RX) don't touch it;
only `Clear selection` removes the whole section (leaving no empty title); `Copy all` includes it when present.
If the log line is not a complete frame (a SYS comment line, a wrapped continuation line) → `Decode selected frame` is greyed out with the hint "Select one complete frame";
if the record itself is shorter than 6 bytes the section shows "This record is not a complete frame" instead of crashing.

Refresh policy: rewritten at most **2 times/second** (status frames arrive every 125 ms, and rewriting every frame makes the scroll position jump); `yview` is saved before and
restored after a rewrite; while the panel isn't the current tab it isn't rewritten and catches up when you switch back; with `Auto refresh` off only "Refresh once" updates it.
`Copy all` copies the text (sent section + received section + counters); `Clear` clears the last frame of both sections.

> Two removals in phase R: the user reported that "Raw TX/RX (latest 50)" duplicated the "Raw frame console" and was the main cause of the jumping scroll,
> so it was removed; the leading line `W2 = 0x… low 6 bits … next 7 bits …` was also removed at the user's request (the raw value now lives in the field decode table).
> Two fixes in phase S: following only "the latest frame" made TX/RX take turns and the panel flicker → now sent and received **each keep one frame**;
> the byte strip went from 16 bytes/row to **32 bytes/row** (a 17-byte RX frame no longer leaves half a row).

## "Not heating" normalisation and the main screen (phase V)

Measured: when the device sits in the standby/settings screen it still reports `payload[5]` as `0x02`, and the power and target fields may hold leftover values.
So there is one rule (`hp20_commands.is_heating`):

```
not heating  <=>  mode ∈ {0 standby, 3 settings, 8 home}  or  payload[5] == 0x00
heating      <=>  otherwise (mode 1 reflow / 2 heating / 4 repair and [5] == 0x02)
```

- **Output state**: shows "Standby" when not heating; while heating it shows "Heating running / Reflow running / Repair running" by mode.
  The raw `payload[5]` is unchanged, and the diagnostics panel still shows the raw `[5]=0x02`;
- **Power**: always treated as 0 when not heating (`effective_power`); the large current-power digits, the power share bar, the chart's power line,
  the tooltip and the CSV's `Output power (W)`/`Power share (%)` all use the same rule; only while heating is the raw `[6]` used;
- **Target temperature curve**: not drawn when not heating, and not counted in the Y-axis range (only the measured temperature is drawn); the device's leftover target still shows in the large "Target temperature" digits;
- **Start heating**: if the command was sent successfully but the device isn't heating, the status bar shows an **orange warning**
  "Sent to the device (note: the device is in the standby/settings screen and may not start heating; switch it to the heating screen first)"
  instead of always "OK"; the button isn't disabled (the mode comes from the device, and disabling it could lock the user out in an odd state).

### Time axis and export

- The chart's **X axis is now real time** (`chart.time_ticks`/`x_time`/`hit_time`): spans < 60 s show `MM:SS`,
  ≥ 60 s show `HH:MM:SS`, with 4~6 ticks; fewer than 2 samples or all at one instant show `--:--`;
  the tooltip/crosshair pick the sample **nearest in time** (no longer by sample index, so a changed poll interval doesn't skew it);
- The monitor tab has **"Save chart"**: a save dialog (default `hp20_chart_YYYYmmdd_HHMMSS.png`),
  **redrawn off-screen** with Pillow (2× size, 200 DPI, with axes/legend/title: device name + time range), not a screenshot;
  without Pillow it saves SVG instead and says so; with no data it only shows a hint and writes no empty image.

### Reset to defaults (reflow / repair)

Each of the two tabs has a "Reset to defaults" button (with a confirmation dialog) that writes back the manual's factory values and **reads them back to compare**:

| Tab | 8 fields (cmd 0x06 / 0x0B) |
|---|---|
| Reflow | preheat 150℃/120s, soak 180℃/90s, reflow 260℃/60s, cooling 80℃/300s |
| Repair | Debond 100℃/120s, Delam 80℃/120s, LAM 80℃/120s, Reballing 260℃/120s |

The constants are `hp20_commands.REFLOW_DEFAULTS` / `REPAIR_DEFAULTS` (single source) and still go through
`validate_fields` before sending; the verdict has three outcomes: `reset and confirmed by read-back` / `read-back doesn't match, please check (wrote X, read Y)` / `reading it back failed`.

## Layering of information on screen (phase O)

The main screen only shows values **users look at and understand**: temperature, target, mode, supply/input/output power, timer, power share.
All field offsets, bit operations, protocol explanations and internal raw values live in **"Device → Diagnostics"**:

| Once on the main screen | Now |
|---|---|
| `Current temperature payload[0:2]` / `Target temperature W1&0x3FF` | **Current temperature** / **Target temperature** |
| `Mode · channel` | **Mode** |
| `Fan unreadable (not reported by firmware)` | removed (the conclusion stays in Diagnostics and this README) |
| raw `W2=0x051B` | moved to the field decode table in "Device → Diagnostics" (the `W2 timer (base-64 MM:SS)` row, with the raw hex and `0x…=decimal`) |
| long notes "timer = W2 packed in base 64…" / "fan: panel levels 1~5 are not reported…" | moved to "Device → Diagnostics" |
| `Temp (0:2) 50℃ / target 50℃ / output 11W / samples 400` | `Samples 400 · supply 140W · input 27.8V · output 11W` |
| CSV drop-down `Compact CSV (matches the phone APP)` | **Compact** (the explanation moved to a small grey line beside it) |

CSV **start/stop + format selection** sit under the chart on the live monitor tab; the status bar at the bottom keeps only a one-line summary
(`CSV: not recording` / `CSV: recording → file name`) and `Poll 0.125s · write gap 0.015s`.

**Poll/write-gap entry boxes** (phase O bug): previously only ▲▼ worked; typed values (including Enter) had no effect.
Now both `<Return>` and `<FocusOut>` submit, validated by the pure function `parse_interval(text, lo, hi)`
(poll 0.05~5.0 s, write gap 0~1.0 s); an invalid value **reverts to the value in effect** with a hint, and once applied the status bar updates too.

## Parameter re-reads (`auto_refresh_params`, off by default)

The old implementation copied the official APP's "W2 changed → re-read 0x04 + 0x0C". But **W2 changes every second while the timer runs**,
so it re-read two parameter sets every second and popped "Repair parameters read back" each time, making the interface stutter.

Now:
- `auto_refresh_params` **defaults to False**: unless the user clicks read, the program never sends 0x04/0x0C on its own;
- if the ability is wanted, the trigger is narrowed to **a mode change** (not W2), and the internal read is marked `silent`,
  updating the widgets without any user-visible hint;
- a test guards it: a continuously changing W2 (0x0087→0x0083) produces no 0x04/0x0C under any configuration.

## The right order for "Start heating" (phase H real-device bug fix)

**`0x05 [channel]` rewrites the target temperature to that channel's preset.** So the order must be:

```text
AF 09 02 05 01 00 40   (0x05 [0] selects T1 -> the target automatically becomes the T1 preset, e.g. 66℃)
AF 09 02 03 03 04 46 00 F6   (0x03 index=4 70℃ is added only when a custom target is needed, overriding the preset)
```

- `start_heating(channel, target_c=None)`: sends 0x05 first; adds 0x03 only when `target_c` is set and **differs from that channel's preset**;
- sending 0x03 first and then 0x05 lets the preset **overwrite and swallow** the user's target (the old implementation's bug);
- interface: selecting a channel echoes its preset (e.g. "T1 preset 66℃"); only with "Custom target" ticked does the entry's value override it.

## How "Stop heating" works (U1, resolved by real-device measurement)

The protocol has **no** separate stop command. Measurements found two equivalent paths; the interface uses the first by default:

**① Default (recommended): select the T4 stop channel**: the official APP only has three channels, T1/T2/T3; T4 is a hidden fourth channel
with its preset fixed at 0℃; selecting it sets the target to 0℃ and stops heating, and **the device panel shows T3**.

```text
AF 09 02 05 01 03 3D      (cmd 0x05, channel=3 / T4)
```

**② Fallback: set the T5 target below the current temperature (0℃)**:

```text
AF 09 02 03 03 04 00 00 3C   (cmd 0x03, index=4/T5, temp=0)
   -> power drops 6 → 0 at once, temperature starts falling 60 → 59 → 58
```

So in the interface:
- **Start heating** = send 0x05 [channel] (the channel is the T1/T2/T3 picked in the interface), then 0x03 to override the target only when a custom target is ticked;
  each transaction respects the 15 ms write gap and one command in flight;
- **Stop heating** = by default send 0x05 [3] to select T4, and log it; after stopping, the status shows **channel field = 3 (T4)**, target 0, power 0
  (the device's physical panel shows T3); **to resume heating send 0x05 [0] to select a channel again**; the fallback path 0x03 index=4 set to 0℃ is kept;
- both are **equivalent methods found by measurement, not separate commands in the protocol**, and neither switches the device's operating mode;
  **the buttons on the device's physical panel remain the final safeguard**.

## Real-device corrections (differences from the APK docs)

1. **Different GATT**: the real device's service is `fff0`, with `fff1` [notify, write-without-response] used for both directions,
   `fff2` [notify, read], `fff3` [write-without-response]. The APK's `ff01/ff02/ffff` don't exist on the real device.
   → UUIDs are not hard-coded: all characteristics are walked; RX takes the first with notify/indicate, TX the first with write
   (preferring write-without-response); if one is missing the **full characteristic table** is printed with a clear error.
2. **The identify reply's device header is `FF FF`**: `AF 09 02 00 00 46` → `DF FF FF 00 02 09 02 16`.
   The model is judged only by **payload bytes 0-1 == 09 02**; the frame header plays no part in model detection or in request/reply pairing (only **cmd** is compared).
3. **Write-command replies carry a 1-byte payload** (e.g. `DF 09 02 03 01 00 12`): success = same cmd + non-empty payload.
4. **payload[0:2] is the current temperature** (the docs said [3:5]); [3:5] is a constant 200, a diagnostic value, not a temperature.
5. **mode measured 0=standby / 2=heating mode** (the docs' "0/1=heating, 2=reflow" doesn't hold); with mode=2 the power can be 0
   (holding/not heating), so the text doesn't say "heating".
   `(W1>>10)&3` is the channel T1..T4.
6. **Command reply timeout raised to 2000 ms**: some real-device replies take 0.7~1.5s, so 1000 ms gives false timeouts.
7. **Not found by scan ≠ device offline**: a device that isn't advertising can still be connected (system-cached address / direct), so connecting became three-stage (next section).
8. The device is purely polled; it never pushes on its own.

## Live status fields (measured meanings)

11-byte payload (17-byte frame):

| Offset | Type | Meaning |
|---|---|---|
| [0:2] | i16le | **current temperature** (the only real temperature, measured) |
| [2] | u8 | **supply power W** (65 before the supply swap → 140 with the 140W supply; the phone's "65W" top bar is this field; measured 125W / 135W while heating, consistent with the 140W supply) |
| [3:5] | i16le | **input voltage ×0.1V**: 200 → 20.0V, 278 → 27.8V; under load 27.9V → 27.1V (≈4.6A @125W; **not a temperature**) |
| [5] | u8 | **output state**: 0x00 standby / 0x02 heating mode running (also 0x02 when holding at 0W → it means "the mode is running", not "outputting power"; other values show "Unknown (0xXX)", raw field `output_state_raw`) |
| [6] | u8 | **current output power W** (measured 0 / 6 / 11 / 56 / 58); % = `[6] / [2] × 100` (the phone's "9%" = 6/65 agrees) |
| [7:9] | u16le | W1: target temperature `&0x3FF` / channel `(>>10)&3` (T1..T4, **3 after stopping**) / mode `(>>12)&7` (0 standby, 2 heating mode; **always 2 throughout, even at power 0**) |
| [9:11] | u16le | W2 = **MM:SS packed in base 64**: MM=(W2>>6)&0x7F, SS=W2&0x3F, -1 per real second; **SS>=60 means the timer is off → OFF** (as with 0x29BF's SS=63). Decisive anchors: set 25 min → W2=**1600**=25×64 → `25:00`; 20 min → **1280**=20×64 → `20:00`; 1229 → `19:13`, 1832 → `28:40`. The label follows the mode: reflow/heating/repair → "Heating time", standby/settings/home → "Sleep countdown". It is a local device setting; **the protocol has no read/write command for it** |

**Mode values** (per the user manual):

| mode | Meaning | Channel/stage field (W1>>10)&3 |
|---|---|---|
| 0 | Standby | last channel (shows the field value) |
| 1 | **Reflow** | stage PH preheat / SK soak / RF reflow / CL cooling |
| 2 | **Heating** | channel T1..T4 (T4 is the hidden stop channel) |
| 3 | Settings | unknown (shows the field value) |
| 4 | Repair | **Debond / Delam / LAM / Reballing** (confirmed by the user on the real device's panel; U4 closed) |
| 8 | Home | shows the field value |

> ⚠ The official APP's `stateStr` **has the string tables for 1 and 2 swapped** (cf==1 returns T1..T4, cf==2 returns PH/SK/RF/CL).
> This implementation follows the manual (1=reflow, 2=heating), with a test that specifically asserts "the slot for mode=1 must be PH/SK/RF/CL, never T1".

Real-device frame samples (pinned down in `test_real_frames.py`):

```text
identify  TX AF 09 02 00 00 46            -> RX DF FF FF 00 02 09 02 16
write ACK TX AF 09 02 03 03 04 1E 00 1E   -> RX DF 09 02 03 01 00 12
status    RX DF 09 02 0A 0B 23 00 41 C8 00 00 02 FA 0C B2 04 17
          = current temperature 35℃ / rated 65 / diagnostic 200 / power 2 / target 250℃ / channel T4 / standby / W2=0x04B2
```

**Timing**: poll 125 ms, command timeout 2000 ms, wait granularity 10 ms, write gap 15 ms, **one command in flight**,
polling paused before writes, handshake 1 s after connecting. Connect/reconnect backoff: **1 / 2 / 4 / 8 s, at most 4 retries**.

## Connect chain: three stages (required by real-device measurements)

"Not found by scan" doesn't mean it can't be connected, so every connect/reconnect tries three stages in order, **each with its own timeout**;
only when all three fail does it back off:

1. **① Look up by known address**: `BleakScanner.find_device_by_address(addr, timeout=6)` (uses the system cache) → connect;
2. **② Direct connect**: `BleakClient(address)`, 15s timeout → connect (needs no advertising/cache);
3. **③ Rescan**: 6s, match by name/address, then connect.

Real-device measurements: ① often waited the full 10s and still failed, ② took about 18s to succeed, so the defaults were tightened to **6 / 15 / 6**;
every stage change writes "Connecting · ① Looking up by address / ② Direct connect / ③ Rescanning" to the status bar and the connection diagnostics tab.

Reconnects **start from the last successful address** (`last_address` is remembered), so after a drop stage ① usually recovers.
The interface's "Rescan and connect" button uses the same three stages.

## Interface

| Tab | Contents |
|---|---|
| Live monitor | three blocks of large digits **Current temperature / Target temperature / Mode**; below them the **output power share** bar; a diagnostic line `Supply … Input … Power W(%) · Output state · Heating time`; **one chart with two axes** (temperature red `#c0392b`, power cyan `#00BCD4`, axis names `Temp ℃` / `Power W`, sharing the X axis and one grid; **both axes start at 0**, the top adapts); **hover crosshair + tooltip**; a summary line `Samples N · supply … · input … · output … W`; **the CSV recording controls (Full/Compact + Start/Stop) are here too**; poll/write-gap entry boxes (Enter and losing focus both submit) |
| Heating | T5 target temperature (**40~350℃**; out of range/non-numeric sends no frame and reverts); presets can be read and written (**T4 is labelled "stop heating", its write button disabled**); **only channels T1/T2/T3** (as in the official APP; selecting one echoes its preset); only with **"Custom target" ticked** does the entry override the preset; **Start heating** (0x05 first, then 0x03 if needed); **Stop heating (selects the T4 channel)** |
| Reflow | read/write the 8-field curve (**the manual's range is shown next to each box**; if any is out of range the whole 0x06 isn't sent); live current channel/timer; **Stop heating** (there is still no command to start reflow, see U1) |
| Repair | read/write the 4 parameter groups (same rules; the whole 0x0B is sent only if all valid); **Stop heating** |
| Device | identification result, GATT characteristics, Bluetooth name read/write, identify again, **Diagnostics (read-only: byte strip + per-field decode table for the sent and received sections + counters)** |
| Raw frame console | HEX send / build & send, TX/RX hexdump, save log |
| Connection diagnostics | the latest 20 connect/disconnect events (time + event + reason), current state, **Cancel reconnect**, **Rescan and connect**, actionable hints |

Status bar at the bottom: TX/RX frame counts, CSV rows, latest hint.

**Threading model**: bleak and the device-layer callbacks run in `AsyncRunner`'s separate asyncio thread; callbacks only post to
a `queue.Queue`, which Tk's `after()` consumes on the main thread, so the interface never blocks BLE and BLE is never held up by the interface.

## Where logs and CSVs go

The default folder is **always the parent of the program folder**, `<project>/logs` (`logs.default_logs_dir()`), independent of the current working
directory: double-click, shortcut, or command line from any cwd all write to the same place:

- after startup the raw frame log prints a line `Logs folder: <actual path>`, so there's no guessing;
- older versions wrote logs to `<current working directory>/logs`. If `.csv` files are still there, startup prints an extra line
  `Found old logs folder X; new logs are written to Y`; move the old data over by hand if you want it;
- to choose the location explicitly: `--log <file>` (frame log) and `--csv <file>` (curve CSV);
  in the interface the "Save log" dialog also opens in the logs folder above, and CSVs are named automatically
  `hp20_curve_<time>.csv` / `hp20_compact_<time>.csv`.

> This was a **deliberate change** in 2026-10: previously (`atk_hp20.py`) had a `default_logs_dir` of the same name that shadowed
> `logs.py`'s implementation and used `os.getcwd()/logs`, so "double-click start" and "command-line start" put logs in different places.

### CSV columns

- **Full CSV** (header text in the interface language; **column order and values are the same in both languages**):
  English: `Time,ISO time,Current temp (℃),Target temp (℃),Output power (W),Supply power (W),Power share (%),Input voltage (0.1V),Mode,Mode name,Channel,Output state,W2 raw,Timer`
  Chinese (`--lang zh`): `时间,ISO时间,当前温度(℃),目标温度(℃),输出功率(W),供电功率(W),功率占比(%),输入电压(0.1V),模式,模式名,挡位,输出状态,W2原始,计时`
- **Compact CSV** (matches the phone APP's three columns): `Time,V(℃),A(W)` (Chinese: `时间,V(℃),A(W)`)

## Connect on startup

Whenever `--address` or `--name` (or `--sim`) is given, the GUI starts connecting 150 ms after startup,
without clicking "Connect"; `--smoke` also connects first and then starts its timer. Without an address/name it stays in manual mode.

## Read-only check without the GUI: `--probe`

```powershell
python atk_hp20.py --probe AA:BB:CC:DD:EE:FF     # address
python atk_hp20.py --probe HP20                  # or advertised name (anything that isn't a MAC is matched by name)
python atk_hp20.py --probe <SIM address> --sim   # offline demo / CI
```

Behaviour: connect → print **device address + connect time** → handshake/identify → read presets / reflow / repair / device name →
print one decoded status frame → print the **total time** → exit (handy for pasting into a bug report).

- **Read-only**: only sends `0x00` (identify) and `0x04/0x07/0x0C/0x09/0x0A` (read/poll), and **never writes any parameter** (asserted by a unit test);
- exit codes: `0` OK, `1` device present but data/status abnormal, `2` not connected (CI can treat it as skipped);
- uses: real-device acceptance, one-step user troubleshooting, CI smoke test.
- Division of labour: **`--probe` reads the real device only**, **`--selftest` uses the simulated device**, **real-device writes go through the GUI**.

## Connection troubleshooting

1. **Device not found by scan**: use `--address <address>` directly, or "Rescan and connect" in the interface; the first two of the three stages don't depend on advertising.
   If all three fail, the status bar/diagnostics tab shows "Device not advertising: it may be in use by the phone app, asleep, or powered off……".
2. **Connected, then Not connected midway**: automatic reconnect in the background (backoff 1/2/4/8 s, at most 4 times); after success it identifies again and resumes polling;
   the interface shows "Reconnecting (n/4)", and "Cancel reconnect" is available at any time.
3. **Don't have several people connect to one device at once**: the BLE peripheral gets taken, and a second connection drops whoever connected first.
4. **Occasional command timeouts**: default 2000 ms; persistent timeouts are logged as "Reply timed out"; adjust with `--timeout`.
5. Don't hammer the buttons when replies are jittery: write commands are one-in-flight and are rejected and logged when busy.

## Final word on the timer encoding (phase N, reversed twice)

`W2` is **MM:SS packed in base 64** (**64** units per minute, -1 per real second), **neither base 60 nor total seconds**.
The official APP's `heartTimeStr` does exactly this; the earlier "convert as seconds" was wrong.

Decisive anchors (values the user said they set vs raw values in the frame):

| Setting | Raw W2 | Base-64 decode |
|---|---|---|
| Heating timeout 25 min | **1600** = 25 × 64 | `25:00` |
| Sleep time 20 min | **1280** = 20 × 64 | `20:00` |
| Partway through a 20 min countdown | 1229 | `19:13` |
| Partway through a 30 min setting | 1832 | `28:40` |
| Timer not enabled | 0x29BF (SS=63) | `OFF` |

Both set values are exactly "minutes × 64", which can't be a coincidence. **SS>=60 means OFF**, which is exactly the official APP's sentinel check.

Implementation: `format_timer(w2)` → `MM=(w2>>6)&0x7F`, `SS=w2&0x3F`, returns `OFF` when SS>=60; the field is named `timer_packed` (a packed value, not seconds).
Note that `SS=60..63` are invalid seconds: whether the real device passes through these 4 values hasn't been measured; the **simulated device** assumes "the device never shows invalid seconds" (it jumps straight to 59 seconds across a minute boundary).

## Total connect budget (added in phase M)

Three stages + full backoff can exceed 90 s (one real-device measurement took **94.5 s**), and the user could only wait.
Now `ConnectionManager` has a **total budget of 45 s** (`DEFAULT_TOTAL_BUDGET_S`):

- each stage's timeout is clipped to "remaining budget" (`min(stage timeout, remaining)`), and `asyncio.wait_for` pins down the total time;
- when the budget runs out it stops, emitting `give_up` + an actionable hint:
  **"Device not responding: it may be in use by the phone app. Turn off Bluetooth on the phone and try again. (This attempt took Xs, over the Ys budget; stopped retrying.)"**;
- while waiting the interface refreshes `② Direct connect … 12s` every second (`progress_text()`) so the user can see it's moving;
- test: `NeverTransport` fails all three stages → asserts time ≤ budget, the event sequence contains `give_up` and that text, and each stage timeout is clipped.

## Names of the 4 repair groups (U4 closed, confirmed by the user on the real device)

On the device panel the user found: group 1 **Debond (除胶)**, group 2 **Delam (分层)**, group 3 **LAM (贴合)**, group 4 **Reballing (植球)**.
`hp20_commands.repair_groups()` and `repair_labels()` (the labels of the 8 entry boxes on the repair tab) come from the same `i18n.py` entries,
and the `slot_text` for `mode=4` uses the same source (one place, so they can't drift).

## Raw frame console: pause/resume auto-scroll (added in phase P)

- By default it **follows the newest** (scrolls to the bottom when new frames arrive);
- the toolbar button text switches with the state: `Pause auto-scroll` / `Resume auto-scroll`; while paused an orange
  "Paused" appears next to it;
- **scrolling up in the list** (mouse wheel/PageUp) → pauses automatically; clicking "Resume" → jumps to the bottom and follows again;
- **Clear log** resumes following automatically;
- the decision logic is in the pure functions `should_follow(manual_follow, yview_end)` + `scroll_at_bottom()` (covered by unit tests).

## Long text on the device tab no longer cut off (phase P bug fix)

The "Identification" block now uses `grid` + `columnconfigure(0, weight=1)` + `sticky="ew"`,
and long text labels set `wraplength` from the container width (`_wrap_label()`).
The window `minsize` was reduced to **1000×700**; measured:

| Window | Usable label width | wraplength | Result |
|---|---|---|---|
| 1180×880 | 1120 px | 1116 | shown in full on one line |
| 1000×700 | 940 px | 936 | shown in full on one line; longer text wraps (an 827px text measured as 2 lines) |

The English fork was checked again at both sizes: no widget is clipped (the device drop-down shrinks to fit, and the Reflow/Repair status line has its own row).

## Connect button state machine (phase L bug fix + cancellable)

After disconnecting or a failed connect, "Connect" must become usable again, or the user is stuck unable to click.
The state comes from the pure function `link_button_states(connected, connecting)`:
connected → (Connect disabled, Disconnect normal); **connecting → (Connect normal, text changes to "Cancel connect", Disconnect disabled)**;
otherwise (not connected/after disconnect/scan done) → (Connect normal, Disconnect disabled).

**Connecting can be cancelled** (user feedback: after connecting to the wrong device you could only wait out the 45s total budget):
click "Cancel connect" → interrupt whichever stage is waiting (① lookup / ② direct / ③ scan) → release the BLE client
(`transport._cleanup()`) → state back to "not connected" → the button returns to "Connect", **no automatic reconnect is triggered**,
and you can scan/connect again right away; the status bar says "Cancelled connection (took Xs)".

## Unconfirmed items (including the fan)

- **The fan is not reported at all**: the panel's 1~5 fan speeds are local to the firmware; the status frame has **no fan information whatsoever**.
  `W2 bit13` was once taken as "running or not"; three sets of frames from one session disproved it (holding 0x04C5 / heating 0x04C3 / recovering 0x04C1
  all have bit13 = 0, while the fan was definitely spinning); the only samples with bit13=1 are all `W2=0x29BF` (the "heating timeout not enabled" sentinel constant),
  whose bit 13 is simply 1. The interface derives nothing from it.
- **Timer**: W2 is packed in base 64 (see the section above). It is a local device setting with no read/write command in the protocol, so the displayed value may lag the panel;
  whether `SS=60..63` ever occurs on the real device is still unmeasured (both the official APP and this program would show OFF).

| ID | Item | How this implementation handles it |
|---|---|---|
| U1 | no separate stop command | **resolved by measurement**: stop = select the T4 stop channel (see above), button enabled |
| — | W2 bit14 "unit bit" | never set on the real device → the unit is fixed at ℃, bit14 is diagnostic only |
| U7 | other mode values (docs: 4=repair, 8=home) | mapped per the manual; anything else shows "Unknown (n)" |
| — | the protocol has no "start reflow/start repair" command | the interface only syncs parameters; channel/timer are read back from the live status |
| — | is stopping heating the same as "switching mode"? | no: it only lowers the target; the device mode doesn't change (measured mode still 2) |

## Tests

```powershell
python -m unittest discover -s winapp -p "test_*.py"
```

- `test_framing.py`: LRC/frame building (real example frames byte for byte), EL15 reference frames, length-driven parsing (split/merged packets, resync, bad frames).
- `test_commands.py`: reads `protocol/hp20_commands.json` and compares the 11 commands + 16 example frames byte for byte, timing constants
  (the documented 1000ms and the runtime 2000ms asserted separately), decoding with the measured meanings ([0:2] temperature including negatives, [3:5] not a temperature,
  mode values, channels, power units, W2), **stop frame bytes**, no separate stop command.
- `test_real_frames.py`: regression fixtures from real-device captures (FF FF identify frame, 1-byte ACK, status frame field by field, default parameters),
  including the **phase F W2 regression**: real frame `…3C 00 41 C8 00 02 06 3C 20 BF 29 70` (W2=0x29BF)
  asserts "never produces an MM:SS like 38:63"; the **phase G frame** `DF 09 02 0A 0B 42 00 8C 16 01 02 0B 42 20 BF 29 C5`
  (66℃ / supply 140W / input 27.8V / output 11W (7.9%) / target 66 / T1 / mode 2) and the **old 65W·20.0V supply variant**
  are independent (swapping the supply doesn't affect temperature and other fields).
- `test_device.py`: identification/non-HP20 blocking, busy rejects, write gap, polling paused while writing, timeouts, empty ACKs, retries, W2 re-reads,
  **start-heating frame order** (target=None sends only 0x05; a custom target comes after 0x05; skipped when equal to the preset; no 0x03 if selecting the channel fails),
  **stop-heating frame and log**, stop/start serialisation.
- `test_connection.py`: **three-stage order** (① hit uses only ①; ① fails → ②; ① and ② fail → ③; back off only when all three fail),
  backoff sequence 1/2/4/8s, a fresh scan each time, **reconnect starts from the last address**, actionable hint when nothing is found, automatic reconnect, cancel reconnect;
  phase M additions: total budget (all three fail ≤ budget + `give_up` text), stage timeouts clipped to the remainder, `progress_text()` shows "stage … seconds", default 45 s.
- `test_commands.py` phase I additions: four timer cases (`0x04B2→18:50`, `0x03C4→15:04`, `0x29BF→OFF`, `0x0000→00:00`),
  the timer is base-64 packed (`1600→25:00`, `1280→20:00`, `1229→19:13`, `1832→28:40`, `0x29BF→OFF`, `0x03FF→OFF`)
  (it **must** give `19:13`: the official APP's base-64 bit fields are right), the three output states, the six modes + `slot_text` interpreted by mode
  (including the guard that mode=1 must be PH/SK/RF/CL), **no fan field in the frame** (asserts `fan_on/fan_text` don't exist,
  and 0x29BF / 0x04C3 / 0x2000 produce no fan meaning).
- `test_ui_style.py`: **colour assertions** (power line #00BCD4 != temperature line #c0392b), tooltip power shown in W,
  **connect button state machine** (enabled after disconnect/scan, "Cancel connect" while connecting and clickable).
- `test_ui_follow.py` (phase P): pure auto-scroll state functions (at bottom → follow, scrolled up → don't follow, manual resume → follow, threshold).
- `test_ui_interval.py` (phase O): nine `parse_interval` cases, **after Enter/focus-out the device layer's poll_interval takes effect**,
  out-of-range values revert with a hint, the CSV controls belong to the monitor tab, **negative assertions** on main-screen text (no `payload[` / `W1&` / `W2=`).
- `test_logs.py` (phase L): CSV **UTF-8 BOM** (the first 3 bytes read back are EF BB BF), the Full/Compact headers,
  compact row format `00:00:00:000,50.0,0`, `_elapsed_text` conversion.
- `test_chart.py`, rewritten for one chart with two axes: `dual_axis()` returns (temperature series, power series, left-axis range, right-axis range),
  the end points of both axes line up in the shared plot area, `power_bar(44/45*100) ≈ 0.978`, point picking and the tooltip; hover point conversion (still accurate after resizing), coordinate clamping, ticks.
- `test_sim.py`: measured command set, thermal behaviour, **heating timer counting down 1:1 in seconds (30:00 → 28:59 → OFF after stopping)**, **target set to 0 drops power to zero at once and the temperature falls**, stage progression, disconnect simulation, end to end + CSV.
- `test_gui_startup.py`: **startup scheduling decisions** (with --address/--name/--sim it must connect automatically; pure manual mode doesn't;
  an injectable schedule asserts which startup tasks were scheduled); this directly guards the "started with an address but didn't connect" regression.
- `test_probe.py`: **--probe is read-only** (asserts every cmd sent is in the read set and no write command at all),
  output fields, exit codes 0 / 1 (no status frame) / 2 (can't connect).
- `test_i18n.py` (English fork): every translation key has both languages with matching placeholders, no Chinese in the English text or in the code outside `i18n.py`, `--lang zh` switches `--help`.
