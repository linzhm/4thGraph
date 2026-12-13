# 多输入竞价与结算参考回放

这一份 4thGraph 夹具对应 #12 (legacy issue #12) 的交易构建。注册从真实节点上的根输出消耗到 `Free`，开拍创建分配凭证 C 和竞价状态 A。每笔 BID 消费实际成对的 C/A 和新参与者的资金输出，支付前任并生成新的 C/A。最终 SETTLE 消费同一确认前驱的两份输出，交付独立 Lease 并支付出价。4thGraph 两个策略输入从同一冻结候选构建见证，资金输入由钱包单独签署。

固定槽位夹具采用 10% 的最小加价。节点绝对锁时只限定最早结算高度。产品目标的至少 1/16 加价、逐轮分润、完整登记交付与按实际确认位置开放的最短加价窗口分别由 #5 (legacy issue #5)、#20 (legacy issue #20)、#13 (legacy issue #13) 和 #26 (legacy issue #26) 跟踪。这些议题仍有未完成的验收，固定高度夹具不证明滚动窗口可由节点强制执行。

| 实际交易 | 区块 | 完整体积 | 输入解锁脚本 |
| --- | ---: | ---: | --- |
| OPEN | 104 | 5,335 B | 分配输入与资金输入 |
| BID | 105 | 6,094 B | 1,539 B、1,539 B、73 B |
| BID | 106 | 6,094 B | 1,539 B、1,539 B、73 B |
| SETTLE | 111 | 6,671 B | 2,628 B、2,628 B |

节点确认成交后继续通过同代 Lease 合约更新 Zone、转让及续期。节点拒绝替换 Free、拍卖代际、赢家交付、Lease 脚本、旧持有人续期及错误续费额。节点也确认了 H230 的迟到续期并消费旧 Lease。YNS 的期限检查拒绝该后继，严格续期截止和恢复仍由 #9、#16 验收。

真实节点回放使用 4thGraph 当前 namespace 共享接口，从实际前驱和冻结候选构造 BID、SETTLE 与 Lease 交易；公开测试密钥只用于本地 regtest。节点反例使用针对实际候选重新签名的见证，区分 Script 拒绝与应用层拒绝。归档节点结果不证明当前链状态。

## 复跑

使用 README 固定的 4thGraph checkout 和其 Python 依赖，需要 Go、Node/WASI、Apple Container 及脚本固定的 BSV Node v1.2.3 regtest 镜像。以下示例本地构建两个 namespace 包，并从这些可信本机构建结果计算摘要供本地回放使用。实际使用时应独立批准两个清单及其摘要。

```sh
(
  set -eu
  yns_run_dir=$(mktemp -d)
  python3 "$YNS_4THGRAPH_CHECKOUT/projects/namespace/reference/build.py" \
    --fourthgraph "$YNS_4THGRAPH_CHECKOUT" \
    --lease-output "$yns_run_dir/lease" "$yns_run_dir/pair"
  export YNS_NAMESPACE_PAIR_MANIFEST="$yns_run_dir/pair/manifest.json"
  export YNS_NAMESPACE_PAIR_SHA256=$(shasum -a 256 "$YNS_NAMESPACE_PAIR_MANIFEST" | cut -d' ' -f1)
  export YNS_NAMESPACE_LEASE_MANIFEST="$yns_run_dir/lease/manifest.json"
  export YNS_NAMESPACE_LEASE_SHA256=$(shasum -a 256 "$YNS_NAMESPACE_LEASE_MANIFEST" | cut -d' ' -f1)
  uv run --no-project --python 3.12 \
    --with-requirements "$YNS_4THGRAPH_CHECKOUT/tools/requirements-chronicle.txt" \
    --with cryptography==50.0.0 --with ecdsa==0.19.1 \
    python fourthgraph/paired_auction/root_regtest.py --fourthgraph "$YNS_4THGRAPH_CHECKOUT" > "$yns_run_dir/receipt.json"
  export YNS_LEASE_REGTEST_RECEIPT="$yns_run_dir/receipt.json"
  export YNS_LEASE_REGTEST_SHA256=$(shasum -a 256 "$YNS_LEASE_REGTEST_RECEIPT" | cut -d' ' -f1)
  uv run --no-project --python 3.12 \
    --with-requirements "$YNS_4THGRAPH_CHECKOUT/tools/requirements-chronicle.txt" \
    --with cryptography==50.0.0 --with ecdsa==0.19.1 \
    python -m unittest discover -s tests -p 'test_lease_lineage.py' -v
  printf 'Node receipt: %s\n' "$yns_run_dir/receipt.json"
)
```

回执包括真实确认的交易、完整 BEEF 前驱和生命周期结果。已提交的历史 `tests/fixtures/paired-lease-regtest.json` 保留原始字节供对照，它不包含完整 Lease 生命周期，也不代表新运行或当前链状态。4thGraph 侧的离线合约和节点测试见其 [namespace 复现指南](https://github.com/linzhm/4thGraph/blob/21adb0ead595010092436c34e3a768edde2a0b35/projects/namespace/docs/reproduction.md)。
