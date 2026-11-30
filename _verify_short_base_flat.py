# -*- coding: utf-8 -*-
"""验证「止损触发后的合约单不再标记持仓」（合成单测，不碰真实台账/快照/数据）。

monkeypatch TICKETS 到临时台账、_acct_perp_held_coins 到模拟账户、_load_short_base 到
模拟段状态，验证 short_opened / short_base_opened 在止损触发后正确排除：
  1. 快照不可用（None）→ 降级纯台账（不排除）
  2. 账户里已无该币 → short_opened（突破层空头）排除
  3. 段状态 stopped=True → short_base_opened 排除（本地状态，最可靠）
  4. 账户里已无该币 → short_base_opened 排除
  5. 账户还有 + 未止损 → 保留（正常持有）
"""
import json
import os
import tempfile

import live_signals as LS

tmp = tempfile.mkdtemp(prefix="sb_flat_")
LS.TICKETS = os.path.join(tmp, "_tickets.json")


def write_tickets(items):
    with open(LS.TICKETS, "w", encoding="utf-8") as f:
        json.dump({"items": items}, f, ensure_ascii=False)


# 场景 1：快照不可用 → 降级纯台账（空头底仓 BTC/NEAR、突破层空头 SOL 都在）
write_tickets([
    {"id": 1, "coin": "BTC", "kind": "开空头底仓", "status": "done"},
    {"id": 2, "coin": "NEAR", "kind": "开空头底仓", "status": "done"},
    {"id": 3, "coin": "SOL", "kind": "开仓", "side": -1, "status": "done"},
])
LS._acct_perp_held_coins = lambda: None
LS._load_short_base = lambda: {}
assert LS.short_base_opened() == {"BTC", "NEAR"}, "快照不可用该降级纯台账"
assert LS.short_opened() == {"SOL"}, "快照不可用该降级（突破层）"
print("1. 快照不可用 → 降级纯台账        OK")

# 场景 2：账户里已无 SOL（止损平了）→ 突破层空头排除
LS._acct_perp_held_coins = lambda: {"BTC", "NEAR"}
LS._load_short_base = lambda: {}
assert LS.short_opened() == set(), "账户里没有的突破层空头该排除"
print("2. 突破层空头：账户无仓 → 排除     OK")

# 场景 3：BTC stopped=True（止损触发）→ 排除，即使账户快照还有 BTC
LS._acct_perp_held_coins = lambda: {"BTC", "NEAR"}
LS._load_short_base = lambda: {"BTC": {"stopped": True}, "NEAR": {"stopped": False}}
assert LS.short_base_opened() == {"NEAR"}, "stopped=True 该排除（本地状态优先）"
print("3. 空头底仓：stopped=True → 排除   OK")

# 场景 4：账户里已无 NEAR（止损/手动平了）→ 排除
LS._acct_perp_held_coins = lambda: {"BTC"}
LS._load_short_base = lambda: {"BTC": {"stopped": False}, "NEAR": {"stopped": False}}
assert LS.short_base_opened() == {"BTC"}, "账户无仓的空头底仓该排除"
print("4. 空头底仓：账户无仓 → 排除       OK")

# 场景 5：账户还有 + 未止损 → 正常保留
LS._acct_perp_held_coins = lambda: {"BTC", "NEAR"}
LS._load_short_base = lambda: {"BTC": {"stopped": False}, "NEAR": {"stopped": False}}
assert LS.short_base_opened() == {"BTC", "NEAR"}, "正常持有该保留"
print("5. 正常持有 → 保留                 OK")

print("\nALL PASS")
