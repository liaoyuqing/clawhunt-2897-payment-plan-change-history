# 回款计划变更留痕（订单 2897）

把回款计划（合同期次）接入企业通用变更历史：字段注册、按操作的写入点、合同级与单期次两个历史接口。

## 1. 依赖与环境

| 项 | 版本（实测） |
| --- | --- |
| Python | 3.11.9 |
| FastAPI | 0.115.6 |
| SQLAlchemy | 2.0.36 |
| Alembic | 1.14.0 |
| psycopg (v3) | 3.2.3 |
| pytest | 8.4.2 |
| PostgreSQL | 16.16（远程测试实例） |

版本原始输出见 `docs/checks/env.log`。数据库只通过环境变量 `CRM_DATABASE_URL` 注入，仓库与日志里没有任何口令。

```bash
python -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 数据库连接（示例值，实际值由部署环境给出）
export CRM_DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:<port>/<db>'

# 独占库时直接跑；共享库（public 里已有别的项目 alembic_version）时加 CRM_DB_SCHEMA
# 让本模块的迁移历史落在自己的 schema 里，避免解析到别人的 revision
export CRM_DB_SCHEMA=crm_payment          # 可选，默认 public
python -m alembic upgrade head
uvicorn app.main:app --reload
```

可选环境变量：`CRM_DB_SCHEMA`（迁移落在哪个 schema，留空即 public）、`CRM_OBJECT_TYPE`（默认 `crm_payment_plan`）、`CRM_HISTORY_DEFAULT_LIMIT`（50）、`CRM_HISTORY_MAX_LIMIT`（200）、`CRM_DB_ECHO`。

## 2. 数据模型

| 表 | 说明 |
| --- | --- |
| `crm_payment_plan` | 合同期次。含 `installment_no / due_date / amount_due_fen / amount_received_fen / status / invoice_status / invoice_no / invoice_date / remark / merged_into_id`，金额全部整数分 |
| `crm_payment_receipt` | 到账流水。`amount_fen`、`receipt_no`（org 内唯一）、`received_on` |
| `crm_change_log` | 通用变更历史。`object_type / object_id / action / before / after / actor / reason / operation_id`，`seq` 为自增序号，用于游标与倒序 |

三张表都带 `id(UUID) / org_id / site_id / created_at / created_by / updated_at / deleted_at`（`crm_change_log` 无 `updated_at/deleted_at`，历史行不可变）。

## 3. 与其他工单的对接点

| 依赖工单 | 本仓库的处理 | 合入后要改的地方 |
| --- | --- | --- |
| 企业变更历史（`crm_change_log` + `record_change`） | `app/change_log.py` 按需求给定的签名写了桩，物理表结构一致 | `app/services.py` 的 `_recorder()` 改为返回共享实现即可，业务调用点不变 |
| S2-IAM（身份、角色、数据范围） | `app/deps.py` 的 `get_actor()` 从请求头取身份与权限码，`Actor` 是稳定边界 | 替换 `get_actor()` 函数体，路由与 `require_read/require_write` 不动 |

权限码：读 `crm.payment.read`，写 `crm.payment.write`。

## 4. 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/crm/payment-plans/tracking-config` | 字段注册块（10 个跟踪字段 + 类型 + 金额单位 fen） |
| POST | `/api/crm/payment-plans` | 新建期次 |
| PATCH | `/api/crm/payment-plans/{id}` | 局部更新，只记录真正变化的字段 |
| POST | `/api/crm/payment-plans/{id}/receipts` | 登记到账 → 一条 `event/receipt` |
| POST | `/api/crm/payment-plans/{id}/write-off` | 核销（原因必填）→ 一条 `event/write_off` |
| POST | `/api/crm/payment-plans/{id}/invoice?phase=apply\|issue\|reverse` | 开票三态 → `invoice_apply / invoice_issue / invoice_red_reverse` |
| POST | `/api/crm/payment-plans/{id}/split` | 拆分，全部相关记录共用一个 `operation_id` |
| POST | `/api/crm/payment-plans/{id}/merge` | 合并，源期次软删除并写 `merged_into_id`，同 `operation_id` |
| GET | `/api/crm/contracts/{contract_id}/payment-plans/history` | 合同级汇总（含已合并、已软删除），倒序 + 游标分页 |
| GET | `/api/crm/payment-plans/{id}/history` | 单期次（已合并的行照样可读） |

历史接口参数：`limit`（默认 50，最大 200）、`cursor`、`action`、`reason`。

## 5. 逐条测试与预期输出

```bash
export CRM_DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:<port>/<db>'
python -m pytest -v
```

预期：`27 passed`，退出码 0（实测见 `docs/checks/pytest.log`）。测试自己建一个临时 schema 跑 Alembic，结束后 DROP，不污染现有数据。

| 文件 | 条数 | 覆盖 |
| --- | --- | --- |
| `tests/test_receipts.py` | 4 | 两笔到账 → 两条 receipt 记录、金额与流水一致、流水号去重、金额必须为正 |
| `tests/test_split.py` | 6 | 拆分共用 `operation_id`、重新编号也记在同一次操作、两次拆分不同 id、金额合计校验、原期次到账历史保留、合并共用 id |
| `tests/test_contract_history.py` | 7 | 合同级含已合并期次、倒序与游标分页、action/reason 过滤、limit 上限 200 与默认 50、非法游标 |
| `tests/test_operations.py` | 10 | 核销原因留存、开票三态、权限码、401/403、跨 org 隔离、字段注册、局部更新只记变化字段、显式 null 清空字段并留痕 |

## 6. 其他自检脚本

| 命令 | 作用 | 预期 |
| --- | --- | --- |
| `python tools/verify_requirements.py` | 用真实库跑三条验收标准，输出 AC 对照表 | `rows=18 mismatches=0`，退出 0 |
| `python tools/self_check.py` | 字段注册、`record_change` 签名、路由与权限码、整数分等 12 项结构自检 + 3 项反向对照 | `checks=15 passed=15 failed=0` |
| `python tools/migration_roundtrip.py` | `upgrade head` → `downgrade base` → `upgrade head` | 三步 exit 0，表清单一致 |
| `python tools/live_smoke.py` | 起真实 uvicorn 进程，用 httpx 走 TCP 打接口 | `FAILURES=0` |
| `python tools/env_report.py` | 打印 Python/依赖/PG 版本（不打印口令） | 见 `docs/checks/env.log` |

## 7. 证据目录

`docs/checks/` 下全部是真实执行输出：`pytest.log`、`verify-requirements.log`、`ac-states.log`（18 行 AC × 期望 × 实测）、`ac1-receipts.log`、`ac2-split.log`、`ac3-merged.log`、`self-check.log` / `self-check.json`、`migration-roundtrip.log`、`live-http.log`、`env.log`。

`docs/ac-validation-guide.md` 写明每条 AC 的复跑办法与预期值。

## 8. 不使用境外第三方 SDK

依赖只有 FastAPI / SQLAlchemy / Alembic / psycopg / pydantic / pytest / httpx / uvicorn，无一向外发送数据。