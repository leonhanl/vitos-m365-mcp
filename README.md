# vitos-m365-mcp

`vitos-m365-mcp` 是一个只读、无状态的 Streamable HTTP MCP Server，通过 Microsoft Graph 提供 SharePoint 搜索和文档读取能力。

## 认证架构

该服务既是受 Microsoft Entra 保护的资源，也是一个机密中间层：

```text
MCP Client / Agent
  │ Token M：aud = vitos-m365-mcp，scp = access_as_user
  ▼
vitos-m365-mcp
  │ 验证签名、issuer、tenant、audience、有效期、azp、oid 和 scope
  │ OBO：Token M → Token G
  ▼
Microsoft Graph
  │ Token G：aud = Microsoft Graph，包含用户委托权限
  ▼
当前登录用户有权访问的 SharePoint 数据
```

Token M 绝不会被转发给 Graph。只有实际调用 MCP tool 时才会获取 Token G；Token G 仅在该次调用期间保存在内存中，不会出现在 tool 参数、返回结果或日志中。

MCP 端点还实现了 OAuth Protected Resource Metadata（RFC 9728）：

- MCP 端点：`/mcp`
- 公开存活检查：`/health`
- `/mcp` 的 metadata：`/.well-known/oauth-protected-resource/mcp`

匿名请求或携带无效 Token 的 MCP 请求会收到 `401`；Token 有效但缺少 MCP 委托 scope 的请求会收到 `403`。健康检查和 metadata 端点无需认证。

## 功能

- `search_sharepoint(query, top=5)` 搜索 Microsoft Graph 中的 `driveItem` 资源。
- `read_document(drive_id, item_id)` 提取 DOCX、UTF-8 TXT 和 Markdown 文档的文本。

PDF 解析和写操作不在当前范围内。

当前版本仅支持单租户 Microsoft Entra、全球版 Entra/Graph 端点和 client secret 形式的服务端凭据。

## Microsoft Entra 配置

### 1. MCP Resource Server

创建一个名为 `vitos-m365-mcp` 的单租户 App Registration：

1. 记录 Directory（tenant）ID 和 Application（client）ID。
2. 在 **Manifest** 中，将 `requestedAccessTokenVersion` 设置为 `2`。
3. 在 **Expose an API** 中，将 Application ID URI 设置为 `api://<ENTRA_MCP_CLIENT_ID>`。
4. 创建名为 `access_as_user` 的委托 scope。对于内部服务，**Who can consent** 通常应设置为 **Admins only**。
5. 在 **API permissions** 中添加 Microsoft Graph 委托权限 `Files.Read.All`，并授予租户级管理员同意。
6. 创建 client secret。该 secret 只属于这个 MCP Server，用于执行从 MCP 到 Graph 的 OBO 交换。当前版本仅实现 client secret；生产部署应通过 secret manager 安全注入并定期轮换。

不要复用属于其他 API 的 resource App Registration。发送到 `/mcp` 的 access token 必须以这个 MCP App Registration 的 client ID 作为 `aud` claim。

### 2. 真实验证客户端

本项目使用预先注册的 public client 进行真实交互式测试。创建另一个名为 `vitos-m365-mcp-live-test` 的单租户 App Registration：

1. 在 **Authentication → Advanced settings** 中启用 **Allow public client flows**。
2. 不要创建 client secret。
3. 在 **API permissions → My APIs** 中添加 `vitos-m365-mcp/access_as_user` 委托权限，并授予管理员同意。
4. 可以选择将该 public client 的 Application ID 添加到 `vitos-m365-mcp → Expose an API → Authorized client applications`，并选择 `access_as_user`。

这个 App Registration 只供 `scripts/verify_live.py` 中的 Device Code 登录使用，不属于部署后的 MCP 服务。

### 3. MCP Client 接入

为 MCP Client 的 App Registration 添加 MCP `access_as_user` 委托权限，并根据租户策略授予管理员同意或在 MCP App Registration 中预授权该客户端。客户端获取面向 `api://<ENTRA_MCP_CLIENT_ID>/access_as_user` 的 Token M 后，必须在每个 MCP HTTP 请求的 `Authorization: Bearer <Token M>` header 中发送它。

## 配置

服务端按启动模式使用独立配置。首次使用时，按需复制模板，已有文件会保留：

```bash
cp -n .env.local.example .env.local
cp -n .env.gateway.example .env.gateway
```

从旧版迁移时，如果原 `.env` 已配置网关，可将其改名为 `.env.gateway`，再将服务端的 Entra 配置填入 `.env.local`。两份文件可分别修改。以下是本地直连示例：

```dotenv
MCP_HOST=127.0.0.1
MCP_PORT=8001
MCP_PATH=/mcp
MCP_RESOURCE_URL=http://127.0.0.1:8001/mcp

ENTRA_TENANT_ID=<Directory tenant ID>
ENTRA_MCP_CLIENT_ID=<vitos-m365-mcp Application client ID>
ENTRA_MCP_CLIENT_SECRET=<仅供服务端使用的 secret>
ENTRA_REQUIRED_SCOPE=access_as_user
```

`MCP_RESOURCE_URL` 是对外可见的准确 MCP 端点地址，用于 Resource Metadata 和 `WWW-Authenticate`。在部署环境中，即使进程监听的是内部 HTTP 地址，这里也必须配置公开的 HTTPS URL。

服务默认监听所有网络接口（`0.0.0.0`），以便在容器和托管平台中接收来自 ingress 的流量。`0.0.0.0` 只用于监听，不能作为 `MCP_RESOURCE_URL`；如果只希望在本机访问，可以将 `MCP_HOST` 改为 `127.0.0.1`。

向 MCP Client 公布的 scope 默认为：

```text
api://<ENTRA_MCP_CLIENT_ID>/access_as_user
```

如果 App Registration 使用了自定义 Application ID URI，请显式配置完整值：

```dotenv
ENTRA_MCP_SCOPE=api://mcp.internal.example/access_as_user
```

## 本地开发

[`scripts/start-dev.sh`](scripts/start-dev.sh) 通过必填参数 `--target` 选择服务端配置文件。网络和 Microsoft Entra 配置均从所选文件加载，终端中已导出的同名变量不会覆盖它。脚本不会修改配置文件，也不会回退到旧版 `.env`。

| 启动模式 | 服务端配置文件 | `MCP_RESOURCE_URL` |
|---|---|---|
| `--target local` | `.env.local` | 模板默认值为 `http://127.0.0.1:8001/mcp` |
| `--target gateway` | `.env.gateway` | 网关对外发布的完整 MCP 地址，包含路由前缀 |

首次使用时，安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，按上面的配置说明准备好对应的文件，然后在项目根目录安装 Python 和开发依赖：

```bash
uv python install 3.13
uv sync --locked --extra dev
```

本地直连时，在项目根目录执行以下命令，按 `Ctrl+C` 停止服务：

```bash
./scripts/start-dev.sh --target local
```

脚本复用现有的 `.venv`。依赖变更后，请重新运行 `uv sync --locked --extra dev`。

启动后，在另一个终端检查服务状态，预期返回 `{"status":"ok"}`：

```bash
curl http://127.0.0.1:8001/health
```

运行自动化测试：

```bash
uv run pytest
```

自动化测试使用本地签名密钥以及模拟的 OBO 和 Graph 边界，覆盖 Token claim、无效签名、401/403 响应、Protected Resource Metadata、scope 强制检查，以及请求范围内 Token M 与 Token G 的隔离。

## 真实端到端验证（本地直连或 AI Gateway）

该仓库包含一个独立的真实验证脚本。它只使用 MSAL 通过 Device Code Flow 获取真实的 Token M，随后使用官方 MCP Inspector CLI 完成 MCP 初始化、`tools/list` 以及一次真实的 `search_sharepoint` 调用。最后一次调用必须完整执行 Token M → OBO → Token G → Microsoft Graph 链路。

除 Python 开发环境外，真实验证还需要已安装 Node.js 和 `npx`。

[`scripts/verify_live.py`](scripts/verify_live.py) 根据必填参数 `--target` 自动读取项目根目录下对应的配置文件。无需手动加载环境变量。脚本只使用选定文件中的验证配置，终端里导出的同名变量不会覆盖它。登录前请核对脚本打印的文件名和目标地址。

| 验证路径 | 参数 | 自动加载的配置 | `MCP_RESOURCE_URL` |
|---|---|---|---|
| 本地直连 | `--target local` | `.env.verify_live.local` | 与 `.env.local` 一致，使用本机回环地址 |
| 通过 AI Gateway | `--target gateway` | `.env.verify_live.gateway` | 网关对外发布的完整 MCP 地址，包含路由前缀 |

首次使用时，在项目根目录按需复制模板。已有配置会保留：

```bash
cp -n .env.verify_live.local.example .env.verify_live.local
cp -n .env.verify_live.gateway.example .env.verify_live.gateway
```

在要使用的文件中填写 `ENTRA_TENANT_ID`、`ENTRA_MCP_CLIENT_ID` 和 `ENTRA_LIVE_TEST_CLIENT_ID`。网关模式还需将示例 URL 替换为实际地址，并在 `.env.verify_live.gateway` 填写 `PORTKEY_API_KEY`。Inspector 通过 `x-portkey-api-key` 发送网关密钥，通过 `Authorization` 发送 Token M。两份配置可独立设置搜索关键词和认证参数，均无需服务端 client secret。

**本地直连**。先用 `./scripts/start-dev.sh --target local` 启动服务，再在另一个终端执行：

```bash
uv run python scripts/verify_live.py --target local
```

**通过 AI Gateway**。如果由本机提供网关后端，先确认 `.env.gateway` 中的 `MCP_HOST`、`MCP_PORT` 和 `MCP_PATH` 与网关转发的后端地址对应。`MCP_RESOURCE_URL` 填写网关对外发布的完整 MCP 地址（含路由前缀），与 `.env.verify_live.gateway` 保持一致。

如果本地直连服务占用了同一端口，先按 `Ctrl+C` 停止它，再运行：

```bash
./scripts/start-dev.sh --target gateway
```

该脚本只启动 MCP Server。AI Gateway 需单独运行。若网关后端已部署，可跳过启动步骤。确认网关可用后，在另一个终端执行：

```bash
uv run python scripts/verify_live.py --target gateway
```

该脚本会执行以下检查：

1. 匿名访问目标主机根路径下的 `/health` 成功。
2. 匿名访问选定的 MCP 地址时返回符合标准的 401 challenge。
3. 直连时检查 Entra issuer 和完整 MCP scope。网关模式检查网关自身的授权服务器地址和 `mcp:tools:list`、`mcp:tools:call` 权限。
4. Device Code Flow 为 live-test public client 获取真实的 Token M。
5. `npx -y @modelcontextprotocol/inspector@2.2.0` 列出真实 MCP tools。
6. Inspector 调用 `search_sharepoint`；MCP Server 执行真实 OBO，并由 Graph 返回当前登录用户的真实响应。

脚本不会主动打印 Token M，也不会将它作为命令行参数传递。它只会被写入权限模式为 `0600` 的临时 Inspector 配置文件，并在 `finally` 块中删除。

默认的 `MCP_INSPECTOR_PACKAGE` 固定为验证该流程时使用的 CLI 版本。升级时应明确修改版本，并重新执行真实验证后再更新该基准。

搜索结果为空仍然代表认证、OBO 和 Graph 验证成功；这只表示测试查询没有匹配到该用户有权查看的文档。

## 容器

### 选择构建方式

| 在项目根目录执行 | 代码来源 | 结果 |
|---|---|---|
| [`./scripts/build-image-local.sh`](scripts/build-image-local.sh) | 当前工作区，包含尚未提交的源码修改 | 按本机默认架构构建 `vitos-m365-mcp:local`，不推送 |
| [`./scripts/build-image-ghcr.sh`](scripts/build-image-ghcr.sh) | GitHub 远端 `main` 最新提交 | 触发 GitHub Actions 测试、构建和发布双架构镜像 |

### 手动发布到 GHCR

镜像只在手动触发时构建。推送到 `main` 不会触发构建，针对 `main` 的 PR 只运行自动化测试。

首次使用时，安装 [GitHub CLI](https://cli.github.com/) 并运行 `gh auth login` 登录有仓库写入权限的账号。之后在项目根目录执行以下命令即可触发构建。

```bash
./scripts/build-image-ghcr.sh
```

脚本只提交构建请求，不等待发布完成。测试通过后，[工作流](.github/workflows/docker.yml) 使用 `GITHUB_TOKEN` 发布 `linux/amd64` 和 `linux/arm64` 镜像。

可用 `gh run list --workflow docker.yml --event workflow_dispatch --limit 5` 查看最近的手动构建。也可以在 [Actions → Docker image](https://github.com/leonhanl/vitos-m365-mcp/actions/workflows/docker.yml) 中点击 **Run workflow** 并选择 `main`。手动选择其他分支时，只运行测试和构建检查。

每次发布为同一镜像设置三个标签。

| 标签示例 | 含义 |
|---|---|
| `latest` | 最近一次成功发布的镜像 |
| `v20261231.15` | 北京时间的构建日期和工作流运行编号，编号不按天重置 |
| `sha-ea21193` | Git 提交 SHA 的前 7 位 |

### 从 GitHub Container Registry 拉取镜像

如果镜像为私有，请先用有读取权限的 GitHub 账号执行 `docker login ghcr.io -u <GitHub用户名>`，在密码提示处输入具有 `read:packages` 权限的 personal access token (classic)。

```bash
docker pull ghcr.io/leonhanl/vitos-m365-mcp:latest
```

如需部署某次构建，将 `latest` 替换为对应的日期标签。部署时可跳过下方的本地构建脚本，将 `docker run` 最后一行替换为所拉取的完整镜像名和标签。

### 在企业内网运行容器

本节使用两台位于同一企业内网的机器说明部署方式：

- **机器 A（服务端）**：运行 Docker 和 `vitos-m365-mcp` 容器，并通过内网地址向其他机器提供 MCP 服务。
- **机器 B（客户端）**：运行 AI Agent 或 MCP Client，通过机器 A 的内网 IP 或域名访问 MCP 服务。

下面以机器 A 的内网 IP 为 `10.10.1.20`、MCP 端口为 `8001` 为例。实际部署时，应替换为机器 A 的真实内网 IP 或域名。

以下示例复用 `.env.local` 的 Entra 配置和默认端口、路径，通过 Docker 的 `-e` 指定容器监听地址和机器 B 实际访问的 MCP 地址，无需修改本地直连配置。

如果企业内网提供 DNS，应优先使用稳定的内网域名，例如 `http://mcp-a.corp.internal:8001/mcp`。`0.0.0.0` 只用于监听，不能出现在 `MCP_RESOURCE_URL` 中。

构建镜像并将容器端口发布到机器 A 的所有网络接口：

```bash
./scripts/build-image-local.sh

docker run -d \
  --name vitos-m365-mcp \
  --env-file .env.local \
  -e MCP_HOST=0.0.0.0 \
  -e MCP_RESOURCE_URL=http://10.10.1.20:8001/mcp \
  -p 0.0.0.0:8001:8001 \
  --restart unless-stopped \
  vitos-m365-mcp:local
```

确保机器 A 的防火墙允许机器 B 或企业 Agent 所在网段访问 TCP 8001。机器 B 可以通过以下命令验证网络连通性和服务状态：

```bash
curl http://10.10.1.20:8001/health
```

预期返回 `{"status":"ok"}`。随后应使用同一个内网 IP 或域名，将 Agent 的 MCP 地址配置为 `http://10.10.1.20:8001/mcp`。

镜像以非 root 用户运行。绝不要将 `.env.*` 配置文件、MCP 凭据、Token M 或 Token G 写入镜像。

以上方式通过企业内网 HTTP 直接暴露 MCP 服务，仅适合受控环境中的端到端验证。Bearer Token 和文档内容在 HTTP 链路上不会被加密，正式部署应切换到 HTTPS。

## 参考资料

- [MCP 授权规范（当前 SDK 对应的 2025-11-25 版本）](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)
- [MCP Inspector](https://github.com/modelcontextprotocol/inspector)
- [Microsoft identity platform OBO 流程](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-on-behalf-of-flow)
- [使用 Microsoft Entra 配置 MCP Server 授权](https://learn.microsoft.com/en-us/azure/app-service/configure-authentication-mcp)

## License

本项目使用 [MIT License](LICENSE)。
