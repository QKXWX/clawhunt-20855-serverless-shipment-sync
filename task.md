# shipment_sync：物流回调幂等联调与轨迹分页对账

## 背景

`shipment_sync` 是一个 Serverless 物流同步函数，负责两件事：

1. **回调批次处理** `handler(event, context=None)`：消费 SQS 风格的承运商物流状态回调批次，验签、规范化字段、按 `provider_event_id` 幂等去重，再调用内部 `orders` 服务写入物流轨迹。
2. **轨迹分页对账** `reconcile(event, context=None)`：按 `tracking_no` 读取承运商轨迹接口的全部分页，汇总页数、条目数与各状态数量。

`workspace/` 中是一份联调未完成的遗留实现：不验签、不去重、只认识部分状态、时间原样透传、orders 错误不分类、单条坏记录会中断整批、`reconcile` 只取第一页。你的任务是在**保留已有可用行为与公开入口**的前提下，把它补齐到本文档定义的契约。

- 包名：`shipment_sync`
- 入口：`shipment_sync.handler.handler(event, context=None)` 与 `shipment_sync.handler.reconcile(event, context=None)`
- 运行环境：Python 3.12，仅标准库，零第三方依赖，完全离线

## 公开入口与文件

```python
from shipment_sync.handler import handler, reconcile
```

- `handler(event, context=None) -> dict`：处理一个回调批次，返回结果摘要与失败列表。
- `reconcile(event, context=None) -> dict`：读取全部轨迹分页并返回汇总。
- `workspace/shipment_sync/store.py`、`orders.py`、`carrier.py` 是离线演示用的内存替身，可修改或扩展，但不得破坏上述入口与基础测试。
- `workspace/tests/test_basic.py` 中的 7 项基础测试必须继续通过；`verifier/` 是独立验收，不要修改它来“通过”。

## context 协议与默认值

`context` 是普通对象（属性或 `SimpleNamespace` 均可），`handler` 与 `reconcile` 都允许 `context=None`。各属性含义如下。

| 属性 | 协议 | 缺失或 `None` 时的行为 |
| --- | --- | --- |
| `store` | `claim_provider_event(provider_event_id) -> bool`；`release_provider_event(provider_event_id) -> None` | 使用**进程内默认内存占用表**；该表在同一进程的多次调用之间共享（仅用于本地演示；生产应显式传入共享存储）。 |
| `orders` | `update_shipping(tracking_no, status, occurred_at, provider_event_id) -> dict` | 配置错误：批次内**每条记录**永久失败，错误码 `orders_unavailable`；不占用事件、不调用 orders。 |
| `carrier` | `list_tracks(tracking_no, page_size, page_token=None) -> {"items": [...], "next_page_token": str \| None}` | 仅 `reconcile` 使用。`context` 为 `None`、`carrier` 缺失/`None`、或缺少可调用的 `list_tracks` 时抛 `ValueError`。`handler` 不使用 `carrier`。 |
| `signing_secret` | 字符串，HMAC 密钥 | 缺失或 `None` 时使用公开的演示密钥 `"shipment-sync-demo-signing-secret"`（**仅 demo/test，禁止用于生产**）。显式传入非字符串或空字符串 `""` 时是配置错误：每条记录永久失败，错误码 `invalid_signing_secret`。 |

补充规则：

- 配置错误按“先 `signing_secret`，后 `orders`”的顺序检查；一旦命中，批次内每条记录产生一条永久失败条目，`provider_event_id` 填 `None`，不解析记录体、不占用事件、不调用 orders。
- `handler(event, None)` 等价于所有属性缺失：签名用默认密钥、store 用默认占用表、orders 缺失，因此非空批次中每条记录都会以 `orders_unavailable` 永久失败；空批次仍返回全零结果。
- `context.store` 显式传入时只通过上述两个方法交互，不假设其内部结构；`context.orders`、`context.carrier` 同理。

## 回调输入格式

`event` 为 SQS 风格批次：

```json
{
  "Records": [
    {"messageId": "msg-0001", "body": "{\"event_id\": \"...\", \"signature\": \"...\"}"}
  ]
}
```

- `Records` 缺失或为 `None`：按空批次处理。
- `Records` 不是 list：抛 `ValueError`。
- 每个 record 的 `body` 必须是 JSON 字符串，解析后必须是 JSON object；否则该条记录永久失败 `invalid_body`，不影响其他记录。
- `messageId` 用于失败条目的 `itemIdentifier`：为非空字符串时直接使用，否则回退为 `record-{index}`（`index` 从 0 开始）。

记录体（`body` 解析后的 object）字段：

| 字段 | 类型与要求 |
| --- | --- |
| `event_id` | 非空字符串（`strip()` 后非空） |
| `provider_event_id` | 非空字符串；幂等去重键 |
| `tracking_no` | 非空字符串；原样传给 orders |
| `carrier_code` | 非空字符串 |
| `status` | 非空字符串；规范化后必须属于允许集合 |
| `occurred_at` | 非空字符串；带时区的 ISO-8601 日期时间 |
| `signature` | 64 位十六进制字符串（大小写均可） |

“非空字符串”指 `isinstance(value, str)` 且 `value.strip()` 非空。校验**不去除**字段原值：传给签名和 orders 的 `tracking_no`、`provider_event_id` 等保持 payload 中的原始字符串；只有 `status` 与 `occurred_at` 按下文规则规范化后传给 orders。

## 签名算法

- 待签名串：把六个字段的**原始值**按以下顺序用单个换行符 `\n` 连接（末尾不加换行）：

  ```text
  event_id
  provider_event_id
  tracking_no
  carrier_code
  status
  occurred_at
  ```

- 算法：`HMAC-SHA256(key=signing_secret.encode("utf-8"), msg=待签名串.encode("utf-8"))`，结果输出为十六进制字符串。
- 签名覆盖的是 payload 中的原始值：**不要** trim、不要转换大小写、不要把 `status` 或 `occurred_at` 规范化后再签名。
- `signature` 必须是 64 位十六进制字符串；校验时接受大小写十六进制（统一转小写后做常量时间比较）。缺失、非字符串、长度或字符不合法、摘要不匹配，均永久失败 `invalid_signature`。
- 示例（演示密钥 `shipment-sync-demo-signing-secret`，与 `workspace/examples/callback_batch.json` 第一条记录一致）：

  ```text
  evt-demo-0001
  pe-demo-0001
  SF1000000001
  SF
  delivered
  2026-01-16T10:15:00+08:00
  ```

  对应签名为：

  ```text
  fe995eea80ca5bf9a21b38b24feffa01d27d5a9299ef3603ef863365d59acb91
  ```

## 处理顺序、状态与时间规范化

对批次中的每条记录按以下顺序处理。**任何单条记录的失败都不得中断整批**；失败条目按输入顺序追加到对应失败列表。

1. **解析 body**：不是字符串、JSON 解析失败、或结果不是 object → 永久失败 `invalid_body`。
2. **字段结构校验**：六个字段中任一缺失、不是字符串、或 `strip()` 后为空 → 永久失败 `invalid_field`。
3. **验签** → 失败为永久失败 `invalid_signature`。
4. **状态规范化**：`status.strip().lower()`，必须属于：

   ```text
   in_transit
   out_for_delivery
   delivered
   exception
   ```

   否则永久失败 `unknown_status`。
5. **时间规范化**：`occurred_at` 必须是合法的、**带时区**的 ISO-8601 日期时间（`Z` 或 `±HH:MM` 等偏移均可；小数秒可有可无）。不带时区的 naive 时间、仅日期、非法日期/时间、任意其他字符串 → 永久失败 `invalid_occurred_at`。合法值转换为 UTC，**小数秒直接截断**（不四舍五入），输出格式固定为 `YYYY-MM-DDTHH:MM:SSZ`（UTC）。
6. **幂等占用**：调用 `store.claim_provider_event(provider_event_id)`。返回 `False` → 计入 `duplicates`，**不调用 orders**，不算失败；返回 `True` → 继续。
7. **调用 orders**：`orders.update_shipping(tracking_no, normalized_status, normalized_occurred_at, provider_event_id)`，四个参数按此顺序传入；`tracking_no` 为原始值。
8. **失败释放占用**：第 7 步得到可重试或永久失败（包括抛出异常）时，调用 `store.release_provider_event(provider_event_id)`，使该事件之后可以重试。成功（含 409）保留占用。
9. **计数与失败列表**：按下一节规则更新结果。

优先级与幂等细节：

- 校验、验签、状态/时间规范化都在占用之前；这些阶段失败的记录不会调用 `store.claim_provider_event` 或 `release_provider_event`，也不会调用 orders。
- 因此：字段结构错误优先于签名错误；签名错误优先于状态错误；状态错误优先于时间错误。
- 同一批次中相同 `provider_event_id` 的后续记录：若前一条仍占用（成功或 409），后续记录计入 `duplicates`；若前一条在 orders 阶段失败并已释放占用，后续记录会再次占用并尝试调用 orders，而不是记为重复。
- 跨调用使用同一个 store 时同理：已占用 → `duplicates`；此前失败已释放 → 可重新处理。
- 重复记录即便 payload 内容不同（如 status、tracking_no 不同），只要 `provider_event_id` 已占用就跳过。
- `event_id` 不参与去重；去重键只有 `provider_event_id`。

## orders 响应分类

`orders.update_shipping` 的响应分类如下（`status` 必须是整数；布尔值 `True/False` 不算整数）：

| orders 返回 / 行为 | 分类 | 错误码 | 占用 |
| --- | --- | --- | --- |
| `dict` 且 `status == 409`（无论 `ok` 取何值） | 成功（`already_exists`） | 无 | 保留 |
| `status` 为 200–299，`ok is True`，`entry_id` 为非空字符串（`strip()` 后非空） | 成功 | 无 | 保留 |
| `status` 为 200–299，但 `ok is not True` | 可重试 | `orders_malformed_response` | 释放 |
| `status` 为 200–299，`ok is True`，但 `entry_id` 缺失、非字符串或为空白 | 可重试 | `orders_missing_entry_id` | 释放 |
| `status == 429` | 可重试 | `orders_rate_limited` | 释放 |
| `status` 为 500–599 | 可重试 | `orders_server_error` | 释放 |
| `status` 为 400–499（409、429 除外） | 永久失败 | `orders_rejected` | 释放 |
| 非 `dict`、`status` 缺失/非整数/为布尔、1xx、3xx、其他数字 | 可重试 | `orders_malformed_response` | 释放 |
| `orders.update_shipping` 抛出异常 | 可重试 | `orders_transport_error` | 释放 |

- 只有 `status == 409` 且响应是 dict 时才算 `already_exists`；409 优先于 `ok` 与 4xx 分类。
- 2xx 成功必须同时满足 `ok is True` 与 `entry_id` 为非空白字符串；`entry_id` 仅做非空校验，原值不需要保存或返回。
- 可重试失败进入 `batchItemFailures`；永久失败进入 `permanentItemFailures`。两者都会释放 `provider_event_id` 占用。

## handler 输出契约

返回一个 dict，键集合固定如下：

| 键 | 含义 |
| --- | --- |
| `processed` | 成功写入 orders 的记录数：2xx 成功 + 409 `already_exists`。不含 duplicates 与失败。 |
| `delivered` | `processed` 中规范化状态为 `delivered` 的数量（包含 409 成功的 delivered 记录）。 |
| `duplicates` | 因 `provider_event_id` 已占用而跳过的记录数（同批次或跨调用）；这些记录不调用 orders。 |
| `failed` | 失败记录总数，等于 `retryable + len(permanentItemFailures)`。 |
| `retryable` | 可重试失败数，等于 `len(batchItemFailures)`。 |
| `already_exists` | orders 返回 409 并被视为成功的记录数（已计入 `processed`，若状态为 delivered 也计入 `delivered`）。 |
| `batchItemFailures` | 可重试失败条目列表，按输入记录顺序。 |
| `permanentItemFailures` | 永久失败条目列表，按输入记录顺序。 |

失败条目结构固定为：

```json
{"itemIdentifier": "<messageId 或 record-index>", "error": "<失败码>", "provider_event_id": "<原始值或 null>"}
```

- `itemIdentifier`：record 的 `messageId` 为非空字符串时用它，否则用 `record-{index}`。
- `provider_event_id`：记录体可解析为 object 且其中 `provider_event_id` 为非空字符串时填原值，否则为 `null`；配置错误（`invalid_signing_secret`、`orders_unavailable`）在解析记录体之前产生，恒为 `null`。
- 重复记录不出现在任何失败列表中。
- 空批次返回：

  ```json
  {"processed": 0, "delivered": 0, "duplicates": 0, "failed": 0, "retryable": 0,
   "already_exists": 0, "batchItemFailures": [], "permanentItemFailures": []}
  ```

必须始终成立的不变量：

```text
len(Records) == processed + duplicates + failed
failed == retryable + len(permanentItemFailures)
retryable == len(batchItemFailures)
```

## 失败码速查

| 失败码 | 类别 | 触发条件 |
| --- | --- | --- |
| `invalid_body` | 永久 | body 非字符串、JSON 解析失败、解析结果不是 object |
| `invalid_field` | 永久 | 六个字段缺失/非字符串/空白 |
| `invalid_signature` | 永久 | 签名缺失、非字符串、格式错误或不匹配 |
| `unknown_status` | 永久 | 规范化后的状态不在允许集合 |
| `invalid_occurred_at` | 永久 | 时间不是合法的带时区 ISO-8601 日期时间 |
| `invalid_signing_secret` | 永久（配置） | `context.signing_secret` 显式传入但不是非空字符串 |
| `orders_unavailable` | 永久（配置） | `context.orders` 缺失或为 `None` |
| `orders_rejected` | 永久 | orders 返回其他 4xx（409/429 除外） |
| `orders_rate_limited` | 可重试 | orders 返回 429 |
| `orders_server_error` | 可重试 | orders 返回 5xx |
| `orders_transport_error` | 可重试 | orders 调用抛异常 |
| `orders_malformed_response` | 可重试 | 响应畸形或无法分类 |
| `orders_missing_entry_id` | 可重试 | 2xx 且 `ok is True` 但 `entry_id` 缺失/非字符串/空白 |

## reconcile 契约

入参：

```json
{"tracking_no": "SF1000000001", "page_size": 2}
```

- `event` 必须是 dict，否则抛 `ValueError`。
- `tracking_no` 必须是非空字符串（`strip()` 后非空），否则抛 `ValueError`；原值传给 carrier，并在结果中原样返回。
- `page_size` 可省略，省略时默认 `50`；若显式提供，必须是整数（布尔值不算整数）且 `1 <= page_size <= 100`，否则抛 `ValueError`（显式 `null` 也非法）。
- `context` 为 `None`、`context.carrier` 缺失/`None`、或缺少可调用的 `list_tracks` → 抛 `ValueError`。
- `reconcile` 不验签，不使用 `store`、`orders`、`signing_secret`。

分页规则：

1. 首次调用 `carrier.list_tracks(tracking_no, page_size, page_token=None)`；之后每次把上一页的 `next_page_token` 作为 `page_token` 传入，直到 `next_page_token` 为 `None`。必须读完**所有**分页。
2. 每一页必须是 dict，且同时包含 `items`（list）与 `next_page_token`（`None` 或**非空字符串**）；缺键、类型不符、`next_page_token` 为空字符串/布尔/数字等 → 抛 `ValueError`。
3. `items` 中每一项必须是 dict，且 `status` 必须是非空字符串（`strip()` 后非空），否则抛 `ValueError`。状态按 `status.strip().lower()` 规范化后计数；**不限于**回调允许的四种状态（例如 `pending`、`returned` 也照常计数）。其他字段忽略。
4. token 循环检测：本次调用中，如果 carrier 返回的某个非 `None` 的 `next_page_token` 在之前已经返回过（包括自循环），必须抛 `ValueError`，不能无限翻页。例如 `None → "a" → "b" → "a"` 应在第三次响应后抛错；`None → "loop" → "loop"` 应在第二次响应后抛错。
5. carrier 抛出的异常必须**原样传播**（不要吞掉、不要改写成其他异常类型或消息）；上述校验失败统一抛 `ValueError`。
6. 输出（成功时）：

   ```json
   {
     "pages": 3,
     "count": 6,
     "status_counts": {"delivered": 2, "exception": 1, "in_transit": 2, "out_for_delivery": 1},
     "tracking_no": "SF1000000001"
   }
   ```

   - `pages`：实际读取的页数（即 `list_tracks` 成功调用次数）。
   - `count`：所有页 `items` 条目总数。
   - `status_counts`：规范化状态 → 条目数；只包含实际出现的状态；没有任何条目时为 `{}`。键顺序不敏感。
   - `tracking_no`：入参原值。
   - 抛错时不返回结果。

## 验收标准

在仓库根目录执行（PowerShell 先设置 `$env:PYTHONUTF8='1'`；下文 `python` 指 Python 3.12 解释器）：

1. 基础测试通过：

   ```powershell
   python -m unittest discover -s workspace/tests -t workspace -v
   ```

   期望退出码 `0`（7 项）。

2. 初始遗留工程运行独立 verifier 必须失败，且失败来自目标功能缺失而非导入错误：

   ```powershell
   python verifier/run.py --target workspace
   ```

   期望退出码 `1`。

3. 参考实现通过全部 verifier（26 项）：

   ```powershell
   python verifier/run.py --target solution
   ```

   期望退出码 `0`。

4. 结构不同的单文件替代实现通过全部 verifier：

   ```powershell
   python verifier/run.py --target verifier/alt_solution
   ```

   期望退出码 `0`。

5. 一键复核四项预期结果：

   ```powershell
   python scripts/verify_all.py
   ```

   期望退出码 `0`，四项均 `PASS`。

verifier 的 26 项测试覆盖：

- 空批次；四种状态的合法回调与字段映射（状态大小写/空白、时区偏移、小数秒截断、大写十六进制签名、显式自定义密钥）；
- 签名缺失、错误、非字符串、被篡改、长度/字符非法；签名优先于状态/时间错误；
- 坏 JSON、非 object、缺字段、空白字段、非字符串字段、未知状态、naive/垃圾/仅日期时间导致的**部分失败**与失败列表；
- 同批次与跨调用的 `provider_event_id` 幂等；失败后释放占用并可重试（可重试与永久失败两种）；
- orders 409 视为成功；429/5xx/传输异常/畸形响应/缺 `entry_id`/其他 4xx 的分类；混合批次的计数、顺序、失败列表与占用/释放调用；
- 默认演示密钥、非法密钥配置、缺失 orders、`context=None`、默认 store（缺失/`None`）；
- reconcile 单页与状态规范化、默认 page_size 与边界、非法输入与上下文、多页 token 跟随、token 循环、畸形页/畸形条目、carrier 异常传播；
- 固定种子 `random.Random(20855)` 的随机混合批次（两轮、含跨调用重复与重试）与随机分页数据，对照 verifier 内的独立 oracle。

## 须保留的原有功能

- `shipment_sync.handler.handler(event, context=None)` 与 `reconcile(event, context=None)` 的模块路径与调用方式不变。
- 空批次返回全零计数与空失败列表；返回 dict 的八个键及类型不变。
- 已支持的 `delivered`、`in_transit` 回调仍会调用 `orders.update_shipping(tracking_no, status, occurred_at, provider_event_id)`，参数顺序不变；成功时计入 `processed`，`delivered` 计入 `delivered`。
- `reconcile` 仍返回 `pages`、`count`、`status_counts`、`tracking_no` 四个键；单页轨迹的汇总能力保留。
- `workspace/tests/test_basic.py` 的 7 项基础测试必须继续通过；`workspace/run_demo.py` 与 `workspace/examples/` 应仍可离线运行。
- 演示用内存替身（`store.py`、`orders.py`、`carrier.py`）与 `config.py` 可调整实现细节，但不得引入网络或第三方依赖。

## 约束

- 仅使用 Python 3.12 标准库（`unittest`、`hmac`、`hashlib`、`json`、`datetime` 等）；不得安装或依赖任何第三方包；全程离线。
- 不写真实密钥、真实承运商凭据、真实订单或个人信息；仓库中的演示密钥 `shipment-sync-demo-signing-secret` 是公开的 demo/test 值。
- 不得通过修改 `verifier/`、`solution/` 或基础测试来规避验收；只需让 `workspace/` 满足契约。
- 行为必须确定：不要依赖当前时间、随机数、网络或睡眠；随机测试由 verifier 使用固定 seed 驱动。
- 单个坏记录、orders 异常、carrier 异常（reconcile 中按契约传播）等不得导致批次中其他记录被跳过；`handler` 的每条记录处理必须互相隔离。
- 时间处理不得依赖系统本地时区；统一转换为 UTC。
- 不要吞掉 `reconcile` 中 carrier 的异常；不要把 `ValueError` 之外的校验异常作为契约输出。

## 运行方式

在仓库根目录（PowerShell）：

```powershell
$env:PYTHONUTF8='1'
$py = 'C:\Users\legen\.clawhunt\venv\Scripts\python.exe'   # 任意 Python 3.12 均可

# 基础测试（初始工程与完成后的工程都应通过）
& $py -m unittest discover -s workspace/tests -t workspace -v

# 离线演示（使用公开演示密钥与内存替身）
& $py workspace/run_demo.py

# 验收
& $py verifier/run.py --target workspace              # 初始工程：退出码 1
& $py verifier/run.py --target solution               # 参考实现：退出码 0
& $py verifier/run.py --target verifier/alt_solution  # 替代实现：退出码 0
& $py scripts/verify_all.py                           # 四项预期结果：退出码 0
```

`workspace/examples/callback_batch.json` 是带有效演示签名的示例批次；修改其中任何字段后需按签名算法重新计算签名。仓库的 `README.md`、`VERIFICATION.md` 与 `verification/` 记录了制作时的真实验证结果。
