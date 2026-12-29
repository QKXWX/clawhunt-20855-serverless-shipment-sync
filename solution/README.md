# solution

参考实现，按职责拆分为多个模块：

| 模块 | 职责 |
| --- | --- |
| `handler.py` | 对外入口 `handler(event, context=None)`、`reconcile(event, context=None)` |
| `service.py` | 批次处理、幂等占用与释放、orders 响应分类、分页与 token 循环检测、默认上下文处理 |
| `signing.py` | 规范化签名串、HMAC-SHA256 计算与常量时间校验 |
| `timeutil.py` | 带时区 ISO-8601 时间戳转 UTC 整秒 |
| `config.py` | 演示密钥（仅 demo/test）、允许状态、分页边界与失败码常量 |

实现要点：

- 验签、字段校验与状态/时间规范化在占用 `provider_event_id` 之前完成；签名覆盖原始字段值。
- 占用成功后调用 `orders.update_shipping`；`409` 视为成功并保留占用；其他失败都会释放占用，可重试失败进入 `batchItemFailures`，永久失败进入 `permanentItemFailures`。
- `context.signing_secret` 缺失或为 `None` 时使用公开演示密钥；显式传入非字符串或空串时，批次内每条记录永久失败（`invalid_signing_secret`），不占用事件、不调用 orders。
- `context.store` 缺失或为 `None` 时使用进程内默认内存占用表（仅演示用途）；`context.orders` 缺失或为 `None` 时每条记录永久失败（`orders_unavailable`）。
- `reconcile` 只依赖 `context.carrier`；缺失或为 `None` 时抛 `ValueError`。

验证：

```powershell
python verifier/run.py --target solution
```

本目录不包含内存演示替身；离线演示请使用 `workspace/`。
