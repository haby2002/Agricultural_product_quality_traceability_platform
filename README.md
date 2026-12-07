# 农产品质量追溯系统

本地 Flask + MySQL 应用，默认使用 OpenRouter Free 将自然语言问题转成候选 SQL。查询采用用户当前角色的数据库只读视图。查询结果可打开批次详情，浏览同批次的已确认检验记录。

## Windows 本地运行

Windows 本地启动脚本使用 **[http://127.0.0.1:5050](http://127.0.0.1:5050)**。Linux 服务器部署包默认使用 **8080**。

| 服务 | Windows 本地端口 |
| --- | --- |
| 网页（Flask） | 127.0.0.1:5050 |
| MySQL（Docker 容器） | 127.0.0.1:33306 |
| PostgreSQL / pgvector（Docker 容器） | 127.0.0.1:35432 |

1. 打开 Docker Desktop，等 Docker 引擎启动。电脑需要能在 PowerShell 中运行 `python`。
2. 打开 PowerShell，执行下面的命令。

~~~powershell
Set-Location -LiteralPath 'D:\Agricultral work'
.\start.ps1
~~~

3. 终端出现 `Running on http://127.0.0.1:5050` 后，打开 [本地页面](http://127.0.0.1:5050)。

首次启动会建立 Python 虚拟环境、安装依赖、创建本地 `.env`（如尚不存在），并在新建的 MySQL 容器中导入模拟数据。基础数据位于 `lab_snapshot` 库。

### 验证和停止

先打开「批次台账」确认数据可读取。要试用自然语言查询，可使用搜索框下方的样例。需要配置模型密钥时，打开右上角「模型连接」。

在启动 Flask 的 PowerShell 窗口按 `Ctrl+C` 停止网页服务。如需同时停掉 MySQL，在项目目录执行：

~~~powershell
docker compose stop
~~~

数据库数据保存在 Docker 命名卷中，下次运行 `.\start.ps1` 会继续使用该卷。

若终端提示无法连接 Docker API，先确认 Docker Desktop 的引擎已启动，再重跑脚本。可用 `docker compose ps` 检查 MySQL 容器的状态。

## Linux 服务器部署

服务器交付包位于 dist/produce-trace-server.zip，详见 [服务器部署说明](deploy/SERVER-DEPLOY.md)。可执行 ./.venv/Scripts/python.exe deploy/package.py 重新生成。

## 连接模型

在右上角选择「模型连接」，切换查询模型并点击「测试并连接」。页面输入的接口密钥保留在当前 Flask 进程。长期配置可写入本机 .env，修改后重启。

- **OpenRouter Free** 使用模型路由 `openrouter/free`，长期配置项为 `OPENROUTER_API_KEY`。系统同时记录请求路由和实际生成 SQL 的模型。[OpenRouter 免费路由](https://openrouter.ai/openrouter/free)
- **Spark Lite** 使用模型标识 `lite`，Base URL 为 `https://spark-api-open.xf-yun.com/v1`。在讯飞控制台开通 Spark Lite 后，使用该应用的 HTTP 服务接口 APIPassword，长期配置项为 `SPARK_API_KEY`。[讯飞 HTTP 接口文档](https://www.xfyun.cn/doc/spark/HTTP%E8%B0%83%E7%94%A8%E6%96%87%E6%A1%A3.html)
- **GLM-4.6V-Flash** 使用智谱开放平台 API，长期配置项为 `ZHIPU_API_KEY`。[智谱模型文档](https://docs.bigmodel.cn/cn/guide/models/free/glm-4.6v-flash)

默认查询路由为 OpenRouter Free。可用 `QUERY_MODEL_PROVIDER=glm` 或 `QUERY_MODEL_PROVIDER=spark` 更改启动时的默认选项。接口收到当前问题、表结构和业务规则。数据库凭据留在本机。

## 查询与回查

- **智能查询**支持直接提问、审查和修改生成的 SQL、只读执行、查看结果及导出原稿与执行记录。
- **批次台账**直接读取 MySQL，可用供应商和关键词筛选，点开批次 ID 查看该批次的检验历史。台账可在未配置模型时使用。
- **扩展功能**列出批次关联入口，以及报告语义检索入口，以及待完成的报告抽取和可核验问答。

首页角色选择用于单机教学模拟。A 组核验员可看 S01，课程审核员可看 S01 至 S02，扩展教学审核员可看 S03 至 S20，访客无读取权限。每个角色对应一个数据库只读账号及专有受限视图。

## 案例二 · 批次记录关联

打开左侧「批次关联」。可按来源、供应商或关联状态筛选，点击来源 ID 查看报告段落和候选规则对照。可勾选有唯一精确匹配的来源批量确认。待核项可保存人工参照，有独立的批次凭证时可填写已核验的内部批次 ID 和依据。导出结果按来源 ID 计数，包含候选、待核原因、人工参照和出处。

数据从共用工作簿的「来源清单」「报告原文」导入 MySQL 的 lab_case2 库。确认关联时保留原检验确认状态，结果独立保存。已运行旧版的项目通过本版启动脚本补建案例二数据表。

## 案例四 · 报告语义检索

启动本地系统并保持 Ollama 运行。在项目目录另开 PowerShell，首次构建段落索引：

~~~powershell
ollama pull bge-m3
.\.venv\Scripts\python.exe .\build_case4_index.py
~~~

打开「报告检索」，可限制内部批次、日期、检验阶段和确认状态。结束日期不含当天。页面返回 Top-5 原文及报告、段落和批次出处。「课堂对照设置」额外运行关键词、纯向量两组对照，可标注相关性并导出结果和耗时。相似度分数只表示文本接近程度。

MySQL 提供角色可见的批次范围，PostgreSQL 的 trace_vectors 库保存结构化段落元数据及 BGE-M3 向量。索引按工作簿段落、语料哈希和 Ollama 模型摘要区分，重跑同版本构建脚本可接续未完成的批次。索引构建完成后，可运行 ./.venv/Scripts/python.exe verify_case4.py 实测 T05、T14、日期边界和权限。

## 数据与验收

业务数据来自 shared-lab-expanded.xlsx 的「供应商」「批次」「核验记录」，包含 20 家供应商、366 个批次和 1091 条检验记录。data/version.txt 记录源工作簿指纹。应用仅通过角色视图读取属于该角色且已确认关联的检验记录。

运行下列命令可以复核公开用例、角色权限、台账和模型请求格式。公开用例及验收结果存放在项目测试文件中。

~~~powershell
.\.venv\Scripts\python.exe .\verify_demo.py
~~~

acceptance-report.json 保存最近一次运行记录。模型测试使用模拟响应，实际连通情况以页面的「测试并连接」为准。
