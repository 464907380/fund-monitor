# ═══════════════════════════════════════════════════
# 基金监控系统 — Docker 镜像（Web 服务 + 盘中监控）
# 纯 Python 标准库，无第三方依赖。
# 数据/配置通过 volume 挂载到 /app/data（config.json、fund_list.json、缓存、日志）
# 密钥通过 .env 挂载到 /app/.env（QQ_EMAIL/QQ_MAIL_AUTH/WECHAT_WEBHOOK）
# ═══════════════════════════════════════════════════

FROM python:3.12-slim

# 时区设为北京时间：基金监控依赖交易时段(9:30-11:30/13:00-15:00)、
# 交易日、推送时刻等本地时间判断，容器默认 UTC 会导致盘中监控时间错乱
RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && ln -sf /usr/share/zoneinfo/Asia/Shanghai /etc/localtime \
    && echo "Asia/Shanghai" > /etc/timezone

ENV TZ=Asia/Shanghai

WORKDIR /app

COPY src/ src/
COPY templates/ templates/

# 数据/配置目录（由 volume 挂载；容器以 root 运行，写 volume 无权限问题）
RUN mkdir -p /app/data

EXPOSE 8080

# 默认启动 Web 服务；其他任务用 command 覆盖：
#   monitor:  docker run -d fund-monitor python /app/src/fund_monitor.py
CMD ["python", "/app/src/fund_server.py"]
