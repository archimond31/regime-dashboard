#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""常驻监控：跑起来就一直等，每根 4H 收盘后 5 分钟自动算一遍信号。

用法：
    python monitor.py              # 前台常驻，Ctrl+C 退出
    python monitor.py --once       # 只跑一次就退出（调试用）
    python monitor.py --dry-heartbeat  # 只验证心跳配置，不跑信号、不绑端口

开机自启：由 shell:startup 里的 RegimeMonitor.cmd 调用 deploy/start_monitor.cmd。
注意 **不能在 WorkBuddy agent 里用 Start-Process 起 monitor.py** —— 4 秒后会被
job object 清掉；开机自启走的是 Windows 登录脚本，不受该限制。

它做的事：
    1. 启动立刻跑一次（这根本 4H 若已算过，run_signal 内部 0.3 秒就跳过）
    2. 算出下一根 4H 的收盘时刻，睡到那时候
    3. 重复，永不退出（除非你 Ctrl+C）

为什么不「睡 4 小时再睡 4 小时」：
    每一轮都重新计算目标时刻，而不是累计 sleep。系统休眠、时钟漂移之后会自动
    重新对齐，不会一天天偏下去 —— 累计 sleep 跑到第三天就已经偏出好几分钟了。

和 Windows 计划任务的关系（二选一，不能同开）：
    计划任务 RegimeSignal4H 目前是 Disabled —— 本脚本是唯一入口。
    两者都会在 4H 收盘后 5 分钟跑，同开会让同一根 4H 算出两封邮件
    （台账只按 bar 去重，同一秒双启动两边都还没写台账，去重挡不住）。
    想换回计划任务（不怕关窗口、不怕重启）：
        deploy\\task_ctl.cmd on
    想再切回来：
        deploy\\task_ctl.cmd off
"""
import datetime as dt
import json
import logging
import os
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LOGDIR = os.path.join(HERE, "logs")
LOG = os.path.join(LOGDIR, "monitor.log")
LOCK_PORT = 47653          # 单实例锁：端口被占 = 已经有一个在跑了
HOLD_STATE = os.path.join(HERE, ".holdings_state.json")   # 持仓监控「今天跑过没」
HB_URL = os.path.join(HERE, "deploy", "heartbeat.url")    # 外部心跳 ping URL
UTC = dt.timezone.utc
BJ = dt.timezone(dt.timedelta(hours=8))
DELAY_MIN = 5              # 4H 收盘后再等 5 分钟（等交易所把最后一根 K 线落盘）


def now():
    return dt.datetime.now(UTC)


def floor4(t):
    """把时刻向下取整到 4H 边界（UTC 00/04/08/12/16/20）。"""
    return t.replace(hour=t.hour // 4 * 4, minute=0, second=0, microsecond=0)


def next_run(t=None):
    """下一次该跑的时刻（UTC）。

    边界 00/04/08/... 各对应一个跑点 00:05/04:05/08:05。
    若当前刚好落在 [边界, 边界+5min) 内，下一班就是边界+5min（马上）；
    否则跳到下一个边界的 +5min。
    """
    t = t or now()
    base = floor4(t)
    cand = base + dt.timedelta(minutes=DELAY_MIN)
    if cand <= t:
        cand = base + dt.timedelta(hours=4, minutes=DELAY_MIN)
    return cand


def read_heartbeat_url():
    """读 deploy/heartbeat.url 的第一行有效 URL。没有就是没配，返回 None。

    和 run_signal.cmd 里那段 for /f 等价（一行、只 URL、# 开头当注释）。
    UTF-8 BOM 必须吃掉：PowerShell 5.1 的 `Set-Content -Encoding UTF8` 会写 BOM，
    用 utf-8 读会把 \\ufeff 留在 URL 前面，curl 静默失败还看不出来。
    UUID 等同口令，不写进日志，只在 dry-run 里回显。
    """
    try:
        with open(HB_URL, encoding="utf-8-sig") as f:
            for line in f:
                s = line.strip()
                if s and not s.startswith("#"):
                    return s
    except Exception:                       # noqa: BLE001 文件不存在=没配，静默降级
        pass
    return None


def heartbeat(logger, dry=False):
    """成功跑完一轮后 ping 一次外部心跳。失败绝不-impact 主流程。

    为什么放在 monitor.py 而不是 run_signal.cmd：
        迁到常驻模式后 monitor 直接 subprocess 调 run_signal.py，根本不经过 cmd，
        cmd 里的心跳块一次都不会执行。放在这里才真能证明「进程活着」。

    dry=True 时只打印会 ping 什么，不真发（--dry-heartbeat 走这条）。
    """
    url = read_heartbeat_url()
    if not url:
        logger.info("心跳：未配置 heartbeat.url（no-op）")
        return
    if dry:
        logger.info("[dry] 心跳会 ping：%s", url)
        return
    # curl 在本机 cmd 里已验证可用；-f 让 4xx/5xx 也算失败，-m 超时 10s
    try:
        devnull = subprocess.DEVNULL
        r = subprocess.run(["curl", "-fsS", "-m", "10", "-o", str(devnull), url],
                           cwd=HERE, stdout=devnull, stderr=devnull, timeout=15)
        if r.returncode == 0:
            logger.info("心跳：已 ping")
        else:
            logger.warning("心跳 ping 失败，退出码 %s（不影响主流程）", r.returncode)
    except Exception as e:                  # noqa: BLE001 心跳挂了绝不拖垮监控
        logger.warning("心跳 ping 异常：%s: %s（不影响主流程）", type(e).__name__, e)


def run_once(logger):
    """跑一遍 run_signal.py，把它的输出原样收进日志。"""
    t0 = time.time()
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, "-u", "run_signal.py"],
                       cwd=HERE, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    for line in ((r.stdout or "") + (r.stderr or "")).splitlines():
        if line.strip():
            logger.info("  " + line)
    dur = time.time() - t0

    if r.returncode == 0:
        logger.info(f"本轮结束，耗时 {dur:.1f}s")
        heartbeat(logger)          # 只在成功轮 ping；失败/未跑都算沉默，外部才会告警
        return 0

    logger.warning(f"本轮失败，退出码 {r.returncode}，耗时 {dur:.1f}s —— 发故障告警")
    try:
        subprocess.run([sys.executable, "alert_fail.py", str(r.returncode)],
                       cwd=HERE, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120)
    except Exception as e:                  # noqa: BLE001
        logger.warning(f"告警脚本也没跑成：{type(e).__name__}: {e}")
    return r.returncode


def run_holdings(logger):
    """每日一次现货持仓监控（日线级别，不需要跟着 4H 跑）。

    按北京日期去重：每天第一班（通常是北京 08:05）跑，之后几班直接跳过。
    失败不写状态文件，下一班自动重试。
    """
    today_bj = dt.datetime.now(BJ).strftime("%Y-%m-%d")
    try:
        with open(HOLD_STATE, encoding="utf-8") as f:
            if json.load(f).get("date") == today_bj:
                return
    except Exception:                       # noqa: BLE001  文件不存在/坏了都当没跑过
        pass

    logger.info("持仓监控：北京 %s 尚未跑过，开始", today_bj)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    try:
        r = subprocess.run([sys.executable, "-u", "holdings_watch.py", "--mail"],
                           cwd=HERE, env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=900)
    except Exception as e:                  # noqa: BLE001
        logger.warning("持仓监控启动失败：%s: %s", type(e).__name__, e)
        return
    for line in ((r.stdout or "") + (r.stderr or "")).splitlines():
        if line.strip():
            logger.info("  " + line)
    if r.returncode == 0:
        with open(HOLD_STATE, "w", encoding="utf-8") as f:
            json.dump({"date": today_bj,
                       "ts": dt.datetime.now(BJ).strftime("%Y-%m-%d %H:%M")}, f)
    else:
        logger.warning("持仓监控失败，退出码 %s —— 下一班重试", r.returncode)


def setup_log(logger):
    os.makedirs(LOGDIR, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s",
                            datefmt="%Y-%m-%d %H:%M:%S")
    fh = logging.FileHandler(LOG, encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(fh)
    logger.addHandler(sh)
    logger.setLevel(logging.INFO)


def main():
    logger = logging.getLogger("monitor")
    setup_log(logger)

    # dry 验证放在端口锁之前：此时可能已有一个 monitor 在跑，不能去抢 47653。
    if "--dry-heartbeat" in sys.argv:
        logger.info("=== 心跳 dry-run（不跑信号、不绑端口、不真发 ping）===")
        heartbeat(logger, dry=True)
        logger.info("=== dry-run 结束 ===")
        return 0

    # 单实例：绑一个本地端口当锁。进程退出时 socket 自动释放，不会留下死锁文件。
    guard = socket.socket()
    try:
        guard.bind(("127.0.0.1", LOCK_PORT))
        guard.listen(1)
    except OSError:
        logger.error("已经有一个 monitor 在跑了（端口 %d 被占）。要重开请先关掉那个。",
                     LOCK_PORT)
        return 1

    logger.info("=" * 62)
    logger.info("监控启动　解释器 %s", sys.executable)
    logger.info("日志：%s", LOG)
    logger.info("计划任务 RegimeSignal4H 已停用，本进程是唯一入口（Ctrl+C 即停）")

    def safe_run():
        """一轮跑挂了也不能把常驻进程带走 —— 记下来，下一班照跑。"""
        try:
            run_once(logger)
        except Exception:                  # noqa: BLE001
            logger.exception("本轮抛出未捕获异常，已吞掉；下一班继续")
        try:
            run_holdings(logger)           # 每天一次，按北京日期去重
        except Exception:                  # noqa: BLE001
            logger.exception("持仓监控抛出未捕获异常，已吞掉；下一班继续")

    safe_run()
    if "--once" in sys.argv:
        logger.info("--once 已跑完，退出")
        return 0

    try:
        while True:
            target = next_run()
            left = (target - now()).total_seconds()
            logger.info("下一班 %s（北京），还有 %.1f 小时",
                        target.astimezone(BJ).strftime("%m-%d %H:%M"), left / 3600)
            while True:
                left = (target - now()).total_seconds()
                if left <= 0:
                    break
                # 分段睡：既能让 Ctrl+C 及时响应，也能在系统休眠后重新对齐
                time.sleep(min(left, 60))
            safe_run()
    except KeyboardInterrupt:
        logger.info("收到 Ctrl+C，监控退出")
        return 0
    finally:
        guard.close()


if __name__ == "__main__":
    sys.exit(main())
