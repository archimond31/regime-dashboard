#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""binance_account.py —— 只读账户快照：现货 + USDT-M 合约（不下任何单）

## 这个模块解决什么

`live_signals.spot_held()` 现在是从**工单台账**推「手上真有多少现货」。这有三处必然失真：

  1. 没有 `fill_notional` 时只能「按建议额收窄到当前目标」猜 → 权重一变猜出来的数就漂
     （2026-11-27 实测 1,004 → 1,056）；
  2. 账户里有、台账里没有的仓，系统**永不发平仓/止损**（BTC/ETH/BNB 11-09 那三笔，
     页面还标「未建仓」，看着像本来就没这笔仓）；
  3. `PC.CAPITAL` 是写死的 2,000，账户权益涨了跌了它不知道 → 目标仓位整体偏。

接上只读 API 之后，这三条全部变成「读到的事实」而不是「推出来的数」。

## 安全模型（**先读这一段再动手**）

**仓库是 public。密钥绝不能进仓库，一行都不行。**

- 存储位置：Windows `%LOCALAPPDATA%\\regime_dashboard\\cex.enc`；Linux
  `$XDG_CONFIG_HOME/regime_dashboard/cex.enc`（默认 `~/.config/...`）。**都在仓库之外**，
  就算哪天 `git add -A` 也不可能带进去。
- 加密方式（2026-12-01 起双平台，密文靠 MAGIC 头自动识别）：
    · **Windows**：DPAPI（`CryptProtectData`），密钥由 Windows 用当前用户登录凭据派生。
      换机器/换用户解不开；不需要记密码。**原有 cex.enc 字节级不变，仍能读。**
    · **Linux**（云服务器没有 DPAPI）：口令 `REGIME_CEX_PASS` → `scrypt` 派生密钥 →
      HMAC-SHA256 CTR 流加密 + HMAC 认证标签。口令由 systemd `EnvironmentFile` 注入
      （仓库外、chmod 600）。口令错了会认证失败，**不会静默解出乱码**。
  代价：重装/换机器口令丢了就重新 `set` 一次（重跑不花钱）。
  缺口令时 `enabled()` 返回 False → 退回纯台账模式，**不崩溃、不假装能用**。
- 明文只在内存里存在一次请求的时间，不落盘、不进日志、不进 json。
- 打印一律走 `mask()`（`AbCdEf…wXyZ`），任何地方都不出现完整 secret。

## 用哪种 key：「税务报告 API」够不够？

币安在 API 管理页另有一个「创建税务报告 API / Create Tax Report API」入口。**它不是一套新接口** ——
官方开发者社区的答复是：

> "There is no new API endpoint released for tax reporting. The newly introduced tax API
>  introduces a special api key that only has read access to user's info."
> "The Tax API Key has no additional functionality from a regular API Key.
>  The difference between the two are the permissions, a Tax API Key is set to READ-ONLY."

所以：
- **好处**：它天生只读、不能下单不能提现，是币安给的最干净的一把钥匙；而且每账户只能建一把，
  丢了要删了重建（会影响已经连上的报税工具）。
- **局限**：它的权限就是「Enable Reading」。而**读 USDT-M 合约端点需要 futures 权限**，
  这是一个**可交易**权限 —— 只读的税务 key 拿不到。实测口径见下。

| 能读到 | Enable Reading（税务 key / 普通只读 key） | 加上 Enable Futures |
|---|---|---|
| 现货余额、现货估值 | ✓ | ✓ |
| USDT-M 钱包/持仓/标记价 | ✗ | ✓ |
| 下单 / 提现 | ✗ | 下单 ✓ / 提现 ✗ |

结论：**税务 key 可以把现货底仓（1.0× 那一层）变成事实数，加仓层（0.5× 永续）仍然只能靠台账推。**
要补齐永续那层，就只能在币安给它勾 Enable Futures —— 接受「技术上能下单」，靠 IP 白名单兜。
另注：有资料称不开 IP 白名单时系统生成的 key 只能拥有 Enable Reading，勾不上其他权限。

**不要靠文档下结论，跑一次 `test` 就有答案**：它会分别实调
`/api/v3/account`、`/fapi/v2/account`、`/sapi/v1/account/apiRestrictions`，
通不通是事实，不是声明。

## 权限清单（普通 key，照这个勾）

  子账号 → API 管理 → 创建 API：
    ✅ Enable Reading                     ← 唯一需要的（只读现货）
    ✅ Restrict access to trusted IPs only ← 强烈建议（填你的出口 IP）
    ❌ Enable Spot & Margin Trading        ← 关掉
    ❌ Enable Withdrawals                  ← 关掉（这条最要命）
    ❌ Enable Internal Transfer            ← 关掉（子账号间可以互转，等于绕过提现限制）
    ⚠ Enable Futures                       ← **只在需要读永续持仓时才开**，开了就等于允许下单

`set` 会调 `GET /sapi/v1/account/apiRestrictions` 核对上面几项，任何一项不该开的开着就**拒绝保存**
（要硬存加 `--force`）。拿不到权限表也不硬拦 —— 改看三个端点实测通不通。

## 接口

    GET /sapi/v1/account/apiRestrictions   权限自检（不需要签名之外的东西）
    GET /api/v3/account                    现货余额（签名）
    GET /api/v3/ticker/price               现货估值（公开）
    GET /fapi/v2/account                   合约钱包/可用/浮盈（签名）
    GET /fapi/v2/positionRisk              逐币持仓/开仓价/标记价/强平价（签名）

## 用法

    python binance_account.py set         # 交互式录入（getpass，不进 shell 历史）
    python binance_account.py set --from %TEMP%\\k.txt
                                          # 从文件读（两行或 {"key","secret"}），读完覆写+删除。
                                          # 给「终端会把输入回显」的情况兜底（Git Bash/mintty 常见）
    python binance_account.py test        # 权限自检 + 拉一次，只打印掩码
    python binance_account.py snap        # 拉一次并写 .cex_snapshot.json
    python binance_account.py show        # 只看本地存了什么（key 打码）
    python binance_account.py rm          # 删掉本地密文

⚠ **不要把 key 贴进聊天窗口 / 微信 / 任何 Agent 的对话框。**
   对话记录是另一份**没有加密**的持久化副本（本机 jsonl + 服务商侧），
   而且它不在你的 `%LOCALAPPDATA%` 里 —— 那样等于把最脏的一份放在最安全的那层外面。
   要在本机输入，或者 `--from` 传文件。

## 网络

币安域名国内直连会 502。代理端口**会漂移**（2026-11 实测 10809 → 7890），
所以这里不写死：先读 `HTTPS_PROXY`，没有就按 7890 → 10809 → 7897 → 10808 → 1080
顺序做 TCP 探测取第一个通的。都探不到才直连（然后大概率 502，会给你明确提示）。
"""
import ctypes
import datetime as dt
import getpass
import hashlib
import hmac
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))

SNAP = os.path.join(HERE, ".cex_snapshot.json")
APP = "regime_dashboard"
ENTROPY = b"regime_dashboard/cex/v1"

# 跨平台（2026-12-01）：Windows 继续用 DPAPI（现有 cex.enc 必须能继续读）；
# Linux 云服务器没有 DPAPI，改用「口令 + scrypt + HMAC-SHA256 CTR + 认证标签」。
# 两套格式靠 MAGIC 头自动识别，**不是靠猜**：读的时候看头，写的时候看平台/口令。
IS_WIN = os.name == "nt"
PASS_ENV = "REGIME_CEX_PASS"
PASS_MIN = 12
MAGIC = b"RDCEX1\x00"
KDF_N, KDF_R, KDF_P, KDF_LEN = 1 << 14, 8, 1, 64

SPOT_HOSTS = ["https://api.binance.com", "https://api1.binance.com",
              "https://api-gcp.binance.com", "https://api4.binance.com"]
FAPI_HOSTS = ["https://fapi.binance.com", "https://fapi1.binance.com"]

# 探测顺序 = 本机历史上真实出现过的端口顺序。加新端口就往后加，别删旧的。
PROXY_PORTS = (7890, 10809, 7897, 10808, 1080, 8080)

# 现金类资产：**按 1:1 计价，要算进权益、算进"能不能下单"**，只是不当作「一个币」参与涨跌。
#
# 【2026-11-27 事故：这个集合原来叫 SKIP_ASSET，并且"跳过"发生在"识别 USDT"之前】
#   `if a in SKIP_ASSET or qty == 0: continue` 排在最前，于是 USDT 永远走不到下面那个
#   `if a == "USDT"` 分支 —— 那一段是**死代码**。账户里 953.84 U 现金被整段丢弃，
#   `cash_usdt` 恒等于 0，`equity` 少了 42%。
#
#   更糟的是它被第二个错误盖住了：下游（包括我自己）看到「spot 里没有 USDT」就推断
#   "余额是 0"，还振振有词地写了「USDT 为 0 时该键不会建」。两个错的互相印证，
#   结论看起来完全自洽 —— 这就是为什么必须去交易所拉一次原始 balances 才能发现。
#
#   教训：**"没读到"和"读到了 0"是两件事，代码里必须分开表达。**
#   现在现金类一起放在 CASH_LIKE 里显式计价，余额为 0 时也会留一条 qty=0 的记录。
CASH_LIKE = {"USDT", "USDC", "BUSD", "FDUSD", "TUSD", "DAI", "LDUSDT"}

# 现货里需要整段丢弃的资产。**目前是空的** —— 想加之前先问：它是钱吗？
# 是钱就该进 CASH_LIKE（1:1），不是钱才有资格进这里。
SKIP_ASSET = set()


# ============================================================
# 一、加解密：Windows DPAPI / Linux scrypt+HMAC（两套并存）
# ============================================================
if IS_WIN:
    import ctypes.wintypes as wt

    class _BLOB(ctypes.Structure):
        _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


if IS_WIN:
    def _mkblob(data):
        """返回 (BLOB, 持有内存的 buffer)。buffer 必须一直被引用，否则 GC 走后指针就悬了 ——
        这是 ctypes 里最经典的 use-after-free，报错形式是「解密出来是乱码」而不是崩溃。"""
        if not data:
            data = b"\0"
        buf = ctypes.create_string_buffer(data, len(data))
        return _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    def _dpapi(data, protect):
        din, _keep_in = _mkblob(data)
        ent, _keep_ent = _mkblob(ENTROPY)
        dout = _BLOB()
        if protect:
            ok = ctypes.windll.crypt32.CryptProtectData(
                ctypes.byref(din), "regime_dashboard", ctypes.byref(ent),
                None, None, 0, ctypes.byref(dout))
        else:
            ok = ctypes.windll.crypt32.CryptUnprotectData(
                ctypes.byref(din), None, ctypes.byref(ent),
                None, None, 0, ctypes.byref(dout))
        if not ok:
            raise OSError("DPAPI 失败（错误码 %d）" % ctypes.GetLastError())
        try:
            return ctypes.string_at(dout.pbData, dout.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(dout.pbData)


# ---- Linux：口令派生（scrypt）+ HMAC-SHA256 CTR 流 + 认证标签 ------------
def passphrase():
    """Linux 的「密钥」= 环境变量里的口令串。没配/太短 → None（= 未启用凭据）。

    为什么用环境变量而不是文件：仓库是 public，任何落在本机项目目录的文件都可能被
    git add 带走。环境变量由 systemd EnvironmentFile 注入，文件在仓库外、chmod 600。
    """
    v = (os.environ.get(PASS_ENV) or "").strip()
    return v.encode("utf-8") if len(v) >= PASS_MIN else None


def _derive(pw, salt):
    return hashlib.scrypt(pw, salt=salt, n=KDF_N, r=KDF_R, p=KDF_P, dklen=KDF_LEN)


def _crypt_stream(key, nonce, n):
    """HMAC-SHA256(nonce||counter) 拼出 n 字节密钥流（CTR 模式）。标准库可实现的 PRG。"""
    out = bytearray()
    ctr = 0
    while len(out) < n:
        out.extend(hmac.new(key, nonce + ctr.to_bytes(4, "big"), hashlib.sha256).digest())
        ctr += 1
    return bytes(out[:n])


def _seal_pass(data, pw):
    salt = os.urandom(16)
    nonce = os.urandom(16)
    enc_k, mac_k = _derive(pw, salt)[:32], _derive(pw, salt)[32:]
    ct = bytes(a ^ b for a, b in zip(data, _crypt_stream(enc_k, nonce, len(data))))
    tag = hmac.new(mac_k, MAGIC + salt + nonce + ct, hashlib.sha256).digest()
    return MAGIC + salt + nonce + ct + tag


def _unseal_pass(blob, pw):
    if not blob.startswith(MAGIC):
        raise OSError("不是本格式的密文（缺少 %s 头）" % MAGIC[:5].decode("ascii", "replace"))
    body = blob[len(MAGIC):]
    if len(body) < 16 + 16 + 32:
        raise OSError("密文长度不足（可能被截断）")
    salt, nonce, ct, tag = body[:16], body[16:32], body[32:-32], body[-32:]
    dk = _derive(pw, salt)
    enc_k, mac_k = dk[:32], dk[32:]
    want = hmac.new(mac_k, MAGIC + salt + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, want):
        raise OSError("认证失败：口令错误或密文被篡改")
    return bytes(a ^ b for a, b in zip(ct, _crypt_stream(enc_k, nonce, len(ct))))


def seal(data):
    """统一加密入口：Windows 无口令走 DPAPI；其余走口令格式。"""
    if IS_WIN and passphrase() is None:
        return _dpapi(data, True)
    pw = passphrase()
    if not pw:
        raise OSError("未配置口令环境变量 %s（长度 >= %d）" % (PASS_ENV, PASS_MIN))
    return _seal_pass(data, pw)


def unseal(blob):
    """统一解密入口：按 MAGIC 头判别格式，兼容历史 DPAPI 密文。"""
    if IS_WIN and not blob.startswith(MAGIC):
        return _dpapi(blob, False)
    pw = passphrase()
    if not pw:
        raise OSError("这封密文需要口令 %s，但没配" % PASS_ENV)
    return _unseal_pass(blob, pw)


def crypt_backend():
    """当前走哪套加密（给 show / 自检显示，不泄密）。"""
    if IS_WIN and passphrase() is None:
        return "DPAPI（绑定当前 Windows 用户）"
    return "scrypt+HMAC（口令环境变量 %s）" % PASS_ENV


# ============================================================
# 二、凭据存储
# ============================================================
def store_path():
    # Linux 用 XDG 约定；Windows 保持原路径一字不改（现有 cex.enc 必须继续可读）
    if IS_WIN:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, APP, "cex.enc")


def mask(s):
    if not s:
        return "—"
    if len(s) <= 12:
        return "*" * len(s)
    return f"{s[:6]}…{s[-4:]}"


def save_creds(key, secret, extra=None):
    """加密写盘。**先写临时文件再原子替换** —— 直接覆盖写到一半断电，密文就废了，
    而你可能以为只是「key 过期了」，去交易所重新建一个。"""
    p = store_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    rec = dict(key=key, secret=secret, saved_bj=now_bj().strftime("%Y-%m-%d %H:%M:%S"))
    if extra:
        rec.update(extra)
    blob = seal(json.dumps(rec, ensure_ascii=False).encode("utf-8"))
    tmp = p + ".tmp"
    with open(tmp, "wb") as f:
        f.write(blob)
    os.replace(tmp, p)
    # 收紧文件权限（失败不致命：文件已在用户目录且是密文）
    try:
        if IS_WIN:
            os.system(f'icacls "{p}" /inheritance:r /grant:r "%USERNAME%":F >nul 2>&1')
        else:
            os.chmod(p, 0o600)
    except Exception:                                        # noqa: BLE001
        pass
    return p


def load_creds():
    p = store_path()
    if not os.path.exists(p):
        return None
    try:
        raw = unseal(open(p, "rb").read())
        c = json.loads(raw.decode("utf-8"))
    except Exception as e:                                   # noqa: BLE001
        print(f"[凭据] 解不开 {p}：{type(e).__name__}: {e}")
        if IS_WIN:
            print("       换了机器/Windows 用户，或者重装过系统 → 重新 `set` 一次即可")
        else:
            print(f"       确认 %s 已设且没错；密文跨机器搬过来也解不开" % PASS_ENV)
        return None
    if not c.get("key") or not c.get("secret"):
        print("[凭据] 密文里缺少 key/secret，重新 `set`")
        return None
    return c


# ============================================================
# 三、网络
# ============================================================
def now_bj():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))


def _probe(port, timeout=0.5):
    s = socket.socket()
    s.settimeout(timeout)
    try:
        s.connect(("127.0.0.1", port))
        return True
    except Exception:                                        # noqa: BLE001
        return False
    finally:
        s.close()


_PROXY = "?"

# 2026-12-02 事故：WorkBuddy 会话注入 HTTPS_PROXY=127.0.0.1:55983（它自己的 MCP
# 端口），TCP 探得通但转发币安一律 502。旧逻辑只看「端口通不通」就采信 →
# 账户层连续几轮读不到快照、页面退回纯台账。现在改成**探通后再实测币安公开端点**：
# /api/v3/time 不需要签名，200 才算这个代理真能用。显式 BINANCE_PROXY 仍最高优先，
# 不做实测（用户指定的就是权威，实测失败让他自己看到报错）。
PROXY_TEST_URL = "https://api.binance.com/api/v3/time"


def _proxy_works(px, timeout=6):
    """代理能否真的访问币安：打一次免签名的 /api/v3/time，200 且能解析才算通。

    不用 _open()：那会递归调用 proxy_url()。这里直接用候选代理建 opener。
    """
    if not px:
        return False
    if "://" not in px:
        px = "http://" + px
    try:
        op = urllib.request.build_opener(
            urllib.request.ProxyHandler({"https": px, "http": px}))
        with op.open(urllib.request.Request(PROXY_TEST_URL,
                                            headers={"User-Agent": "Mozilla/5.0"}),
                     timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
            return isinstance(d, dict) and "serverTime" in d
    except Exception:                                        # noqa: BLE001
        return False


def proxy_url():
    """`BINANCE_PROXY` > 环境变量（探通**且实测币安可用**才采信）> 端口列表探测。

    三个坑，都是实测踩出来的：

    1. **本会话的 `HTTPS_PROXY=http://127.0.0.1:59826` 是 WorkBuddy 沙箱注入的**，
       在你自己的终端里不存在。无条件采信它 → 脚本在我这儿"能跑"、在你那儿超时。
       所以本地地址必须先探通。

    2. **Windows 的环境变量名不区分大小写。** `os.environ` 会把 `HTTPS_PROXY` 和
       `https_proxy` 合并成同一个键，后写的那个赢。代理工具写大写、shell profile 写小写
       是常见组合，合并结果就不可预测 —— 实测拿到的就是小写那个（59826）。
       想指定就用 `BINANCE_PROXY`，显式覆盖一切猜测。

    3. **端口通 ≠ 代理能用**（2026-12-02）。WorkBuddy 注入的 55983 TCP 通，但转发
       币安一律 502；真正能用的 7890 排在它后面。所以环境变量候选也要实测币安端点，
       失败就继续往下试，不能一个伪代理把整条链堵死。
    """
    global _PROXY
    if _PROXY != "?":
        return _PROXY
    v = (os.environ.get("BINANCE_PROXY") or "").strip()
    if v:
        _PROXY = v if "://" in v else "http://" + v
        return _PROXY
    for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        v = (os.environ.get(k) or "").strip()
        if not v:
            continue
        m = urllib.parse.urlparse(v if "://" in v else "http://" + v)
        try:
            port = m.port or 8080
        except Exception:                                    # noqa: BLE001
            continue
        host = m.hostname or "127.0.0.1"
        if host in ("127.0.0.1", "localhost") and not _probe(port):
            continue                       # 幽灵代理：变量在、进程不在
        if not _proxy_works(v):
            continue                       # 端口通但转发 502（WorkBuddy 伪代理）
        _PROXY = v
        return v
    for port in PROXY_PORTS:
        if not _probe(port):
            continue
        px = f"http://127.0.0.1:{port}"
        if not _proxy_works(px):
            continue                       # 同理：探通不等于能用
        _PROXY = px
        return px
    _PROXY = ""
    return ""


def _open(req, timeout=20):
    px = proxy_url()
    if px:
        op = urllib.request.build_opener(
            urllib.request.ProxyHandler({"https": px, "http": px}))
        return op.open(req, timeout=timeout)
    return urllib.request.urlopen(req, timeout=timeout)


def _err_hint(code, msg, kind):
    m = (msg or "").lower()
    hints = []
    if code == -2015 or "invalid api-key" in m or "permissions for action" in m:
        hints.append("key 无效 / IP 不在白名单 / 该 key 没开读数权限")
        hints.append("  → 去币安核对：Enable Reading 是否勾上；若勾了 IP 白名单，"
                     "把当前出口 IP 加进去（本机走代理，出口 IP 不是你家宽带）")
    if code == -1022 or "signature" in m:
        hints.append("签名不匹配 → secret 抄错（注意首尾空格、有没有漏字符）")
    if code == -1021 or "timestamp" in m:
        hints.append("时间戳超窗 → 本机时钟偏了，校一下 Windows 时间同步")
    if code == 0 or code is None:
        hints.append("连不上 → 国内直连会 502，确认代理在跑（本模块会自动探端口）")
    return (f"[{kind}] {code} {msg}\n  " + "\n  ".join(hints)) if hints else \
           f"[{kind}] {code} {msg}"


def request(kind, path, params=None, key=None, secret=None, timeout=20):
    """kind = 'spot' | 'fapi'。secret 有值就签名。返回解析后的 json。

    域名逐个试：币安有多个入口，某个 502/超时换下一个。**只在网络层失败时换**，
    签名错（-2015/-1022）换域名也没用，必须立刻抛出去 —— 否则会把「key 错了」
    误报成「网络问题」，让你去查代理。
    """
    hosts = SPOT_HOSTS if kind == "spot" else FAPI_HOSTS
    q = dict(params or {})
    last = None
    for i, h in enumerate(hosts):
        try:
            if secret:
                q["timestamp"] = int(time.time() * 1000)
                q.setdefault("recvWindow", 5000)
                qs = urllib.parse.urlencode(q)
                sig = hmac.new(secret.encode(), qs.encode(),
                               hashlib.sha256).hexdigest()
                url = f"{h}{path}?{qs}&signature={sig}"
            else:
                qs = urllib.parse.urlencode(q)
                url = f"{h}{path}" + (f"?{qs}" if qs else "")
            req = urllib.request.Request(url, headers={"X-MBX-APIKEY": key or ""})
            with _open(req, timeout=timeout) as r:
                body = r.read().decode("utf-8", "replace")
            return h, json.loads(body)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            try:
                j = json.loads(body)
            except Exception:                                # noqa: BLE001
                j = {}
            code, msg = j.get("code"), j.get("msg") or body[:120]
            # 业务错误：不换域名，直接抛
            if code is not None:
                raise RuntimeError(_err_hint(code, msg, kind))
            last = f"HTTP {e.code} {msg}"
        except Exception as e:                               # noqa: BLE001
            last = f"{type(e).__name__}: {e}"
        if i + 1 < len(hosts):
            print(f"  [{kind}] {h} 不通（{last}），换下一个入口 …")
    raise RuntimeError(_err_hint(None, last or "全部入口不可达", kind))


# ============================================================
# 四、业务读取
# ============================================================
RO_CHECKS = [
    ("enableReading", True, "读数"),
    ("enableSpotAndFuturesTrading", False, "现货/合约交易"),
    ("enableWithdrawals", False, "提现"),
    ("enableInternalTransfer", False, "内部划转"),
]


def api_restrictions(creds):
    """权限自检。返回 (ok, rows)。ok=False 表示这个 key 能搬钱或能下单。"""
    _h, j = request("spot", "/sapi/v1/account/apiRestrictions",
                    key=creds["key"], secret=creds["secret"])
    rows, ok = [], True
    for k, want, lab in RO_CHECKS:
        got = bool(j.get(k))
        bad = (got != want)
        if bad:
            ok = False
        rows.append({"field": k, "label": lab, "want": want, "got": got, "bad": bad})
    rows.append({"field": "ipRestrict", "label": "IP 白名单", "want": True,
                 "got": bool(j.get("ipRestrict")), "bad": not bool(j.get("ipRestrict"))})
    return ok, rows, j


def spot_balances(creds):
    """现货余额 + 估值。估值用公开行情，不需要额外权限。

    **现金类（CASH_LIKE）永远建记录，哪怕是 0** —— 这样"没有这个键"才真的意味着
    "没读到"，而不是"余额为零"。2026-11-27 的 953 U 事故就是把两者混成一件事造成的。
    """
    _h, acc = request("spot", "/api/v3/account",
                      key=creds["key"], secret=creds["secret"])
    bal = {}
    for b in acc.get("balances", []):
        a = b["asset"]
        qty = float(b["free"]) + float(b["locked"])
        if a in SKIP_ASSET:
            continue
        if a in CASH_LIKE:
            # 稳定币按 1:1 计。真要看偏离（脱锚）应该是另一个议题，
            # 拿它当 1.0 至少不会像"丢掉整笔现金"那样错得离谱。
            bal[a] = {"qty": qty, "usd": qty, "px": 1.0}
            continue
        if qty == 0:
            continue
        bal[a] = {"qty": qty, "usd": 0.0, "px": None}
    coins = [a for a in bal if a not in CASH_LIKE]
    if coins:
        px = _prices(coins)
        for a in coins:
            p = px.get(a)
            bal[a]["px"] = p
            bal[a]["usd"] = (bal[a]["qty"] * p) if p else 0.0
    return bal, acc


def _prices(coins):
    """一次请求拿全部 `{COIN}USDT` 最新价。

    不用 `/ticker/price` 全量（3,000+ 条，慢且没必要），用 `symbols=[...]`。
    注意 `symbols` 要传 JSON 数组字符串并且 **URL 编码**（花括号和引号都得转），
    否则币安返回 -1100 参数错误。
    """
    syms = [f"{c}USDT" for c in coins]
    q = {"symbols": json.dumps(syms, separators=(",", ":"))}
    _h, arr = request("spot", "/api/v3/ticker/price", q)
    out = {}
    for it in arr:
        s = it["symbol"]
        if s.endswith("USDT"):
            try:
                out[s[:-4]] = float(it["price"])
            except Exception:                                # noqa: BLE001
                pass
    return out


def futures_state(creds):
    """USDT-M：钱包余额、可用、浮盈、逐币持仓。"""
    _h1, acc = request("fapi", "/fapi/v2/account",
                       key=creds["key"], secret=creds["secret"])
    _h2, pr = request("fapi", "/fapi/v2/positionRisk",
                      key=creds["key"], secret=creds["secret"])
    pos = {}
    for p in pr:
        amt = float(p["positionAmt"])
        if abs(amt) < 1e-12:
            continue
        s = p["symbol"]
        # 只认 USDT 本位。positionRisk 会把 BTCUSDC / BTCUSD1 一起返回，
        # 用 [:-4] 硬切会把它们切成 "BTCUS" / "BTCUSD1" 这种不存在的币。
        if not s.endswith("USDT"):
            continue
        mark = float(p["markPrice"])
        pos[s[:-4]] = {
            "amt": amt, "notional": amt * mark,
            "entry": float(p["entryPrice"]), "mark": mark,
            "upnl": float(p["unRealizedProfit"]),
            "liq": float(p.get("liquidationPrice") or 0),
            "lev": int(float(p.get("leverage") or 0)),
            "margin_type": p.get("marginType"),
        }
    return {"wallet": float(acc["totalWalletBalance"]),
            "upnl": float(acc["totalUnrealizedProfit"]),
            "avail": float(acc["availableBalance"]),
            "maint": float(acc.get("totalMaintMargin") or 0),
            "pos": pos}


def probe(creds):
    """能力探测：三个能力分别试，**不因为一个失败就否掉整个 key**。

    为什么需要这个而不是只看 `apiRestrictions`：
      · 「税务报告 API」是币安的一种特殊 key —— 官方开发者社区明确说
        **没有新增任何 /tax 接口**，它就是一把「只读」的普通 key
        （"The Tax API Key has no additional functionality from a regular API Key.
          The difference between the two are the permissions, a Tax API Key is set to
          READ-ONLY"）。所以能不能读合约，取决于**它有没有 futures 权限**，
        而不是取决于它是哪种 key。
      · 而且 `sapi/v1/account/apiRestrictions` 未必对这类 key 开放。只靠它判，
        会把一把能用的 key 判死。

    所以：权限表能读就读（用来核对），读不到就退化成"能不能真的取到数"。
    **能取到数比能读到权限表更有说服力** —— 前者是事实，后者是声明。
    """
    out = {"restrictions": None, "rows": None, "spot": None, "futures": None,
           "errors": {}}
    try:
        ok, rows, raw = api_restrictions(creds)
        out["restrictions"], out["rows"], out["raw"] = ok, rows, raw
    except Exception as e:                                   # noqa: BLE001
        out["errors"]["restrictions"] = str(e)
    try:
        spot_balances(creds)
        out["spot"] = True
    except Exception as e:                                   # noqa: BLE001
        out["spot"] = False
        out["errors"]["spot"] = str(e)
    try:
        futures_state(creds)
        out["futures"] = True
    except Exception as e:                                   # noqa: BLE001
        out["futures"] = False
        out["errors"]["futures"] = str(e)
    return out


def snapshot(creds=None, write=True, quiet=False):
    """统一快照。**这是唯一对外的出口**，live_signals / ticket / 报表都读这个结构。

    返回：{
      ts, spot_value, spot:{ASSET:{qty,px,usd}}, cash_usdt, cash_usd,
      perp:{wallet,upnl,avail,maint,pos:{COIN:{...}}}, perp_ok,
      equity, gross, net
    }
    equity = 现货估值（**含现金**）+ 合约钱包 + 合约浮盈
      ← 不能用「现货 + 可用保证金」：合约的钱包余额已经包含被占用的保证金，
        再加一遍可用会把权益算大。
    cash_usdt = USDT 数量；cash_usd = 全部现金类合计（USDT/USDC/…，按 1:1）。
      判断"买得起吗"用 cash_usd —— 只有 USDT 那一个是 2026-11-27 少算 953 U 的老口径。

    `perp_ok=False`（只读现货的 key，或合约端点没权限）时合约那几项记 0，
    `equity` 只含现货并标 `equity_partial=True` —— **不要静默当成"合约没钱了"**，
    那会让「总敞口 0.5×」看起来像清仓了。
    """
    creds = creds or load_creds()
    if not creds:
        raise RuntimeError("没有凭据，先 `python binance_account.py set`")
    spot, _acc = spot_balances(creds)
    perp_ok, perp_err = True, None
    try:
        perp = futures_state(creds)
    except Exception as e:                                   # noqa: BLE001
        perp_ok, perp_err = False, str(e)
        perp = {"wallet": 0.0, "upnl": 0.0, "avail": 0.0, "maint": 0.0, "pos": {}}
    spot_value = sum(v["usd"] for v in spot.values())
    cash_usdt = float(spot.get("USDT", {}).get("qty", 0.0))
    cash_usd = sum(v["usd"] for k, v in spot.items() if k in CASH_LIKE)
    equity = spot_value + perp["wallet"] + perp["upnl"]
    # 毛/净敞口只数「币」，现金不是敞口（它的 beta 是 0）—— 但不能因此把现金从权益里也去掉。
    gross = sum(v["usd"] for k, v in spot.items() if k not in CASH_LIKE)
    gross += sum(abs(p["notional"]) for p in perp["pos"].values())
    net = sum(v["usd"] for k, v in spot.items() if k not in CASH_LIKE)
    net += sum(p["notional"] for p in perp["pos"].values())
    snap = {"ts": now_bj().strftime("%Y-%m-%d %H:%M:%S"),
            "ts_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "spot": spot, "cash_usdt": cash_usdt, "cash_usd": cash_usd,
            "spot_value": spot_value,
            "perp": perp, "perp_ok": perp_ok, "perp_err": perp_err,
            "equity": equity, "equity_partial": not perp_ok,
            "gross": gross, "net": net,
            "proxy": proxy_url() or "（直连）"}
    if write:
        # 原子替换：读的一方（live_signals）可能正在读，不能让它读到半个文件
        tmp = SNAP + ".tmp"
        json.dump(snap, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        os.replace(tmp, SNAP)
    if not quiet:
        if perp_ok:
            print(f"  权益 {equity:,.0f} U = 现货 {spot_value:,.0f} + 合约钱包 "
                  f"{perp['wallet']:,.0f} + 浮盈 {perp['upnl']:+,.0f}")
        else:
            print(f"  权益 {equity:,.0f} U = **仅现货**（合约读不到，这是半个账户）")
            print(f"    合约端点失败：{perp_err}")
        print(f"  现货 {len([k for k in snap['spot'] if k not in CASH_LIKE])} 个币、"
              f"现金 {cash_usd:,.0f} U"
              f"{f'（USDT {cash_usdt:,.0f}）' if abs(cash_usd - cash_usdt) > 0.5 else ''}"
              f"；合约 {len(perp['pos'])} 个持仓、"
              f"可用保证金 {perp['avail']:,.0f} U")
    return snap


def read_snapshot(max_age_min=60):
    """给生产代码读的快照（不联网）。过期或不存在返回 None —— **绝不在这里发请求**：

    live_signals 每条邮件都会跑，如果它自己联网拉账户，那 (a) 币安挂了整条信号链就挂了，
    (b) 一次失败就变成「读不到 → 退回猜」，而人看不出这次是猜的。
    宁可拿一个 30 分钟前的真实数，也不要现场去赌一次网络。
    """
    if not os.path.exists(SNAP):
        return None
    try:
        s = json.load(open(SNAP, encoding="utf-8"))
    except Exception:                                        # noqa: BLE001
        return None
    try:
        t = dt.datetime.strptime(s["ts"], "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=dt.timezone(dt.timedelta(hours=8)))
    except Exception:                                        # noqa: BLE001
        return None
    age = (now_bj() - t).total_seconds() / 60
    s["age_min"] = round(age, 1)
    if max_age_min and age > max_age_min:
        return None
    return s


def enabled():
    """有没有凭据。**所有集成点的总开关** —— 没配就是纯台账模式，行为与今天完全一致。

    Linux 上必须同时有密文文件和口令；缺口令时密文解不开，等于没凭据，
    绝不能让下游拿到一个「假 enabled=True」然后在 refresh 里抛异常。
    """
    if not os.path.exists(store_path()):
        return False
    if not IS_WIN and passphrase() is None:
        return False
    return True


def refresh(max_age_min=10, quiet=True):
    """按需刷新：够新就直接用，过期才联网。**任何失败都返回 None，不抛异常。**

    这是给 run_signal / monitor 用的入口。它必须永不抛 —— 一条读不到账户的邮件
    仍然是一封有用的邮件，而一个因为币安限频就中断的信号链不是。
    """
    if not enabled():
        return None
    s = read_snapshot(max_age_min=max_age_min)
    if s:
        return s
    try:
        return snapshot(load_creds(), quiet=quiet)
    except Exception as e:                                   # noqa: BLE001
        if not quiet:
            print(f"[账户] 刷新失败，沿用上一次快照：{type(e).__name__}: {e}")
        return read_snapshot(max_age_min=0)


# ============================================================
# 五、CLI
# ============================================================
def _read_secret_file(p):
    """从文件读 key/secret。认两种格式：`{"key":..,"secret":..}` 或两行纯文本。"""
    txt = open(p, encoding="utf-8-sig").read()
    try:
        j = json.loads(txt)
        if isinstance(j, dict):
            return (str(j.get("key") or "")).strip(), (str(j.get("secret") or "")).strip()
    except Exception:                                        # noqa: BLE001
        pass
    lines = [x.strip() for x in txt.replace("\r", "").split("\n") if x.strip()]
    if len(lines) >= 2:
        return lines[0], lines[1]
    return "", ""


def _shred(p):
    """先覆写随机字节再删。**这是"尽力"，不是保证** ——

    SSD 的写时复制、Windows 的卷影副本、杀软隔离区都可能留着旧内容。
    所以 `--from` 只在 getpass 不可用时用（有些终端不禁用回显），
    能本地敲就打本地敲。
    """
    try:
        n = max(os.path.getsize(p), 1)
        with open(p, "r+b") as f:
            f.write(os.urandom(n))
            f.flush()
            os.fsync(f.fileno())
    except Exception:                                        # noqa: BLE001
        pass
    try:
        os.remove(p)
    except Exception:                                        # noqa: BLE001
        pass


def _cmd_set(argv):
    force = "--force" in argv
    src = None
    if "--from" in argv:
        i = argv.index("--from")
        if i + 1 < len(argv):
            src = argv[i + 1]
    if src:
        if not os.path.exists(src):
            print(f"文件不存在：{src}")
            return 1
        key, secret = _read_secret_file(src)
        print(f"从 {src} 读取（读完会覆写并删除）")
    else:
        print("输入 key 与 secret（不回显、不进 shell 历史）。")
        print("若你的终端把输入回显出来了，Ctrl+C 中止，改用 --from 传文件。")
        print("先确认权限已按文件头的清单勾好：只开 Enable Reading。")
        key = getpass.getpass("API Key   : ").strip()
        secret = getpass.getpass("API Secret: ").strip()
    if src:
        _shred(src)
        print(f"  已覆写并删除 {src}")
    if not key or not secret:
        print("空输入，放弃")
        return 1
    print(f"  key = {mask(key)}  长度 {len(key)}")
    creds = {"key": key, "secret": secret}
    print("\n探测能力（权限表 + 三个端点各试一次）…")
    pr = probe(creds)
    if pr["rows"]:
        for r in pr["rows"]:
            mark = "✓" if not r["bad"] else ("✗" if r["want"] else "!")
            print(f"  {mark} {r['label']:14} 期望 {'开' if r['want'] else '关'}，"
                  f"实际 {'开' if r['got'] else '关'}")
    else:
        print(f"  · 权限表读不到（{pr['errors'].get('restrictions', '')[:90]}）")
        print("    有些 key 类型不开放这个端点，改用下面三项实测判断。")
    print(f"  {'✓' if pr['spot'] else '✗'} 现货读取  "
          f"{'通' if pr['spot'] else pr['errors'].get('spot', '')[:100]}")
    print(f"  {'✓' if pr['futures'] else '✗'} 合约读取  "
          f"{'通' if pr['futures'] else pr['errors'].get('futures', '')[:100]}")

    if pr["restrictions"] is False and not force:
        print("\n拒绝保存：这个 key 不是纯只读。")
        print("  去币安把交易/提现/划转权限关掉再重来；确定要硬存加 --force。")
        return 1
    if not pr["spot"]:
        print("\n拒绝保存：现货都读不到，这把 key 对我们没有用处。")
        print("  先确认 Enable Reading 已勾，且代理是通的。")
        return 1
    if not pr["futures"]:
        print("\n⚠ 合约读不到 —— 能存，但只能用一半：")
        print("   · 现货底仓（1.0× 那层）是事实数 ✓")
        print("   · 永续加仓层（0.5× 那层）仍只能从台账推，页面会标「推定」")
        print("   要补上合同层，需要在币安给这把 key 加 Enable Futures 权限。")
        print("   **那是一个可交易权限** —— 加之前请务必同时设 IP 白名单，")
        print("   并接受「技术上它能下单」。我们这边永远只发 GET。")
    caps = {"spot": pr["spot"], "futures": pr["futures"],
            "restrictions": pr["restrictions"]}
    p = save_creds(key, secret, {
        "readonly_ok": bool(pr["restrictions"]),
        "caps": caps,
        "restrictions": ({r["field"]: r["got"] for r in pr["rows"]}
                         if pr["rows"] else None),
    })
    print(f"\n已加密写入 {p}")
    print(f"  加密方式 {crypt_backend()}")
    print(f"  能力 现货={'✓' if caps['spot'] else '✗'}　"
          f"合约={'✓' if caps['futures'] else '✗'}")
    print("  下一步：python binance_account.py snap")
    return 0


def _cmd_test(argv):
    creds = load_creds()
    if not creds:
        print("没有凭据。先 `python binance_account.py set`")
        return 1
    print(f"凭据 {mask(creds['key'])}，存于 {store_path()}")
    print(f"代理 {proxy_url() or '（直连，国内大概率 502）'}")
    print("\n探测能力 …")
    pr = probe(creds)
    if pr["rows"]:
        for r in pr["rows"]:
            mark = "✓" if not r["bad"] else ("✗" if r["want"] else "!")
            print(f"  {mark} {r['label']:14} 期望 {'开' if r['want'] else '关'}，"
                  f"实际 {'开' if r['got'] else '关'}")
        if pr["restrictions"] is False:
            print("  ⚠ 这个 key 不是纯只读 —— 建议立刻去交易所收权限")
    else:
        print(f"  · 权限表读不到：{pr['errors'].get('restrictions', '')[:110]}")
    print(f"  {'✓' if pr['spot'] else '✗'} 现货读取  "
          f"{'通' if pr['spot'] else pr['errors'].get('spot', '')[:110]}")
    print(f"  {'✓' if pr['futures'] else '✗'} 合约读取  "
          f"{'通' if pr['futures'] else pr['errors'].get('futures', '')[:110]}")
    if not pr["spot"]:
        print("\n现货都读不到，先别往下走。")
        return 1
    print()
    try:
        snapshot(creds)
    except Exception as e:                                   # noqa: BLE001
        print(f"拉取失败：{e}")
        return 1
    print(f"  已写 {SNAP}")
    return 0


def _cmd_show(argv):
    creds = load_creds()
    if not creds:
        print("没有凭据")
        return 1
    print(f"存储 {store_path()}")
    print(f"  key    {mask(creds['key'])}")
    print(f"  secret {mask(creds['secret'])}")
    print(f"  存入   {creds.get('saved_bj')}")
    print(f"  只读   {creds.get('readonly_ok')}")
    caps = creds.get("caps") or {}
    if caps:
        print("  能力   现货=%s　合约=%s　权限表=%s" % (
            "✓" if caps.get("spot") else "✗",
            "✓" if caps.get("futures") else "✗",
            "✓" if caps.get("restrictions") else "✗"))
    r = creds.get("restrictions") or {}
    if r:
        print("  权限   " + "，".join(f"{k}={'开' if v else '关'}" for k, v in r.items()))
    s = read_snapshot(max_age_min=0)
    if s:
        half = "（仅现货，合约缺失）" if s.get("equity_partial") else ""
        print(f"  快照   {s['ts']}（{s['age_min']} 分钟前）"
              f"权益 {s['equity']:,.0f} U{half}")
    return 0


def _cmd_rm(argv):
    p = store_path()
    if os.path.exists(p):
        os.remove(p)
        print(f"已删除 {p}")
    else:
        print("本来就没有")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else "show"
    if cmd == "set":
        return _cmd_set(argv)
    if cmd == "test":
        return _cmd_test(argv)
    if cmd == "snap":
        creds = load_creds()
        if not creds:
            print("没有凭据。先 `python binance_account.py set`")
            return 1
        try:
            snapshot(creds)
        except Exception as e:                               # noqa: BLE001
            print(f"拉取失败：{e}")
            return 1
        return 0
    if cmd == "show":
        return _cmd_show(argv)
    if cmd == "rm":
        return _cmd_rm(argv)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
