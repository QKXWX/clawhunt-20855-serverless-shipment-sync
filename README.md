# shipment_sync：物流回调幂等联调与轨迹分页对账（B5 · Serverless 函数 · 中等）

这是为 ClawHunt 基准题 20855 制作的原创、可离线复现的 Serverless 接口联调题。候选人需要在一个联调未完成的遗留 `shipment_sync` 工程上，补齐承运商回调验签、幂等去重、状态/时间规范化、orders 错误分类与释放重试，以及轨迹接口的全分页对账。

全部代码与数据均为原创合成，仅使用 Python 3.12 标准库（`unittest`、`hmac`、`hashlib`、`json`、`datetime`），无第三方依赖、无网络访问、无真实密钥或个人数据。仓库中的 `shipment-sync-demo-signing-secret` 是公开的演示/测试密钥，**不得用于生产**。

## 目录结构

```text
.
├── README.md                  # 本文件
├── task.md                    # 给候选人的完整中文任务契约
├── VERIFICATION.md            # 环境、覆盖范围与真实验证记录
├── SOURCES.md                 # 原创性与参考标准说明
├── LICENSE                    # MIT（Copyright (c) 2026 QKXWX）
├── .gitignore
├── scripts/
│   └── verify_all.py          # 一键复核四项预期退出码
├── workspace/                 # 初始工程：遗留实现 + 演示 + 7 项基础测试
│   ├── README.md
│   ├── run_demo.py
│   ├── examples/              # 带演示签名的示例批次与 reconcile 入参
│   ├── shipment_sync/         # handler / store / orders / carrier / config
│   └── tests/test_basic.py
├── solution/                  # 多模块参考实现（26/26 通过）
│   ├── README.md
│   └── shipment_sync/         # handler / service / signing / timeutil / config
├── verifier/                  # 独立验收（不导入目标内部模块）
│   ├── README.md
│   ├── run.py                 # 通过 SHIPMENT_SYNC_TARGET_ROOT 在子进程跑 unittest
│   ├── support.py             # VerifierStore / FakeOrders / FakeCarrier / oracle
│   ├── test_verifier.py       # 26 项验收测试
│   └── alt_solution/          # 单文件服务类替代实现（26/26 通过）
└── verification/              # 五项命令的真实 stdout+stderr、退出码与摘要
```

## 快速开始

在仓库根目录（PowerShell，先启用 UTF-8；`python` 指任意 Python 3.12 解释器）：

```powershell
$env:PYTHONUTF8='1'

# 1) 初始工程基础测试：7 项通过，退出码 0
python -m unittest discover -s workspace/tests -t workspace -v

# 2) 初始工程跑独立验收：应失败，退出码 1（目标是补齐联调，不是修导入）
python verifier/run.py --target workspace

# 3) 参考实现跑验收：26 项通过，退出码 0
python verifier/run.py --target solution

# 4) 结构不同的单文件替代实现跑验收：26 项通过，退出码 0
python verifier/run.py --target verifier/alt_solution

# 5) 一键复核四项预期结果：退出码 0，四项 PASS
python scripts/verify_all.py

# 离线演示初始工程（内存替身 + 演示密钥）
python workspace/run_demo.py
```

`verifier/run.py` 会把目标目录写入 `SHIPMENT_SYNC_TARGET_ROOT`，在独立子进程中只导入目标的 `shipment_sync.handler` 公开入口；`verifier/support.py` 内置独立的 `VerifierStore`、`FakeOrders`、`FakeCarrier` 与 `HandlerOracle`，不依赖 `solution/` 内部模块。

## 初始工程（workspace）的已知缺口

`workspace/shipment_sync/handler.py` 保留了能跑通基础测试的遗留行为：

- 不验签，签名缺失/错误/篡改都会被放行；
- 不调用 store，同批次与跨调用的 `provider_event_id` 重复都会被再次写入；
- 状态只识别 `in_transit`、`delivered`，`out_for_delivery`、`exception` 被当作未知状态；
- `occurred_at` 原样传给 orders，不做 UTC 规范化；
- orders 的 409、429、5xx、4xx、畸形响应、异常没有分类，也没有占用释放；
- 坏 JSON 或 orders 异常会中断整批；
- `reconcile` 只读取第一页，不检查 token 循环与畸形页。

这些缺口正是 `verifier` 在初始工程上失败的原因；完整目标契约见 [task.md](task.md)。

## 契约要点

- **签名**：HMAC-SHA256 十六进制，覆盖六个字段的原始值，按 `event_id\nprovider_event_id\ntracking_no\ncarrier_code\nstatus\noccurred_at` 连接；不 trim、不转大小写、不先转 UTC。签名须为 64 位十六进制（大小写均可）。
- **处理顺序**：body 解析 → 六字段非空字符串校验 → 验签 → 状态规范化 → 时间规范化 → `store.claim_provider_event` → `orders.update_shipping`。校验/验签/规范化失败不占用事件、不调用 orders。
- **状态**：`status.strip().lower()` 后必须为 `in_transit`、`out_for_delivery`、`delivered`、`exception` 之一，否则永久失败 `unknown_status`。
- **时间**：带时区 ISO-8601 → UTC `YYYY-MM-DDTHH:MM:SSZ`，小数秒截断；naive、仅日期、非法时间 → 永久失败 `invalid_occurred_at`。
- **幂等**：同一/跨调用重复的 `provider_event_id` 计入 `duplicates` 且不调用 orders；orders 成功与 409 保留占用；任何 orders 失败（含异常）都释放占用，之后可重试。
- **orders 分类**：409 → `already_exists` 成功；429 → `orders_rate_limited`；5xx → `orders_server_error`；其他 4xx → 永久 `orders_rejected`；2xx 需 `ok is True` 且 `entry_id` 非空白，否则 `orders_malformed_response` / `orders_missing_entry_id`；异常 → `orders_transport_error`；其余畸形 → `orders_malformed_response`。
- **输出**：`processed`、`delivered`、`duplicates`、`failed`、`retryable`、`already_exists`、`batchItemFailures`、`permanentItemFailures`。失败条目为 `{"itemIdentifier", "error", "provider_event_id"}`；`failed = retryable + len(permanentItemFailures)`，`retryable = len(batchItemFailures)`。
- **默认值**：`signing_secret` 缺失/`None` → 公开演示密钥；显式非法（非字符串或空串）→ 每条 `invalid_signing_secret`；`orders` 缺失/`None` → 每条 `orders_unavailable`；`store` 缺失/`None` → 进程内默认占用表；`handler(event, None)` 时非空批次会以 `orders_unavailable` 永久失败，空批次返回全零。
- **reconcile**：`tracking_no` 非空字符串；`page_size` 省略默认 50，显式时必须为 1–100 的整数（布尔不算）；跟随 `next_page_token` 读完全部分页；页必须含 `items`（list）与 `next_page_token`（`None` 或非空字符串）；条目须为 dict 且 `status` 非空字符串，按 `strip().lower()` 计数（不限回调四状态）；token 循环、畸形页/条目、非法输入/上下文抛 `ValueError`；carrier 异常原样传播。输出 `{"pages", "count", "status_counts", "tracking_no"}`。

更完整的逐条规则、失败码表与验收标准见 [task.md](task.md)。

## 验证结果

本仓库制作时真实运行的结果（完整 stdout+stderr 见 [verification/](verification/)，环境与覆盖范围见 [VERIFICATION.md](VERIFICATION.md)）：

| 命令 | 期望退出码 | 测试数 | 结果 |
| --- | --- | --- | --- |
| `python -m unittest discover -s workspace/tests -t workspace -v` | 0 | 7 | 通过 |
| `python verifier/run.py --target workspace` | 1 | 26 | 失败（22 failures + 6 errors，均为遗留缺口，无 ImportError） |
| `python verifier/run.py --target solution` | 0 | 26 | 全部通过 |
| `python verifier/run.py --target verifier/alt_solution` | 0 | 26 | 全部通过 |
| `python scripts/verify_all.py` | 0 | — | 四项 PASS |

## 环境

- Windows 11 x64，Python 3.12.14（`C:\Users\legen\.clawhunt\venv\Scripts\python.exe`）
- 仅 Python 标准库；零第三方依赖；完全离线
- 随机测试使用固定种子 `random.Random(20855)`，结果可复现

## 许可与来源

- 许可：MIT，见 [LICENSE](LICENSE)（Copyright (c) 2026 QKXWX）。
- 来源：全部题目、代码、测试与数据为原创合成；未复制第三方代码或数据，未使用真实凭据/个人信息。详见 [SOURCES.md](SOURCES.md)。
