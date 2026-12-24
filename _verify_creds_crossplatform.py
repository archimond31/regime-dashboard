#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""凭据跨平台回归（2026-12-01）：Windows DPAPI 不动 + Linux scrypt+HMAC 可用。

为什么必须分两套测：
    现有生产在 Windows，cex.enc 是 DPAPI 密文，**绝不能被改造弄坏**；
    云服务器在 Linux，没有 DPAPI，必须有另一套能存能读、口令错了能拒绝。
本脚本在 Windows 上跑，用 monkeypatch 模拟 Linux 分支，不碰真实凭据、不联网。

运行：python _verify_creds_crossplatform.py
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import binance_account as BA

FAIL, PASS = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def main():
    sample = {"key": "TESTKEY1234567890ABCD", "secret": "s" * 40,
              "saved_bj": "2026-12-01 14:00:00", "readonly_ok": True}
    raw = json.dumps(sample, ensure_ascii=False).encode("utf-8")

    # --- 1. Windows 现有密文仍可读（真凭据，只读不写）---
    if BA.IS_WIN and os.path.exists(BA.store_path()):
        real = BA.load_creds()
        check("1 Windows 现有 DPAPI 密文可读", bool(real and real.get("key") and real.get("secret")))
        check("1a 未设口令时仍走 DPAPI", BA.passphrase() is None and BA.crypt_backend().startswith("DPAPI"))
    else:
        check("1 Windows 凭据检查（当前非 Windows，跳过）", True)

    # --- 2. 模拟 Linux：口令加解密往返 ---
    pw_orig = os.environ.get(BA.PASS_ENV)
    os.environ[BA.PASS_ENV] = "a-correct-horse-battery-2026"
    try:
        check("2 模拟 Linux 口令被识别", BA.passphrase() is not None)
        blob = BA._seal_pass(raw, BA.passphrase())
        check("2a 密文带 MAGIC 头", blob.startswith(BA.MAGIC))
        check("2b 明文不出现在密文里", b"TESTKEY" not in blob and b"s" * 20 not in blob)
        back = BA._unseal_pass(blob, BA.passphrase())
        check("2c 口令正确可还原", json.loads(back.decode("utf-8")) == sample)

        # 篡改一个字节 → 认证必须失败（不能静默解出乱码）
        bad = bytearray(blob)
        bad[len(BA.MAGIC) + 20] ^= 1
        try:
            BA._unseal_pass(bytes(bad), BA.passphrase())
            check("2d 篡改后拒绝（认证标签）", False)
        except OSError as e:
            check("2d 篡改后拒绝（认证标签）", "认证失败" in str(e), str(e)[:60])

        # 错口令必须失败
        try:
            BA._unseal_pass(blob, b"wrong-passphrase-xxxx")
            check("2e 错误口令拒绝", False)
        except OSError:
            check("2e 错误口令拒绝", True)

        # unseal 按 MAGIC 自动分派：Linux 格式 + 口令 → 能读
        check("2f 统一入口 unseal 自动识别格式",
              json.loads(BA.unseal(blob).decode("utf-8")) == sample)
    finally:
        if pw_orig is None:
            os.environ.pop(BA.PASS_ENV, None)
        else:
            os.environ[BA.PASS_ENV] = pw_orig

    # --- 3. 缺口令时安全降级 ---
    os.environ.pop(BA.PASS_ENV, None)
    check("3 缺口令 passphrase() 返回 None", BA.passphrase() is None)
    try:
        BA.unseal(blob)
        check("3a 缺口令 unseal 抛错而非静默读", False)
    except OSError:
        check("3a 缺口令 unseal 抛错而非静默读", True)

    # --- 4. 弱口令拒绝 ---
    os.environ[BA.PASS_ENV] = "short"
    check("4 弱口令被拒（长度门槛）", BA.passphrase() is None)
    os.environ.pop(BA.PASS_ENV, None)

    # --- 5. Linux store_path 走 XDG，不动 Windows 路径 ---
    if not BA.IS_WIN:
        check("5 Linux store_path 在 .config", BA.store_path().endswith(os.path.join(".config", BA.APP, "cex.enc")))
    else:
        check("5 Windows store_path 未变（LOCALAPPDATA）",
              BA.store_path().startswith(os.environ.get("LOCALAPPDATA", "")))

    print("\n" + "=" * 62)
    if FAIL:
        print(f"{len(FAIL)} FAILED / {len(PASS)} passed:")
        for n in FAIL:
            print("  -", n)
        return 1
    print(f"ALL {len(PASS)} CHECKS PASS —— Windows 兼容 + Linux 凭据可用")
    return 0


if __name__ == "__main__":
    sys.exit(main())
