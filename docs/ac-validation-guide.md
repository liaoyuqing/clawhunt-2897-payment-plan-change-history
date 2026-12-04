# 验收复跑指南

三条验收标准都在真实 PostgreSQL 16.16 上跑过。下面给出复跑命令、预期值与对应证据文件。

## 0. 准备

```bash
pip install -r requirements.txt
export CRM_DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:<port>/<db>'
python -m alembic upgrade head   # 或者交给 pytest 自建临时 schema
```

`tools/verify_requirements.py` 每个用例自建 `v2897_*` schema、跑 Alembic、用完 DROP，可重复执行。

## AC1 登记 2 笔到账后该期次有 2 条 reason=receipt 的历史，金额与到账流水一致

- 入口：`POST /api/crm/payment-plans/{id}/receipts`，请求头带 `X-Org-Id` 与 `X-Permissions: crm.payment.read,crm.payment.write`。
- 操作：同一期次先登记 500000 分（RC-2026-0001），再登记 300000 分（RC-2026-0002）。
- 预期：`GET /api/crm/payment-plans/{id}/history?reason=receipt` 返回 2 条，`action=event`、`reason=receipt`，`amount_received_fen` 的 old→new 依次是 0→500000、500000→800000，两条各自带 `receipt_id` 与 `receipt_amount_fen`，后者等于落库的 `crm_payment_receipt.amount_fen`。
- 实测：2 条 / `event,event` / `500000->800000,0->500000` / 金额 `500000,300000` / 2 个不同 `receipt_id`。
- 命令与证据：`python tools/verify_requirements.py`；`docs/checks/ac1-receipts.log`、`docs/checks/ac-states.log` 的 AC1 五行；`tests/test_receipts.py` 4 个用例。

## AC2 一次拆分涉及的全部历史记录共用同一 operation_id

- 入口：`POST /api/crm/payment-plans/{id}/split`，body `parts=[400000, 500000]`，被拆期次原金额 900000 分，合同内还有第 3 期。
- 操作：拆分后按 `operation_id` 在合同级历史里筛选。
- 预期：3 条记录（原期次改为 `event/split`、新增期次 `create/split`、被挤到后面的期次因 `installment_no` 3→4 也记一条 `event/split`）共用同一个 `operation_id`；拆分后合同下共 4 期，编号连续。
- 实测：3 条、1 个不同 `operation_id`、3 个不同期次、`installment_no` 3→4、拆分后 4 期。
- 命令与证据：`python tools/verify_requirements.py`；`docs/checks/ac2-split.log`、`docs/checks/ac-states.log` 的 AC2 六行；`tests/test_split.py` 6 个用例。

## AC3 合同级汇总包含已被合并期次的历史

- 入口：`GET /api/crm/contracts/{contract_id}/payment-plans/history`。
- 操作：期次 2（已有 1 笔到账）合并进期次 1，然后读合同级历史。
- 预期：期次 2 已被软删除且 `merged_into_id` 指向期次 1，但它的历史行仍出现在合同级结果里（本场景 3 条：create、receipt、merge），`installment_count=2`，整体按时间倒序；`GET /api/crm/payment-plans/{被合并id}/history` 仍返回 200。
- 实测：被合并期次在结果中 `true`、期次 2 个、该期次 3 条、`merged_into_id` 指向期次 1、倒序 `true`、单期次接口 200。
- 命令与证据：`python tools/verify_requirements.py`；`docs/checks/ac3-merged.log`、`docs/checks/ac-states.log` 的 AC3 六行；`tests/test_contract_history.py` 7 个用例。

## 补充：非 AC 但需求点名的行为

| 需求原文 | 实现 | 证据 |
| --- | --- | --- |
| 注册 10 个跟踪字段 | `app/tracking.py` 的 `TRACKED_FIELDS` + `/tracking-config` | `docs/checks/self-check.log` 第 1–2 行；`tests/test_operations.py` |
| `record_change(session, object_type, object_id, action, before, after, actor, reason=None, operation_id=None)` | `app/change_log.py`，参数逐一对齐 | `docs/checks/self-check.log` 第 3 行（AST 比对参数表） |
| 核销带操作人填写的原因 | `write_off` 必填校验，写进 `changes.write_off_reason` | `tests/test_operations.py::test_write_off_keeps_the_operator_reason` |
| 开票三态 | `invoice_apply / invoice_issue / invoice_red_reverse` | `tests/test_operations.py::test_invoice_phases_write_their_own_reasons` |
| 金额一律整数分 | 列类型 `BigInteger`，无浮点字段 | `docs/checks/self-check.log` 第 5 行 + `alembic/versions/` |
| limit 默认 50 / 最大 200 | `resolve_limit` | `tests/test_contract_history.py` 两个 limit 用例 |
| 权限码 `crm.payment.read` | `app/deps.py` | `tests/test_operations.py` 的 401/403 用例 |
