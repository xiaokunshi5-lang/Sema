# HARRY 账号与密钥控制面

该服务只处理登录、账号状态和密钥分配，不代理音频、字幕或翻译 WebSocket。客户端拿到账号绑定的 DashScope Key 后，由本机 Python sidecar 直接连接阿里云端点。

## 已部署入口

- 公网入口：`https://studio.closure.asia/harry-account/`
- 健康检查：`GET /harry-account/health`
- 云管理面板：`https://studio.closure.asia/harry-account/admin`（使用管理员令牌登录）
- 浏览器管理请求经 `/harry-account/admin-api/*` 转发；公网 `/v1/admin/*` 仍返回 404，命令行只在服务器本机使用
- systemd 服务：`harry-account-gateway.service`
- SQLite：`/var/lib/harry-account-gateway/accounts.db`
- 环境配置：`/etc/harry-account-gateway/service.env`
- 管理令牌：`/etc/harry-account-gateway/admin.env`（仅 root 可读）

## 安全设计

- 密码使用 `scrypt` 加盐哈希，校验采用恒定时间比较。
- 会话令牌为 256-bit 随机值，数据库只保存 SHA-256 哈希，默认 12 小时过期。
- DashScope Key 使用 AES-256-GCM 加密后写入 SQLite；列表、健康检查和审计事件均不返回明文。
- 管理接口与用户接口分离；公网 Nginx 对 `/v1/admin/*` 返回 404。
- 登录按账号和来源 IP 双重限流，错误信息不区分账号不存在与密码错误。
- 客户端拒绝非回环地址的明文 HTTP，始终校验 TLS 证书，不提供跳过证书校验选项。
- 账号托管的 Key 只保存在本机 sidecar 内存中，不写入 `.env` 或设置文件；退出账号后会清除内存凭据并停止当前实时翻译。
- 账号服务短暂不可达时，本机已登录且内存中仍有有效凭据的会话可以继续直连翻译。
- 一个账号可以绑定多组来源 Key，由管理员在云端切换当前来源；客户端不提供切换按钮，只自动拉取当前启用的 Key。
- 管理面板只在当前浏览器标签页的 `sessionStorage` 中保存管理员令牌，不保存 Key 明文。

## 服务器管理命令

在 `studio.closure.asia` 服务器上以 root 或 `sudo` 使用：

```bash
sudo harry-account-admin overview
sudo harry-account-admin create-account meeting-harry --display-name "正式会议测试账号" --password-stdin
sudo harry-account-admin add-key --label "主来源" --api-key-stdin
sudo harry-account-admin add-key --label "备用来源" --workspace-id ws-backup --api-key-stdin
sudo harry-account-admin bind <account_id> <key_id>
sudo harry-account-admin bind <account_id> <backup_key_id>
sudo harry-account-admin select-key <account_id> <backup_key_id>
sudo harry-account-admin unbind <account_id> --key-id <key_id>
sudo harry-account-admin rotate-key <key_id> --api-key-stdin
sudo harry-account-admin set-account-active <account_id> off
sudo harry-account-admin set-key-active <key_id> off
sudo harry-account-admin reset-password <account_id> --password-stdin
```

所有 `--*-stdin` 命令从标准输入读取密钥或密码，不要把原文放进命令行参数或 shell 历史。

## 重要边界

客户端需要直接连接 DashScope，所以已登录用户理论上可以从本机内存或流量中提取被分配的 Key。账号关联和会话吊销解决的是“谁能通过客户端拿到 Key”，不能替代上游密钥管理：

- 每组来源应使用独立、最小权限、有限额度的 DashScope Key，不要把生产总 Key 混入测试账号。
- 多组来源分别加密存储；客户端自动同步管理员选中的当前来源，切换后旧客户端会话会在下一次同步（最长约 20 秒）切换到新 Key。
- 会议结束或账号疑似泄露时，必须同时在阿里云侧停用/轮换真实 Key，再在控制面执行 `rotate-key` 或 `set-key-active off`。
- 不要在日志、截图或聊天记录中发送测试密码、会话令牌或 DashScope Key。

## 重新部署

```bash
# 在仓库根目录打包后上传到服务器
tar -czf /tmp/harry-account-gateway.tar.gz -C cloud account_gateway
scp /tmp/harry-account-gateway.tar.gz ubuntu@162.211.181.66:/tmp/

# 在服务器解压后执行；不会覆盖现有 studio 路由，只会添加 /harry-account/ 位置块
stage="$(mktemp -d /tmp/harry-account-gateway.XXXXXX)"
tar -xzf /tmp/harry-account-gateway.tar.gz -C "$stage"
sudo bash "$stage/account_gateway/deploy/install_existing_nginx.sh" \
  studio.closure.asia harry-account
```

安装脚本会备份 `/etc/nginx/conf.d/studio.conf` 到 `/root/`，先执行 `nginx -t`，失败时自动恢复。
