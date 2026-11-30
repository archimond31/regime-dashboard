# -*- coding: utf-8 -*-
"""验证「已止损平仓的永续单不再出现在当前持仓表」（合成单测，不碰真实台账/账户）。

2026-11-30 用户指出 LINK/XRP 多单已止损、账户已无仓，页面「当前持仓」表却还印着
两行「已执行·待入库」。根因：那两行读 `perp_by_coin()`（纯台账 done 推），止损后
平仓工单没 done → 台账还在场。`perp_by_coin_real()` 用账户持仓集合 override。

配对 `acct_perp_held_coins` 验证 5 场景：
  1. 快照读不到（None）→ 降级纯台账（LINK/XRP 仍在，历史行为）
  2. 账户确实无仓（空集）→ override 生效，两笔幽灵仓被过滤
  3. 账户还有 LINK、没了 XRP → 只留 LINK
  4. 账户还有两笔 → 都保留
  5. 台账口径 `perp_by_coin()` 不受影响（诊断脚本仍能用它做对照）
"""
import ticket as TK

_ITEMS = [
    {"id": 1, "coin": "LINK", "kind": "开仓", "side": 1, "status": "done",
     "notional": 40.0, "fill_notional": 40.0, "fill_px": 9.5010, "stop": 9.1746, "bar": "11-27 12:00"},
    {"id": 2, "coin": "XRP", "kind": "开仓", "side": 1, "status": "done",
     "notional": 141.0, "fill_notional": 141.0, "fill_px": 0.97860, "stop": 0.94589, "bar": "11-27 16:00"},
]
_orig = TK.acct_perp_held_coins

# 1. 快照读不到 → 降级纯台账
TK.acct_perp_held_coins = lambda **kw: None
assert set(TK.perp_by_coin_real(_ITEMS)) == {"LINK", "XRP"}, "降级该保留台账两笔"
print("1. 快照读不到 → 降级纯台账        OK")

# 2. 账户确实无仓（空集）→ 幽灵仓全过滤
TK.acct_perp_held_coins = lambda **kw: set()
assert TK.perp_by_coin_real(_ITEMS) == {}, "账户已无仓该过滤掉两笔幽灵仓"
print("2. 账户无仓 → 幽灵仓全过滤        OK")

# 3. 账户还有 LINK、没了 XRP → 只留 LINK
TK.acct_perp_held_coins = lambda **kw: {"LINK"}
assert set(TK.perp_by_coin_real(_ITEMS)) == {"LINK"}, "只留账户还持有的 LINK"
print("3. 部分平仓 → 只留账户有的        OK")

# 4. 账户还有两笔 → 都保留
TK.acct_perp_held_coins = lambda **kw: {"LINK", "XRP"}
assert set(TK.perp_by_coin_real(_ITEMS)) == {"LINK", "XRP"}, "账户还有该全留"
print("4. 账户都有 → 都保留              OK")

# 5. 台账口径不受影响（诊断脚本仍能用）
TK.acct_perp_held_coins = lambda **kw: set()
assert set(TK.perp_by_coin(_ITEMS)) == {"LINK", "XRP"}, "台账口径不该被 override 动"
print("5. 台账口径 perp_by_coin 不受影响 OK")

TK.acct_perp_held_coins = _orig
print("\nALL PASS")
