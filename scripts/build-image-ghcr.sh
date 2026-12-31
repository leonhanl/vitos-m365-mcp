#!/bin/sh
set -eu

if [ "$#" -ne 0 ]; then
    echo "用法: $0" >&2
    exit 2
fi

if ! command -v gh >/dev/null 2>&1; then
    echo "请先安装 GitHub CLI (gh)，然后运行 gh auth login。" >&2
    exit 1
fi

cd "$(dirname "$0")/.."
echo "正在触发 GitHub Actions 构建并发布远端 main 分支的镜像…"
exec gh workflow run docker.yml --ref main
