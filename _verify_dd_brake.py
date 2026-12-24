#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""_verify_dd_brake.py —— 组合级回撤熔断的稳健性检验

核心命题：
  P1 固定比例降杠杆**不改变回本时间**，只等比缩收益与回撤 → Calmar 不变
  P2 回撤熔断是**非对称**的（跌了砍、回升就补），所以能改善 Calmar
  P3 但 Z9 的改善有多少来自 2022 单次事件？去掉 2022 还剩多少？

五段：
  【1】恒定杠杆对照（×0.85 / ×0.70 / ×0.55）—— 验证 P1
  【2】阈值敏感性扫描（15/20/25/30/35）—— 看是否单调，最优点是否在边界
  【3】去掉 2022 重算 —— 验证 P3
  【4】触发次数与在场时间 —— 摩擦是否失控
  【5】滚动 250 日窗口胜率
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bt_skeleton as BT
import portfolio_config as PC
import vol_target as VT
from _proto_4h import atr_wilder
from fetch_binance_vision import load_bars, to_daily
from fetch_hyperliquid import load_hype
from strategy_1h_rsi import align_regime_safe, regime_and_blood
from test_regime_fit import agg4h

CAP = 500_000
F4 = BT.FUND_DAILY / 6.0
START_NAV = "2020-09-01"
ALL12 = ["BTC", "ETH", "SOL", "BNB", "XRP", "LINK", "UNI", "AAVE",
         "HYPE", "ZEC", "DOGE", "NEAR"]
W = PC.weights_for(CAP)
TGT = min(1.0, sum(W.values()))
YEARS = list(range(2020, 2027))


def pad(s, n, right=True):
    s = str(s)
    return s.ljust(n) if right else s.rjust(n)


def load_coin(c):
    if c == "HYPE":
        b4 = [dict(x, date=x["date"][:10]) for x in load_hype("4h")]
        d1 = [dict(x, date=x["date"][:10]) for x in load_hype("1d")]
    else:
        b = load_bars(c, "1h", tail=False)
        b4 = agg4h(b)
        d1 = to_daily(b)
    reg, blood = regime_and_blood(d1)
    rg4 = align_regime_safe(b4, reg)
    bl4 = align_regime_safe(b4, blood)
    atr = atr_wilder(b4, 14)
    sig, trades = BT.signals(b4, rg4, atr, vol_q=BT.VOL_Q, coin=c, blood4=bl4)
    return dict(b4=b4, d1=d1, rg4=rg4, sig=sig, trades=trades, atr=atr, bl4=bl4)


print("加载 12 币 …", flush=True)
DATA = {c: load_coin(c) for c in ALL12}
COEF = {c: VT.coef_series(DATA[c]["b4"]) for c in ALL12}
print("加载完成\n", flush=True)


def new_bseq(c):
    D = DATA[c]
    return BT.base_series(D["b4"], D["d1"], D["rg4"])


NAVS = {}
for c in ALL12:
    b4, rg4, sig = DATA[c]["b4"], DATA[c]["rg4"], DATA[c]["sig"]
    b = new_bseq(c)
    pv = []
    for k in range(len(b4)):
        rg = rg4[k]
        coef = COEF[c][k] * VT.KAPPA
        if rg == "UP":
            p = b[k] + BT.ADD * sig[k]
        elif rg == "RANGE":
            p = b[k]
        elif rg == "DOWN":
            p = BT.ADD * sig[k]
        else:
            p = 0.0
        pv.append(p * coef)
    qv = PC.CAP_4H_WORST.get(c) or 1e12
    w = W.get(c, 0.09)
    nav, res = 1.0, {}
    k0 = next((k for k, x in enumerate(b4) if x["date"] >= START_NAV), len(b4))
    for k in range(k0 + 1, len(b4)):
        r = b4[k]["close"] / b4[k - 1]["close"] - 1
        x = 1 + pv[k] * r
        nav *= x if x > 0 else 0.0
        base_k = b[k] * COEF[c][k] * VT.KAPPA
        sl = pv[k] - base_k if rg4[k] != "DOWN" else pv[k]
        if F4 and sl:
            nav *= (1 - F4 * sl)
        if pv[k] != pv[k - 1]:
            d = abs(pv[k] - pv[k - 1])
            nav *= (1 - BT.COST * d)
            nav *= (1 - 100 / 1e4 * math.sqrt(nav * CAP * max(w, 1e-6) * d / qv) * d)
        res[b4[k]["date"]] = nav
    NAVS[c] = res
FIRST = {c: min(NAVS[c]) for c in ALL12}
ALLD = sorted(set().union(*[set(NAVS[c]) for c in ALL12]))


def make_asym(cut_at, cut_to, reb_by):
    st = {"low": 0.0}

    def f(dd, g):
        st["low"] = min(st["low"], dd)
        if g >= 1.0 and dd <= -cut_at:
            return cut_to, "cut"
        if g < 1.0 and dd >= st["low"] + reb_by:
            st["low"] = dd
            return 1.0, "restore"
        if g < 1.0 and dd > -cut_at / 2:
            st["low"] = dd
            return 1.0, "restore"
        return g, None
    return f


def run(brake=None, const_lev=1.0, rebal=True):
    last, units, cq, cash, out = {}, {}, None, 0.0, []
    v, hwm, gate, gate_used = 1.0, 1.0, 1.0, 1.0
    ncut = nrest = 0
    gate_days = 0.0
    for dt_ in ALLD:
        live = [c for c in ALL12 if FIRST[c] <= dt_]
        if not live:
            continue
        sw = sum(W[c] for c in live)
        uw = {c: W[c] / sw * TGT for c in live}
        for c in live:
            if dt_ in NAVS[c]:
                last[c] = NAVS[c][dt_]
        if units:
            v = cash + sum(units.get(c, 0.0) * last.get(c, 1.0) for c in live)
            if brake is not None:
                g, ev = brake(v / hwm - 1, gate)
                if ev == "cut":
                    ncut += 1
                elif ev == "restore":
                    nrest += 1
                gate = g
            gate_days += (1.0 if gate < 0.999 else 0.0)
        q = (int(dt_[:4]), (int(dt_[:7][5:]) or 1) - 1) if False else \
            (int(dt_[:4]), (int(dt_[5:7]) - 1) // 3)
        need = (cq is None) or (q != cq) or (set(units) != set(live)) \
            or (abs(gate * const_lev - gate_used) > 1e-9)
        if need:
            wsum = sum(uw.values())
            lev = gate * const_lev
            if units:
                g_ = sum(abs(v * uw[c] * lev - units.get(c, 0.0) * last[c])
                         for c in live) / max(v, 1e-12) / 2
                v *= (1 - min(g_, 1.0) * 7e-4)
            cash = v * max(0.0, 1.0 - wsum * lev)
            units = {c: v * uw[c] * lev / last[c] for c in live}
            cq = q
            gate_used = lev
        v = cash + sum(units.get(c, 0.0) * last.get(c, 1.0) for c in live)
        hwm = max(hwm, v)
        out.append((dt_, v))
    return out, ncut, nrest, gate_days / max(len(out), 1)


def stats(cv, drop_years=()):
    import datetime as dt
    if drop_years:
        # 坑：不能从中间删点 —— 剩下的 2021 末净值与 2023 初净值之间会形成跳空，
        # 被当成一次单日暴跌。正确做法是从被剔除年份的次年起**重新起算**。
        cut = max(drop_years)
        cv = [p for p in cv if int(p[0][:4]) > cut]
    VAL = [x[1] for x in cv]
    DTS = [x[0] for x in cv]
    if not VAL:
        return None
    hwm, mdd, pk_at, tr_i = VAL[0], 0.0, 0, 0
    pk_i = 0
    for i, v in enumerate(VAL):
        if v > hwm:
            hwm, pk_i = v, i
        if v / hwm - 1 < mdd + 1e-12:
            mdd, pk_at, tr_i = v / hwm - 1, pk_i, i
    y0 = dt.date.fromisoformat(DTS[0])
    y1 = dt.date.fromisoformat(DTS[-1])
    yrs = max((y1 - y0).days / 365.25, 1e-9)
    cagr = (VAL[-1] / VAL[0]) ** (1 / yrs) - 1
    ys = {}
    for y in YEARS:
        v = [p for p in cv if p[0][:4] == str(y)]
        if len(v) >= 5:
            ys[y] = v[-1][1] / v[0][1] - 1
    return dict(final=VAL[-1], mdd=mdd, cagr=cagr,
                calmar=cagr / abs(mdd) if mdd else 0,
                pnl=sum(CAP * r for r in ys.values()), ys=ys,
                peak=DTS[pk_at], trough=DTS[tr_i])


base_cv, _, _, _ = run()
S0 = stats(base_cv)

# ---------- 【1】恒定杠杆对照 ----------
print("=" * 100)
print("【1】恒定杠杆对照：等比降杠杆能不能改善 Calmar？（验证 P1）")
print("=" * 100)
print(pad("杠杆", 8) + pad("累计", 11) + pad("净值", 10) + pad("最大回撤", 11)
      + pad("复利年化", 11) + pad("Calmar", 9))
print("-" * 100)
print(pad("1.00", 8) + pad("%+.0f 万" % (S0["pnl"] / 1e4), 11)
      + pad("%.2f×" % S0["final"], 10) + pad("%.1f%%" % (S0["mdd"] * 100), 11)
      + pad("%+.1f%%" % (S0["cagr"] * 100), 11) + pad("%.2f" % S0["calmar"], 9))
for lev in (0.85, 0.70, 0.55):
    cv, _, _, _ = run(None, lev)
    s = stats(cv)
    print(pad("%.2f" % lev, 8) + pad("%+.0f 万" % (s["pnl"] / 1e4), 11)
          + pad("%.2f×" % s["final"], 10) + pad("%.1f%%" % (s["mdd"] * 100), 11)
          + pad("%+.1f%%" % (s["cagr"] * 100), 11) + pad("%.2f" % s["calmar"], 9))
print("\n  → 若 Calmar 基本不动，说明降杠杆只是等比缩小，没有风险效率增益。")

# ---------- 【2】阈值扫描 ----------
print("\n" + "=" * 100)
print("【2】阈值敏感性（快降快回，砍半，回升 8pp 回满）")
print("=" * 100)
print(pad("触发线", 9) + pad("累计", 11) + pad("最大回撤", 11) + pad("复利年化", 11)
      + pad("Calmar", 9) + pad("触发", 8) + pad("恢复", 8) + pad("半仓天数", 11))
print("-" * 100)
print(pad("无（基线）", 9) + pad("%+.0f 万" % (S0["pnl"] / 1e4), 11)
      + pad("%.1f%%" % (S0["mdd"] * 100), 11) + pad("%+.1f%%" % (S0["cagr"] * 100), 11)
      + pad("%.2f" % S0["calmar"], 9))
SCAN = {}
for cut in (0.15, 0.20, 0.25, 0.30, 0.35):
    cv, nc, nr, gd = run(make_asym(cut, 0.5, 0.08))
    s = stats(cv)
    SCAN[cut] = (s, nc, nr, gd)
    print(pad("%.0f%%" % (cut * 100), 9) + pad("%+.0f 万" % (s["pnl"] / 1e4), 11)
          + pad("%.1f%%" % (s["mdd"] * 100), 11) + pad("%+.1f%%" % (s["cagr"] * 100), 11)
          + pad("%.2f" % s["calmar"], 9) + pad(nc, 8) + pad(nr, 8)
          + pad("%.0f%%" % (gd * 100), 11))

# ---------- 【3】去掉 2022 ----------
print("\n" + "=" * 100)
print("【3】从 2023 年初重新起算：熔断的改善是否全靠 2022 那一次熊市？（验证 P3）")
print("=" * 100)
print(pad("口径", 24) + pad("累计", 11) + pad("最大回撤", 11) + pad("Calmar", 9)
      + pad("回撤区间", 26))
print("-" * 100)
cv9, _, _, _ = run(make_asym(0.25, 0.5, 0.08))
S9 = stats(cv9)
s_b = stats(base_cv, drop_years=(2022,))
s_9 = stats(cv9, drop_years=(2022,))


def row(lab, s):
    print(pad(lab, 24) + pad("%+.0f 万" % (s["pnl"] / 1e4), 11)
          + pad("%.1f%%" % (s["mdd"] * 100), 11) + pad("%.2f" % s["calmar"], 9)
          + pad(f"{s['peak'][:7]}→{s['trough'][:7]}", 26))


row("基线 全样本", S0)
row("Z9   全样本", S9)
row("基线 2023 起", s_b)
row("Z9   2023 起", s_9)
print(f"\n  全样本：Z9 相对基线 {(S9['pnl']-S0['pnl'])/1e4:+.0f} 万，"
      f"Calmar {S9['calmar']-S0['calmar']:+.2f}")
print(f"  2023 起：Z9 相对基线 {(s_9['pnl']-s_b['pnl'])/1e4:+.0f} 万，"
      f"Calmar {s_9['calmar']-s_b['calmar']:+.2f}")
print("  → 若 2023 起 Calmar 增益消失，说明它本质是「2022 保险」，只保一次。")

# ---------- 【4】摩擦 ----------
print("\n" + "=" * 100)
print("【4】Z9（25% 触发）摩擦检查")
print("=" * 100)
s, nc, nr, gd = SCAN[0.25]
print(f"  6.21 年触发 {nc} 次砍仓 / {nr} 次回满 → 平均每年 {nc/6.21:.1f} 次")
print(f"  半仓（含以下）天数占比 {gd*100:.0f}%")
print(f"  每次触发调仓成本约 7bp × 换手 25% ≈ 2bp（可忽略）")

# ---------- 【5】滚动 250 日 ----------
print("\n" + "=" * 100)
print("【5】滚动 250 日窗口：Z9 是否稳定优于基线")
print("=" * 100)
V0 = [x[1] for x in base_cv]
V9 = [x[1] for x in cv9]
win = tot = 0
for i in range(0, len(V0) - 250, 20):
    r0 = V0[i + 250] / V0[i] - 1
    r9 = V9[i + 250] / V9[i] - 1
    tot += 1
    if r9 > r0:
        win += 1
print(f"  窗口数 {tot}（步长 20 天）　Z9 优于基线 {win} 个 = {win/tot:.0%}")
print(f"  解读：熔断是**保险**，不是 alpha。它在下跌窗口赢、上涨窗口输，")
print(f"  胜率低于 50% 是正常的 —— 关键看它赢的时候赢多少。")
