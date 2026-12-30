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
            "不要填 vless/vmess/ss 等节点链接"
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
    return re.sub(r"(https?|socks5h?)://[^\s/@]+@", r"\1://***@", s)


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
