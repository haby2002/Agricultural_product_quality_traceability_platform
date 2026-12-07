# 农产品质量追溯系统服务器部署

适用于安装了 Docker Engine 和 Docker Compose v2 的 Linux 服务器。构建时需要访问 Docker 镜像仓库和 Python 软件包仓库。使用 OpenRouter 查询时，服务器还需能访问 OpenRouter API。

## 上传与启动

将 produce-trace-server.zip 上传到服务器后执行：

~~~sh
unzip produce-trace-server.zip
cd produce-trace-server
bash deploy.sh
~~~

首次运行会在服务器生成 .env 和独立的 MySQL 密码，构建 Flask 应用镜像，导入随包提供的模拟数据。默认网页地址是服务器本机的 http://127.0.0.1:8080/。

### 从自己的电脑访问

在自己的电脑上执行下列命令，将 user 和 server-address 换为服务器的 SSH 用户名及地址，然后用浏览器打开 http://127.0.0.1:8080/。如本机 8080 已占用，可以改命令中第一个 8080 及浏览器地址。

~~~sh
ssh -N -L 8080:127.0.0.1:8080 user@server-address
~~~

如果服务器已有反向代理，可将站点代理到 http://127.0.0.1:8080，保留原 Host 请求头，并在 .env 的 APP_TRUSTED_HOSTS 中加入访问域名，现有值用逗号保留。反向代理的读取超时应至少为 70 秒。应用的角色选择用于教学模拟，共享给班级时应在反向代理上设置访问认证。

### 启用自然语言查询

在服务器的 .env 中填写 OPENROUTER_API_KEY，再执行：

~~~sh
docker compose up -d --wait
~~~

默认选择 openrouter/free。可从网页右上角「模型连接」测试。也可以在该页面临时配置密钥，当应用进程重启后，页面填入的临时密钥会丢失。服务器的 .env 会在服务重建时加载。批次台账在没有模型密钥时也可访问。

## 案例二 · 批次记录关联

打开左侧「批次关联」。可按来源、供应商或关联状态筛选，点击来源 ID 查看报告段落和候选规则对照。可勾选有唯一精确匹配的来源批量确认。待核项可保存人工参照，有独立的批次凭证时可填写已核验的内部批次 ID 和依据。导出结果按来源 ID 计数，包含候选、待核原因、人工参照和出处。

数据从共用工作簿的「来源清单」「报告原文」导入 MySQL 的 lab_case2 库。确认关联时保留原检验确认状态，结果独立保存。已运行旧版的项目通过本版启动脚本补建案例二数据表。

## 案例四 · 报告语义检索

新版 bash deploy.sh 启动内部 PostgreSQL/pgvector 服务，语义查询使用 BGE-M3。要启用案例四，可在服务器执行：

~~~sh
docker compose --profile semantic up -d ollama
docker compose exec ollama ollama pull bge-m3
docker compose exec app python build_case4_index.py
~~~

索引构建完成后，刷新页面并打开「报告检索」。若服务器已运行 Ollama，可在 .env 中配置应用容器能访问的 OLLAMA_BASE_URL，再运行 docker compose up -d --wait 并构建索引。默认模型标签是 bge-m3:latest。向量库保存在 vector-data 命名卷，Ollama 模型保存在 ollama-data 命名卷。案例四实测命令为 docker compose exec app python verify_case4.py。

## 数据与运维

- MySQL 基础库为 lab_snapshot，包含供应商、批次和核验记录。网页通过角色视图和只读账号访问。应用连接 Compose 内部的 mysql:3306。
- 数据保存在 MySQL 命名卷。正常重启或执行 docker compose down 后可以继续使用同一卷。请保留服务器 .env 中的数据库密码。已初始化的数据库不会根据 .env 自动变更密码。
- 检查运行状态用 docker compose ps，查看应用日志用 docker compose logs -f app，执行回归检查用 docker compose exec app python verify_demo.py。回归检查包含本地数据库用例和模拟模型响应。
- 服务健康接口为 http://127.0.0.1:8080/healthz，检查应用及数据库读取。模型 API 可在网页中单独验证。
- 需要查看基础库时，在本目录运行 docker compose exec mysql mysql -uroot -p lab_snapshot，按提示输入服务器 .env 中的 MYSQL_ROOT_PASSWORD。
