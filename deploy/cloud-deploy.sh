#!/usr/bin/env bash
# ═══════════════════════════════════════════════════
# 基金监控 — 云服务器一键部署（Ubuntu / Debian）
# 用法：在项目根目录执行
#     bash deploy/cloud-deploy.sh
# 前置：能 SSH 登录 + 有 root 或 sudo 权限
# 效果：自动装 Docker → 构建镜像 → 启动 Web服务(8080)+盘中监控，
#       开机自动重启（长期稳定运行）
# ═══════════════════════════════════════════════════
set -euo pipefail

# compose 统一命令：-f 指定文件；--project-directory 让 ./data 等相对路径基于项目根；-p 固定项目名
DC="docker compose -f docker/docker-compose.yml --project-directory . -p fund-monitor"

echo "=============================================="
echo "  基金监控 · 一键部署"
echo "=============================================="

# 1. 检查 / 安装 Docker
if ! command -v docker >/dev/null 2>&1; then
  echo "[1/4] 未检测到 Docker，正在自动安装..."
  curl -fsSL https://get.docker.com | sh
  sudo systemctl enable --now docker
else
  echo "[1/4] Docker 已安装: $(docker --version)"
fi

# 2. 准备数据 / 配置文件
echo "[2/4] 准备数据与配置文件..."
mkdir -p data
if [ ! -f data/config.json ]; then
  echo '{}' > data/config.json
  echo "     ✓ 已生成 data/config.json（默认配置，可在 Web 页面调整）"
fi
if [ ! -f data/fund_list.json ]; then
  echo '[]' > data/fund_list.json
  echo "     ✓ 已生成 data/fund_list.json（空监控列表，可在 Web 页面添加基金）"
fi
if [ ! -f data/.fund_recommend_result.json ]; then
  echo '{"funds":[]}' > data/.fund_recommend_result.json
  echo "     ✓ 已生成 data/.fund_recommend_result.json（推荐结果持久化）"
fi
if [ ! -f .env ]; then
  cp .env.example .env
  echo "     ⚠️ 已生成 .env（暂未配置推送），请编辑填入邮箱/微信："
  echo "        sudo nano .env   （QQ_EMAIL / QQ_MAIL_AUTH / WECHAT_WEBHOOK）"
fi

# 3. 构建并启动
echo "[3/4] 构建镜像并启动 Web 服务 + 盘中监控..."
$DC up -d --build

# 4. 输出结果
echo "[4/4] 完成！当前服务状态："
$DC ps

IP="$(curl -s --max-time 5 ifconfig.me 2>/dev/null || hostname -I 2>/dev/null | awk '{print $1}')"
echo ""
echo "=============================================="
echo " ✅ 部署成功！"
echo "    管理页面:  http://${IP}:8080"
echo ""
echo "    常用命令（在项目目录执行）:"
echo "      $DC logs -f             查看日志"
echo "      $DC restart server      重启 Web 服务"
echo "      sudo nano .env          修改推送邮箱/微信（改完 $DC restart）"
echo "=============================================="
echo ""
echo " ⚠️ 首次请务必编辑 .env 填入邮箱，否则收不到推送："
echo "    sudo nano .env"
echo "    $DC restart"
