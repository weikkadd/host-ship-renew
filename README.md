# hostship

可以连续  点一次有10天 自动化10天即可

## 自动化https://panel.host-ship.com/

GitHub Actions 每 10 天自动登录面板执行一次续期（`30 13 */10 * *`，即每月 1/11/21 日 UTC 13:30 = 北京时间 21:30）。
也可在 Actions → **Host-Ship Auto Renew** → **Run workflow** 手动触发。

需要配置的 Secrets（Settings → Secrets and variables → Actions）：

| Secret | 说明 |
|--------|------|
| `HOSTSHIP_EMAIL` | 面板登录邮箱 |
| `HOSTSHIP_PASSWORD` | 面板登录密码 |
| `TG_BOT_TOKEN` | Telegram Bot Token（可选，用于通知） |
| `TG_CHAT_ID` | Telegram Chat ID（可选，用于文字通知） |
|`PROXY_URL` | 家宽节点链接或 http/socks5 代理（可选，见下文“家宽节点设置”） |

## 运行记录自动清理

每次运行结束时会执行 `cleanup-runs` job：调用 GitHub API 把本工作流的**历史运行记录全部删除，只保留最新一份**（当前这次），Actions 页面不再堆积历史。

- 只删除状态为 `completed` 的记录，正在进行中的运行不受影响
- 清理失败不影响续期结果（该 job 标记为 `continue-on-error`）
- 默认额外保留 `0` 条；如需再留几条历史，添加 Variable `KEEP_RUNS`（如 `1` 表示保留最近 1 条已完成记录 + 当前运行）
- 依赖 `permissions: actions: write`（已写入 workflow）。若仓库把 `GITHUB_TOKEN` 设为只读，需到 Settings → Actions → General → Workflow permissions 改为 **Read and write**

## 过程截图

每次运行会把 `*.png` 截图作为 artifact 上传（名称带 run id，保留 7 天），便于排查登录 / 续期异常。Telegram 通知只发送文字，不发送截图。

## 家宽节点设置 / 干净代理出口（可选）

在 Settings → Secrets and variables → Actions 新建 Secret `PROXY_URL`，填入家宽节点链接或代理地址。配置后浏览器全程走该代理出口（家宽节点等干净 IP），未配置则直连。支持 `http` / `https` / `socks5` / `socks5h`，格式：`socks5://账号:密码@主机:端口` 或 `http://账号:密码@主机:端口`（无账号密码可省略）。也可直接填 vless/vmess/trojan/ss/hysteria2/tuic/anytls 节点链接，脚本会用 sing-box 转成本地 socks5 出口。日志只打印代理协议，主机、账号、密码与出口 IP 均脱敏。真实节点链接只填入 Secret，不要写进 README、代码或日志。
