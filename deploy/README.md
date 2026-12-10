# 分离部署

## Windows 后端

在项目根目录运行 `powershell -File scripts/Start-Project.ps1 -Rebuild`。浏览器访问 `http://127.0.0.1:8765` 即可使用构建后的前端和后端。

云端连接前，复制 `.env.example` 为 `.env`，设置高强度 `API_TOKEN` 并重启后端。接口默认仅允许本机无令牌访问；配置令牌后，包括本机前端在内的调用都需要在连接设置填写令牌。密钥不要写入前端构建参数。

## Linux 静态前端

1. 在开发机进入 `frontend`，执行 `npm ci`、`npm run build`。
2. 将 `frontend/dist/` 中的文件复制到 Linux 的 `/var/www/yuji/`。
3. 使用 `nginx.conf.example` 配置静态文件和 `/api/` 转发。
4. 建立从 Windows 到 Linux 的经鉴权加密隧道，使 Linux 的 `127.0.0.1:18765` 能访问 Windows 的 `127.0.0.1:8765`。该端口只绑定 Linux 回环地址。
5. 配置实际域名及 HTTPS，在前端连接设置填写后端 `API_TOKEN`。

部署模板需要按实际服务器填写域名、证书和 SSH 连接参数。对外提供服务时，仅转发经鉴权的后端 API，SQLite 数据目录应留在后端本机。

## 只读快照

在后端在线时执行：

```powershell
.\.venv\Scripts\python.exe scripts/export_snapshot.py --output frontend/dist/snapshot.json
```

如果已启用 API 令牌，先在当前终端设置 `API_TOKEN` 环境变量（值应与后端一致，勿提交到代码仓库）。将生成的文件随前端上传。该文件包含概览、事件标题和来源元数据，不包含模型密钥、API令牌、原始正文或完整任务日志；上传前仍应确认其中是否含人工补录的非公开事件标题。

后端离线时，前端会显示静态快照或当前浏览器最后一次成功加载的概览，明确标记时间，并禁用写操作。没有快照时显示连接状态，不生成模拟数据。快照目前需要手动导出和上传。

## 运维边界

- Windows 休眠、关机、断网期间无法持续采集和研判。
- 原始证据及状态保存在 Windows `data/yuji.db`。停机后可备份整个 `data` 文件夹；在线备份应使用 SQLite backup API，勿只复制主文件而遗漏 WAL。
- 自动巡查运行在单个后端进程中，启动时只运行一个 Uvicorn worker。不要使用多个 worker 重复触发调度。
- `OUTBOUND_PROXY` 支持单个明确配置的代理地址；未实现动态 IP 池。
