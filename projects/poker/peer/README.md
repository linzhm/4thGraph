# Direct Poker tables for two to six players

[简体中文](#两到六席直连牌局) · [#406](https://github.com/linzhm/4thGraph/issues/406) · [Poker WASM host v1](../docs/poker-v1.en.md)

The [WASM applications guide](../docs/wasm-apps.en.md) builds both app components and exercises them through the MOSAIC host with the existing 4thg Forth contract package.

For private table setup with an explicitly pinned BSV Testnet checkpoint, use [`room-create` and `room-join`](../docs/testnet-room.en.md). The commands confirm the full mesh and room terms before funding. Testnet hand acceptance is pending.

The runner starts the configured number of clients with one public synthetic chain fixture and collects their public logs. Every client creates its own identity, TLS key and #404 decryption key. Its local Rust subprocess keeps the identity key, decryption key, received private shares and cards. Public bootstrap files carry each seat's TLS pin and identity. Each pair of players opens one mutually authenticated TLS 1.3 connection over loopback by default. Seat 0 sends the table invitation directly to the other seats and every peer confirms the same invitation. The hand ID commits to the Fund outpoint and the table ID, which commits to the player count and ordered seat roster.

Each seat independently verifies the active roster’s #404 registrations and one shuffle proof per seat. Once each has verified Activate against Fund, each non-owner sends a private share for each of the owner's two slots on its direct encrypted channel. Each owner opens its two cards locally and publishes a count. At showdown, each owner checks its newly opened cards against those it stored during the deal before publishing authorized openings.

The acting seat chooses its move from the unchanged Poker v1 WASM interface. Each player builds the candidate from its own observation and the shared public material, then verifies the completed spend against its actual parents with chain-gang. The Forth/WASM and native BSV Script perform the funded rules, opening and payment calculations. The client compiles the existing lock templates and assembles their existing witnesses. The offline chain fixture selects the next height when all peers have individually verified and agreed on the same spend. Fee grants are public synthetic prevouts whose spending keys are held by the corresponding players. Seat 0 pays the final fee while the settlement covenant determines the payments.

## Play a hand in two terminals

From the repository root on a POSIX host with Rust 1.94.1 and `uv`, set up the Python 3.12 environment and build the local worker and WASM package once.

```sh
mkdir -p workspace/poker-demo
uv venv --python 3.12 workspace/poker-demo/venv
uv pip install --python workspace/poker-demo/venv/bin/python --editable . \
  --requirement tools/requirements-linear-wasm.txt \
  --requirement tools/requirements-chronicle.txt 'cryptography==50.0.0'
. workspace/poker-demo/venv/bin/activate
CARGO_TARGET_DIR="$PWD/workspace/poker-demo/target" cargo +1.94.1 build --locked --release \
  --manifest-path projects/poker/peer/Cargo.toml
4thg build projects/poker/forth/poker-v1.fth --kind wasm --output workspace/poker-demo/wasm
python projects/poker/peer/demo.py create workspace/poker-demo/hand --seats 2
```

Run one client per terminal from the same repository root. Use a fresh table directory for a new hand. For a larger table, create it with `--seats 3` through `--seats 6` and start each seat from `0` through `N-1`.

```sh
# Terminal 0
. workspace/poker-demo/venv/bin/activate
python projects/poker/peer/demo.py join workspace/poker-demo/hand 0 \
  workspace/poker-demo/target/release/poker-peer-crypto workspace/poker-demo/wasm

# Terminal 1
. workspace/poker-demo/venv/bin/activate
python projects/poker/peer/demo.py join workspace/poker-demo/hand 1 \
  workspace/poker-demo/target/release/poker-peer-crypto workspace/poker-demo/wasm
```

Each terminal shows its own two hole cards and the current public board, street and actor. When prompted, enter `raise_to 5873` in seat 0 and `call` in seat 1. On Flop, Turn and River, enter `check` when prompted in seat 1, then in seat 0. Entering `raise_to 1` at the first prompt exercises the rejection and leaves the same outpoint available. Start both seats and answer the prompts within the existing two-minute peer I/O timeout.

The clients perform the authorized board reveals and settle automatically. After both verify the terminal spend, both show the public showdown cards, settlement ID and per-seat payment amounts, including returned bonds. Before showdown the hole cards are printed only to the owner's terminal and are absent from the public logs. The existing funded profile supports preflop raises and calls, and postflop checks on the ordinary path. Fold-and-release is a separate acceptance step. This demo uses loopback and the public synthetic chain fixture.

After the hand, replay the public records. To repeat the terminal acceptance on Linux, run `check_demo.py` with a fresh directory, the worker and the WASM package. It opens two pseudo-terminals, drives the same `join` command, checks the rejected wager against the first valid spend and runs the independent verifier.

```sh
python projects/poker/peer/verify_run.py workspace/poker-demo/hand
python projects/poker/peer/check_demo.py workspace/poker-demo/smoke \
  workspace/poker-demo/target/release/poker-peer-crypto workspace/poker-demo/wasm
```

Use `--poker-manifest-sha256 SHA256` with `demo.py join`, `demo.py direct` or `run.py` to open a versioned Poker package. Use the SHA-256 of the approved build's `manifest.json`. Each seat checks the artifacts, runtime identity and version before it starts the crypto worker, then confirms the same package identity as part of the table invitation. The original commands also support the legacy package path. [Poker v1 package and host calls](../docs/poker-v1.en.md)

## Exchange invitations on a private network

The demo passed on one Linux host using two loopback addresses on the same port and separate record directories. It also completed a two-host Tailnet hand between macOS arm64 and Linux x86_64. Both clients verified the same settlement and payouts, and all 17 spends passed independent offline Script replay. Node admission remains unverified.

Build the same worker and WASM package on both machines. Use existing, mutually reachable private IPv4 addresses and a fresh local directory on each machine. The examples use `192.168.50.10` and `192.168.50.11`, both on port `19406`. Substitute the addresses already assigned to your two machines. The `create` and `join` commands above remain loopback-only.

On an existing Tailscale network, use the IPv4 address reported by `tailscale ip -4` on each machine. The explicit `direct` listener accepts Tailscale's `100.64.0.0/10` range alongside RFC 1918 and loopback. Both peers still confirm the exact invited endpoint, identity key and certificate fingerprint before the TLS connection. A table using Tailscale addresses for all seats compresses frames inside TLS and enforces the frame size limit after decompression.

```sh
# Seat 0 on the first machine
. workspace/poker-demo/venv/bin/activate
python projects/poker/peer/demo.py direct workspace/hand-0 0 \
  workspace/poker-demo/target/release/poker-peer-crypto workspace/poker-demo/wasm \
  --seats 2 --listen 192.168.50.10:19406

# Seat 1 on the second machine
. workspace/poker-demo/venv/bin/activate
python projects/poker/peer/demo.py direct workspace/hand-1 1 \
  workspace/poker-demo/target/release/poker-peer-crypto workspace/poker-demo/wasm \
  --seats 2 --listen 192.168.50.11:19406
```

Each terminal writes its public invitation to `invitations/<its-seat>.json` in its own directory. Exchange those JSON files and copy each incoming file to the path printed by the local terminal. Separately confirm the other seat's `IPv4:port`, compressed identity public key and SHA-256 certificate fingerprint over a channel where you already recognize the other player. Paste those three values, separated by spaces, into the confirmation prompt. Use the values the other player reads from their terminal. Only the invitation JSON and those three public values are needed. Each player keeps its own directory and secrets locally.

Both clients check the entered values and the unique address-and-port pairs before listening. They then authenticate the pinned leaf certificates over direct TLS and agree on the ordered invitations before funding or private dealing. Different IP addresses may use the same port. Start both seats and complete the confirmations promptly once either seat finishes its check, since a peer awaiting the connection has the existing two-minute I/O timeout. Then play the same hand as in the loopback example and compare the settlement ID and ordered payments in the two terminals.

To replay afterward, bring the public records to one machine. From each player directory copy `table.json`, the two invitation JSON files, that seat's `seat-N.jsonl`, and `seat-N/{public-chain.json.gz,public-transcript.json,result.json}`, preserving their relative paths. Give the copied directories to the verifier in seat order.

```sh
python projects/poker/peer/verify_run.py workspace/direct-replay \
  --seat-dir workspace/records-0 --seat-dir workspace/records-1
```

Use the same commands on one Linux machine with `127.0.0.1` and `127.0.0.2` for a local equivalent. The following check uses two loopback IPs at one port, two separate directories and two pseudo-terminals. It replays the finished hand and checks both pin and endpoint rejections before seating.

```sh
python projects/poker/peer/check_demo.py workspace/poker-demo/direct-smoke \
  workspace/poker-demo/target/release/poker-peer-crypto workspace/poker-demo/wasm --direct
```

## Compare serialized transaction sizes

The default uses the original Script templates. Select one cumulative 4thg compilation pass on `demo.py create`, on every seat's `demo.py direct`, or on `run.py`. The signed table setup commits to the selected profile before funding. Players must agree on that profile. `demo.py join` uses the profile saved by `create`.

| Profile | Script change | Two-seat hand, 17 spends | Fee at 100 sat/kB |
| --- | --- | ---: | ---: |
| Default | Original templates | 2,506,710 bytes | 250,680 sat |
| `--indexed-loop` | Shorter elliptic-curve proof rounds | 2,157,889 bytes | 215,797 sat |
| `--compact-ranking` | Shorter showdown scoring expressions | 2,104,417 bytes | 210,450 sat |
| `--compact-lanes` | Reconstruct each card in one required input, with both inputs checking their assigned shares and the same bundle | 2,030,820 bytes | 203,091 sat |

The samples count serialized spends from Fund through settlement. They exclude synthetic funding sources and peer traffic. Fresh deals and signatures can change the byte count slightly. The fee estimate rounds each spend up to a whole satoshi at 1 kB = 1,000 bytes. The public offline fixture retains its own fees. These compilation profiles have offline Script replay evidence. Node admission remains unverified.

The optional `--paired-windows` profile computes the same two proof equations using 128 two-bit steps. The matching WASM package supplies the closing-call expander for this profile. On a matched synthetic two-seat deal, `--compact-lanes` used 2,030,855 bytes and `--paired-windows` used 1,545,865 bytes. The four proof-output transactions saved 515,351 bytes. Larger reconstruction literals increased the other thirteen spends by 30,361 bytes.

```sh
python projects/poker/peer/run.py workspace/poker-demo/compact-hand \
  workspace/poker-demo/target/release/poker-peer-crypto workspace/poker-demo/wasm \
  --seats 2 --compact-lanes
python projects/poker/peer/verify_run.py workspace/poker-demo/compact-hand --sat-per-kb 100
python projects/poker/peer/check_demo.py workspace/poker-demo/compact-direct \
  workspace/poker-demo/target/release/poker-peer-crypto workspace/poker-demo/wasm \
  --direct --compact-lanes
```

```sh
4thg build projects/poker/forth/poker-v1-paired-windows.fth --kind wasm \
  --output workspace/poker-demo/wasm-paired
python projects/poker/peer/check_demo.py workspace/poker-demo/paired-direct \
  workspace/poker-demo/target/release/poker-peer-crypto workspace/poker-demo/wasm-paired \
  --direct --paired-windows
python projects/poker/peer/verify_run.py workspace/poker-demo/paired-direct \
  --seat-dir workspace/poker-demo/paired-direct/direct/0 \
  --seat-dir workspace/poker-demo/paired-direct/direct/1 --sat-per-kb 100
```

## Reproduce

From the repository root with Rust 1.94.1, Python 3.12 and `uv`, build the local crypto worker and the original #405 WASM package, then run the ordinary scenarios at each table size and all-in at the endpoints. These commands use loopback and an offline Script fixture.

```sh
mkdir -p workspace
out=$(mktemp -d "$PWD/workspace/poker-406.XXXXXX")
CARGO_TARGET_DIR="$out/target" cargo +1.94.1 build --locked --release \
  --manifest-path projects/poker/peer/Cargo.toml
uv run --no-project --python 3.12 --with-editable . --with 'cryptography==50.0.0' \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  bash -ceu '
    4thg build projects/poker/forth/poker-v1.fth --kind wasm --output "$1/wasm"
    for seats in 2 3 4 5 6; do
      python projects/poker/peer/run.py "$1/ordinary-$seats" "$1/target/release/poker-peer-crypto" "$1/wasm" --seats "$seats"
      python projects/poker/peer/verify_run.py "$1/ordinary-$seats"
    done
    for seats in 2 6; do
      python projects/poker/peer/run.py "$1/all-in-$seats" "$1/target/release/poker-peer-crypto" "$1/wasm" --seats "$seats" --all-in
      python projects/poker/peer/verify_run.py "$1/all-in-$seats"
    done
  ' bash "$out"
```

Each run saves all players’ public transcripts and transaction records, a runner summary and an independent replay receipt. The independent verifier compares all seats' observations, checks the public invite and proof counts, replays the transactions against their recorded parents at the fixture heights, and checks the actual terminal recipients. Each opening time runs from the player's confirmed game observation to receiving its required public share set. Fresh decks, public keys, transaction IDs and payouts vary by run.

The same WASM package initializes the button-zero opening state and handles all five table sizes. Heads-up the button posts the small blind and acts first preflop. The big blind acts first on Flop, Turn and River. The confirmed roster fixes the proof threshold and dealt slots through payout. Proof bundles carry one share per active seat, and settlement spends the actual proof inputs and pays one output per active seat. Fold-and-release, mucking, restart and reorg recovery, and node admission have separate acceptance work. The local run uses public certificate pins on one machine and tests direct transport and process ownership of secrets.

## 两到六席直连牌局

[WASM 应用指南](../docs/wasm-apps.zh-CN.md)提供两个应用组件与 Forth 合约包的构建方式，以及通过 MOSAIC 宿主的实跑入口。

要确认固定 BSV Testnet 检查点的私密房间，使用 [`room-create` 和 `room-join`](../docs/testnet-room.zh-CN.md)。各席会在出资前确认全互联及开局条款，Testnet 实际牌局仍待验收。

按[双终端演示](#play-a-hand-in-two-terminals)构建一次，在两边分别用 `demo.py join` 加入。`demo.py create --seats` 支持 2–6 席。双人普通局里，0 号席输入 `raise_to 5873`，1 号席输入 `call`。之后每条街按提示先由 1 号席、再由 0 号席输入 `check`。可先在 0 号席输 `raise_to 1`，观察被拒后继续使用原出点。摊牌前各席终端只显示本席底牌和公共状态。各席核验终局后显示获准公开的底牌、同一终局交易及各席付款。各席的公开记录可用 `verify_run.py` 重放，自动模式入口仍为 `run.py`。

用 `--poker-manifest-sha256 SHA256` 加载[版本化 Poker 包](../docs/poker-v1.zh-CN.md)。SHA-256 来自已核准构建产物的 `manifest.json`。每席先核验包文件、运行时身份和版本，再把包身份纳入桌面确认。此参数适用于 `demo.py join`、`demo.py direct` 和 `run.py`。

跨机时按[私网邀请](#exchange-invitations-on-a-private-network)用 `demo.py direct --listen IPv4:PORT` 启动，各席使用自己的本地目录。在已有的 Tailscale 私网中，两台机器分别使用 `tailscale ip -4` 显示的地址。只交换公开邀请 JSON，并通过能确认对方身份的独立渠道核对对方终端上的地址、身份公钥和证书指纹。各自输入三项核对值后，客户端才监听并建立固定证书的 TLS 直连，确认同桌后进入资金和私发流程。当手所有席位均使用 Tailscale 地址时，客户端在 TLS 内压缩报文，并校验解压后的长度上限。不同地址可用同一端口。已在同机环回和 macOS arm64 到 Linux x86_64 的双机 Tailnet 上各完成一手普通局。双机终局和付款一致，17 笔交易均通过独立离线 Script 重放。节点接纳仍待验收。

[交易大小对照](#compare-serialized-transaction-sizes)列出 4thg 编译选项。默认使用原有模板。选择 `--paired-windows` 时，各席都要使用上面单独构建的 WASM 包，并在入金前确认同一选项。同一批合成牌面和动作在 `--compact-lanes` 与双位窗口版本分别重放了 17 笔，整手从 2,030,855 降到 1,545,865 字节。重放时加 `verify_run.py --sat-per-kb 100` 可查看逐类大小和费用估算。估算按每 1,000 字节 100 sat 并逐笔取整。双位窗口已通过离线 Script 重放，节点接纳仍待验收。

启动器只启动所选人数的客户端、提供公开的合成链事件夹具并收集公开记录。每个客户端自己创建身份密钥、TLS 密钥和 #404 解密密钥。供本席调用的 Rust 子进程持有身份私钥、解密秘密、收到的私发份额和本席牌面。每对玩家用公开引导材料固定对端证书，然后建立一条双向认证 TLS 1.3 连接，默认使用环回地址。0 号席直接发送桌面邀请，各席确认同一邀请。手牌 ID 绑定 Fund 出点和桌面 ID，桌面 ID 承诺参与人数和有序席位。

每席独立核验所有当手席位的密钥注册和逐席洗牌证明，核验 Activate 消费真实 Fund 输出后才私发。发牌时，各席只向对应牌主发送份额，牌主本地核验并打开两张底牌，只报告数量。有权摊牌时，牌主重新核验收到的材料，与自己在私发时保存的结果比对，再公开获准材料。

当前行动席从 Poker v1 WASM 给出的合法动作中作选择。各客户端从自己的观察和公开材料重建候选，再用 chain-gang 对实际父交易核验签后花费。资金态规则、开牌和付款沿用现有 Forth/WASM 与原生 BSV Script。客户端编译既有锁模板并组装既有见证。离线链夹具在各席验过相同花费并达成一致后给出下一高度。费用出点为公开合成夹具，签名密钥由对应玩家持有。0 号席承担终局费用，付款由结算合约决定。

从仓库根目录按[复现命令](#reproduce)运行。结果包括每席的公开证明记录、逐笔交易及实际父交易，以及独立 chain-gang 回执。新运行会产生新牌堆和密钥，因此出点、牌面和胜者可能变化。逐街等待从本席确认游戏输出到收齐获准的公开份额。

同一份 WASM 负责 2–6 人的按钮 0 开局和资金动作。单挑时按钮兼小盲，翻牌前先行动。大盲在翻牌、转牌、河牌先行动。开局确认的席位固定当手的份额门槛与发牌位置，证明输入和付款输出均对应实际席位。弃牌并放行、盖牌、重连与重组恢复和节点接纳各有后续验收。当前用同机环回与公开证书固定方式验证直连和各席私密状态的进程归属。
