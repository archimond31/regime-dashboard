#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P0 开机自启 + 心跳路径回归（2026-12-01）。

守三件事：
  1. shell:startup 的入口存在、指向项目里的 start_monitor.cmd；
  2. start_monitor.cmd 先探测 47653 再启动，且用 start /min（不是 Start-Process）；
  3. monitor.py 的心跳函数在成功轮调用，dry-run 不绑端口、不真发 ping。

运行：python _verify_p0_startup.py
不发邮件、不启动 monitor、不碰 47653 端口锁。
"""
import io
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

FAIL = []
PASS = []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def main():
    startup = os.path.join(
        os.environ.get("APPDATA",
                       os.path.join(os.path.expanduser("~"), "AppData", "Roaming")),
        "Microsoft", "Windows", "Start Menu", "Programs", "Startup")
    entry = os.path.join(startup, "RegimeMonitor.cmd")
    launcher = os.path.join(HERE, "deploy", "start_monitor.cmd")
    mon = os.path.join(HERE, "monitor.py")

    # --- 1. 开机入口 ---
    check("1 开机入口存在", os.path.exists(entry), entry)
    if os.path.exists(entry):
        txt = open(entry, encoding="ascii", errors="replace").read()
        check("1a 入口指向 start_monitor.cmd", "start_monitor.cmd" in txt)
        check("1b 入口含项目绝对路径", "regime_rsi_ema_strategy" in txt)

    # --- 2. 启动脚本 ---
    check("2 启动脚本存在", os.path.exists(launcher), launcher)
    if os.path.exists(launcher):
        txt = open(launcher, encoding="ascii", errors="replace").read()
        check("2a 先探测 47653", "connect_ex" in txt and "47653" in txt)
        check("2b 已运行则跳过", "goto :already" in txt)
        check("2c 用 start /min 而非 Start-Process",
              re.search(r"start\s+\"RegimeMonitor\"\s+/min", txt) is not None
              and "Start-Process" not in txt)
        check("2d 支持 --dry", "--dry" in txt and "WOULD START" in txt)
        check("2e Python 指向独立安装", "Python313" in txt)

    # --- 3. monitor 心跳函数 ---
    check("3 monitor.py 存在", os.path.exists(mon))
    code = open(mon, encoding="utf-8").read()
    check("3a 成功轮调用心跳", "heartbeat(logger)" in code)
    check("3b dry 分支在端口锁之前",
          code.find("--dry-heartbeat") < code.find("guard.bind"))
    check("3c 心跳失败不影响主流程", "不影响主流程" in code)

    import monitor as M
    check("3d 默认未配心跳时返回 None", M.read_heartbeat_url() is None)

    # 用一个临时 heartbeat.url 验证读取逻辑（不改生产文件，不发 ping）
    orig = M.HB_URL
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as f:
            f.write("# comment\nhttps://hc-ping.com/test-uuid\n")
            tmp = f.name
        M.HB_URL = tmp
        check("3e 读 URL 跳过注释行", M.read_heartbeat_url() == "https://hc-ping.com/test-uuid")

        # PowerShell 5.1 的 Set-Content -Encoding UTF8 会写 BOM；必须吃掉
        with tempfile.NamedTemporaryFile("wb", delete=False) as f:
            f.write(b"\xef\xbb\xbfhttps://hc-ping.com/bom-uuid\n")
            tmp_bom = f.name
        M.HB_URL = tmp_bom
        check("3e2 UTF-8 BOM 不污染 URL",
              M.read_heartbeat_url() == "https://hc-ping.com/bom-uuid")
        M.HB_URL = tmp  # 恢复给下面的 dry-run 用例

        buf = io.StringIO()
        import logging
        lg = logging.getLogger("verify_hb")
        lg.handlers = [logging.StreamHandler(buf)]
        lg.setLevel(logging.INFO)
        M.heartbeat(lg, dry=True)
        check("3f dry-run 不真发 ping、只回显", "https://hc-ping.com/test-uuid" in buf.getvalue())
    finally:
        M.HB_URL = orig
        for p in (tmp, tmp_bom):
            if p and os.path.exists(p):
                os.unlink(p)

    print("\n" + "=" * 60)
    if FAIL:
        print(f"{len(FAIL)} FAILED / {len(PASS)} passed:")
        for n in FAIL:
            print("  -", n)
        return 1
    print(f"ALL {len(PASS)} CHECKS PASS —— 开机自启 + 心跳路径就绪")
    return 0


if __name__ == "__main__":
    sys.exit(main())
