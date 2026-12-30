#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys
import time
import re
import platform
import requests
from datetime import datetime, timedelta
from seleniumbase import SB; from proxy_support import proxy_kwargs, scrub


# ================== 环境变量 ==================
HOSTSHIP_BASE = "https://panel.host-ship.com"
HOSTSHIP_LOGIN = f"{HOSTSHIP_BASE}/auth/login"
EMAIL = (os.getenv("HOSTSHIP_EMAIL") or "").strip()
PASSWORD = (os.getenv("HOSTSHIP_PASSWORD") or "").strip()
SERVER_NAME = (os.getenv("SERVER_NAME") or "meuus").strip()
SERVER_INFO = {"days_left": "未知天数", "expires": None}

def update_server_info(text):
    # 从页面文本解析到期剩余天数与到期时间，供所有 TG 通知统一打印
    days = re.search(r"RENEWAL IN\s*(\d+\s*Days)", text or "", re.I) or re.search(r"EXPIRES.*?[\r\n]+(\d+\s*Days)", text or "", re.I)
    if days:
        SERVER_INFO["days_left"] = days.group(1)
    expires = re.search(r"EXPIRES\s*[:\-]?\s*([^\r\n]+)", text or "", re.I)
    if expires and not re.fullmatch(r"\d+\s*Days", expires.group(1).strip(), re.I):
        SERVER_INFO["expires"] = expires.group(1).strip()

# ================== 辅助功能 ==================
def is_linux() -> bool:
    return platform.system().lower() == "linux"

def _cn_expiry_line():
    _s = str(SERVER_INFO.get("days_left") or ""); _n = "".join(c for c in _s if c.isdigit()); _d = datetime.utcnow() + timedelta(hours=8, days=int(_n or 0)); return f"剩余{_n}天，到期{_d.month}月{_d.day}日" if _n else "未能获取"
    dt = None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%b %d %Y", "%B %d %Y", "%d %b %Y", "%d %B %Y"):
        for m in re.finditer(r"[A-Za-z]{3,9} \d{1,2},? \d{4}|\d{1,2} [A-Za-z]{3,9} \d{4}|\d{4}[-/]\d{1,2}[-/]\d{1,2}(?: \d{1,2}:\d{2}(?::\d{2})?)?|\d{1,2}[-/]\d{1,2}[-/]\d{4}", raw):
            try:
                dt = datetime.strptime(m.group(0).replace(",", ""), fmt)
            except ValueError:
                pass
            _dm = re.search(r"\d+", str(SERVER_INFO.get("days_left") or ""))
            days = int(_dm.group(0)) if _dm else None
            if dt is None and days is not None:
                dt =     datetime.utcnow() + timedelta(hours=8, days=days) 
            if dt is not None:
                if not str(days).isdigit():
                    days = max(0, (dt.date() - (datetime.utcnow() + timedelta(hours=8)).date()).days)
                return f"剩余{days}天，到期{dt.month}月{dt.day}日"
            if str(days).isdigit():
                return f"剩余{days}天"
            return "未能获取"

def send_tg_notification(message):
    # 所有 TG 文字通知统一打印服务器名字与到期剩余天数
    message = f"{message}\n🖥️ 服务器: <b>{SERVER_NAME}</b>\n⏳ 到期: {_cn_expiry_line()}"
    if False:
        message += f"\n📅 到期时间: {SERVER_INFO['expires']}"
    print(message)
    token = os.getenv("TG_BOT_TOKEN")
    chat_id = os.getenv("TG_CHAT_ID")
    if not token or not chat_id:
        return
    try:
        # 发送文本消息，并检查 API 响应：TG API 失败（401=token错 / 403=未/start过对话 / 400=chat_id错）不会抛异常，
        # 必须主动检查响应体才能发现，否则通知失败是静默的
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        resp = requests.post(url, json={"chat_id": chat_id, "text": message, "parse_mode": "HTML"}, timeout=10)
        print(f"TG sendMessage 响应: HTTP {resp.status_code} -> {resp.text[:200]}")
    except Exception as e:
        print(f"TG 通知异常: {scrub(e)}")

# ================== CF 过盾逻辑 ==================
def wait_for_turnstile(sb, timeout: int = 15) -> bool:
    start = time.time()
    while time.time() - start < timeout:
        try:
            success = sb.execute_script('''
                var resp = document.querySelector('input[name="cf-turnstile-response"],input[name="g-recaptcha-response"],input[name="h-captcha-response"]'); if (!resp && !document.querySelector('iframe[src*="turnstile"],iframe[src*="recaptcha"],.cf-turnstile')) return true;
                if (resp && resp.value && resp.value.length > 20) return true;
                return false;
            ''')
            if success:
                return True
        except:
            pass
        time.sleep(1)
    return False

# ================== 续期逻辑 ==================
def process_renewal(sb):
    time.sleep(5)
    try:
        update_server_info(sb.get_text("body"))
    except Exception:
        pass 
    
    # 1. 点击 MANAGE SERVER 进入详情页
    try:
        print("🔍 正在查找 'MANAGE SERVER' 按钮...")
        server_selectors = [
            "a:contains('MANAGE SERVER')", 
            "button:contains('MANAGE SERVER')",
            "a:contains('Manage Server')",
            "button:contains('Manage Server')",
            'a[href*="/server/"]'
        ]
        
        found = False
        for selector in server_selectors:
            if sb.is_element_visible(selector):
                print(f"✅ 找到入口，点击进入控制台...")
                sb.click(selector)
                found = True
                break
        
        if not found:
            print("⚠️ 未能在主页找到 'MANAGE SERVER' 按钮，当前账号下可能没有服务器。")
            sb.save_screenshot("hostship_no_server.png")
            send_tg_notification("⚠️ <b>Host-Ship 状态</b>\n账号登录成功，但未发现 Manage Server 按钮。")
            return

    except Exception as e:
        print(f"进入服务器详情页失败: {scrub(e)}")
        return

    time.sleep(8) # 增加等待时间确保侧边栏加载
    current_server_url = sb.get_current_url()
    print(f"🌐 打开服务器控制台: {current_server_url}")
    
    # 2. 抓取页面上的续期信息
    try:
        page_text = sb.get_text("body")
        days_match = re.search(r'RENEWAL IN\s*(\d+\s*Days)', page_text, re.IGNORECASE)
        if not days_match:
            # 兼容截图右侧的 "11 Days" 格式
            days_match = re.search(r'EXPIRES.*?\n(\d+\s*Days)', page_text, re.IGNORECASE)
            
        days_left = days_match.group(1) if days_match else "未知天数"
        update_server_info(page_text)
        
        print(f"📅 当前续期倒计时: {days_left}")
        
        renew_button_selector = "button:contains('Renew'), button:contains('RENEW'), a:contains('Renew')"
        
        if sb.is_element_visible(renew_button_selector):
            btn_text = sb.get_text(renew_button_selector).strip()
            
            if "Limit Reached" in btn_text or "limit reached" in btn_text.lower():
                print(f"ℹ️ 按钮显示 '{btn_text}', 已达续期上限(如14天)，无需操作")
                msg = f"⏳ <b>Host-Ship 续期检查</b>\n状态: 已达续期上限无需操作 ({btn_text})"
                sb.save_screenshot("hostship_limit.png")
                send_tg_notification(msg)
            else:
                print(f"🖱️ 按钮显示 '{btn_text}', 尝试点击第一次续期按钮！")
                sb.click(renew_button_selector)
                
                # 等待弹窗出现
                time.sleep(5) 
                
                # 尝试点击二次确认弹窗里的最终按钮
                try:
                    print("👀 正在寻找弹窗中的确认按钮...")
                    # ================= 核心修复 =================
                    # 兼容 "Add 3 days", "Add ", "Renew now", "Confirm" 等多种面板可能出现的文案
                    confirm_selector = "button:contains('Add 3 days'), button:contains('Add '), button:contains('Renew now'), button:contains('Confirm'), button.btn-primary"
                    
                    if sb.is_element_visible(confirm_selector):
                        print("✅ 找到弹窗确认按钮，执行点击！")
                        sb.click(confirm_selector)
                        time.sleep(5)
                    else:
                        print("⚠️ 没有发现二次确认按钮，请检查运行日志面板是否再次改版。")
                except Exception as e:
                    print(f"点击二次确认按钮时发生异常: {scrub(e)}")
                
                sb.save_screenshot("hostship_renew_success.png")
                try:
                    update_server_info(sb.get_text("body"))
                except Exception:
                    pass
                msg = f"🎉 <b>Host-Ship 续期成功</b>\n已成功完成二次确认续期操作！"
                print(msg)
                send_tg_notification(msg)
        else:
            print("⚠️ 未能在详情页找到 'Renew' 按钮组件")
            sb.save_screenshot("hostship_no_renew_btn.png")
            send_tg_notification("⚠️ <b>Host-Ship 状态</b>\n进入了详情页，但未发现续期组件。")

    except Exception as e:
         print(f"处理续期状态时发生异常: {scrub(e)}")
         send_tg_notification(f"❌ <b>Host-Ship 解析异常</b>\n{scrub(e)}")

# ================== 主流程 ==================
def run():
    if not EMAIL or not PASSWORD:
        print("❌ 错误: 缺少 HOSTSHIP_EMAIL 或 HOSTSHIP_PASSWORD")
        sys.exit(1)

    sb_kwargs = dict(
        uc=True,
        test=True,
        locale="en",
        headed=True,  # Linux 上靠 xvfb 提供显示；headless 会让 Turnstile 拿不到 token 且 GUI 点击坐标失效
        chromium_arg="--disable-blink-features=AutomationControlled",
    )
    
    # 干净代理出口（可选）：PROXY_URL 未配置时直连，配置后浏览器全程走代理
    sb_kwargs.update(proxy_kwargs())  # 干净代理出口：Secret PROXY_URL（http/https/socks5/socks5h），见 proxy_support.py

    try:
        with SB(**sb_kwargs) as sb:
            print(f"🚀 打开登录页: {HOSTSHIP_LOGIN}")
            sb.activate_cdp_mode(HOSTSHIP_LOGIN)  # CDP 模式断开 WebDriver，Turnstile 更易通过；solve_captcha 为其专用过盾
            time.sleep(8)

            user_selector = next((s for s in ("input[name='user']", "input[name='username']", "input[name='email']", "input[autocomplete='username']") if sb.is_element_present(s)), "input[name='user']")  # 精确字段优先，勿用逗号选择器命中首个 text 输入框

            if "login" in sb.get_current_url() or sb.is_element_visible(user_selector):
                try:
                    print("📝 正在输入账号密码...")
                    sb.wait_for_element_visible(user_selector, timeout=15)
                    
                    sb.clear(user_selector)
                    sb.update_text(user_selector, EMAIL)
                    
                    pwd_selector = next((s for s in ("input[name='password']", "input[type='password']") if sb.is_element_present(s)), "input[name='password']")
                    sb.wait_for_element_visible(pwd_selector, timeout=5)
                    sb.clear(pwd_selector)
                    sb.update_text(pwd_selector, PASSWORD)
                    time.sleep(2)
                    
                    print("🔒 检查 Cloudflare 验证...")
                    already_done = wait_for_turnstile(sb, timeout=5)
                    if not already_done:
                        for attempt in range(6):
                            try: sb.execute_script("document.querySelector('iframe')?.scrollIntoView({block:'center'})"); time.sleep(1); (sb.solve_captcha() if attempt % 3 == 0 else sb.uc_gui_click_captcha(retry=True) if attempt % 3 == 1 else sb.uc_gui_handle_captcha())
                            except: pass
                            time.sleep(3)
                            if wait_for_turnstile(sb, timeout=8): break
                    if not wait_for_turnstile(sb, timeout=3): raise RuntimeError("Cloudflare 验证未通过（未拿到 token），已停止提交；这不是账号密码错误")
                    
                    print("➡️ 寻找并点击提交按钮...")
                    # 兼容 "Complete the security check" 和 "Sign In" 按钮
                    submit_selector = "button[type='submit']"
                    
                    if sb.is_element_visible(submit_selector):
                        sb.update_text(user_selector, EMAIL) if sb.get_value(user_selector) != EMAIL else None; sb.update_text(pwd_selector, PASSWORD) if len(sb.get_value(pwd_selector) or "") != len(PASSWORD) else None; sb.wait_for_element_visible(submit_selector, timeout=15); sb.click(submit_selector)
                    else:
                        print("未找到提交按钮，尝试回车提交...")
                        sb.type(pwd_selector, "\n")
                    
                    time.sleep(15) 

                except Exception as e:
                    print(f"❌ 登录动作异常: {scrub(e)}")
                    sb.save_screenshot("hostship_login_error.png")
                    send_tg_notification("❌ <b>Host-Ship 异常</b>\n执行填表或过盾时发生错误。")
                    sys.exit(1)

            print("🔍 检查登录结果...")
            time.sleep(5)
            current_url = sb.get_current_url()
            
            if "login" in current_url or sb.is_element_visible(user_selector):
                print("❌ 登录失败！页面提示:", sb.get_text("body").replace(EMAIL, "<email>").replace(PASSWORD, "<password>")[:500].replace(chr(10), " | "))
                sb.save_screenshot("hostship_login_failed.png")
                send_tg_notification("❌ <b>Host-Ship 登录失败</b>\n请查看运行日志排查原因（密码错误或被封锁）。")
                sys.exit(1)
            else:
                print(f"✅ 登录成功，当前 URL: {current_url}")
                process_renewal(sb)
                sys.exit(0)

    except Exception as e:
        print(f"脚本致命异常: {scrub(e)}")
        sys.exit(1)

if __name__ == "__main__":
    run()
# 
