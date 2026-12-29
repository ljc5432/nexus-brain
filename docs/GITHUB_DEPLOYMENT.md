# GitHub 托管、桌面打包与隐私

Nexus Brain 的主要形态是本地桌面应用：Tauri 管理 FastAPI API、Worker 和 Qdrant，应用使用本地 SQLite 与知识库。将源码推送到 GitHub 不会自动产生在线应用地址。

## 本地运行与安装包

1. 准备 Python 3.12、Node/Corepack、项目锁定的 pnpm、Rust MSVC 和 Visual Studio C++ Build Tools，按根目录 README 安装依赖。
2. 按 `scripts/bootstrap-runtime.ps1` 准备 Qdrant 开发运行时，运行 `scripts/check.ps1` 检查源码。
3. 开发入口为 `corepack pnpm --dir apps/desktop run dev`；模型 API Key 在应用设置界面录入，由操作系统凭据库保存。
4. 正式构建请按 [packaging/README.md](../packaging/README.md) 操作。仓库还包含手动触发的 `S11 Windows RC Build` 工作流，其输出是 Actions 构建产物；当前不自动创建 GitHub Release，也不自动部署服务器。
5. 如需分发，可在安装包验证通过后创建私有 GitHub Release。不要把真实知识库、SQLite、运行日志、用户配置和已录入凭据打进安装包；正式对外分发还需考虑代码签名与升级验证。

## 如果需要网页在线版

GitHub Pages 只能托管静态资源。本项目前端依赖 Tauri 桥接和本机服务，完整网页在线版需要适配 API 连接、身份认证、用户/工作区隔离、凭据保存与存储部署，并将 FastAPI、Worker、Qdrant 等部署到服务器。直接发布 `apps/web/dist` 不能得到功能完整的 Nexus Brain。

## 提交范围

只提交源码、无密钥配置模板、公开/合成夹具和通用文档。下列内容留在本机：

- `.env*`（保留 `.env.example`）、证书私钥、运行令牌和真实模型 API Key；
- SQLite/数据库及其 WAL/SHM、知识库文档和向量数据、日志、`data`/`runtime`；
- 私人 `test_docs`、手工标注的本地评测材料、交接打包脚本；
- `clean-machine-*.json` 本机验收证据、构建产物、安装包与下载的第三方运行时。

模型提供方配置保存在 SQLite；API Key 由 `KeyringCredentialStore` 调用系统凭据库，未随源码导出。测试使用内存凭据存储。提交前运行 `scripts/repo_hygiene.py`、`scripts/check_secrets.py`，并检查实际暂存内容。忽略规则和扫描器不能替代人工检查，也不能删除已有 Git 历史。

官方参考：[GitHub Pages](https://docs.github.com/en/pages/getting-started-with-github-pages/what-is-github-pages)、[Actions Secrets](https://docs.github.com/en/actions/security-for-github-actions/security-guides/using-secrets-in-github-actions)、[GitHub Releases](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases)。
