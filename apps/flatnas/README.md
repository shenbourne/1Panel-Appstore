# FlatNas

面向 NAS 和自托管用户的个人导航页与仪表盘，提供书签分组、拖拽布局、文件传输、音乐播放、壁纸及 Docker 管理等功能。

## 来源与版本

- [官方项目与部署说明](https://github.com/Garry-QD/FlatNas) · [官方镜像 qdnas/flatnas](https://hub.docker.com/r/qdnas/flatnas)
- 使用正式版本标签并固定镜像摘要；具体版本、摘要和平台记录在版本目录的 `release.json` 中。
- 应用目录使用 `x.y`：补丁更新原位更新当前目录，主、次版本更新才新增目录。
- 本模板提供 Linux amd64 / arm64。图标来自官方 `frontend/public/favicon.ico`，转换为 180×180 PNG。

## 安装与访问

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| Web 访问端口 | 23000 | 映射到容器 3000 端口 |
| 主机监听 IPv4 地址 | 0.0.0.0 | 所有网卡；仅供本机反向代理时可填 127.0.0.1 |

同步本地商店后安装 FlatNas，访问 `http://服务器IP:23000`（自定义端口时相应替换）。官方说明中的初始密码为 `admin`，首次登录后在设置中修改。应用自行初始化数据文件，安装表单不额外设置上游未提供的密码环境变量。

默认不挂载宿主机 Docker Socket，应用内 Docker 管理功能默认不可用，导航、文件和媒体功能不受影响。如确需管理 Docker，可在确认权限后自行修改安装 Compose，按官方文档添加 Socket 挂载，并在应用设置中启用该功能；此操作会授予应用管理宿主机 Docker 的能力。不建议通过 FlatNas 的自动升级功能管理 1Panel 应用实例。

## 持久化与备份

以下路径均相对于 1Panel 应用安装目录：

| 主机目录 | 容器目录 | 内容 |
| --- | --- | --- |
| `./data` | `/app/server/data` | 用户、书签、布局、设置、密钥及图标缓存 |
| `./doc` | `/app/server/doc` | 文件传输助手文件 |
| `./music` | `/app/server/music` | 本地音乐 |
| `./PC` | `/app/server/PC` | 桌面壁纸 |
| `./APP` | `/app/server/APP` | 移动端壁纸 |

停止应用后备份以上五个目录及 Compose / `.env`；恢复后重新启动。不要把宿主机的 Docker Socket 当作数据文件备份。

## 验证状态

已在 GitHub 临时 Linux amd64 Docker 环境启动官方 `1.2.6` 固定摘要镜像，确认 HTTP 首页返回 HTML，并初始化持久化数据；镜像清单确认支持 amd64 / arm64。目录、表单、Compose 与发布规则由仓库 CI 校验。尚未在实际 1Panel 主机、ARM 主机验证完整安装和全部组件功能。
