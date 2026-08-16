# Sealos 部署说明（DevBox 云端构建，不依赖本机 Docker Hub / GitHub）

本机访问不了 `github.com` / `registry-1.docker.io`，因此改为 **Sealos DevBox → Release → Deploy**。

## 已准备好的文件

- `entrypoint.sh`：启动 `0.0.0.0:8767`，首次把 `storage-seed` 拷到持久目录
- `Dockerfile`：本机镜像构建用（可选）
- `.sealos/template/index.yaml`：含 `/app/storage` 1Gi 持久卷

## 控制台步骤（约 10 分钟）

1. 打开已登录区域：https://usw-1.sealos.io （工作区 `ns-usapqq90`）
2. 打开 **DevBox** → 新建项目  
   - 运行时选 **Python**  
   - 名称可用：`accreditation-agent` 或 `accred-hongwei`
3. 把本地项目同步进 DevBox（任选）  
   - Cursor / VS Code Remote 连上 DevBox 后，把 `d:\datawhale\accreditation-agent` 拷进去  
   - 或在 DevBox 终端用 `scp`/`rz` 上传 zip 后解压
4. 在 DevBox 终端：

```bash
cd ~/accreditation-agent   # 按实际目录改
chmod +x entrypoint.sh
pip install -e . -i https://mirrors.aliyun.com/pypi/simple/
# 可选：复制一份 seed，方便 Release 后空盘恢复
mkdir -p storage-seed && cp -a storage/. storage-seed/ 2>/dev/null || true
bash entrypoint.sh
```

浏览器打开 DevBox 提供的 **8767** 预览，确认页面正常。

5. 确认根目录 `entrypoint.sh` 内容正确后，在 DevBox 详情 → **Releases** → 新建版本（如 `v1`）→ 等待镜像构建完成  
6. 点 **Deploy**  
   - 容器端口：**8767**  
   - 环境变量：`HOST=0.0.0.0` `PORT=8767`  
   - 存储：挂载持久卷到项目 `storage` 或 `/app/storage`（与 entrypoint 一致）  
   - 可选：`DEEPSEEK_API_KEY`  
7. 部署成功后复制公网 URL 发给别人即可

## 本机曾尝试过的用户名线索（非仓库账号）

| 来源 | 值 |
|------|-----|
| git user.name | `hongwei-2026` |
| Windows 用户 | `yuhon` |

这些**不是**已登录的 Docker Hub / GHCR 账号；本机也连不上 Docker Hub，所以不能替你推镜像。

## 若以后网络恢复

仍可用 GHCR / Docker Hub + `sealos-deploy` skill 一键更新；镜像用户名建议用 `hongwei-2026`（需你先在对应平台注册并登录）。
