# 非遗工坊传承平台

非遗传承人、大师和学员在工坊传承平台中管理谱系关系、技艺步骤与授徒考核，确保手工技艺按代际脉络完整传承。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 工坊名录 | `workshop` | 工坊 | 工坊名称、所属流派、创办年份 |
| 谱系脉络 | `lineage` | 谱系节点 | 师承关系、代际层数、入门年份 |
| 技艺步骤 | `technique` | 技艺条目 | 工序名称、使用工具、标准时长 |
| 授徒记录 | `apprentice` | 授徒档案 | 学员姓名、入门时间、所学技艺 |
| 作品收录 | `artifact` | 作品 | 作品名称、创作年份、所用技法 |
| 展览排期 | `exhibition` | 展项 | 展览名称、展期起止、参展作品 |
| 评级申报 | `review` | 申报材料 | 申报级别、技艺类别、推荐单位 |
| 传承经费 | `funding` | 经费记录 | 拨款来源、金额、用途说明 |
| 培训课程 | `training` | 课程 | 课程名称、授课师傅、学时安排 |
| 考核评估 | `assessment` | 考核记录 | 考核项目、参评学员、评分结果 |
| 媒体报道 | `media` | 报道记录 | 媒体名称、报道标题、发布时间 |
| 档案归档 | `archive` | 档案 | 档案分类、存放位置、密级标识 |
| 交流访问 | `exchange` | 交流记录 | 来访单位、交流主题、接待日期 |
| 技艺对比 | `comparison` | 对比记录 | 对比对象、差异要点、参考流派 |
| 原料采购 | `material` | 采购记录 | 原料名称、产地来源、采购数量 |
| 工具养护 | `tool_maintenance` | 养护记录 | 工具名称、养护方式、养护周期 |
| 成果发布 | `publish` | 发布记录 | 成果类型、发布平台、发布日期 |
| 社区推广 | `community` | 推广活动 | 活动名称、受众群体、举办日期 |

## 巡展物流（批量交件与车次回执）

展览排期的批量出库独立于上述 18 个业务模块，存放在 `logistics_records` 表，
由「巡展工作台」（`/logistics`）统一办理，不进入 `/api/{module}` 通用资源路由。

- 后端领域逻辑：`backend/app/services/shipping.py`；薄路由：`backend/app/routers/shipping.py`
- 前端入口：`frontend/src/views/LogisticsView.vue`，接口封装 `frontend/src/api/logistics.ts`
- 主要接口（前缀 `/api/logistics`）：
  - `POST /shipments/batch-outbound`：多选已排定作品，一次提交封箱清单（批次出库回执）
  - `POST /shipments/{id}/inspect|load|receipt-late|deliver|return`：验件、装车取车次回执、回执迟到、逐件交付、接收返库
  - `POST /shipments/{id}/resend`：清单回执超时后再送一次（补发生成新封箱单号/到站）
  - `POST /pickups`：用其他车次空柜提领待装作品
  - `POST /trips/{id}/depart`、`GET /overview`、`GET /loading-list`

领域不变量（只在 `ShippingService` 内改状态）：

1. 未验件藏品只能落在候装柜，不得移到已出库（装车前强制验件闸门）。
2. 一件藏品在还回库房前只能落在一张实际装车回执上；返库释放该锁并保留 `last_trip_receipt` 审计号。
3. 补发给下一班车的待装作品不带走已装车件的封箱记录与原到站，生成全新封箱单号与到站。
4. 原柜未释放前，空柜提领请求不能装车，须等原柜释放。
5. 清单回执超时可再送一次；同一藏品最终只随一辆车、一张实际装车回执离场。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
