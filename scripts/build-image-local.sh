#!/bin/sh
set -eu

if [ "$#" -ne 0 ]; then
    echo "用法: $0" >&2
    exit 2
fi

if ! command -v docker >/dev/null 2>&1; then
    echo "请先安装并启动 Docker。" >&2
    exit 1
fi

cd "$(dirname "$0")/.."
echo "正在使用当前工作区构建本地镜像 vitos-m365-mcp:local…"
exec docker build --load -t vitos-m365-mcp:local .
