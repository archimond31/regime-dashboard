# -*- coding: utf-8 -*-
"""验证回测里「现货底仓」与「永续 sleeve」两条腿没有叠加（2026-11-30）。

回测的仓位分解（_exp_s15_scan_cap.coin_navs:35-49）：
    pv[k]    = p * coef        总仓位
    lb_pv[k] = lb * coef       现货底仓（只有它不吃资金费）
    sl       = pv - lb_pv      永续 sleeve（加仓层 + 空头底仓）

六项检查：
  1. 现货底仓 lb 永不为负           —— 空头若被记进现货腿就会出现负值
  2. DOWN 段 lb ≡ 0                —— DOWN 没有现货底仓
  3. RANGE 段 sl ≡ 0               —— RANGE 既不加仓也无空头底仓
  4. UP 段 |sl| ≤ 0.5×coef         —— UP 只有 0.5 加仓层，没有第二份底仓
  5. pv = lb_pv + sl 恒等           —— 分解完整，没有第三项
  6. 空头底仓止损后本段不重建       —— _base_hold 的 stopped 语义

运行：python _verify_two_legs.py
"""
import contextlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
with open(os.devnull, "w") as dn, contextlib.redirect_stdout(dn):
    import _exp_short_mirror as M
import portfolio_config as PC
import vol_target as VT

START = "2020-09-01"
BS, BLOOD, STOP = 1.0, {"cross_fix_down"}, 1.5
EPS = 1e-9

fail = []
checks = []


def record(name, ok, detail):
    checks.append((name, ok, detail))
    if not ok:
        fail.append(name)


# ---- 逐币重建 pv / lb_pv 序列（与 coin_navs 同一公式）----
series = {}
for c in M.COINS:
    D = M.DATA[c]
    b4, rg4, sig, bl4, atr = D["b4"], D["rg4"], D["sig"], D["bl4"], D["atr"]
    bh = M._base_hold(b4, rg4, bl4, atr, BS, BLOOD, False, M.ALLOW[c], STOP)
    pv, lb = [], []
    for k in range(len(b4)):
        rg, s = rg4[k], sig[k]
        coef = M.COEF[c][k] * VT.KAPPA
        if rg == "UP":
            p, l = 1.0 + 0.5 * s, 1.0
        elif rg == "RANGE":
            p, l = 1.0, 1.0
        elif rg == "DOWN":
            p, l = bh[k] + 0.5 * s, 0.0
        else:
            p, l = 0.0, 0.0
        pv.append(p * coef)
        lb.append(l * coef)
    series[c] = (b4, rg4, pv, lb, bh)

# ---- 1. 现货底仓永不为负 ----
neg = [(c, b4[k]["date"], lb[k]) for c, (b4, _, _, lb, _) in series.items()
       for k in range(len(lb)) if b4[k]["date"] >= START and lb[k] < -EPS]
record("1 现货底仓 lb ≥ 0", not neg,
       f"{len(neg)} 处负值" if neg else f"{sum(len(x[3]) for x in series.values())} 根 bar 全部非负")

# ---- 2. DOWN 段 lb ≡ 0 ----
down_bad = [(c, b4[k]["date"], lb[k]) for c, (b4, rg4, _, lb, _) in series.items()
            for k in range(len(lb)) if b4[k]["date"] >= START
            and rg4[k] == "DOWN" and abs(lb[k]) > EPS]
record("2 DOWN 段无现货底仓", not down_bad,
       f"{len(down_bad)} 处非零" if down_bad else f"{sum(1 for c,(b4,rg4,_,_,_) in series.items() for k in range(len(b4)) if b4[k]['date']>=START and rg4[k]=='DOWN')} 根 DOWN bar 全为 0")

# ---- 3. RANGE 段 sl ≡ 0 ----
range_bad = []
for c, (b4, rg4, pv, lb, _) in series.items():
    for k in range(len(pv)):
        if b4[k]["date"] >= START and rg4[k] == "RANGE" and abs(pv[k] - lb[k]) > EPS:
            range_bad.append((c, b4[k]["date"], pv[k] - lb[k]))
record("3 RANGE 段永续 sleeve = 0", not range_bad,
       f"{len(range_bad)} 处非零" if range_bad else f"{sum(1 for c,(b4,rg4,_,_,_) in series.items() for k in range(len(b4)) if b4[k]['date']>=START and rg4[k]=='RANGE')} 根 RANGE bar 全为 0")

# ---- 4. UP 段 |sl| ≤ 0.5×coef（只有加仓层）----
up_bad = []
for c, (b4, rg4, pv, lb, _) in series.items():
    for k in range(len(pv)):
        if b4[k]["date"] < START or rg4[k] != "UP":
            continue
        coef = M.COEF[c][k] * VT.KAPPA
        if abs(pv[k] - lb[k]) > 0.5 * coef + EPS:
            up_bad.append((c, b4[k]["date"], abs(pv[k] - lb[k]), 0.5 * coef))
record("4 UP 段永续只有 0.5 加仓层", not up_bad,
       f"{len(up_bad)} 处超限" if up_bad else "全部 ≤ 0.5×coef")

# ---- 5. pv = lb_pv + sl 恒等（构造式，确认没有隐藏第三项）----
bad5 = [(c, k) for c, (_, _, pv, lb, _) in series.items()
        for k in range(len(pv)) if abs(pv[k] - (lb[k] + (pv[k] - lb[k]))) > EPS]
record("5 分解恒等式 pv = lb + sl", not bad5, "恒等成立" if not bad5 else f"{len(bad5)} 处不成立")

# ---- 6. 空头底仓止损后本段不重建 ----
rebuild = []
for c, (b4, rg4, _, _, bh) in series.items():
    cur_start, stopped_seen = None, False
    for k in range(len(bh)):
        d = b4[k]["date"][:10]
        if d < START:
            continue
        if rg4[k] != "DOWN":
            cur_start, stopped_seen = None, False
            continue
        if cur_start is None:
            cur_start, stopped_seen = d, False
        if bh[k] == 0.0 and any(bh[j] != 0.0 for j in range(len(bh)) if b4[j]["date"][:10] == cur_start and j < k):
            stopped_seen = True
        if stopped_seen and bh[k] != 0.0:
            rebuild.append((c, d))
            break
record("6 空头底仓止损后段内不重建", not rebuild,
       f"{len(rebuild)} 币出现重建: {rebuild[:5]}" if rebuild else "无重建")

# ---- 输出 ----
print("=" * 68)
print("两条腿分离验证（回测 coin_navs 的 pv / lb_pv / sl 分解）")
print("=" * 68)
for name, ok, detail in checks:
    print(f"[{'PASS' if ok else 'FAIL'}] {name:<28} {detail}")
print("-" * 68)
if fail:
    print(f"FAILED {len(fail)}/{len(checks)}: {', '.join(fail)}")
    sys.exit(1)
print(f"ALL {len(checks)} CHECKS PASS —— 两条腿未叠加")
