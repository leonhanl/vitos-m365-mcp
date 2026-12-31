#!/bin/sh
# 启动本地直连或 AI Gateway 后端 MCP Server。
set -eu

usage() {
    echo "用法: $0 --target {local|gateway}" >&2
    exit 2
}

[ "$#" -eq 2 ] && [ "$1" = "--target" ] || usage
target=$2
case "$target" in
    local|gateway) ;;
    *) usage ;;
esac

cd "$(dirname "$0")/.."

env_file=".env.$target"
if [ ! -f "$env_file" ]; then
    echo "缺少 $env_file，请复制 ${env_file}.example 为 $env_file 并填写网络和 Microsoft Entra 配置。" >&2
    exit 1
fi
if [ ! -x .venv/bin/python ]; then
    echo "缺少本地虚拟环境，请先运行 uv sync --locked --extra dev。" >&2
    exit 1
fi

# uv 优先使用已导出的变量，避免终端里的配置覆盖选中的文件。
unset MCP_HOST MCP_PORT MCP_PATH MCP_RESOURCE_URL
unset ENTRA_TENANT_ID ENTRA_MCP_CLIENT_ID ENTRA_MCP_CLIENT_SECRET ENTRA_REQUIRED_SCOPE ENTRA_MCP_SCOPE

export PYTHONPATH=src
echo "使用 $env_file 启动 MCP Server（按 Ctrl+C 停止）"
exec uv run --no-sync --env-file "$env_file" python -m m365_mcp.server
