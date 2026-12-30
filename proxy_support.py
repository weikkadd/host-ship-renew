# -*- coding: utf-8 -*-
"""干净代理出口支持。

从环境变量 PROXY_URL 读取代理（由 GitHub Secret PROXY_URL 注入），
支持 http / https / socks5 / socks5h，格式示例：
    socks5://账号:密码@主机:端口
    http://账号:密码@主机:端口
    socks5://主机:端口          （无账号密码）
未配置 PROXY_URL 时直连。

日志脱敏：本模块从不打印代理主机、账号、密码或出口 IP
（仓库公开、Actions 日志可见，家宽节点信息不能进日志）；
scrub() 用于把异常文本里的代理凭据抹掉后再打印/通知。
"""
import os
import re
from urllib.parse import quote, unquote, urlparse

import requests

_ALLOWED_SCHEMES = {"http", "https", "socks5", "socks5h"}
_RAW = os.getenv("PROXY_URL", "").strip().strip('"').strip("'")


def _parsed():
    if not _RAW:
        return None
    raw = _RAW if "://" in _RAW else "http://" + _RAW
    p = urlparse(raw)
    try:
        port = p.port
    except ValueError:
        port = None
    if p.scheme.lower() not in _ALLOWED_SCHEMES or not p.hostname or not port:
        raise ValueError(
            "PROXY_URL 格式不正确：应为 socks5://[账号:密码@]主机:端口 "
            "或 http://[账号:密码@]主机:端口（也支持 https/socks5h），"
            "或填 vless/vmess/trojan/ss/hysteria2/tuic/anytls 节点链接"
        )
    return p


def scrub(text):
    """抹掉文本中的代理地址/账号/密码/主机，供日志与通知使用。"""
    s = str(text)
    if _RAW:
        s = s.replace(_RAW, "<PROXY_URL>")
        try:
            p = urlparse(_RAW if "://" in _RAW else "http://" + _RAW)
        except Exception:
            p = None
        if p is not None:
            for v in (p.username, p.password, p.hostname):
                if v:
                    s = s.replace(v, "***").replace(unquote(v), "***")
    return re.sub(r"(https?|socks5h?|vless|vmess|trojan|ss|hysteria2|hy2|tuic|anytls)://[^\s/@]+@", r"\1://***@", s)


def _normalized(p, scheme=None):
    auth = ""
    if p.username:
        auth = quote(unquote(p.username), safe="")
        if p.password:
            auth += ":" + quote(unquote(p.password), safe="")
        auth += "@"
    host = p.hostname
    if ":" in host and not host.startswith("["):
        host = "[" + host + "]"
    return "%s://%s%s:%d" % (scheme or p.scheme.lower(), auth, host, p.port)


def _preflight(url):
    """经代理访问登录页确认出口可用；只打印状态码，不打印出口 IP。"""
    try:
        r = requests.get(
            "https://panel.host-ship.com/login",
            proxies={"http": url, "https": url},
            timeout=20,
        )
        print("🌐 代理预检：panel 可达，HTTP %s" % r.status_code)
    except Exception as e:
        raise RuntimeError(
            "代理预检失败（已脱敏）：%s；请检查 PROXY_URL 与家宽节点是否在线、端口是否放行"
            % scrub(e)
        ) from None


def proxy_kwargs():
    """返回传给 SeleniumBase SB() 的代理参数；未配置时返回 {}（直连）。"""
    p = _parsed()
    if p is None:
        print("🌐 未配置 PROXY_URL，浏览器直连")
        return {}
    scheme = p.scheme.lower()
    print("🌐 代理已启用：%s://***（主机与凭据已脱敏）" % scheme)
    _preflight(_normalized(p))
    # SeleniumBase/Chrome 不认 socks5h，统一转 socks5（Chrome 本就远程解析 DNS）
    sb_scheme = "socks5" if scheme == "socks5h" else scheme
    return {"proxy": _normalized(p, sb_scheme)}

# ---- 家宽节点链接支持 ----
# PROXY_URL 也可直接填节点链接（vless/vmess/trojan/ss/hysteria2/tuic/anytls），
# 本模块用 sing-box 把节点转成本地 socks5 出口，浏览器走 127.0.0.1:18080。
# 节点凭据只写进 runner 临时目录的 sing-box 配置（600 权限），日志全程脱敏。
import atexit
import base64
import json
import platform
import socket
import subprocess
import tarfile
import tempfile
import time
from urllib.parse import parse_qsl

_NODE_SCHEMES = {"vless", "vmess", "trojan", "ss", "hysteria2", "hy2", "tuic", "anytls"}
_LOCAL_SOCKS = "socks5://127.0.0.1:18080"
_PROC = None


def _is_node_link():
    return "://" in _RAW and _RAW.split("://", 1)[0].lower() in _NODE_SCHEMES


def _b64d(s):
    s = s.strip()
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)).decode("utf-8", "replace")


def _truthy(v):
    return str(v).lower() in {"1", "true", "yes"}


def _tls_opts(q, sni, reality=False):
    tls = {"enabled": True, "server_name": q.get("sni") or q.get("peer") or sni}
    if _truthy(q.get("insecure") or q.get("allowInsecure") or q.get("allow_insecure")):
        tls["insecure"] = True
    if q.get("alpn"):
        tls["alpn"] = [a for a in q["alpn"].split(",") if a]
    fp = q.get("fp") or ("chrome" if reality else "")
    if fp:
        tls["utls"] = {"enabled": True, "fingerprint": fp}
    if reality:
        tls["reality"] = {"enabled": True, "public_key": q.get("pbk", ""), "short_id": q.get("sid", "")}
    return tls


def _transport_opts(q):
    t = (q.get("type") or q.get("net") or "tcp").lower()
    if t in {"tcp", "none", "raw"}:
        return None
    if t == "ws":
        tr = {"type": "ws", "path": q.get("path") or "/"}
        if q.get("host"):
            tr["headers"] = {"Host": q["host"]}
        return tr
    if t == "grpc":
        return {"type": "grpc", "service_name": q.get("serviceName") or q.get("path") or ""}
    if t == "httpupgrade":
        tr = {"type": "httpupgrade", "path": q.get("path") or "/"}
        if q.get("host"):
            tr["host"] = q["host"]
        return tr
    raise ValueError("节点传输类型 %s 暂不支持（支持 tcp/ws/grpc/httpupgrade）" % t)


def _outbound_from_link():
    scheme = _RAW.split("://", 1)[0].lower()
    if scheme == "vmess":
        d = json.loads(_b64d(_RAW.split("://", 1)[1].split("#", 1)[0]))
        q = {"type": d.get("net", "tcp"), "path": d.get("path", ""), "host": d.get("host", ""), "sni": d.get("sni", ""), "fp": d.get("fp", ""), "alpn": d.get("alpn", "")}
        out = {"type": "vmess", "tag": "out", "server": d["add"], "server_port": int(d["port"]), "uuid": d["id"], "security": d.get("scy") or "auto", "alter_id": int(d.get("aid") or 0)}
        if str(d.get("tls", "")).lower() == "tls":
            out["tls"] = _tls_opts(q, d["add"])
        tr = _transport_opts(q)
        if tr:
            out["transport"] = tr
        return out
    p = urlparse(_RAW)
    q = dict(parse_qsl(p.query))
    host, port = p.hostname, p.port
    if not host or not port:
        raise ValueError("节点链接缺少主机或端口（内容已脱敏，不回显）")
    user = unquote(p.username or "")
    pwd = unquote(p.password or "")
    if scheme == "vless":
        out = {"type": "vless", "tag": "out", "server": host, "server_port": port, "uuid": user}
        if q.get("flow"):
            out["flow"] = q["flow"]
        sec = (q.get("security") or "").lower()
        if sec in {"tls", "reality"}:
            out["tls"] = _tls_opts(q, host, reality=(sec == "reality"))
        tr = _transport_opts(q)
        if tr:
            out["transport"] = tr
        return out
    if scheme == "trojan":
        out = {"type": "trojan", "tag": "out", "server": host, "server_port": port, "password": user, "tls": _tls_opts(q, host)}
        tr = _transport_opts(q)
        if tr:
            out["transport"] = tr
        return out
    if scheme == "ss":
        if p.username and p.hostname:
            cred = _b64d(unquote(p.username)) if ":" not in unquote(p.username) else unquote(p.username)
            if pwd:
                cred = user + ":" + pwd
            method, _, password = cred.partition(":")
        else:
            cred = _b64d(_RAW.split("://", 1)[1].split("#", 1)[0].split("?", 1)[0])
            method, _, rest = cred.partition(":")
            password, _, hostport = rest.rpartition("@")
            host, _, port_s = hostport.rpartition(":")
            port = int(port_s)
        if q.get("plugin"):
            raise ValueError("带 plugin 的 ss 节点暂不支持")
        return {"type": "shadowsocks", "tag": "out", "server": host, "server_port": port, "method": method, "password": password}
    if scheme in {"hysteria2", "hy2"}:
        out = {"type": "hysteria2", "tag": "out", "server": host, "server_port": port, "password": user, "tls": _tls_opts(q, host)}
        if q.get("obfs"):
            out["obfs"] = {"type": q["obfs"], "password": q.get("obfs-password", "")}
        return out
    if scheme == "tuic":
        out = {"type": "tuic", "tag": "out", "server": host, "server_port": port, "uuid": user, "password": pwd, "tls": _tls_opts(q, host)}
        if q.get("congestion_control"):
            out["congestion_control"] = q["congestion_control"]
        if not out["tls"].get("alpn"):
            out["tls"]["alpn"] = ["h3"]
        return out
    if scheme == "anytls":
        return {"type": "anytls", "tag": "out", "server": host, "server_port": port, "password": user, "tls": _tls_opts(q, host)}
    raise ValueError("不支持的节点协议：%s" % scheme)


def _download_singbox(workdir):
    arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine().lower(), "amd64")
    versions = ["1.14.12"]
    try:
        tag = requests.get("https://api.github.com/repos/SagerNet/sing-box/releases/latest", timeout=15).json().get("tag_name", "")
        if tag.startswith("v") and tag[1:] not in versions:
            versions.insert(0, tag[1:])
    except Exception:
        pass
    last = ""
    for ver in versions:
        url = "https://github.com/SagerNet/sing-box/releases/download/v%s/sing-box-%s-linux-%s.tar.gz" % (ver, ver, arch)
        try:
            r = requests.get(url, timeout=120)
            r.raise_for_status()
            tar_path = os.path.join(workdir, "sing-box.tar.gz")
            with open(tar_path, "wb") as f:
                f.write(r.content)
            with tarfile.open(tar_path) as tf:
                member = next(m for m in tf.getmembers() if m.name.endswith("/sing-box"))
                src = tf.extractfile(member)
                bin_path = os.path.join(workdir, "sing-box")
                with open(bin_path, "wb") as f:
                    f.write(src.read())
            os.chmod(bin_path, 0o755)
            return bin_path
        except Exception as e:
            last = scrub(e)
    raise RuntimeError("sing-box 下载失败（已脱敏）：%s" % last)


def _node_proxy_kwargs():
    global _PROC
    scheme = _RAW.split("://", 1)[0].lower()
    print("🌐 代理已启用：家宽节点（%s）→ 本地 socks5（节点信息已脱敏）" % scheme)
    outbound = _outbound_from_link()
    workdir = tempfile.mkdtemp(prefix="singbox-")
    config = {
        "log": {"level": "warn"},
        "dns": {"servers": [{"type": "udp", "tag": "dns", "server": "8.8.8.8"}]},
        "inbounds": [{"type": "socks", "tag": "in", "listen": "127.0.0.1", "listen_port": 18080}],
        "outbounds": [outbound, {"type": "direct", "tag": "direct"}],
        "route": {"final": "out", "auto_detect_interface": True, "default_domain_resolver": "dns"},
    }
    cfg_path = os.path.join(workdir, "config.json")
    with open(cfg_path, "w") as f:
        json.dump(config, f)
    os.chmod(cfg_path, 0o600)
    bin_path = _download_singbox(workdir)
    chk = subprocess.run([bin_path, "check", "-c", cfg_path], capture_output=True, text=True, timeout=30)
    if chk.returncode != 0:
        raise RuntimeError("sing-box 配置校验失败（已脱敏）：%s" % scrub(chk.stderr or chk.stdout))
    log_path = os.path.join(workdir, "sing-box.log")
    log_f = open(log_path, "wb")
    _PROC = subprocess.Popen([bin_path, "run", "-c", cfg_path], stdout=log_f, stderr=log_f)
    atexit.register(lambda: _PROC and _PROC.poll() is None and _PROC.terminate())
    deadline = time.time() + 20
    while time.time() < deadline:
        if _PROC.poll() is not None:
            tail = open(log_path, "rb").read()[-2000:].decode("utf-8", "replace")
            raise RuntimeError("sing-box 启动后退出（已脱敏）：%s" % scrub(tail))
        try:
            with socket.create_connection(("127.0.0.1", 18080), timeout=2):
                break
        except OSError:
            time.sleep(0.5)
    else:
        raise RuntimeError("sing-box 本地 socks5 端口未就绪（已脱敏）")
    _preflight("socks5h://127.0.0.1:18080")
    return {"proxy": _LOCAL_SOCKS}
_proxy_kwargs_direct = proxy_kwargs


def proxy_kwargs():
    """节点链接走 sing-box 转本地 socks5；http/socks5 代理直连该代理；未配置直连。"""
    if _is_node_link():
        return _node_proxy_kwargs()
    return _proxy_kwargs_direct()
