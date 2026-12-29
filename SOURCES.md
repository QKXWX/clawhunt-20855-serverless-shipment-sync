# 来源与原创性说明

## 结论

本仓库（ClawHunt 基准题 20855「B5 接口联调·Serverless 函数·中等」）中的题目设定、任务契约、遗留工程、参考实现、替代实现、verifier、测试数据与文档均为**原创合成**，不包含复制的第三方代码、测试或数据集，也不包含真实密钥、真实订单、真实承运商凭据或个人信息。

## 参考的公开标准与惯例

制作过程中只参考了通用的公开技术标准与 Python 标准库行为，未下载或嵌入外部代码/数据：

- **HMAC-SHA256**：RFC 2104（HMAC）与 FIPS 180-4 / RFC 4231 中的 SHA-256 与 HMAC 测试向量惯例；本仓库使用 Python 标准库 `hmac`、`hashlib` 实现，签名输入与演示密钥为本题目自定义。
- **ISO 8601 日期时间**：带时区偏移的时间戳与 UTC 规范化规则；实现依赖 Python 3.12 `datetime.fromisoformat` 的公开行为。
- **AWS SQS 部分批处理失败（partial batch response）惯例**：使用 `Records[].messageId` 与 `batchItemFailures[].itemIdentifier` 的命名方式；本题的 `batchItemFailures` / `permanentItemFailures` 条目结构为自定义契约。
- **Serverless 函数接口**：`handler(event, context=None)` 的调用形式；本题的 `context` 是自定义依赖注入对象，并非真实 AWS Lambda 运行时上下文。
- **Python 标准库文档**：`unittest`、`hmac`、`hashlib`、`json`、`datetime`、`argparse`、`subprocess`、`pathlib` 的公开行为。官方文档入口：<https://docs.python.org/3.12/library/index.html>。

## 演示密钥声明

仓库中的：

```text
shipment-sync-demo-signing-secret
```

是公开的演示/测试密钥，仅用于 `workspace/examples/`、`workspace/run_demo.py`、`workspace/tests/test_basic.py` 与 verifier 的默认值测试。它不是任何真实服务的凭据，**禁止用于生产环境**。`task.md` 与源码注释中均明确标注了这一点。

## 数据说明

- 示例物流单号（如 `SF1000000001`）、事件 id、承运商代码与轨迹状态均为虚构。
- 随机测试数据由固定种子 `random.Random(20855)` 生成，不含真实数据。
- 没有调用外部网络服务、没有使用真实 ClawHunt API、没有复制其他任务目录的代码或内容。

## 许可

MIT License，Copyright (c) 2026 QKXWX。完整文本见仓库根目录 `LICENSE`。
