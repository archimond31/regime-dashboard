# -*- coding: utf-8 -*-
"""验证空头底仓「开仓单 drop 后重发」兜底（P0-1，合成单测，不碰真实台账/数据）。

monkeypatch TICKETS 到临时台账、SHORT_BASE_SIG 到临时目录，复现 main() 动作段分支，
验证：
  1. 冷启动不追旧段（回归，确认没破坏）
  2. 段切换正常开空头底仓
  3. 工单被 drop → 同段下一轮重发（重新锚定）
  4. 工单 open（未处理）→ 不重发
  5. 工单 done（真开）→ 不重发开仓（走平仓分支）
  6. done 后又 drop 一张 → 不重发（真开过，opened=True）
"""
import json
import os
import tempfile

import live_signals as LS

tmp = tempfile.mkdtemp(prefix="sb_drop_")
LS.SHORT_BASE_SIG = os.path.join(tmp, "_short_base_sig.json")
LS.TICKETS = os.path.join(tmp, "_tickets.json")


def write_tickets(items):
    with open(LS.TICKETS, "w", encoding="utf-8") as f:
        json.dump({"items": items}, f, ensure_ascii=False)


def mkrow(c, rs):
    return {"c": c, "regime_start": rs, "short_base": True,
            "short_base_cold": None, "blood_label": "cross_fix_down",
            "base_full": 100, "short_base_stop": 50000.0,
            "short_base_stopped": False, "state": "DOWN", "action": "空仓"}


def run(rows):
    """复现 main() 动作段分支（含 P0-1 的 drop 重发）。"""
    _sbo = LS.short_base_opened()
    _sb_sig = LS._load_short_base_sig()
    for o in rows:
        c = o["c"]
        rs = o.get("regime_start") or ""
        r = _sb_sig.setdefault(c, {})
        if o.get("short_base"):
            prev = r.get("seen")
            if prev is None:
                r["seen"] = rs
                r["skipped"] = rs
                o["short_base_cold"] = True
            elif prev != rs:
                r["seen"] = rs
                if c not in _sbo and r.get("open") != rs:
                    o["action"] = "开空头底仓"
                    r["open"] = rs
            else:
                if r.get("skipped") == rs:
                    o["short_base_cold"] = True
                elif c not in _sbo and r.get("open") == rs \
                        and LS._short_base_open_dropped(c):
                    o["action"] = "开空头底仓"
                    o["note"] = "前一张被放弃，重新锚定重发"
        elif c in _sbo:
            o["action"] = "平空头底仓"
    LS._save_short_base_sig(_sb_sig)
    return rows


# ---- _short_base_open_dropped 单测 ----
write_tickets([])
assert LS._short_base_open_dropped("BTC") is False, "无工单不该判 drop"
write_tickets([{"id": 1, "coin": "BTC", "kind": "开空头底仓", "status": "drop"}])
assert LS._short_base_open_dropped("BTC") is True, "drop 该判 True"
write_tickets([{"id": 1, "coin": "BTC", "kind": "开空头底仓", "status": "open"}])
assert LS._short_base_open_dropped("BTC") is False, "open 不该判 drop"
write_tickets([{"id": 1, "coin": "BTC", "kind": "开空头底仓", "status": "done"}])
assert LS._short_base_open_dropped("BTC") is False, "done（真开）不该判 drop"
# done 后又 drop 一张 → opened=True → 不重发
write_tickets([
    {"id": 1, "coin": "BTC", "kind": "开空头底仓", "status": "done"},
    {"id": 2, "coin": "BTC", "kind": "开空头底仓", "status": "drop"},
])
assert LS._short_base_open_dropped("BTC") is False, "真开过不该判 drop"
print("0. _short_base_open_dropped 单测  OK")

# ---- 分支复现 ----
# 重置 sig 文件
if os.path.exists(LS.SHORT_BASE_SIG):
    os.remove(LS.SHORT_BASE_SIG)

# 1. 冷启动不追旧段（回归）
r = run([mkrow("BTC", "2025-10-25")])
assert r[0]["action"] == "空仓" and r[0]["short_base_cold"] is True
print("1. 冷启动不追旧段              OK")

# 2. 段切换正常开
write_tickets([])
r = run([mkrow("BTC", "2025-11-28")])
assert r[0]["action"] == "开空头底仓", f"段切换该开：{r[0]['action']}"
assert r[0]["short_base_cold"] is None
print("2. 段切换正常开空头底仓        OK")

# 3. 工单被 drop → 同段重发
write_tickets([{"id": 1, "coin": "BTC", "kind": "开空头底仓", "status": "drop"}])
r = run([mkrow("BTC", "2025-11-28")])
assert r[0]["action"] == "开空头底仓", f"drop 后该重发：{r[0]['action']}"
assert "重新锚定" in (r[0].get("note") or "")
print("3. drop 后重发（重新锚定）     OK")

# 4. 重发后新工单是 open → 不再重发
write_tickets([{"id": 2, "coin": "BTC", "kind": "开空头底仓", "status": "open"}])
r = run([mkrow("BTC", "2025-11-28")])
assert r[0]["action"] == "空仓", f"open 工单不该重发：{r[0]['action']}"
print("4. open 工单（未处理）不重发   OK")

# 5. 工单 done → 不重发开仓（走平仓分支）
write_tickets([{"id": 2, "coin": "BTC", "kind": "开空头底仓", "status": "done"}])
r = run([mkrow("BTC", "2025-11-28")])
assert r[0]["action"] != "开空头底仓", "done 后不该重发开仓"
print("5. done（真开）不重发开仓      OK")

# 6. done 后又 drop 一张 → 不重发（opened=True）
write_tickets([
    {"id": 2, "coin": "BTC", "kind": "开空头底仓", "status": "done"},
    {"id": 3, "coin": "BTC", "kind": "开空头底仓", "status": "drop"},
])
r = run([mkrow("BTC", "2025-11-28")])
assert r[0]["action"] != "开空头底仓", "真开过不因 drop 重发"
print("6. 真开过 + 再 drop 不重发     OK")

print("\nALL PASS")
