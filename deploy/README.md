# Linux systemd 部署

## 安装

```bash
sudo ./deploy/install.sh
```

## 组件

| Service | Timer | 触发时间 | 说明 |
|---------|-------|----------|------|
| `global-briefing.service` | `global-briefing.timer` | 工作日 09:30 | 全球股市早报 |
| `fund-watch.service` | `fund-watch.timer` | 工作日 15:30 | 先运行全市场推荐评分，再生成收盘晚报 |

> `fund-watch.service` 在启动晚报生成前会自动先执行 `fund_recommend.py`（全市场推荐评分），确保晚报使用的数据是最新的。推荐评分约需 4~16 分钟，晚报约需 5~15 秒。
| `fund-monitor.service` | `fund-monitor.timer` | 工作日 09:25 | 盘中实时监控（运行到 15:00 自动退出） |

## 管理命令

```bash
# 查看所有定时器
systemctl list-timers 'fund-*' 'global-*'

# 查看任务日志
journalctl -u fund-watch.service -n 50 --no-pager
journalctl -u fund-monitor.service -f   # 实时追踪盘中监控

# 手动触发
sudo systemctl start global-briefing.service

# 停止并禁用
sudo systemctl stop  fund-monitor.timer
sudo systemctl disable fund-monitor.timer

---

# ☁️ 云服务器一键部署（推荐，Docker）

最简单的上云方式：**一条命令**装好 Web 管理页面 + 盘中监控，开机自动重启，长期稳定运行。

## 前置
- 一台云服务器（阿里云/腾讯云**轻量应用服务器**，2核2G，系统选 **Ubuntu 22.04**）
- 控制台「防火墙/安全组」**放行 8080 端口**
- SSH 能登录（root 或 sudo）

## 步骤

```bash
# 1. 把项目传到服务器（任选其一）
git clone <你的仓库地址> && cd 基金监控
# 或本地上传到服务器后进入项目目录

# 2. 一条命令部署（自动装 Docker → 构建 → 启动）
bash deploy/cloud-deploy.sh

# 3. 配置推送邮箱（首次必做）
sudo nano .env        # 填入 QQ_EMAIL / QQ_MAIL_AUTH / WECHAT_WEBHOOK
docker compose restart

# 4. 浏览器打开
#    http://服务器IP:8080
```

## 日常管理

> 下面命令里的 `-f docker/docker-compose.yml --project-directory . -p fund-monitor`
> 是固定的（让 `./data` 等路径基于项目根），可直接整段复制。

```bash
DC="docker compose -f docker/docker-compose.yml --project-directory . -p fund-monitor"

$DC ps                              # 查看服务状态
$DC logs -f server                  # 查看 Web 服务日志
$DC logs -f monitor                 # 查看盘中监控日志
$DC restart                         # 改配置后重启
$DC down && $DC up -d               # 完全重启
$DC down && $DC up -d --build       # 更新代码后重建并重启
```

## 说明
- 数据/配置全部持久化在 `./data`（config.json、基金列表、缓存、日志、推荐结果），重启/升级不丢
- `restart: unless-stopped` 保证断电/崩溃自动恢复
- Web 服务端口 8080；盘中监控是独立容器（`AUTO_SPAWN_MONITOR=0`，不重复拉起）
- 监控/推荐共享 `data` 卷，跨进程锁（`inter_process_lock`）保证缓存一致
- 推荐结果 `data/.fund_recommend_result.json` 单独持久化，容器重建后 TOP 评分不丢
```
