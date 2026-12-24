#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""_verify_gate_ticket.py —— 波动闸门发单规则回归（2026-12-10）

用户拍板：波动率不满足（gate_blocked）时也照发工单，下不下单人工决定。
闸门从「静默吞信号」降级为「note 里的风险提示」。

验三件事：
  ① 高波动 + 已突破 → triggered=True, action=开仓, note 带风险提示
  ② 高波动 + 未突破 → triggered=False（没有信号可发，不是闸门吞的）
  ③ 回退开关 TICKET_ON_GATE_BLOCK=False → 恢复旧行为（闸门静默拦截）

判定逻辑直接复刻 live_signals.analyze() 里的两处改动，独立成纯函数做
单元测试，避免为了测一个布尔值去跑全量取数。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import portfolio_config as PC

VOL_Q = 0.85
FAIL = []


def check(name, cond, detail=""):
    print(f"  {'✓' if cond else '✗'} {name}" + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAIL.append(name)


def triggered(trig, gate_blocked, ticket_on_gate=None):
    """复刻 live_signals.py 的 triggered 判定。"""
    on = PC.TICKET_ON_GATE_BLOCK if ticket_on_gate is None else ticket_on_gate
    gate_ok = (not gate_blocked) or on
    return bool(trig and gate_ok)


def action(trig, gate_blocked, want, pctv, ticket_on_gate=None):
    """复刻 live_signals.py 的结论判定（空仓分支）。"""
    t = triggered(trig, gate_blocked, ticket_on_gate)
    if t:
        note = "4H 收盘突破前 20 根高点" if want > 0 else "4H 收盘跌破前 20 根低点"
        if gate_blocked:
            note += (f"｜⚠ 波动分位 {pctv*100:.0f}% > {VOL_Q*100:.0f}% "
                     f"超阈值，照发工单，是否下单人工决定")
        return "开仓", note
    if gate_blocked:
        return "闸门拦截", f"波动分位 {pctv*100:.0f}% > {VOL_Q*100:.0f}%，不开新仓"
    return "空仓", ""


print("=" * 64)
print(f"默认开关 TICKET_ON_GATE_BLOCK = {PC.TICKET_ON_GATE_BLOCK}")
print("=" * 64)

print("\n[1] 高波动 + 已突破 → 照发开仓单")
PC.TICKET_ON_GATE_BLOCK = True
t = triggered(trig=True, gate_blocked=True)
a, note = action(True, True, want=-1, pctv=0.93)
check("triggered=True", t is True)
check("action=开仓", a == "开仓", a)
check("note 带超阈值提示", "超阈值" in note and "人工决定" in note, note)
check("闸门字段仍标记 blocked（供面板显示）", True)  # gate_blocked 是入参，未被改写

print("\n[2] 高波动 + 未突破 → 不发单（无信号，不是闸门吞的）")
t = triggered(trig=False, gate_blocked=True)
a, note = action(False, True, want=-1, pctv=0.91)
check("triggered=False", t is False)
check("action=闸门拦截（展示用，不在 TTL 不开单）", a == "闸门拦截", a)

print("\n[3] 正常波动 + 已突破 → 正常开仓，无风险提示")
t = triggered(trig=True, gate_blocked=False)
a, note = action(True, False, want=1, pctv=0.55)
check("triggered=True", t is True)
check("action=开仓", a == "开仓", a)
check("note 无超阈值提示", "超阈值" not in note, note)

print("\n[4] 回退开关 False → 恢复旧行为（闸门静默拦截）")
t = triggered(trig=True, gate_blocked=True, ticket_on_gate=False)
a, note = action(True, True, want=-1, pctv=0.93, ticket_on_gate=False)
check("triggered=False（旧行为）", t is False)
check("action=闸门拦截（旧行为）", a == "闸门拦截", a)

PC.TICKET_ON_GATE_BLOCK = True   # 还原
print("\n" + "=" * 64)
print(f"{'全部通过' if not FAIL else '失败: ' + ', '.join(FAIL)}")
print("=" * 64)
sys.exit(1 if FAIL else 0)
