"""User-interface strings in English ("en") and Chinese ("zh").

Every string the user can see (window, dialogs, status bar, logs, CSV headers, chart export, CLI output)
lives here, keyed by a stable id. English is the default; start the app with ``--lang zh`` for the
original Chinese interface (or set the environment variable ``HP20_LANG=zh``).

Usage::

    from i18n import t
    t("heat.start")                         # -> "Start heating"
    t("status.summary_target", temp=60)     # placeholders use str.format

Nothing in this file is sent to the plate: protocol bytes, UUIDs and device names stay in the
protocol modules. Keys are grouped by the module that uses them.
"""
from __future__ import annotations

import os

LANGS = ("en", "zh")
DEFAULT_LANG = "en"

_lang = os.environ.get("HP20_LANG", DEFAULT_LANG)
if _lang not in LANGS:
    _lang = DEFAULT_LANG


def set_lang(lang: str) -> None:
    """Switch the interface language ("en" or "zh"). Call before building the UI."""
    global _lang
    if lang not in LANGS:
        raise ValueError(f"unsupported language {lang!r}; choose one of {', '.join(LANGS)}")
    _lang = lang


def get_lang() -> str:
    return _lang


def t(key: str, **kwargs) -> str:
    """Look up ``key`` in the current language and fill in ``{placeholders}``.

    An unknown key raises KeyError (a typo should fail loudly in the tests, not show up as a blank label).
    """
    entry = STRINGS[key]
    text = entry.get(_lang) or entry["en"]
    return text.format(**kwargs) if kwargs else text


STRINGS: dict[str, dict[str, str]] = {}

# ---------------------------------------------------------------------------- hp20_commands
STRINGS.update({
    # command names (diagnostics panel, logs)
    "cmd.identify": {"en": "Identify / read model", "zh": "识别/读型号"},
    "cmd.set_thermostat": {"en": "Set preset temperature", "zh": "设置预设温度"},
    "cmd.get_thermostat": {"en": "Read preset temperatures", "zh": "读取预设温度"},
    "cmd.set_preheat": {"en": "Start preheat channel", "zh": "启动预热通道"},
    "cmd.set_reflow": {"en": "Write reflow curve", "zh": "写回流曲线"},
    "cmd.get_reflow": {"en": "Read reflow curve", "zh": "读回流曲线"},
    "cmd.set_name": {"en": "Write Bluetooth name", "zh": "写蓝牙名"},
    "cmd.get_name": {"en": "Read Bluetooth name", "zh": "读蓝牙名"},
    "cmd.realtime": {"en": "Read live status", "zh": "读实时状态"},
    "cmd.set_repair": {"en": "Write repair parameters", "zh": "写维修参数"},
    "cmd.get_repair": {"en": "Read repair parameters", "zh": "读维修参数"},
    # reflow / repair field labels
    "field.preheat_temp": {"en": "Preheat temp", "zh": "预热温度"},
    "field.preheat_time": {"en": "Preheat time", "zh": "预热时间"},
    "field.soak_temp": {"en": "Soak temp", "zh": "恒温温度"},
    "field.soak_time": {"en": "Soak time", "zh": "恒温时间"},
    "field.reflow_temp": {"en": "Reflow temp", "zh": "回流温度"},
    "field.reflow_time": {"en": "Reflow time", "zh": "回流时间"},
    "field.cool_temp": {"en": "Cooling temp", "zh": "冷却温度"},
    "field.cool_time": {"en": "Cooling time", "zh": "冷却时间"},
    "field.debond_temp": {"en": "Debond temp", "zh": "除胶温度"},
    "field.debond_time": {"en": "Debond time", "zh": "除胶时间"},
    "field.delam_temp": {"en": "Delam temp", "zh": "分层温度"},
    "field.delam_time": {"en": "Delam time", "zh": "分层时间"},
    "field.lam_temp": {"en": "LAM temp", "zh": "贴合温度"},
    "field.lam_time": {"en": "LAM time", "zh": "贴合时间"},
    "field.reball_temp": {"en": "Reballing temp", "zh": "植球温度"},
    "field.reball_time": {"en": "Reballing time", "zh": "植球时间"},
    # repair groups as shown on the device panel
    "group.debond": {"en": "Debond", "zh": "除胶(Debond)"},
    "group.delam": {"en": "Delam", "zh": "分层(Delam)"},
    "group.lam": {"en": "LAM", "zh": "贴合(LAM)"},
    "group.reball": {"en": "Reballing", "zh": "植球(Reballing)"},
    "label.group_temp": {"en": "{group} temp", "zh": "{group}温度"},
    "label.group_time": {"en": "{group} time", "zh": "{group}时间"},
    # validation
    "validate.field_count": {"en": "Wrong number of fields: need {need}, got {got}",
                             "zh": "字段数量不对：需要 {need} 个，收到 {got}"},
    "validate.field_range": {"en": "{name} must be between {lo} and {hi}{unit} (got {value})",
                             "zh": "{name}需在 {lo}~{hi}{unit} 之间（当前 {value}）"},
    # modes and channel/stage names
    "mode.idle": {"en": "Standby", "zh": "待机"},
    "mode.reflow": {"en": "Reflow", "zh": "回流焊"},
    "mode.heating": {"en": "Heating", "zh": "加热"},
    "mode.setting": {"en": "Settings", "zh": "设置"},
    "mode.repair": {"en": "Repair", "zh": "维修"},
    "mode.main": {"en": "Home", "zh": "主页"},
    "mode.unknown": {"en": "Unknown ({mode})", "zh": "未知({mode})"},
    "slot.ph": {"en": "PH Preheat", "zh": "PH 预热"},
    "slot.sk": {"en": "SK Soak", "zh": "SK 恒温"},
    "slot.rf": {"en": "RF Reflow", "zh": "RF 回流"},
    "slot.cl": {"en": "CL Cooling", "zh": "CL 冷却"},
    # live status
    "status.field_value": {"en": "Field value {value}", "zh": "字段值 {value}"},
    "status.t4_stop": {"en": "T4 (stop channel)", "zh": "T4（停止通道）"},
    "status.timer_heat": {"en": "Heating time", "zh": "加热时间"},
    "status.timer_sleep": {"en": "Sleep countdown", "zh": "休眠倒计时"},
    "status.timer": {"en": "Timer", "zh": "计时"},
    "state.standby": {"en": "Standby", "zh": "待机"},
    "state.reflow_running": {"en": "Reflow running", "zh": "回流焊运行中"},
    "state.repair_running": {"en": "Repair running", "zh": "维修模式运行中"},
    "state.heating_running": {"en": "Heating running", "zh": "加热模式运行中"},
    "status.power_text": {"en": "{watts}W ({pct})", "zh": "{watts}W（{pct}）"},
    "status.summary": {
        "en": "{temp}{unit} / target {target}{unit} | {mode}·{slot} | power {power} | "
              "supply {supply} | input {voltage} | {timer_label} {timer} | {w2}",
        "zh": "{temp}{unit} / 目标 {target}{unit} | {mode}·{slot} | 功率 {power} | "
              "供电 {supply} | 输入 {voltage} | {timer_label} {timer} | {w2}"},
})

# ---------------------------------------------------------------------------- framediag (diagnostics panel)
STRINGS.update({
    "diag.n_bytes": {"en": "{n} bytes", "zh": "{n} 字节"},
    "diag.len_mismatch": {"en": " (actual {actual}, length mismatch)", "zh": "（实际 {actual}，长度不符）"},
    "diag.f_sof": {"en": "SOF header", "zh": "SOF 帧头"},
    "diag.sof_req": {"en": "Request (TX→device)", "zh": "请求 (TX→设备)"},
    "diag.sof_resp": {"en": "Reply/notification (RX←device)", "zh": "应答/通知 (RX←设备)"},
    "diag.unknown_hex": {"en": "Unknown 0x{value}", "zh": "未知 0x{value}"},
    "diag.f_dev": {"en": "Device header dev_id|family<<8", "zh": "设备头 dev_id|family<<8"},
    "diag.unknown_model": {"en": "Unknown model", "zh": "未知机型"},
    "diag.f_cmd": {"en": "Command cmd", "zh": "命令 cmd"},
    "diag.unknown_cmd": {"en": "Unknown command", "zh": "未知命令"},
    "diag.f_len": {"en": "Payload length", "zh": "payload 长度"},
    "diag.f_lrc": {"en": "LRC checksum", "zh": "LRC 校验"},
    "diag.lrc_bad": {"en": "Wrong (expected 0x{want})", "zh": "错（应为 0x{want}）"},
    "diag.f_short": {"en": "Payload (incomplete)", "zh": "payload（不完整）"},
    "diag.expect_bytes": {"en": "Expected {n} bytes", "zh": "期望 {n} 字节"},
    "diag.got_bytes": {"en": "Got {n} bytes", "zh": "收到 {n} 字节"},
    "diag.short_note": {"en": "Payload of 0x{cmd} is shorter than {n} bytes; fields not decoded",
                        "zh": "0x{cmd} 的 payload 不足 {n} 字节，未按字段解析"},
    "diag.f_ack": {"en": "Reply ack", "zh": "应答 ack"},
    "diag.ack_ok": {"en": "Success", "zh": "成功"},
    "diag.f_model": {"en": "Model payload", "zh": "型号 payload"},
    "diag.not_hp20": {"en": "Not HP20 (0x{dev})", "zh": "非 HP20 (0x{dev})"},
    "diag.target_t5": {"en": "Target temp T5", "zh": "目标温度 T5"},
    "diag.bad_index": {"en": "Invalid index {index}", "zh": "非法 index {index}"},
    "diag.f_temp": {"en": "Temperature temp", "zh": "温度 temp"},
    "diag.t4_stop_fixed": {"en": "T4 (stop channel, fixed 0℃)", "zh": "T4（停止通道，固定 0℃）"},
    "diag.bad_channel": {"en": "Invalid channel {channel}", "zh": "非法 channel {channel}"},
    "diag.stop_fixed_suffix": {"en": " (stop channel, fixed 0℃)", "zh": "（停止通道，固定 0℃）"},
    "diag.f_preset": {"en": "Preset T{n}", "zh": "预设 T{n}"},
    "diag.f_name": {"en": "Bluetooth name", "zh": "蓝牙名"},
    "diag.f_cur_temp": {"en": "Current temp", "zh": "当前温度"},
    "diag.f_supply": {"en": "Supply power", "zh": "供电功率"},
    "diag.f_voltage": {"en": "Input voltage", "zh": "输入电压"},
    "diag.f_out_state": {"en": "Output state", "zh": "输出状态"},
    "diag.f_power": {"en": "Current power", "zh": "当前功率"},
    "diag.f_w1": {"en": "W1 target/channel/mode", "zh": "W1 目标/挡位/模式"},
    "diag.w1_value": {"en": "target {target}℃ / channel {slot} / mode {mode}",
                      "zh": "目标 {target}℃ / 挡位 {slot} / 模式 {mode}"},
    "diag.f_w2": {"en": "W2 timer (base-64 MM:SS)", "zh": "W2 计时（64 进制 MM:SS）"},
    "diag.w2_value": {"en": "{timer} (0x{hex}={dec})", "zh": "{timer}（0x{hex}={dec}）"},
    "diag.unknown_cmd_note": {"en": "Unknown command 0x{cmd}: payload not decoded ({n} bytes)",
                              "zh": "未知命令 0x{cmd}：payload 未解析（共 {n} 字节）"},
    "diag.too_short": {"en": "Frame too short ({n} bytes); showing the byte strip only",
                       "zh": "帧太短（{n} 字节），只显示字节带"},
    "diag.byte_strip": {"en": "Byte strip", "zh": "字节带"},
    "diag.col_offset": {"en": "Offset", "zh": "偏移"},
    "diag.col_byte": {"en": "Byte", "zh": "字节"},
    "diag.col_length": {"en": "Length", "zh": "长度"},
    "diag.col_field": {"en": "Field", "zh": "字段"},
    "diag.col_type": {"en": "Type", "zh": "类型"},
    "diag.col_raw": {"en": "Raw bytes", "zh": "原始字节"},
    "diag.col_decoded": {"en": "Decoded", "zh": "解码"},
    "diag.field_table": {"en": "Field decode", "zh": "字段解析"},
    "diag.note": {"en": "Note: {note}", "zh": "注：{note}"},
})

# ---------------------------------------------------------------------------- chart / chart_export / logs
STRINGS.update({
    # chart tooltip
    "chart.time": {"en": "Time", "zh": "时间"},
    "chart.cur_temp": {"en": "Current temp", "zh": "当前温度"},
    "chart.target_temp": {"en": "Target temp", "zh": "目标温度"},
    "chart.cur_power": {"en": "Current power", "zh": "当前功率"},
    "chart.mode": {"en": "Mode", "zh": "模式"},
    # exported chart image
    "export.title": {"en": "HP20 heating curve · device {device} · {lo} ~ {hi} · {n} samples",
                     "zh": "HP20 加热曲线 · 设备 {device} · {lo} ~ {hi} · {n} 样本"},
    "export.legend_temp": {"en": "Measured temp", "zh": "实测温度"},
    "export.legend_target": {"en": "Target temp", "zh": "目标温度"},
    "export.legend_power": {"en": "Output power", "zh": "输出功率"},
    "export.no_data": {"en": "No data to save yet: let the device report a few frames first",
                       "zh": "没有数据可保存：先让设备上报几帧再试"},
    "export.saved_svg": {"en": "Saved SVG chart {path} ({w}×{h})", "zh": "已保存 SVG 图表 {path}（{w}×{h}）"},
    "export.fallback_svg": {"en": "Pillow not available ({err}); saved as SVG instead: {path} ({w}×{h})",
                            "zh": "Pillow 不可用（{err}），已改存 SVG：{path}（{w}×{h}）"},
    "export.saved_png": {"en": "Saved PNG chart {path} ({w}×{h}, {dpi} DPI)",
                         "zh": "已保存 PNG 图表 {path}（{w}×{h}, {dpi} DPI）"},
    "export.failed": {"en": "Failed to save chart: {err}", "zh": "保存图表失败：{err}"},
    # logs
    "logs.legacy_hint": {"en": "Found old logs folder {old}; new logs are written to {new}",
                         "zh": "发现旧日志目录 {old}，新日志写入 {new}"},
    "logs.frame_write_failed": {
        "en": "Failed to write frame log to disk (recording continues; later lines will retry): {err}",
        "zh": "收发日志写盘失败（采集继续，后续行继续尝试）：{err}"},
    "logs.csv_write_failed": {
        "en": "Failed to write CSV to disk (recording continues; later lines will retry): {err}",
        "zh": "CSV 写盘失败（采集继续，后续行继续尝试）：{err}"},
    # CSV header (column order and values never change, only the text)
    "csv.time": {"en": "Time", "zh": "时间"},
    "csv.iso_time": {"en": "ISO time", "zh": "ISO时间"},
    "csv.cur_temp": {"en": "Current temp (℃)", "zh": "当前温度(℃)"},
    "csv.target_temp": {"en": "Target temp (℃)", "zh": "目标温度(℃)"},
    "csv.out_power": {"en": "Output power (W)", "zh": "输出功率(W)"},
    "csv.supply_power": {"en": "Supply power (W)", "zh": "供电功率(W)"},
    "csv.power_pct": {"en": "Power share (%)", "zh": "功率占比(%)"},
    "csv.voltage": {"en": "Input voltage (0.1V)", "zh": "输入电压(0.1V)"},
    "csv.mode": {"en": "Mode", "zh": "模式"},
    "csv.mode_name": {"en": "Mode name", "zh": "模式名"},
    "csv.channel": {"en": "Channel", "zh": "挡位"},
    "csv.out_state": {"en": "Output state", "zh": "输出状态"},
    "csv.w2_raw": {"en": "W2 raw", "zh": "W2原始"},
    "csv.timer": {"en": "Timer", "zh": "计时"},
})

# ---------------------------------------------------------------------------- transport / sim_device
STRINGS.update({
    "transport.ble_mode": {"en": "Bluetooth mode", "zh": "蓝牙模式"},
    "transport.no_bleak": {"en": "bleak is not available: {err}", "zh": "bleak 不可用: {err}"},
    "transport.unnamed": {"en": "(unnamed)", "zh": "(未命名)"},
    "transport.no_address": {"en": "No device address given", "zh": "未指定设备地址"},
    "transport.lookup_failed": {"en": "Lookup by address failed: {err}", "zh": "按地址查找失败: {err}"},
    "transport.cached_address": {"en": "Address from system cache", "zh": "系统缓存地址"},
    "transport.connected": {"en": "Connected {address}, notify characteristic {notify}, write characteristic {write}",
                            "zh": "已连接 {address}, 通知特征 {notify}, 写特征 {write}"},
    "transport.no_chars": {"en": "(no characteristics found)", "zh": "(未发现特征)"},
    "transport.no_notify_char": {
        "en": "No notify/indicate characteristic found. Device characteristic table:\n{table}",
        "zh": "未发现任何 notify/indicate 特征。设备特征表:\n{table}"},
    "transport.no_write_char": {
        "en": "No write characteristic found. Device characteristic table:\n{table}",
        "zh": "未发现任何 write 特征。设备特征表:\n{table}"},
    "transport.chars_selected": {"en": "Characteristics selected: RX={rx} TX={tx} (write_with_response={wwr})",
                                 "zh": "特征选择: RX={rx} TX={tx} (write_with_response={wwr})"},
    "transport.stop_notify_error": {"en": "Error while stopping notifications (ignored): {err}",
                                    "zh": "停止通知时异常(已忽略): {err}"},
    "transport.disconnect_error": {"en": "Error while disconnecting (ignored): {err}",
                                   "zh": "断开时异常(已忽略): {err}"},
    "transport.not_connected": {"en": "Not connected", "zh": "未连接"},
    "transport.link_lost": {"en": "Link lost", "zh": "链路已断开"},
    # simulated device (shown in scan list, title bar, logs)
    "sim.name": {"en": "HP20 Simulator", "zh": "HP20 模拟加热台"},
    "sim.describe": {"en": "Simulated device (in-process)", "zh": "模拟设备(进程内)"},
    "sim.chars": {"en": "(simulated) 0000fff1 notify+write-without-response / fff2 notify / fff3 write",
                  "zh": "(模拟) 0000fff1 notify+write-without-response / fff2 notify / fff3 write"},
    "sim.scan_detail": {"en": "In-process simulated device, no Bluetooth needed",
                        "zh": "进程内模拟设备，无需蓝牙"},
    "sim.found_by_address": {"en": "Found by address (simulated)", "zh": "按地址命中(模拟)"},
    "sim.direct_failed": {"en": "Simulated direct connect failed: no such device {address}",
                          "zh": "模拟设备直连失败：无此设备 {address}"},
    "sim.direct_name": {"en": "(simulated direct connect)", "zh": "(模拟直连)"},
    "sim.connected": {"en": "Simulated device connected: {name} (attempt {n})",
                      "zh": "模拟设备已连接：{name}（第 {n} 次）"},
    "sim.not_connected": {"en": "Simulated device not connected", "zh": "模拟设备未连接"},
    "sim.disconnect_reason": {"en": "Simulated link drop (device side disconnected)",
                              "zh": "模拟断线(设备侧断开)"},
})

# ---------------------------------------------------------------------------- hp20_device (log / status bar messages)
STRINGS.update({
    "device.stats": {"en": "TX {tx} / RX {rx} / timeouts {timeouts} / retries {retries} / "
                           "busy rejects {busy} / empty acks {empty}",
                     "zh": "TX {tx} / RX {rx} / 超时 {timeouts} / 重试 {retries} / "
                           "忙拒 {busy} / 空应答 {empty}"},
    "device.poll_not_started": {"en": "Polling not started: {reason}", "zh": "未启动轮询：{reason}"},
    "device.no_ident_reply": {"en": "no reply to identify command 0x00", "zh": "识别命令 0x00 无应答"},
    "device.not_hp20_type": {"en": "{type} is not an HP20", "zh": "{type} 不是 HP20"},
    "device.poll_started": {"en": "Polling started ({ms} ms)", "zh": "轮询已启动（{ms} ms）"},
    "device.ident_no_reply": {"en": "Identification failed: no reply to command 0x00",
                              "zh": "识别失败：命令 0x00 无应答"},
    "device.ident_short": {"en": "Identification failed: reply payload shorter than 2 bytes ({hex})",
                           "zh": "识别失败：应答 payload 不足 2 字节（{hex}）"},
    "device.ident_header": {"en": "Handshake reply device header 0x{header}; model judged by payload {payload}",
                            "zh": "握手应答设备头 0x{header}，型号按 payload {payload} 判定"},
    "device.unknown_type": {"en": "Unknown (0x{header})", "zh": "未知(0x{header})"},
    "device.ident_ok": {"en": "Device identified: {type} (0x{header})", "zh": "设备识别成功：{type} (0x{header})"},
    "device.ident_not_hp20": {"en": "Device identified: {type} (0x{header}) is not an HP20; stopped sending commands",
                              "zh": "设备识别：{type} (0x{header}) —— 非 HP20，已停止发送任何命令"},
    "device.ignore_not_hp20": {"en": "Not an HP20 device; ignoring command 0x{cmd}",
                               "zh": "非 HP20 设备，忽略命令 0x{cmd}"},
    # same wording as the official APP's busy message
    "device.busy": {"en": "Command busy, duplicate call rejected: {what}",
                    "zh": "指令任务繁忙，拒绝重复调用: {what}"},
    "device.empty_ack": {"en": "Empty reply payload (cmd 0x{cmd}): {what} treated as failed",
                         "zh": "应答 payload 为空（cmd 0x{cmd}）：{what} 按失败处理"},
    "device.timeout_retry": {"en": "Reply timed out, retry {n}/{total}: {what}",
                             "zh": "应答超时，重试 {n}/{total}：{what}"},
    "device.timeout": {"en": "Reply timed out after {ms} ms: {what}", "zh": "应答超时 {ms} ms：{what}"},
    "device.stale_dropped": {
        "en": "Discarded late reply for cmd 0x{cmd} (the previous request timed out; it can't stand in for this one)",
        "zh": "丢弃 cmd 0x{cmd} 的迟到应答（上一条请求已超时，不能顶替本次）"},
    "device.t5_target": {"en": "T5 target temperature", "zh": "T5 目标温度"},
    "device.set_temp": {"en": "Set {what} {temp}℃", "zh": "设置{what} {temp}℃"},
    "device.start_channel": {"en": "Start preheat channel T{n}", "zh": "启动预热通道 T{n}"},
    "device.target_same": {"en": "Target {temp}℃ equals the T{n} preset; no override needed",
                           "zh": "目标 {temp}℃ 与 T{n} 预设相同，无需覆盖"},
    "device.custom_target_preset": {
        "en": "Sending custom target {temp}℃ (0x05 already set the target to the T{n} preset {preset}℃)",
        "zh": "下发自定义目标 {temp}℃（0x05 已把目标设为 T{n} 预设 {preset}℃）"},
    "device.custom_target": {"en": "Sending custom target {temp}℃ (0x05 already selected channel T{n})",
                             "zh": "下发自定义目标 {temp}℃（0x05 已选挡位 T{n}）"},
    "device.stop_t4": {
        "en": "Stop heating: selecting the T4 stop channel (0x05 [3], same as the official APP's stop; "
              "the panel will show T3)",
        "zh": "停止加热：选 T4 停止通道（0x05 [3]，等价官方 APP 的停止，面板会显示 T3）"},
    "device.stop_fallback": {"en": "Stop heating (fallback): target temperature set to 0 (0x03 index=4)",
                             "zh": "停止加热（备用）：目标温度置 0（0x03 index=4）"},
    "device.read_presets": {"en": "Read T1..T4 presets", "zh": "读 T1..T4 预设"},
    "device.write_name": {"en": "Write Bluetooth name {name}", "zh": "写蓝牙名 {name}"},
    "device.raw_send": {"en": "Raw frame send", "zh": "原始帧发送"},
    "device.raw_bytes": {"en": "raw bytes", "zh": "原始字节"},
    "device.poll_error": {"en": "Polling error: {err}", "zh": "轮询异常：{err}"},
    "device.refresh_failed": {"en": "Re-reading presets/repair parameters failed repeatedly; giving up for now",
                              "zh": "预设/维修参数补读连续失败，先放弃"},
    "device.status_short": {"en": "Status frame payload shorter than 11 bytes ({n})",
                            "zh": "状态帧 payload 不足 11 字节({n})"},
    "device.link_broken": {"en": "Link interrupted: {reason}", "zh": "链路中断：{reason}"},
})

# ---------------------------------------------------------------------------- connection
STRINGS.update({
    "conn.not_broadcast": {
        "en": "Device not advertising: it may be in use by the phone app, asleep, or powered off. "
              "Close the phone app / wake the device, then click \"Rescan and connect\".",
        "zh": "设备未广播：可能正被手机 APP 占用，或已进入休眠/断开电源。"
              "请先关闭手机 APP / 唤醒设备，再点「重新扫描并连接」。"},
    "conn.budget_hint": {
        "en": "Device not responding: it may be in use by the phone app. Turn off Bluetooth on the phone and try again. "
              "(This attempt took {elapsed}s, over the {budget}s budget; stopped retrying)",
        "zh": "设备未响应：可能正被手机 APP 占用，请关闭手机蓝牙后重试。"
              "（本次已用 {elapsed}s，超过 {budget}s 预算，已停止重试）"},
    "conn.connected": {"en": "Connected", "zh": "已连接"},
    "conn.reconnecting": {"en": "Reconnecting ({n}/{total})", "zh": "重连中(第 {n}/{total} 次)"},
    "conn.connecting": {"en": "Connecting ({n}/{total})", "zh": "连接中(第 {n}/{total} 次)"},
    "conn.failed": {"en": "Connection failed", "zh": "连接失败"},
    "conn.idle": {"en": "Not connected", "zh": "未连接"},
    "conn.what_connect": {"en": "connection", "zh": "连接"},
    "conn.what_reconnect": {"en": "reconnection", "zh": "重连"},
    "conn.cancelled": {"en": "Cancelled {what} (took {secs}s)", "zh": "已取消{what}（耗时 {secs}s）"},
    "conn.user_disconnect": {"en": "Disconnected by user", "zh": "用户主动断开"},
    "conn.link_down": {"en": "Link down", "zh": "链路断开"},
    "conn.retry_in": {"en": "Retrying in {delay}s (attempt {n}/{total})", "zh": "{delay}s 后重试（第 {n}/{total} 次）"},
    "conn.stage1": {"en": "① Looking up by address {address}", "zh": "①按地址查找 {address}"},
    "conn.stage1_error": {"en": "① Lookup error {err}", "zh": "①查找异常 {err}"},
    "conn.stage1_ok": {"en": "① Found by address and connected {name} ({address})",
                       "zh": "①按地址查找并连接成功 {name} ({address})"},
    "conn.stage1_missing": {"en": "① Address not in the system cache", "zh": "①系统缓存里没有该地址"},
    "conn.stage2": {"en": "② Direct connect {address}", "zh": "②直接连接 {address}"},
    "conn.stage2_error": {"en": "② Direct connect failed {err}", "zh": "②直连失败 {err}"},
    "conn.stage2_ok": {"en": "② Direct connect succeeded {address}", "zh": "②直接连接成功 {address}"},
    "conn.stage3": {"en": "③ Rescanning", "zh": "③重新扫描"},
    "conn.stage3_none": {"en": "③ Scan found no matching device", "zh": "③扫描未发现匹配设备"},
    "conn.stage3_ok": {"en": "③ Connected after scan {name} ({address})", "zh": "③扫描后连接成功 {name} ({address})"},
    "conn.connect_failed": {"en": "{tag} Connect failed {err}", "zh": "{tag}连接失败 {err}"},
    "conn.handshake_failed": {"en": "{tag} Handshake failed {err}", "zh": "{tag}握手失败 {err}"},
    "conn.what_type": {"en": " ({type} 0x{header})", "zh": "（{type} 0x{header}）"},
    "conn.what_no_reply": {"en": " (no reply to identify command)", "zh": "（识别命令无应答）"},
    "conn.not_hp20": {"en": "{tag} Connected, but the device was not identified as an HP20{what}",
                      "zh": "{tag}已连上但设备未识别为 HP20{what}"},
    "conn.scan": {"en": "Scanning {secs}s", "zh": "扫描 {secs}s"},
    "conn.scan_failed": {"en": "Scan failed: {err}", "zh": "扫描失败: {err}"},
})

# ---------------------------------------------------------------------------- selftest (--selftest output)
STRINGS.update({
    # must appear inside conn.budget_hint in the same language (the self-test and tests look for it)
    "conn.not_responding": {"en": "Device not responding", "zh": "设备未响应"},
    "st.banner": {"en": "=== HP20 controller self-test (simulated device, measured protocol) ===",
                  "zh": "=== HP20 上位机自检 (模拟设备, 实测协议) ==="},
    "st.none": {"en": "none", "zh": "无"},
    "st.scan_connect": {"en": "Scan and connect", "zh": "扫描并连接"},
    "st.handshake": {"en": "Handshake identify (cmd 0x00)", "zh": "握手识别 (cmd 0x00)"},
    "st.handshake_bytes": {"en": "Handshake frame bytes", "zh": "握手帧字节"},
    "st.ident_header": {"en": "Identify reply header tolerated", "zh": "识别应答头容错"},
    "st.read_presets": {"en": "Read presets (cmd 0x04)", "zh": "读预设 (cmd 0x04)"},
    "st.start_preset": {"en": "Start heating (channel preset only)", "zh": "开始加热（只用挡位预设）"},
    "st.start_preset_info": {"en": "T1 preset 66℃", "zh": "T1 预设 66℃"},
    "st.preset_only_05": {"en": "Preset only sends just 0x05", "zh": "只用预设时只发 0x05"},
    "st.start_custom": {"en": "Start heating (custom 60℃)", "zh": "开始加热（自定义 60℃）"},
    "st.start_custom_info": {"en": "T1 + target override", "zh": "T1 + 覆盖目标"},
    "st.custom_after_channel": {"en": "Custom target frame after channel select", "zh": "自定义目标帧在选挡位之后"},
    "st.write_ack_payload": {"en": "Write reply has payload", "zh": "写应答含 payload"},
    "st.read_status": {"en": "Read live status (cmd 0x0A)", "zh": "读实时状态 (cmd 0x0A)"},
    "st.n_frames": {"en": "{n} frames", "zh": "{n} 帧"},
    "st.temp_from_payload": {"en": "Temperature from payload[0:2]", "zh": "温度取 payload[0:2]"},
    "st.voltage": {"en": "[3:5] = input voltage x0.1V", "zh": "[3:5] = 输入电压 ×0.1V"},
    "st.target_w1": {"en": "Target temp = W1&0x3FF", "zh": "目标温度 = W1&0x3FF"},
    "st.mode_map": {"en": "Mode mapped as measured", "zh": "模式按实测映射"},
    "st.output_state": {"en": "Output state byte [5]", "zh": "输出状态字节 [5]"},
    "st.timer_packed": {"en": "Heating timer (base-64 packed)", "zh": "加热计时（64 进制打包）"},
    "st.timer_label": {"en": "Timer label follows mode", "zh": "计时标签随模式"},
    "st.power_pct": {"en": "Power share 0-100", "zh": "功率占比 0~100"},
    "st.no_fan": {"en": "No fan info in frame", "zh": "帧内无风扇信息"},
    "st.no_fan_info": {"en": "Status frame has no fan field (W2 bit13 disproved)",
                       "zh": "状态帧不含风扇字段（W2 bit13 已证伪）"},
    "st.power_w": {"en": "Supply/output power (W)", "zh": "供电/输出功率（W）"},
    "st.power_w_info": {"en": "output {power} / supply {supply}", "zh": "输出 {power} / 供电 {supply}"},
    "st.no_refresh": {"en": "No parameter re-reads while polling", "zh": "轮询期间不补读参数"},
    "st.no_refresh_ok": {"en": "{n} TX frames, no 0x04/0x0C", "zh": "{n} 帧 TX，无 0x04/0x0C"},
    "st.no_refresh_hit": {"en": "re-read commands seen {hit}", "zh": "出现补读命令 {hit}"},
    "st.stop": {"en": "Stop heating", "zh": "停止加热"},
    "st.stop_bytes": {"en": "Stop frame bytes", "zh": "停止帧字节"},
    "st.stopped": {"en": "After stop: power zero / target 0", "zh": "停止后功率归零/目标 0"},
    "st.fallback_stop": {"en": "Fallback stop path still present", "zh": "备用停止路径仍在"},
    "st.write_reflow": {"en": "Write reflow curve (cmd 0x06)", "zh": "写回流曲线 (cmd 0x06)"},
    "st.read_reflow": {"en": "Read reflow curve (cmd 0x07)", "zh": "读回流曲线 (cmd 0x07)"},
    "st.write_repair": {"en": "Write repair parameters (cmd 0x0B)", "zh": "写维修参数 (cmd 0x0B)"},
    "st.read_repair": {"en": "Read repair parameters (cmd 0x0C)", "zh": "读维修参数 (cmd 0x0C)"},
    "st.read_name": {"en": "Read device name (cmd 0x09)", "zh": "读设备名 (cmd 0x09)"},
    "st.sim_drop": {"en": "Self-test: simulated device dropped the link", "zh": "自检：模拟设备主动断开"},
    "st.reconnect": {"en": "Automatic reconnect after drop", "zh": "断线自动重连"},
    "st.reconnect_info": {"en": "state {state}, {n} new frames after reconnect",
                          "zh": "状态 {state}，重连后新增 {n} 帧"},
    "st.rehandshake": {"en": "Handshake again after reconnect", "zh": "重连后重新握手"},
    "st.events_logged": {"en": "Events logged after reconnect", "zh": "重连后有事件记录"},
    "st.n_entries": {"en": "{n} entries", "zh": "{n} 条"},
    "st.disconnect": {"en": "Disconnect", "zh": "断开连接"},
    "st.csv_power": {"en": "CSV has power column", "zh": "CSV 含功率列"},
    "st.csv_power_info": {"en": "header contains {col}, {n} rows", "zh": "表头含 {col}，{n} 行"},
    "st.csv_row": {"en": "CSV data row parses", "zh": "CSV 数据行可解析"},
    "st.csv_header": {"en": "CSV header fields", "zh": "CSV 表头字段"},
    "st.csv_bom": {"en": "CSV has UTF-8 BOM (Excel-safe)", "zh": "CSV 带 UTF-8 BOM（Excel 不乱码）"},
    "st.compact_header": {"en": "Compact CSV header matches phone app", "zh": "简洁 CSV 列头对齐手机 APP"},
    "st.compact_header_info": {"en": "{head}, {n} rows", "zh": "{head}，{n} 行"},
    "st.compact_row": {"en": "Compact CSV row format", "zh": "简洁 CSV 行格式"},
    "st.key_frames": {"en": "Key frames:", "zh": "关键帧:"},
    "st.conn_events": {"en": "Connection events:", "zh": "连接事件:"},
    "st.traffic": {"en": "Traffic: TX {tx} / RX {rx} frames; device stats {stats}",
                   "zh": "收发统计: TX {tx} / RX {rx} 帧；设备统计 {stats}"},
    "st.last_message": {"en": "Last device message: {msg}", "zh": "最后一条设备消息: {msg}"},
    "st.timer_base64": {"en": "Timer = base-64 packed", "zh": "计时 = 64 进制打包"},
    "st.budget": {"en": "Total connection budget enforced", "zh": "连接总预算生效"},
    "st.budget_info": {"en": "budget 0.9s, actual {spent}s, give_up text {hint}",
                       "zh": "预算 0.9s，实际 {spent}s，give_up 文案{hint}"},
    "st.present": {"en": "present", "zh": "有"},
    "st.missing": {"en": "missing", "zh": "缺"},
    "st.buttons": {"en": "Connect button usable after disconnect", "zh": "断开后连接按钮可用"},
    "st.buttons_info": {"en": "enabled after disconnect/scan; shows \"Cancel connect\" while connecting",
                        "zh": "断开/扫描完成 enabled，连接中显示「取消连接」"},
    "st.result": {"en": "Result: {verdict} ({passed}/{total})", "zh": "结果: {verdict} ({passed}/{total})"},
})

# ---------------------------------------------------------------------------- atk_hp20 (main window)
STRINGS.update({
    "app.title": {"en": "ALIENTEK HP20 Heating Plate Controller", "zh": "正点原子 HP20 加热台上位机"},
    "app.mode_log": {"en": "Mode: {mode}; target device header 0x{header}", "zh": "模式: {mode}；目标设备头 0x{header}"},
    "app.logs_dir": {"en": "Logs folder: {path}", "zh": "日志目录: {path}"},
    "app.error": {"en": "Error: {err}", "zh": "错误: {err}"},
    "ui.label_colon": {"en": "{label}:", "zh": "{label}："},
    "ui.list_sep": {"en": "; ", "zh": "；"},
    # temperature entry validation
    "temp.range_nan": {"en": "Temperature must be between {lo} and {hi}℃ (enter a number)",
                       "zh": "温度需在 {lo}~{hi}℃ 之间（请输入数字）"},
    "temp.range_got": {"en": "Temperature must be between {lo} and {hi}℃ (got {value})",
                       "zh": "温度需在 {lo}~{hi}℃ 之间（当前 {value}）"},
    "temp.empty": {"en": "empty", "zh": "空"},
    # top bar and status bar
    "top.device": {"en": "Device:", "zh": "设备:"},
    "top.scan": {"en": "Scan", "zh": "扫描"},
    "top.connect": {"en": "Connect", "zh": "连接"},
    "top.cancel_connect": {"en": "Cancel connect", "zh": "取消连接"},
    "top.disconnect": {"en": "Disconnect", "zh": "断开"},
    "top.rescan_connect": {"en": "Rescan and connect", "zh": "重新扫描并连接"},
    "bar.rate": {"en": "Poll {poll}s · write gap {gap}s", "zh": "轮询 {poll}s · 写间隔 {gap}s"},
    "bar.ready": {"en": "Ready", "zh": "就绪"},
    # tabs
    "tab.monitor": {"en": " Live monitor ", "zh": " 实时监控 "},
    "tab.heat": {"en": " Heating ", "zh": " 加热 "},
    "tab.reflow": {"en": " Reflow ", "zh": " 回流焊 "},
    "tab.repair": {"en": " Repair ", "zh": " 维修 "},
    "tab.device": {"en": " Device ", "zh": " 设备 "},
    "tab.raw": {"en": " Raw frame console ", "zh": " 原始帧控制台 "},
    "tab.diag": {"en": " Connection diagnostics ", "zh": " 连接诊断 "},
    # live monitor tab
    "mon.cur_temp": {"en": "Current temperature", "zh": "当前温度"},
    "mon.target_temp": {"en": "Target temperature", "zh": "目标温度"},
    "mon.mode": {"en": "Mode", "zh": "模式"},
    "mon.power_share": {"en": "Output power share {pct}%", "zh": "输出功率占比 {pct}%"},
    "mon.diag_idle": {"en": "Supply --W   Input --.-V   Power --W (--)   Output state --   Heating time --",
                      "zh": "供电 --W   输入 --.-V   当前功率 --W（--）   输出状态 --   加热时间 --"},
    "mon.diag": {"en": "Supply {supply}   Input {voltage}   Power {power}   Output state {state}   "
                       "{timer_label} {timer}",
                 "zh": "供电 {supply}   输入 {voltage}   当前功率 {power}   输出状态 {state}   "
                       "{timer_label} {timer}"},
    "mon.chart_waiting": {"en": "Chart: waiting for data", "zh": "曲线: 等待数据"},
    "mon.clear_chart": {"en": "Clear chart", "zh": "清空曲线"},
    "mon.save_chart": {"en": "Save chart", "zh": "保存图表"},
    "mon.gap_label": {"en": "->Write gap (s)", "zh": "->写间隔(s)"},
    "mon.poll_label": {"en": "->Poll interval (s)", "zh": "->轮询间隔(s)"},
    # CSV recording
    "csv.kind_full": {"en": "Full", "zh": "完整"},
    "csv.kind_compact": {"en": "Compact", "zh": "简洁"},
    "csv.kind_hint": {"en": "(Full = all fields; Compact = the phone app's three columns)",
                      "zh": "（完整=全部字段；简洁=对齐手机 APP 的三列）"},
    "csv.start": {"en": "Start recording", "zh": "开始记录"},
    "csv.stop": {"en": "Stop recording", "zh": "停止记录"},
    "csv.not_recording": {"en": "CSV: not recording", "zh": "CSV: 未记录"},
    "csv.recording": {"en": "CSV: recording → {name}", "zh": "CSV: 记录中 → {name}"},
    "csv.status_rows": {"en": "CSV: {name} ({rows} rows)", "zh": "CSV: {name} ({rows} 行)"},
    "csv.saved": {"en": "CSV saved {path} ({rows} rows)", "zh": "CSV 已保存 {path} ({rows} 行)"},
    # heating tab
    "heat.t5_box": {"en": "Temporary temperature T5", "zh": "临时温度 T5"},
    "heat.set_target": {"en": "Set target temperature", "zh": "设置目标温度"},
    "heat.presets_box": {"en": "Preset temperatures", "zh": "预设温度"},
    "heat.stop_channel_label": {"en": "{name} (stop heating):", "zh": "{name}（停止加热）:"},
    "heat.write": {"en": "Write", "zh": "写入"},
    "heat.read_presets": {"en": "Read all presets", "zh": "读取全部预设"},
    "heat.t4_note": {"en": "T4 (stop heating): the panel will show T3.", "zh": "T4（停止加热）：面板会显示 T3。"},
    "heat.channel_box": {"en": "Heating channel", "zh": "加热挡位切换"},
    "heat.channel": {"en": "Channel:", "zh": "挡位:"},
    "heat.custom_target": {"en": "Custom target", "zh": "自定义目标"},
    "heat.custom_target_temp": {"en": "Custom target temperature", "zh": "自定义目标温度"},
    "heat.channel_hint": {"en": "T{n} preset {preset}", "zh": "T{n} 预设 {preset}"},
    "heat.channel_hint_custom": {"en": "T{n} preset {preset}℃ → will be overridden by the custom target",
                                 "zh": "T{n} 预设 {preset}℃ → 将覆盖为自定义目标"},
    "heat.start": {"en": "Start heating", "zh": "开始加热"},
    "heat.stop": {"en": "Stop heating", "zh": "停止加热"},
    "heat.idle": {"en": "Current: not connected", "zh": "当前: 未连接"},
    "heat.status": {"en": "Current {cur}{unit} → target {target}{unit}, {mode}·{slot}, power {power}, "
                          "supply {supply} / input {voltage}",
                    "zh": "当前 {cur}{unit} → 目标 {target}{unit}，{mode}·{slot}，功率 {power}，"
                          "供电 {supply} / 输入 {voltage}"},
    "heat.start_failed": {"en": "Start heating: failed / no reply", "zh": "开始加热: 失败/无应答"},
    "heat.current_mode": {"en": " (current: {mode})", "zh": "（当前：{mode}）"},
    "heat.sent_not_heating": {
        "en": "Sent to the device (note: the device is in the standby/settings screen and may not start heating; "
              "switch it to the heating screen first){where}",
        "zh": "已下发到设备（注意：设备当前在待机/设置界面，可能不会开始加热；请先切到加热界面）{where}"},
    "heat.start_ok": {"en": "Start heating: OK", "zh": "开始加热: 成功"},
    "mode.status": {"en": "Current {mode}·{slot} / {timer_label} {timer}",
                    "zh": "当前 {mode}·{slot} / {timer_label} {timer}"},
    # reflow / repair tabs
    "reflow.box": {"en": "Reflow curve", "zh": "回流曲线"},
    "reflow.stage_ph": {"en": "Preheat PH", "zh": "预热 PH"},
    "reflow.stage_sk": {"en": "Soak SK", "zh": "恒温 SK"},
    "reflow.stage_rf": {"en": "Reflow RF", "zh": "回流 RF"},
    "reflow.stage_cl": {"en": "Cooling CL", "zh": "冷却 CL"},
    "reflow.write": {"en": "Write curve", "zh": "写曲线"},
    "reflow.read": {"en": "Read curve", "zh": "读曲线"},
    "reflow.idle": {"en": "Current -- / W2=----", "zh": "当前 -- / W2=----"},
    "repair.box": {"en": "Repair parameters", "zh": "维修参数"},
    "repair.write": {"en": "Write parameters", "zh": "写参数"},
    "repair.read": {"en": "Read parameters", "zh": "读参数"},
    "repair.idle": {"en": "Current --", "zh": "当前 --"},
    "reset.button": {"en": "Reset to defaults", "zh": "重置默认参数"},
    "reset.title": {"en": "Reset to defaults", "zh": "重置默认参数"},
    "reset.reflow_body": {
        "en": "Write the manual's factory values to the reflow curve?\n\n"
              "Preheat 150℃/120s, soak 180℃/90s, reflow 260℃/60s, cooling 80℃/300s",
        "zh": "把回流曲线写成手册出厂值？\n\n预热 150℃/120s，恒温 180℃/90s，回流 260℃/60s，冷却 80℃/300s"},
    "reset.repair_body": {
        "en": "Write the manual's factory values to the repair parameters?\n\n"
              "Debond 100℃/120s, Delam 80℃/120s, LAM 80℃/120s, Reballing 260℃/120s",
        "zh": "把维修参数写成手册出厂值？\n\n除胶 100℃/120s，分层 80℃/120s，贴合 80℃/120s，植球 260℃/120s"},
    "reset.reflow_label": {"en": "Reset reflow parameters", "zh": "重置回流参数"},
    "reset.repair_label": {"en": "Reset repair parameters", "zh": "重置维修参数"},
    "reset.what_reflow": {"en": "reflow parameters", "zh": "回流参数"},
    "reset.what_repair": {"en": "repair parameters", "zh": "维修参数"},
    "reset.failed": {"en": "Reset {what} failed: {msg}", "zh": "重置{what}失败：{msg}"},
    "reset.no_reply": {"en": "Reset {what} failed: no reply from the device", "zh": "重置{what}失败：设备无应答"},
    "reset.readback_failed": {"en": "Reset {what}: sent, but reading it back failed; please check",
                              "zh": "重置{what}：已下发，但读回失败，请检查"},
    "reset.mismatch": {"en": "Reset {what}: read-back doesn't match, please check (wrote {values}, read {got})",
                       "zh": "重置{what}：读回不一致，请检查（写入 {values}，读回 {got}）"},
    "reset.ok": {"en": "Reset {what}: reset and confirmed by read-back", "zh": "重置{what}：已重置并读回确认"},
    # device tab
    "dev.ident_box": {"en": "Identification", "zh": "识别结果"},
    "dev.not_identified": {"en": "Not identified", "zh": "未识别"},
    "dev.ident_detail_idle": {"en": "Device header --; GATT characteristics --", "zh": "设备头 --；GATT 特征 --"},
    "dev.ident_detail": {"en": "Device header 0x{header}; {chars}", "zh": "设备头 0x{header}；{chars}"},
    "dev.identify": {"en": "Identify again", "zh": "重新识别"},
    "dev.name_box": {"en": "Bluetooth name (fixed 20-byte ASCII)", "zh": "蓝牙名（固定 20 字节 ASCII）"},
    "dev.read": {"en": "Read", "zh": "读取"},
    "dev.name_empty": {"en": "Bluetooth name can't be empty", "zh": "蓝牙名不能为空"},
    "dev.detail_box": {"en": "Diagnostics", "zh": "诊断详情"},
    "dev.copy_all": {"en": "Copy all", "zh": "复制全部"},
    "dev.refresh_once": {"en": "Refresh once", "zh": "刷新一次"},
    "dev.auto_refresh": {"en": "Auto refresh", "zh": "自动刷新"},
    "dev.clear": {"en": "Clear", "zh": "清空"},
    "dev.clear_pin": {"en": "Clear selection", "zh": "清除选择"},
    "dev.snapshot_hint": {
        "en": "Read-only snapshot: latest sent/received frames + counters. To pin a third frame, select a line "
              "in the \"Raw frame console\" and click \"Decode selected frame\".",
        "zh": "只读快照：最近发送/接收两帧 + 计数；另可在「原始帧控制台」选中一条 →「解析选中帧」钉成第三段"},
    "ident.not_hp20_suffix": {"en": "  —— not an HP20!", "zh": "  —— 非 HP20！"},
    "ident.not_hp20_tip": {"en": "Device {type} is not an HP20; stopped sending commands",
                           "zh": "设备 {type} 不是 HP20，已停止发送命令"},
    "ident.not_hp20_log": {"en": "Non-HP20 device (0x{header}); no more automatic commands",
                           "zh": "非 HP20 设备（0x{header}），不再自动发命令"},
    "ident.ok": {"en": "Identified: {type}", "zh": "识别成功: {type}"},
    "params.presets": {"en": "Preset temperatures: {values}", "zh": "预设温度: {values}"},
    "params.reflow_read": {"en": "Reflow curve read back", "zh": "回流曲线已读回"},
    "params.repair_read": {"en": "Repair parameters read back", "zh": "维修参数已读回"},
    # diagnostics snapshot
    "debug.counts": {"en": "TX {tx} / RX {rx} / timeouts {timeouts} / retries {retries} / busy rejects {busy} / "
                           "empty acks {empty} / dropped {dropped} / reconnects {ok}/{tries} (ok/attempts)",
                     "zh": "TX {tx} / RX {rx} / 超时 {timeouts} / 重试 {retries} / 忙拒 {busy} / "
                           "空应答 {empty} / 丢帧 {dropped} / 重连 {ok}/{tries}（成功/尝试）"},
    "debug.where_tx": {"en": "TX→device", "zh": "TX→设备"},
    "debug.where_rx": {"en": "RX←device", "zh": "RX←设备"},
    "debug.pinned_title": {"en": "Selected frame (from the raw frame console  {where}  {stamp})",
                           "zh": "选中的帧（来自原始帧控制台  {where}  {stamp}）"},
    "debug.not_frame": {"en": "This record is not a complete frame", "zh": "该记录不是完整帧"},
    "debug.last_tx": {"en": "Latest sent", "zh": "最近发送"},
    "debug.last_rx": {"en": "Latest received", "zh": "最近接收"},
    "debug.no_tx": {"en": "no frame sent yet", "zh": "还没有发送过帧"},
    "debug.no_rx": {"en": "no frame received yet", "zh": "还没有收到过帧"},
    "debug.counters": {"en": "Counters", "zh": "计数"},
    "debug.copy_failed": {"en": "Copy failed: {err}", "zh": "复制失败：{err}"},
    "debug.copied": {"en": "Copied diagnostics snapshot ({n} characters)", "zh": "已复制诊断快照（{n} 字符）"},
    # raw frame console
    "raw.send": {"en": "Send", "zh": "发送"},
    "raw.build_send": {"en": "Build & send", "zh": "组帧发送"},
    "raw.clear_log": {"en": "Clear log", "zh": "清空日志"},
    "raw.save_log": {"en": "Save log", "zh": "保存日志"},
    "raw.pause_scroll": {"en": "Pause auto-scroll", "zh": "暂停自动滚动"},
    "raw.resume_scroll": {"en": "Resume auto-scroll", "zh": "恢复自动滚动"},
    "raw.paused": {"en": "Paused", "zh": "已暂停"},
    "raw.parse_selected": {"en": "Decode selected frame", "zh": "解析选中帧"},
    "raw.hex_odd": {"en": "HEX length must be even", "zh": "HEX 长度必须是偶数"},
    "raw.hex_bad": {"en": "Couldn't parse HEX", "zh": "HEX 解析失败"},
    "raw.raw_send": {"en": "Raw send", "zh": "原始发送"},
    "raw.built": {"en": "Built frame: {hex}", "zh": "组帧: {hex}"},
    "raw.select_frame": {"en": "Select one complete frame", "zh": "请选择一条完整帧"},
    "raw.decoded": {"en": "Decoded the selected {direction} frame ({stamp})", "zh": "已解析选中的 {direction} 帧（{stamp}）"},
    "raw.save_log_title": {"en": "Save frame log", "zh": "保存收发日志"},
    "raw.log_saved": {"en": "Saved {rows} lines to {path}", "zh": "已保存 {rows} 行到 {path}"},
    # connection diagnostics tab
    "diag.cancel_reconnect": {"en": "Cancel reconnect", "zh": "取消重连"},
    "diag.hint_idle": {
        "en": "Look here if you can't connect: the most common reason a device isn't advertising is that the phone "
              "app is using it, or it is asleep / powered off.",
        "zh": "连接不上时看这里：设备未广播最常见原因是正被手机 APP 占用，或已休眠/断电。"},
    "conn.connecting_detail": {"en": "Connecting · {detail}", "zh": "连接中 · {detail}"},
    # chart on screen
    "chart.waiting": {"en": "Waiting for temperature data…", "zh": "等待温度数据…"},
    "chart.info": {"en": "Samples {n} · supply {supply} · input {voltage} · output {power}W",
                   "zh": "样本 {n} · 供电 {supply} · 输入 {voltage} · 输出 {power}W"},
    "chart.axis_temp": {"en": "Temp ℃", "zh": "温度 ℃"},
    "chart.axis_power": {"en": "Power W", "zh": "功率 W"},
    "chart.legend": {"en": "— (red) temperature   -- target temperature   — (blue) power",
                     "zh": "— （红色）温度   -- 目标温度   — （蓝色）功率"},
    "export.dialog_title": {"en": "Save chart", "zh": "保存折线图"},
    "export.png_type": {"en": "PNG image", "zh": "PNG 图片"},
    "export.svg_type": {"en": "SVG vector image", "zh": "SVG 矢量图"},
    # scanning / connecting
    "scan.scanning": {"en": "Scanning…", "zh": "扫描中…"},
    "scan.done": {"en": "Scan complete: {n} devices (not filtered by name)", "zh": "扫描完成，共 {n} 个设备（未按名字过滤）"},
    "scan.manual_address": {"en": "(manual address)", "zh": "(手动地址)"},
    "scan.cli_address": {"en": "(command-line address)", "zh": "(命令行地址)"},
    "scan.select_first": {"en": "Scan and select a device first (or use --address / --name)",
                          "zh": "请先扫描并选择设备（或使用 --address / --name）"},
    "scan.no_auto_pick": {
        "en": "No device picked automatically: select one in the drop-down and click \"Connect\" "
              "(or start with --address / --name)",
        "zh": "未自动选择设备：请在下拉框里选中后点「连接」（或用 --address / --name 启动）"},
    "scan.found_pick": {
        "en": "Found {n} devices: select one in the drop-down and click \"Connect\" (or start with --address / --name)",
        "zh": "扫描到{n}个设备：请在下拉框里选中后点「连接」（或用 --address / --name 启动）"},
    "scan.cancelling": {"en": "Cancelling connection…", "zh": "正在取消连接…"},
    "label.auto_connect": {"en": "Auto connect", "zh": "自动连接"},
    # command buttons / input checks
    "input.not_number": {"en": "{what} must be a number", "zh": "{what} 必须是数字"},
    "input.nth_not_number": {"en": "{what}: value {n} is not a number", "zh": "{what} 第 {n} 个值不是数字"},
    "input.what_msg": {"en": "{what}: {msg}", "zh": "{what}：{msg}"},
    "label.set_target": {"en": "Set target temperature {value}℃", "zh": "设目标温度 {value}℃"},
    "label.write_preset": {"en": "Write T{n} = {value}℃", "zh": "写 T{n} = {value}℃"},
    "label.read_presets": {"en": "Read preset temperatures", "zh": "读预设温度"},
    "label.start_custom": {"en": "Start heating T{n} @ {target}℃ (custom)", "zh": "开始加热 T{n} @ {target}℃（自定义）"},
    "label.start_preset": {"en": "Start heating T{n} (channel preset)", "zh": "开始加热 T{n}（挡位预设）"},
    # poll / write intervals
    "interval.poll_bad": {"en": "Poll interval must be between {lo} and {hi} s; reverted to {cur}s",
                          "zh": "轮询间隔需在 {lo}~{hi} s 之间，已回退为 {cur}s"},
    "interval.poll_ok": {"en": "Poll interval {value}s applied", "zh": "轮询间隔 {value}s 已生效"},
    "interval.gap_bad": {"en": "Write gap must be between {lo} and {hi} s; reverted to {cur}s",
                         "zh": "写间隔需在 {lo}~{hi} s 之间，已回退为 {cur}s"},
    "interval.gap_ok": {"en": "Write gap {value}s applied", "zh": "写间隔 {value}s 已生效"},
    # submitting work
    "submit.failed_to_submit": {"en": "{label} could not be submitted: {err}", "zh": "{label} 无法提交: {err}"},
    "submit.failed": {"en": "{label} failed: {err}", "zh": "{label} 失败: {err}"},
    "submit.operation": {"en": "Operation", "zh": "操作"},
    "submit.ok": {"en": "OK", "zh": "成功"},
    "submit.no_reply": {"en": "failed / no reply", "zh": "失败/无应答"},
    # smoke run / startup errors
    "smoke.ran": {"en": "window created and ran for {secs}s", "zh": "窗口已创建并运行 {secs}s"},
    "gui.no_tk": {"en": "Could not load tkinter: {err}", "zh": "未能加载 tkinter: {err}"},
    "gui.no_window": {"en": "Could not create a window (no graphical environment?): {err}",
                      "zh": "无法创建窗口(无图形环境?): {err}"},
    # read-only probe (--probe)
    "probe.banner": {"en": "=== HP20 read-only probe: {target} ===", "zh": "=== HP20 只读探测：{target} ==="},
    "probe.ident": {"en": "Identify: {type}", "zh": "识别：{type}"},
    "probe.not_hp20": {"en": "Device is not an HP20 ({type}); stopping the probe", "zh": "设备不是 HP20（{type}），停止探测"},
    "probe.ident_no_reply": {"en": "Identify: no reply", "zh": "识别：无应答"},
    "probe.connect_failed": {"en": "Connection failed: {err}", "zh": "连接失败：{err}"},
    "probe.unknown_reason": {"en": "unknown reason", "zh": "未知原因"},
    "probe.exit2": {"en": "Exit code 2 = device not connected (CI can treat it as skipped)",
                    "zh": "退出码 2 = 未连上设备（CI 可当作跳过）"},
    "probe.address": {"en": "Device address: {address}   connect time: {secs}s",
                      "zh": "设备地址：{address}   连接耗时：{secs}s"},
    "probe.presets": {"en": "Presets T1..T4: {values}", "zh": "预设 T1..T4：{values}"},
    "probe.reflow": {"en": "Reflow curve: {values}", "zh": "回流曲线：{values}"},
    "probe.repair": {"en": "Repair parameters: {values}", "zh": "维修参数：{values}"},
    "probe.name": {"en": "Device name: {name}", "zh": "设备名：{name}"},
    "probe.no_status": {"en": "Status frame: none received within {secs}s (polling not working?)",
                        "zh": "状态帧：{secs}s 内没收到（轮询未生效？）"},
    "probe.status": {"en": "Status frame: RX {hex} => {summary}", "zh": "状态帧：RX {hex} => {summary}"},
    "probe.readonly_note": {"en": "(This command is read-only: it only sends 0x00/0x04/0x07/0x0C/0x09/0x0A and "
                                  "writes no parameters)",
                            "zh": "（本命令只读：只发 0x00/0x04/0x07/0x0C/0x09/0x0A，不写任何参数）"},
    "probe.total": {"en": "Total time: {secs}s", "zh": "总耗时：{secs}s"},
    # command line (--help) and --scan-only
    "cli.lang": {"en": "interface language: en (default) or zh", "zh": "界面语言：en（默认）或 zh"},
    "cli.sim": {"en": "use the in-process simulated device (no Bluetooth needed)", "zh": "使用进程内模拟设备(无需蓝牙)"},
    "cli.selftest": {"en": "non-GUI end-to-end self-test, exit code 0/1", "zh": "非 GUI 端到端自检, 退出码 0/1"},
    "cli.seconds": {"en": "SECONDS", "zh": "秒"},
    "cli.smoke": {"en": "open the window, run for N seconds, then close and print a verdict",
                  "zh": "起窗口运行 N 秒后自动关闭并打印结论"},
    "cli.scan_only": {"en": "only scan for BLE devices and print them", "zh": "只扫描 BLE 设备并打印"},
    "cli.address_or_name": {"en": "ADDRESS_OR_NAME", "zh": "地址或名称"},
    "cli.probe": {"en": "read-only check of a real device without the GUI (never writes; exit code 0/1/2)",
                  "zh": "无 GUI 的真机只读自检（只读、绝不写；退出码 0/1/2）"},
    "cli.address": {"en": "connect directly to this BLE address (skip scanning by name)",
                    "zh": "直接连接指定 BLE 地址(跳过按名扫描)"},
    "cli.name": {"en": "find the device by advertised name (substring match)", "zh": "按广播名查找设备(子串匹配)"},
    "cli.csv": {"en": "CSV recording path (default: logs/hp20_curve_*.csv)", "zh": "CSV 记录路径(默认: logs/hp20_curve_*.csv)"},
    "cli.log": {"en": "frame log file (default: memory only; can be saved from the UI)",
                "zh": "收发日志文件(默认仅内存, 可界面另存)"},
    "cli.gap": {"en": "minimum write-queue gap in seconds, default 0.015", "zh": "写队列最小间隔秒, 默认 0.015"},
    "cli.timeout": {"en": "command reply timeout in seconds, default 2.0", "zh": "命令应答超时秒, 默认 2.0"},
    "cli.retries": {"en": "retries after a command timeout, default 0", "zh": "命令超时重试次数, 默认 0"},
    "cli.connect_retries": {"en": "connect/reconnect backoff retries, default 4 (intervals 1/2/4/8s)",
                            "zh": "连接/重连退避重试次数, 默认 4 (间隔 1/2/4/8s)"},
    "cli.poll": {"en": "poll interval in seconds, default 0.125", "zh": "轮询间隔秒, 默认 0.125"},
    "cli.dev_id": {"en": "device ID inside the frame, HP20=0x09", "zh": "帧内设备 ID, HP20=0x09"},
    "cli.family": {"en": "family inside the frame, HP20=0x02", "zh": "帧内 family, HP20=0x02"},
    "scanonly.found": {"en": "Found {n} devices ({mode}):", "zh": "发现 {n} 个设备 ({mode}):"},
    "scanonly.col_address": {"en": "Address", "zh": "地址"},
    "scanonly.col_name": {"en": "Name", "zh": "名称"},
    "scanonly.col_services": {"en": "Advertised services", "zh": "广播服务"},
    "scanonly.hint1": {"en": "Tip: the model is judged by the cmd 0x00 handshake reply (HP20 = payload 09 02), "
                             "not by the Bluetooth name;",
                       "zh": "提示: 型号靠 cmd 0x00 握手应答判定（HP20 = payload 09 02），不靠蓝牙名；"},
    "scanonly.hint2": {"en": "direct: python atk_hp20.py --address <address>   by name: --name HP20",
                       "zh": "直连: python atk_hp20.py --address <地址>   按名: --name HP20"},
})
