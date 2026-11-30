# -*- coding: utf-8 -*-
"""验证空头底仓「冷启动不追旧段」语义（合成单测，不碰真实台账/数据）。

直接 import live_signals 的真实持久化函数（_load_short_base_sig / _save_short_base_sig），
把 SHORT_BASE_SIG 指到临时目录，再复现 main() 里那段「空头底仓动作」的分支逻辑，
验证四个场景：
  1. 冷启动首次观测旧段 → 记 seen/skipped，不开仓，标 cold
  2. 同段后续轮次 → 持续标 cold，仍不开
  3. 段切换（regime_start 变化）→ 正常开空头底仓，不标 cold
  4. 已开段同段 → 不重复开、不标 cold
  5. 段切换但上个空头底仓未平（c in _sbo）→ 不开、也不误标 cold（skipped 精确区分）
"""
import os
import tempfile

import live_signals as LS

tmp = tempfile.mkdtemp(prefix="cold_skip_")
LS.SHORT_BASE_SIG = os.path.join(tmp, "_short_base_sig.json")
# 冷启动：没有任何 done 的空头底仓开/平记录
LS.short_base_opened = lambda: set()


def mkrow(c, rs, sb=True):
    return {"c": c, "regime_start": rs, "short_base": sb,
            "short_base_cold": None, "blood_label": "cross_fix_down",
            "base_full": 100, "short_base_stop": 50000.0,
            "short_base_stopped": False, "state": "DOWN", "action": "空仓"}


def run(rows, sbo=None):
    _sbo = sbo if sbo is not None else LS.short_base_opened()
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
                    o["note"] = "..."
                    r["open"] = rs
            else:
                if r.get("skipped") == rs:
                    o["short_base_cold"] = True
        elif c in _sbo:
            pass
    LS._save_short_base_sig(_sb_sig)
    return rows


# 1. 冷启动首次观测旧段（BTC 段起点 10-25）
r = run([mkrow("BTC", "2025-10-25")])
assert r[0]["action"] == "空仓", f"冷启动不该开：{r[0]['action']}"
assert r[0]["short_base_cold"] is True, "冷启动应标 cold"
print("1. 冷启动不追旧段             OK")

# 2. 同段后续轮次
r = run([mkrow("BTC", "2025-10-25")])
assert r[0]["action"] == "空仓", f"同段不该开：{r[0]['action']}"
assert r[0]["short_base_cold"] is True, "同段应持续标 cold"
print("2. 同段持续标不追             OK")

# 3. 段切换 → 正常开
r = run([mkrow("BTC", "2025-11-28")])
assert r[0]["action"] == "开空头底仓", f"段切换该开：{r[0]['action']}"
assert r[0]["short_base_cold"] is None, "段切换不该标 cold"
print("3. 段切换正常开空头底仓       OK")

# 4. 已开段同段 → 不重复开
r = run([mkrow("BTC", "2025-11-28")])
assert r[0]["action"] == "空仓", f"已开段不该重开：{r[0]['action']}"
assert r[0]["short_base_cold"] is None, "已开段不该标 cold"
print("4. 已开段不重复开             OK")

# 5. 段切换但上个空头底仓未平（c in _sbo）→ 不开、也不误标 cold
r = run([mkrow("BTC", "2025-12-03")], sbo={"BTC"})
assert r[0]["action"] == "空仓", f"未平不该开：{r[0]['action']}"
assert r[0]["short_base_cold"] is None, "未平场景不该误标 cold（skipped 精确区分）"
# 同段后续也不该标 cold
r = run([mkrow("BTC", "2025-12-03")], sbo={"BTC"})
assert r[0]["short_base_cold"] is None, "未平后同段仍不该标 cold"
print("5. 段切换未平：不开且不误标    OK")

print("\nALL PASS")
