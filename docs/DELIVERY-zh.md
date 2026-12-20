# Delivery notes: Windows Bluetooth controller for the ALIENTEK HP20 heating plate

> English translation of the original Chinese delivery notes (the file name is kept so existing links still work).
> Three deliverables: (1) the reverse-engineered protocol spec (2) a working Windows controller (3) evidence from end-to-end testing on the real device.

## 1. Quick start
```powershell
python winapp\atk_hp20.py --address AA:BB:CC:DD:EE:FF     # real device (or --name HP20; or double-click run_real.bat)
python winapp\atk_hp20.py --probe  AA:BB:CC:DD:EE:FF     # read-only self-check (exit code 0/1/2)
python winapp\atk_hp20.py --sim                          # simulated device: try the whole flow without hardware
python winapp\atk_hp20.py --selftest                     # non-GUI end-to-end self-test (44 steps)
python winapp\atk_hp20.py --lang zh                      # Chinese interface (default: English)
python -m unittest discover -s winapp -p "test_*.py"     # unit tests (232 at the time of delivery)
```
Bundled Python: `C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe` (bleak installed)

## 2. Protocol (all confirmed on the real device)
| Item | Value |
|---|---|
| GATT | service `0000fff0`; `fff1` (notify + write-without-response) used for both directions; `fff2` (read/notify) and `fff3` (write) as fallbacks. **The `ff01/ff02/ffff` UUIDs in the APK don't exist on the real device** |
| Frame format | `SOF(0xAF request / 0xDF reply) lo hi cmd len payload… LRC`; 16-bit device header = `dev_id | family<<8`, **HP20 = 0x0209** (`AF 09 02`); total length = 6 + len |
| LRC | `(256 - (sum(all preceding bytes, including SOF) & 0xFF)) & 0xFF` |
| Identify | `AF 09 02 00 00 46` → `DF FF FF 00 02 09 02 16` (the reply's device header is `FFFF`; the model is judged by payload `09 02`) |
| Commands | `0x00` identify / `0x03` set temperature (`[index,i16le]`, 0–3=T1–T4, 4=T5 target) / `0x04` read presets / `0x05` select channel / `0x06` write reflow (8×u16le) / `0x07` read reflow / `0x08` write name (20B) / `0x09` read name / `0x0A` read status / `0x0B` write repair (8×u16le) / `0x0C` read repair |
| Timing | poll 125 ms; one command in flight; write gap 15 ms; reply timeout 2000 ms; total connect budget 45 s |
| Fragmentation | accumulate across notifies, several frames per packet, frames with a bad LRC dropped; request/reply paired by cmd |

## 3. Status frame fields (cmd `0x0A`, 11-byte payload)
| Offset | Meaning | Decisive evidence |
|---|---|---|
| `[0:2]` i16 | **current temperature ℃** | matches the large digits on the panel |
| `[2]` u8 | **supply power W** | followed the supply swap 65→140; the official APP's top bar shows "65W" |
| `[3:5]` u16 | **input voltage ×0.1V** | 200→20.0V, 278→27.8V |
| `[5]` u8 | **output state**: `0x00` standby / `0x02` heating mode running (also 0x02 when holding at 0W) | comparison of the two states on the real device |
| `[6]` u8 | **current output power W** | measured while heating 57→125→135W, 0W after stopping |
| `W1=[7:9]` | `W1&0x3FF` target temperature; `(W1>>10)&3` channel/stage; `(W1>>12)&7` mode | write/read round trip |
| `W2=[9:11]` | **heating timer: MM:SS packed in base 64** (see 3.1) | see the exact anchors in 3.1 |

### 3.1 Timer conversion (packed in base 64, matches the panel)
```python
def timer_text(w2):
    mm = (w2 >> 6) & 0x7F      # one minute = 64 units (not 60!)
    ss =  w2       & 0x3F
    if ss >= 60:               # this is what turns 0x29BF (SS=63) into OFF
        return "OFF"
    return f"{mm:02d}:{ss:02d}"
```
**Exact anchors (values the user set on the real device; decisive evidence)**: heating timeout 25 min → `W2=1600` (= 25×64) → shows `25:00`; sleep time 20 min → `W2=1280` (= 20×64) → shows `20:00`; `1229 → 19:13`, `1832 → 28:40`, `0x29BF → OFF`.
> History of misreadings: this project twice treated it as "total seconds" (`1600 s → 26:40`, `1280 s → 21:20`, clearly not what the panel shows). The official APP's `MM=(w2>>6)&0x7F / SS=w2&0x3F` implementation **is right**; it is now implemented that way, with a negative assertion (`1229` must give `19:13`).

### 3.2 Mode values (`(W1>>12)&7`)
| Value | Meaning | Meaning of the channel field |
|---|---|---|
| 0 | Standby | last channel |
| 1 | **Reflow** | stage PH preheat / SK soak / RF reflow / CL cooling |
| 2 | **Heating** | channel T1..T4 |
| 3 | Settings | measured `slot=0`, no parameter echo (settings don't go over Bluetooth) |
| 4 | **Repair** | sub-function Debond / Delam / LAM / Reballing |
| 8 | Home | — |
> `mode` is **the screen/working mode the panel is currently in**; it does not say whether it is heating. To tell whether it is heating, look at `[5]` and `[6]`. The official APP's `stateStr` has the strings for 1 and 2 swapped; this project follows the manual and has tests that guard against copying the APP.
> The timer label follows the mode: 1/2/4 → "Heating time", 0/3/8 → "Sleep countdown" (user observation + consistent implementation).

## 4. Key operations (verified round trip on the real device)
| Operation | How | Note |
|---|---|---|
| Select channel | `0x05 [ch]` (0..3 → T1..T4) | **sets the target temperature to that channel's preset** |
| Start heating (preset) | send only `0x05 [ch]` | one frame is enough |
| Start heating (custom target) | first `0x05 [ch]`, **then** `0x03 index=4 <target>` | in the wrong order the preset swallows the custom value |
| Stop heating | `0x05 [3]` (T4 stop channel) | equivalent to the official APP; the panel shows T3; to resume send `0x05 [0]` again |
| Fallback stop | `0x03 index=4 0` | also sets the target to 0 |
| Write presets/reflow/repair/device name | `0x03` / `0x06` / `0x0B` / `0x08` | all have a 1-byte ACK |

## 5. Features
- Scan / connect / **automatic reconnect after a drop** (three stages: system-cached address → direct address → rescan; backoff 1/2/4/8 s; total budget 45 s; while waiting it shows `② Direct connect … 12s`)
- Live monitor: **one chart with two Y axes** (temperature on the left in red, power on the right in cyan) + hover crosshair and readout, large temperature/target/mode digits, supply/input voltage/output power, **power share bar**
- Heating tab: T1–T3 channel radio buttons (with preset echo) + custom target checkbox + start/stop (stop uses the T4 channel)
- Reflow curve read/write (8×u16), repair parameter read/write (4 groups), device name read/write
- Raw frame console (auto-scroll can be paused/resumed), **two CSV formats** (Full = 14 columns `Time,ISO time,Current temp (℃),...,Timer`, headers in the interface language; Compact = `Time,V(℃),A(W)`; both UTF-8 with BOM), connection diagnostics tab
- **Input validation**: temperature 40-350℃; reflow stage temperatures 120-180/150-220/230-300/50-80℃, times 60-300/30-300/30-300/300-480 s; repair group temperatures 60-150/60-260/60-260/40-300℃, times all 10-300 s; if any field is out of range the whole command is not sent and the range is shown
- **Cancellable connect**: while connecting or reconnecting the main button becomes "Cancel connect" and interrupts whichever stage is waiting; after cancelling you can connect again right away
- **Diagnostics**: a read-only panel showing **the "Latest sent (TX)" and "Latest received (RX)" frames side by side** (each with a timestamp and a placeholder when empty), with a **byte strip (32 bytes per row, one frame never wraps) + per-field decode table** (offset/length/field/type/raw bytes/decoded, covering the read and write frames of 0x00/03/04/05/06/07/08/09/0A/0B/0C; unknown commands only get the byte strip; LRC marked ok or with the expected value) + counters; refresh throttled to 2x/second while keeping the scroll position, and "Auto refresh" can be turned off for manual single steps; you can also pick any past frame in the "Raw frame console" (or double-click it) → `Decode selected frame` to **pin** a separate decode at the top of the panel (polling refreshes and clearing don't touch it; only `Clear selection` removes it)
- No automatic re-reading of parameters every second (avoids stutter and false hints)

## 6. Real-device verification record
| Check | Result |
|---|---|
| Set-temperature round trip | T5 250→30→250, `W1&0x3FF` follows |
| Presets | T2 200→205→200; after changing T1=66 on the panel, BLE follows |
| Power supply swap | 65W/20.0V → 140W/27.8V, `[2]`/`[3:5]` follow |
| Start/stop | `0x05[0]` → target = preset; `0x05[3]` → target 0 / power 0 / channel 3 |
| Custom target | `start_heating(0, 68)` → target 68 not overwritten by the preset |
| Heating power | 57 → 109 → 125 → **135W** (supply 140W) |
| Timer | 40 s speed test 0.994 units/second; `1600↔25min`, `1280↔20min` pin down base 64 exactly |
| Fan | comparison of holding at 0W and heating at 135W, bits 12–15 all 0 → **no fan information in the frame** |
| Settings mode | with `mode=3` the fields stay live, `slot=0`, no parameter echo |
| Program self-checks | `--probe` exit 0; `--address --smoke` 131 frames, zero timeouts |
| Tests | unittest **232**, selftest **44**, smoke all green |

## 7. Known limitations (device firmware, not program bugs)
1. **Panel fan levels 1–5 are not reported at all**: when the fan really spins nothing in the frame changes (the only samples with bit13=1 are the `0x29BF` sentinel constant itself). The interface always shows "unreadable (not reported by firmware)".
2. **Heating timeout / temperature trim / supply power / buzzer / backlight / sleep / language and other settings don't go over Bluetooth**: none of the 11 commands can read or write them; the remaining "heating timeout" can only be read from `W2`.
3. **There is no command to start reflow / start repair**: `0x06`/`0x0B` only write parameters; starting needs the panel; "stop" can use the T4 stop channel.
4. With `mode=3` the meaning of the channel field is unknown (measured as always 0); `[5]` has only been seen as `0x00`/`0x02`.
5. Whether timer values with `SS=60..63` appear on the real device (and so would flash OFF) hasn't been observed; the simulated device "skips invalid seconds".
6. The phone app and the PC connected to the same device at once fight over it; the program can only back off, reconnect and show a hint.

## 8. Troubleshooting
- **Not found by scan / connect fails**: first quit atk-xtool on the phone or turn off the phone's Bluetooth; the program automatically goes "cached address → direct → rescan", and clearly says so when the 45 s budget runs out; if it still fails, power-cycle the device.
- **Connecting takes over ten seconds**: that is the wait before the device advertises again; the status bar shows the current stage and the elapsed time.
- **Values differ from the panel**: check the fields: `[0:2]` temperature, `[2]` supply power, `[3:5]` input voltage, `[6]` output power, `W2` timer (base 64).

## 9. File layout (winapp/)
| File | Role |
|---|---|
| `atk_hp20.py` | entry point + Tkinter interface (live monitor/heating/reflow/repair/device/raw frames/connection diagnostics) |
| `transport.py` | BLE transport (characteristics discovered by property) + simulated transport + asyncio bridge |
| `connection.py` | three-stage connect + reconnect after drops + total budget + event diagnostics |
| `hp20_commands.py` | command bytes and status frame encoding/decoding (the only command source, cross-checked against the protocol JSON) |
| `hp20_device.py` | write queue / reply matching / polling / timeouts / start-stop semantics |
| `framing.py` | frame building and length-driven parsing |
| `chart.py` | dual-axis chart point picking and hover conversion |
| `sim_device.py` | simulated device (offline self-test; reproduces the real device's fields and T4 stop behaviour) |
| `logs.py` | frame log + two CSV recorders |
| `i18n.py` | (added in the English fork) all interface text in English and Chinese |

## 10. Evidence and reproducibility
- Protocol: `docs/hp20_protocol.md` (including the two rounds of corrections in chapters 14/15 and the final timer conclusion), `protocol/hp20_commands.json`, `protocol/hp20_extra.json`, `docs/hp20_extra_findings.md`
- Reverse-engineering output: `out/blutter/**` (575 disassemblies with Dart IL annotations), `out/evidence_hp20/**`
- Real-device scripts: `tools/lead/hp20_*.py` (read-only snapshots, field diffs, timer speed test, fan two-state comparison, stop mechanism, connection chain, base-64 timer comparison)
- Plans and decisions: `docs/00-plan.md`, `docs/decisions.md`

(These evidence files are referenced by the original project but are not part of this repository.)

## 11. Code-quality refactor record (closing the loop on a third-party audit report)
Audit report: `docs/屎山审计报告-winapp.md` ("spaghetti-code audit report"; 115 items: P0 3 / P1 26 / P2 58 / P3 28, total score 74.5). It was handled in three phases, "fix the fatal ones first, then pull out the big pieces, then tidy up", **without changing any external behaviour** (command line, interface elements and text, CSV columns and exit codes all unchanged at the time).

### 11.1 Fixed (each with negative evidence of "how the new tests fail if you put the old implementation back")
| Category | Fix | Behaviour of the old implementation |
|---|---|---|
| P0 event pump silently freezing | `after()` reschedules first, each event handled inside try/except + stack trace printed | once a handler raised, the pump never rescheduled → the interface froze forever with no error |
| P0 BLE client leak | single `_cleanup()` (stop_notify → disconnect → clear references), roll back on failure, the disconnect callback uses the same cleanup | 4 failed connects piled up 4 zombie GATT connections ("harder and harder to connect") |
| P0 false connect success | `device.open() -> bool` + `NotHp20Error`, `_blocked` reset, no blind connect to the strongest-RSSI device without an address | failed identification still counted as CONNECTED; connecting to the wrong device first and then the right one couldn't recover |
| Request/reply mismatch | timeout debt table: a late reply is dropped instead of standing in for the current result | data systematically one step behind (`[111,222,333,444] != [10,20,30,40]`) |
| Standby power bar stuck | `bar_power_percent()` recomputed every frame; standby/no data always 0% | standby read a static 1~2W → stuck at 1%~3% |
| God class | `_selftest_async` (252 lines) moved into `selftest.py`; `atk_hp20.py` 1732→1467 lines | longest function 252 lines, cyclomatic complexity 80 |
| Single protocol source | new `proto_const.py`: the only source of frame headers/DEV_ID/FAMILY/timeouts/sentinels; `framing`/`hp20_commands`/`sim_device` all derive from it | the same fact in 2~4 copies; changing one had no effect |
| Argument validation not running | the device layer now goes through `hc.frame_*`; invalid arguments raise `ValueError` **before sending** | `set_thermostat(9,…)`/`set_preheat(4)`/`write_reflow([1,2])` quietly sent odd frames |
| Three simulator implementations | reuse `pack/parse`, new round-trip tests (sim frames decode with `parse_realtime`) | simulator and real-device parsing written separately; all tests green yet misleading |
| Degradation on long runs | diagnostics/log boxes trimmed at 2000 lines | after a few hours the interface got slower and slower |
| Disk-write failures spreading | `CsvRecorder`/`FrameLogger` warn once on a write failure and keep sampling | disk full → exception bubbled up to the event pump |
| Thread shutdown | `AsyncRunner.stop()` cancels in-flight tasks, settles futures, repeated stop is safe | thread hung after closing the window |
| Unstable logs folder | always `<project root>/logs` (independent of cwd), the actual path printed at startup, a hint when an old folder has CSVs | double-click and command-line starts landed in different folders |

### 11.2 Deliberately left alone
- 6 "apparently unreferenced" symbols that tests use (`COMMAND_NAMES`, `REFLOW_LABELS`, `slot_name`, `identify_matches`, `chart.hit_sample`, `FrameParser.pending`): the test suite is a contract too (in the English fork `REFLOW_LABELS` became `reflow_labels()` so it follows the language);
- the `frame_*` family is not dead code (the audit report got this one backwards); once the device layer used it, validation came back to life;
- whether the chart's target is included in the scale, interface text/layout: waiting for user feedback;
- for TX counting, only the "count" moved after a successful write; **the TX log event is still emitted before the write** (otherwise the `--selftest` key-frames block would show RX first, breaking output consistency).

### 11.3 Size at the time (tests 256 → 337)
| File | Approx. lines | Role |
|---|---|---|
| `atk_hp20.py` | ~1467 | entry point + UI (monitor/heating/reflow/repair/device/raw frames/connection diagnostics) |
| `selftest.py` (new) | ~277 | non-GUI self-test (44 steps) |
| `proto_const.py` (new) | ~41 | single protocol source (pure data) |
| `hp20_device.py` | ~585 | write queue/reply matching/polling/timeouts/start-stop semantics/argument validation |
| `hp20_commands.py` | ~489 | frame builders + status frame encoding/decoding |
| `connection.py` | ~415 | three-stage connect / reconnect / total budget / event diagnostics |
| `transport.py` | ~375 | BLE transport (characteristics discovered by property) + simulated transport + asyncio bridge |
| `sim_device.py` | ~323 | simulated device (reuses the same pack/parse) |
| `logs.py` | ~190 | frame log + two CSV recorders |
| `framing.py` / `chart.py` | ~142 / ~176 | frame parsing / dual-axis chart |

> Note: the file table in §9 is the pre-refactor version; this section 11.3 is the reference.

## 12. Packaging (no-install exe)

| File | Type | Use |
|---|---|---|
| dist/HP20-Controller.exe (about 32 MB; originally named HP20上位机.exe) | no console | double-click to use: scan → pick device → connect |
| dist/hp20-cli.exe (about 32 MB) | console | troubleshooting: --probe address / --selftest / --sim / --scan-only |
| dist/使用说明.txt | — | user guide: which one to double-click, CLI usage, log location, FAQ |

Packaging: PyInstaller onefile ×2, the same winapp/ code (packaging/hp20.spec + two entry shims), zero changes to app code; the only change was a frozen branch in logs.default_logs_dir(), so once packaged the logs and CSVs land in logs/ next to the exe (source runs behave as before, guarded by tests).

### 12.1 Acceptance record (run by the lead in person)

    dist/hp20-cli.exe --selftest      → PASS 44/44, exit 0
    dist/hp20-cli.exe --scan-only     → found 9 BLE devices, exit 0 (bleak + winrt fully collected)
    PYZ inspection of both exes       → modules=531, test_*=0, no unittest, all 12 app modules present
    HP20上位机.exe --sim --smoke 3    → exit 0 (5.3s including onefile extraction)
    Cold start (process to main window) → 1.3~1.5 s
    Logs written                      → measured in dist/logs/, with a hint that an old logs folder exists

(In the English fork the GUI exe is HP20-Controller.exe and there are 13 app modules, including i18n.)

### 12.2 Notes

- No icon or code signing: on first run Windows SmartScreen may warn about an "unknown publisher"; click "More info → Run anyway".
- build/ is intermediate build output (about 36 MB) and can be deleted at any time; to repackage, run the spec in packaging/.
- The GUI version has no console; to see --probe / --selftest output use hp20-cli.exe.

### 12.3 Automated build (use this for future features / bug fixes)

    powershell -ExecutionPolicy Bypass -File packaging\build.ps1      # or double-click packaging\build.bat

The script does seven things and aborts if any step fails (so it never produces an exe that only "looks successful"):

1. Picks the interpreter (by default the DSH-bundled Python first, because it has bleak; the 3.14 on PATH has no bleak)
2. Dependency check: bleak must be present (otherwise it stops with an error, since the exe would find no devices); PyInstaller is installed automatically if missing, retrying once on failure
3. Continues only if unittest is all green (416 tests at that time)
4. Continues only if --selftest passes 44/44
5. Cleans build/ and dist/, then runs PyInstaller packaging/hp20.spec
6. Copies packaging/使用说明.txt into dist/
7. packaging/verify_dist.py verifies the output: both exes exist and their sizes, PYZ inspection of the finished exes (0 test_* modules, all app modules present, no unittest), hp20-cli.exe --selftest 44/44

Common parameters: -SkipTests (skip unit tests when only text changed), -SkipTests -SkipSelftest (package only), -NoClean (incremental), -VerifyOnly (only verify the existing dist), -Python <path> (choose the interpreter).

Workflow for future changes: change winapp/ → add winapp/test_*.py → iterate quickly with -SkipSelftest first → run the full set before delivering → confirm read-only on the real device with dist\hp20-cli.exe --probe <address>.

Packaging pitfalls and design choices are in packaging/README.md (winrt needs collect_all, the build machine needs USERPROFILE/HOME, the frozen logs folder, why test files aren't packaged).

### 12.4 Size note (after chart export was added in phase V)

Adding "Save chart as PNG/SVG" needs Pillow, so the exe grew from **14.2 MB to about 32 MB** (modules 277 → 531):
PyInstaller's Pillow hook pulls in numpy and every PIL plugin; this extra size doesn't affect features.
To slim it down, add `excludes=['numpy', 'PIL.ImageQt', ...]` in `packaging/hp20.spec` and rebuild with `packaging/build.ps1`;
after slimming you must **actually click "Save chart" once** to confirm PNG export still works (the current version was verified in the packaged build: `chart_export` and 81 PIL modules are in the package).
