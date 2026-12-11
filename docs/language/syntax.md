# 4thGraph 语法书 · v0.2.7

[English](syntax.en.md)

本书定义 4thGraph 的源码词法、规范声明语法和兼容语法。标准词采用 Forth 2012 Core 在本实现支持范围内的语义。栈类型、整数范围与交易布局见 [语言语义](specification.md)。[Forth 2012 Core](https://forth-standard.org/standard/core)

## 1. 记号

- 源文件使用 UTF-8。`CRLF` 和 `CR` 统一为 `LF`。空白分隔记号，换行和空格在解析声明时等价。`;`、`--`、`:`、`IF`、`ELSE`、`THEN` 各自占一个记号。`work:` 和 `relation:` 各是一个完整记号。
- 独立的 `(` 记号开始注释，读到下一处 `)` 即结束。支持跨行。独立的 `\` 记号从当前位置注释到行尾。注释可出现在记号之间。
- 关键字和词名查找使用 Unicode case folding。规范词名通常写作小写，原生 Script 指令写作 `OP_*`。原始拼写和行列可出现在诊断里。
- 文法中的 `symbol` 在 case folding 后匹配 `[a-z][a-z0-9_-]*`，用于锁名、命名输入、字节参数、阶段、角色、值名、范围名和 `relation:` 引用的词名。一般定义名和由 `work:`、`gate:`、`join:` 查找的计算词是单个记号，可使用 `+` 一类拼写。
- `REQUIRE` 读取同一行的文件名，文件名按原拼写处理。4thGraph 先在当前源码文件所在目录解析相对路径，再查询打包的标准库。通过内存源码接口调用且没有源路径时，以当前工作目录为起点。`BSV` 是内置模块别名，查找时不区分大小写。
- `bsv-` 前缀保留。应用不能用它声明新词。扩展词的执行位置由接口给出，例如 `bsv-sign` 由宿主执行。

## 2. 规范文法

以下使用 EBNF。引号内为字面记号，`[ … ]` 表示可选，`{ … }` 表示可重复零次或多次。`nonspace` 表示非空白字符。数字和文件名各是一个连续记号，`REQUIRE` 的文件名与命令同一行。

```ebnf
source           = { item } ;
item             = requirement | definition | declaration ;
requirement      = "require", filename ;
filename         = nonspace, { nonspace } ;
alphanumeric     = ascii-letter | digit ;
symbol           = ascii-letter, { alphanumeric | "_" | "-" } ;

definition       = ":", word-name, stack-effect, { instruction }, ";" ;
stack-effect     = "(", { stack-type }, "--", { stack-type }, ")" ;
instruction      = straight-instruction | branch | counted-loop ;
straight-instruction = call | cell-literal | byte-literal | range-check | merkle-root ;
call             = word-name ;
byte-literal     = "bytes-hex", hex-pairs ;
range-check      = "check-range", symbol ;
merkle-root      = "merkle-sha256-root", cell-literal, hex-pair ;
branch           = "if", { instruction }, [ "else", { instruction } ], "then" ;
counted-loop     = ( "do" | "?do" ), { instruction }, "loop" ;

declaration      = bytes-param | lock | range | work | join | gate | split-authority | recovery
                 | independent | workflow-input | stage | relation ;
bytes-param      = "bytes-param:", symbol, integer, ";" ;
lock             = "lock:", symbol, "(", { named-input }, ")",
                   { instruction }, ";" ;
named-input      = symbol, ":", stack-type ;
range            = "range:", symbol, numeric-type, integer, integer, ";" ;
work             = "work:", symbol, symbol, word-name, symbol, ";" ;
join             = "join:", symbol, symbol, symbol, word-name, ";" ;
gate             = "gate:", symbol, symbol, word-name, symbol, ";" ;
split-authority  = "split-authority:", symbol, ";" ;
recovery         = "recovery:", block-height, symbol, ";" ;
independent      = "independent-submit:", symbol, ";" ;
workflow-input   = "workflow-input:", symbol, "u32", ";" ;
stage            = "stage:", symbol, symbol, symbol, symbol, symbol, ";" ;
relation         = "relation:", symbol, symbol, ";" ;

stack-type       = built-in-type | declared-range | backend-type ;
built-in-type    = numeric-type | "bytes" | "script" | "transaction"
                 | "utxo" | "outpoint" | "request" ;
numeric-type     = "cell" | "u32" | "route" | "script-int" ;
integer          = decimal | "#", decimal
                 | "$", signed-hex | "%", signed-binary ;
decimal          = [ "-" ], digit, { digit } ;
signed-hex       = [ "-" ], hex-digit, { hex-digit } ;
signed-binary    = [ "-" ], binary-digit, { binary-digit } ;
hex-pair         = hex-digit, hex-digit ;
hex-pairs        = hex-pair, { hex-pair } ;
cell-literal     = integer | quoted-character ;
```

`ascii-letter` 为 `a–z`，`digit` 为 `0–9`，`binary-digit` 为 `0` 或 `1`，`hex-digit` 为 `0–9`、`a–f` 或 `A–F`。`decimal`、`signed-hex`、`signed-binary` 和 `hex-pairs` 各为一个连续记号。使用进制前缀时，负号写在前缀后，例如 `$-ff`。`block-height` 为 1 至 9 位十进制数字，值域为 1 到 499,999,999。字符字面量由两个单引号包住一个可打印字符，例如 `'A'` 和 `' '`。数字和字符字面量产生 `cell`。数字字面量接受 `[-2^63, 2^64)` 内的整数，并归一化到有符号 64 位 cell。范围边界和字节参数长度按数学整数读取。`word-name` 是一个记号，定义名需避开控制词、源声明和保留前缀。`call` 须解析到当前作用域中的命名输入、内置词、已导入词或已定义词。每个 `named-input` 写成一个无空格的记号，例如 `signature:bytes`。左括号后留空白，空输入列表写作 `( )`。

## 3. 声明与解析

| 声明 | 参数顺序与约束 |
| --- | --- |
| `REQUIRE` | 读取同一行的一个文件名，在该位置加载源码 |
| `( 输入类型 -- 输出类型 )` | 紧跟定义名。两侧按栈底到栈顶书写，可为空 |
| `bytes-param:` | 参数名、无符号 32 位字节长度。使用 `--bind-bytes NAME=HEX` 在编译时绑定 |
| `lock:` | 锁名、按见证顺序书写的 `名:类型` 输入、验证主体。主体留下一个 `cell`，或以消耗最后一个 `cell` 的 `verify` 结束 |
| `range:` | 范围名、数值基类型、包含的下界、排除的上界。区间应非空并落在基类型范围内 |
| `work:` | 步骤、输入值、计算词、签名角色。词的栈效果须为 `u32 -- u32` |
| `join:` | 步骤、左工作步骤、右工作步骤、路由词。词的栈效果须为 `u32 u32 -- route` |
| `gate:` | 步骤、输入值、门控词、签名角色。词的栈效果须为 `u32 -- cell`，非零允许继续 |
| `split-authority:` | 拆分签名角色 |
| `recovery:` | 绝对区块高度、退款签名角色。锁绑定该高度，最早确认区块为高度加一 |
| `independent-submit:` | 一个门、工作或线性状态阶段，要求它具有独立交易边界 |
| `workflow-input:` | 初始值名、类型 `u32` |
| `stage:` | 阶段名、计算词、输入值名、输出值名、签名角色。值连接形成有向依赖 |
| `relation:` | 转换词、路由词。栈效果依次为 `u32 -- u32` 和 `u32 -- route` |

- 顶层指令和声明在读取源码时生效。普通计算、转换、构造和验证词通过定义体调用。
- 冒号定义名之后紧跟一个包含 `--` 的栈效果注释。标准 Forth 按普通注释处理，4thGraph 将其用作静态类型合同。签名只能引用当时已知的栈类型。定义体调用在解析到该位置时已定义、导入或内置的词。`IF` 从栈上消费一个 `cell`，两条分支合并时的栈类型和顺序须一致。
- `limit start DO ... LOOP` 与 `limit start ?DO ... LOOP` 使用相邻的 `cell` 字面量作为边界，按从 start 到 limit（不含）的顺序在构建期展开。`I` 表示最内层循环索引，`?DO` 的相等边界执行零次。编译器检查每次展开的栈效果，拒绝反向或动态边界，以及超过展开预算的定义。
- `work:`、`gate:`、`join:` 在读取时查找计算词。`join:` 的工作步骤、`stage:` 的计算词与值依赖、`relation:` 的两个词在构建对应计划时解析。`stage:` 可以按与依赖顺序不同的次序书写。
- 并行计划需要两个不同的工作步骤、一个汇合和一个拆分签名角色，可附带一个门。线性计划需要一个初始值、一个或多个 `u32 -- u32` 阶段，以及最终的 `u32 -- route` 阶段。每个线性值只有一个生产者，并且最多消费一次。两阶段支持 `fused`、`serial` 和 `atomic`，更长的链使用 `serial`。`deploy`、`split`、`fused` 为保留的步骤名。两类计划均可附带一个退款规则及独立提交约束。 [交易图](specification.md#交易图)
- `relation:` 须先执行 `REQUIRE stdlib/verify.fth`。一个关系文件至多声明一个关系，且独立于交易流程声明。它给编译器提供要验证的状态关系。编译器按后端能力、策略和预算选择同一关系的实现。 [关系构建与复放](stdlib.zh-CN.md#验证路径)

栈效果注释描述词的输入和输出，由 4thGraph 静态核对。`range:`、`work:` 和 `relation:` 则是显式声明。它们分别影响数值检查、交易调度和验证关系。声明词借用 Forth 定义词的写法，每种声明有自己的参数和结束符。Forth 2012 的 `CREATE` 与 `DOES>` 提供了在完整 Forth 系统中实现定义词的机制。 [Forth 2012 CREATE](https://forth-standard.org/standard/core/CREATE) · [Forth 2012 DOES>](https://forth-standard.org/standard/core/DOES)

TypeScript 的 JSDoc 类型是工具读取注解的例子。Rust 属性提供显式语法，可参与编译处理。4thGraph 采用同样的区分，把类型合同放在词定义处，把影响交易或验证的约束写成可见的源码声明。 [TypeScript JSDoc](https://www.typescriptlang.org/docs/handbook/jsdoc-supported-types.html) · [Rust 属性](https://doc.rust-lang.org/reference/attributes.html)

### 3.1 命名输入与锁定验证

- `bytes-param: name size ;` 声明固定长度的构建参数。编译器读取声明时检查绑定和字节数。每个参数通过 `--bind-bytes NAME=HEX` 传入，可重复使用该选项为多个参数绑定。缺少绑定、重复绑定、未声明的绑定和字节数错误都会使编译失败。主体引用参数名时读取绑定的字节常量。

  `script-build` 可以重复使用 `--bind-bytes-file NAME=PATH` 为 `bytes-param:` 绑定文件中的原始字节，而非十六进制文本。生成 Script 之前会检查声明长度，并拒绝缺失、重复或未知的绑定。相对路径从命令的工作目录解析。
- `lock:` 声明供编译和验证的独立花费入口。把可组合的验证写成普通词，在词内使用 `verify` 立即中止失败路径。
- `lock:` 和 CLI `--entry` 默认先校验数值见证的规范 ScriptNum 编码和声明类型的取值区间。调用方已完成这些检查时，可用 `--assume-input-ranges` 导出片段。
- `lock:` 的输入从左到右对应见证的压入顺序，也就是从栈底到栈顶。输入名在锁主体内有效，必须唯一，且不能与已有词重名。主体遵循 Forth 后缀顺序。Script 以留下的唯一 `cell` 作最终判定，非零通过，零不通过。末尾的 `verify` 可以接收这个值，编译器将它直接接到 Script 的最终判定。中间的 `verify` 会消费栈顶并在零值时中止。
- 锁主体及其调用的词须能编译到 Script。`IF … [ELSE …] THEN` 消耗一个 `cell` 作为条件，两支必须留下相同顺序和类型的栈项。编译器为各支安排所需的值，并保留检查的执行顺序。 [Forth 2012 IF](https://forth-standard.org/standard/core/IF)

栈效果中的 `--` 左边是词读取的栈项，右边是它在主栈上留下的栈项。两边都按栈底到栈顶书写。用 `dup` 显式保留后续词还需要的值。下表的 `x`、`y` 和 `flag` 表示值的位置。实际定义的栈效果使用 `bytes`、`cell` 等类型名。

| 操作 | 主栈效果 | 含义 |
| --- | --- | --- |
| `dup` | `x -- x x` | 复制栈顶值 |
| `drop` | `x --` | 丢弃栈顶值 |
| `verify`、`OP_VERIFY` | `flag --` | 消耗结果。值为零时立即中止 |
| `OP_EQUALVERIFY` | `x y --` | 消耗两个字节串。值不等时中止 |
| `OP_CHECKSIG` | `signature public-key -- flag` | 消耗签名和公钥，留下验签结果 |
| `OP_CHECKSIGVERIFY` | `signature public-key --` | 消耗签名和公钥。验签失败时中止 |

在构造 Script 的词中，`op-toaltstack` 和 `op-fromaltstack` 分别生成 `OP_TOALTSTACK` 和 `OP_FROMALTSTACK`。它们在 Script 执行时从主栈移到 alt stack，或从 alt stack 移回主栈。

`over` 和 `2dup` 用于复制已有的栈项。`swap`、`rot` 和 `nip` 用于调整主栈。Gforth 工作流可以用 `DO … LOOP` 在宿主上迭代。Script 构造词可用 `bsv-repeat-code` 展开固定次数的指令片段。 [Forth 2012 Core](https://forth-standard.org/standard/core) · [Forth 2012 DO](https://forth-standard.org/standard/core/DO)

`bsv-tile-top ( script cell -- script )` 追加代码，将运行时栈顶字节项替换为若干份拼接结果。构造时传入正数份数，生成的代码通过倍增和拼接完成重复。

`bsv-push-compact ( script bytes -- script )` 追加代码，执行后留下一个与构建期输入逐字节相同的栈项。对不超过 4,096 字节的数据，它尝试直接压入、拼接较短种子的完整重复，以及用 `OP_NUM2BIN` 生成两端零段或最长内部零段。它选择字节最少的候选，同长时优先选指令较少的方案，直接压入同长时优先。超过上限时直接压入。生成过程中的单个中间栈项不会超过结果的宽度。要求纯压栈的上下文应使用 `bsv-push`。

这个词复用了 ML-DSA 对重复打包数据存储短种子和在 Script 中生成 SHAKE 填充的经验。把 8 字节种子重复 17 次的片段从 138 B 缩到 19 B。用 `1f` 和 `80` 包围 118 个零字节的 120 字节填充片段从 122 B 缩到 10 B。[ML-DSA 尺寸测量](../../projects/ml-dsa/README.zh-CN.md#脚本尺寸)

将构造器保存为 `padding.fth`，即可编译带标记字节的填充示例。

```forth
bytes-param: padding 120 ;
: emit-padding ( -- script ) bsv-empty padding bsv-push-compact ;
```

```sh
4thgraph build padding.fth --kind script-builder --entry emit-padding \
  --bind-bytes padding="$(python3 -c 'print("1f" + "00" * 118 + "80")')"
```

<a name="stack-compaction"></a>

`bsv-compact-stack ( script -- script )` 是显式调用的 `ScriptBuilder` 构造词。它在构建时把 Script 累加器中支持的栈操作改写为更短的指令序列，并保留相同的栈效果和最低输入栈深。

先用 `bsv-empty` 构造独立片段，压缩后再用 `bsv-cat-code` 追加。下例追加一条 `OP_2DROP`。

```forth
: append-drop-pair ( script -- script )
    bsv-empty op-drop op-drop bsv-compact-stack bsv-cat-code ;
```

编译器会拒绝带链接信息的片段，以及含有 `OP_CHECKSIG`、`OP_CODESEPARATOR` 等影响签名的指令的片段。普通片段可以包含原样保留的占位指令。链接位置以压缩后的字节偏移为准。sighash 输入和签名所需的元数据以最终拼装的 Script 为准。

`bsv-optimize? ( -- cell )` 以 Forth flag 读取 ScriptBuilder 的构建配置。使用 `--optimize auto` 或构建请求中的 `"optimize": true` 时为真。构造词可以用 Forth 的 `if` 在发码前选择同一验证关系的较小实现。标志和未选实现均不占输出 Script 的字节。

ScriptBuilder 词可用 `{ 输入名 | 局部变量 -- }` 起头，按声明顺序绑定输入。`cell` 局部变量初值为零，`名字:bytes` 和 `名字:script` 初值为空。变量名读取其值，`to 名字` 写入同类型的值。以 `{ -- }` 开头时，输入留在数据栈上。这些词中的 `limit start do ... loop` 和 `?do ... loop` 接受构建期计算出的界限，循环体保持栈类型，并可用 `i` 和 `j` 读取循环索引。编译器在构建时执行局部变量操作和循环。

运算采用后缀写法（RPN）。`2 3 +` 先压入两个值，再由 `+` 消耗它们并留下 `5`。`+`、`-` 和 `*` 使用 64 位 `cell` 的回绕语义。`=`、`<` 和 `>` 产生 Forth flag。使用 `u32+` 进行无符号 32 位加法，使用 `int+`、`int-` 和 `int*` 进行 ScriptNum 运算。字节串使用 `bytes-cat` 和 `bytes=` 拼接或比较，`OP_SIZE` 保留输入并产生长度，`OP_SPLIT` 消耗输入和偏移并留下两段。 [语言语义](specification.md)

如果唯一的解锁条件是两个见证值相等，就把 `OP_EQUAL` 的结果交给末尾的 `verify`。值不等时，结果为 `0`，解锁失败。这个锁只编译出一条 `OP_EQUAL`。

<a name="byte-kernels"></a>

### 定宽 Script 构建词

这些 `ScriptBuilder` 词在构建时接收布局参数。调用它们的 Forth 验签器负责建立运行时字节宽度和数值范围。

| 构建词及栈效果 | 生成的操作 |
| --- | --- |
| `bsv-rotl-bits ( script cell cell -- script )` | 循环左移栈顶字节串。参数是正字节宽度和位数，位数按总位宽取模。编译器用切分和拼接完成整字节旋转，其他位数按实际大小选择更短的移位编码。 |
| `bsv-push-constant ( script bytes -- script )` | 生成压入编译期原始字节串的代码。编译器比较最短字面量、数值补位和重复片段的长度，短常量还尝试分段拼接。数值补位读取的 ScriptNum 受 Genesis 后默认中继策略的宽度约束。 |
| `bsv-xor-mask ( script bytes -- script )` | 将栈顶字节串与等宽常量掩码异或。编译器比较直接推入、可用的 ScriptNum 填充和只处理非零区间三种编码。全零掩码保留原值。 |
| `bsv-interleave-bytes ( script cell -- script )` | 消耗主栈上的高字节列和栈顶的低字节列，每列最多 `N` 字节。结果按低字节在前生成 `N` 对字节，缺位补零。容量 `N` 为 1 至 262,144 之间的二次幂，最大的临时栈项为 `4N` 字节。 |
| `bsv-positive-lane-bias ( bytes cell cell -- bytes )` | 接收非空无符号大端幅值上界 `B`、正模数 `q` 和宽度 `w`，宽度为 1 至 750,000 字节。求出一个 `q` 的倍数，使偏移后的 `[-B, B]` 区间始终具有非零且符号位为零的最高字节。返回 `w` 个大端字节，放不下时构建失败。调用处负责证明运行时各槽的幅值上界。 |

```forth
REQUIRE BSV
: rotate-mask ( -- script )
    bsv-empty 4 9 bsv-rotl-bits
    bytes-hex 00008000 bsv-xor-mask ;
```

用 `4thg build example.fth --kind script-builder --entry rotate-mask` 构建。生成的 Script 消耗并返回一个四字节值。标准库 `stdlib/script-fragments.fth` 中的 `script-push-tiled ( script bytes cell -- script )` 可生成正数份常量字节的拼接代码。

<a name="wasm-target"></a>

### WASM 目标

用 `4thg build --kind wasm` 构建的源文件需要声明每个词的栈效果，并用 `export` 声明公开入口。`REQUIRE` 加载相对路径的 Forth 模块。编译器会检查词调用、条件分支及循环回边的栈深。

```forth
: sum-bytes ( address length -- sum ) { address length -- }
    0 length 0 ?do address i + c@ + loop ;
export sum-bytes
```

目标使用 64 位单元，支持局部变量和 `to`、`if ... else ... then`、`begin ... while ... repeat`、`begin ... until`，以及 `do` 或 `?do ... loop`。起点和上限相同时，`?do` 跳过循环。可用 `create name N allot` 分配静态内存，也可用 `create table 3 , 5 ,` 初始化单元。内存操作包括 `@`、`!`、`c@`、`c!`、`move`、`fill` 和 `erase`。

执行 `4thg build example.fth --kind wasm --output build` 会生成 `contract.wasm`、`abi.json` 和 `manifest.json`。ABI 按顺序列出参数和结果，均为 i64 单元。`input-base` 是调用者可使用的首个字节地址，`memory-size` 是当前线性内存的字节数。更低的地址留给模块。各导出词分别定义并检查可接受的缓冲区范围。[可执行的 ML-DSA 示例](../../projects/ml-dsa/docs/developer.zh-CN.md#forth-wasm)

```forth
REQUIRE BSV
lock: values-match ( left:bytes right:bytes )
    left right OP_EQUAL verify ;
```

### 3.2 原生 Script 指令

在 BSV Script 源码开头使用 `REQUIRE BSV` 加载受支持的 Genesis 和 Chronicle 共有原生 `OP_*` 词，以及 `verify`。这些词使用同一套静态类型检查。`OP_CAT` 的栈效果为 `bytes bytes -- bytes`，`OP_ADD` 的栈效果为 `script-int script-int -- script-int`。`OP_EQUAL` 和 `OP_CHECKSIG` 正常返回时产生 `1` 或 `0`。标准 Forth 比较词 `=` 产生 `-1` 或 `0`。`OP_EQUALVERIFY` 在字节不等时中止，`OP_CHECKSIG` 根据花费交易验证签名。支持的指令见 `4thgraph --capabilities` 输出的 `bsv.native_opcodes`。

### 3.3 有界 SHA-256 Merkle 路径

参数化词 `merkle-sha256-root <depth> <tag>` 的栈效果为 `( bytes bytes u32 -- bytes )`。操作数依次是 32 字节叶摘要、按叶到根顺序拼接的 32 字节兄弟摘要和从零开始的索引。深度为 0–32 的字面值，标签为一个十六进制字节。该词检查长度和索引范围，再按 `SHA256(tag || left || right)` 逐层计算。调用方提供索引并将结果与预期承诺比较。 [Winterfell 示例](../../projects/stark-winterfell-sha256/opening.fth)

## 4. 公开导出

文件通过 `REQUIRE` 在调用方的词典中解析，同一文件每次构建只加载一次。随后定义的同名词对后续调用生效。之前的定义继续引用其编译时绑定的词。标准库清单记录约定的公开接口及后端要求。相对文件依赖、加载循环、栈签名错误和不支持的后端都有构建诊断。

如果项目文件的相对路径与标准库的登记名相同，构建报告会用 `./` 标记项目文件，例如分别用 `std/bsv` 和 `./std/bsv` 记录两份依赖及其摘要。

| 拼写 | 合同 |
| --- | --- |
| 类型加操作 | 类型确定操作域。例如 `u32+` 是 32 位回绕加法，`bytes-cat` 拼接字节 |
| `源>目标` | 显式转换，接口说明截断、扩展、编码和越界行为 |
| `…?` | 返回 Forth flag。真为 `-1`，假为 `0`。`u32<` 和 `bytes=` 保持各自的比较运算拼写 |
| `…-lock` | 用于返回序列化锁定 Script 的构造词。参数和返回值由栈签名定义。`lock:` 声明可直接定义花费验证入口 |
| `…-verify` | 失败终止当前执行。成功后的返回值由栈签名定义。算法及影响互操作的参数写入词名 |

`4thgraph --capabilities` 的 `bsv.source_syntax` 给出规范声明及兼容形式。`libraries.<module>.interfaces.<word>` 的记录采用以下字段。

| 字段 | 内容 |
| --- | --- |
| `name`、`module`、`aliases` | 规范名、所属模块、可解析的兼容名列表 |
| `takes`、`gives` | 从栈底到栈顶排列的类型列表。导入时核对实际词定义 |
| `build_parameters`、`runtime_inputs`、`transaction_context` | 参数列表，每项有 `name`、`type`、`description`。空列表表示该接口无对应要求。运行时输入也可描述由后端解包的花费见证 |
| `failure_mode`、`failure` | `total` 表示对声明域内输入有定义。`abort` 表示违反验证条件时终止。`failure` 描述适用条件 |
| `backends` | 支持该接口的编译或执行后端 |

`groth16-bls12-381-verify` 的验证密钥在构建时固定，证明及动态公开信号由花费提供。它返回 `groth16-verified` 成功标记。若应用还要约束当前 outpoint、输出或授权，应在关系或交易层明确表达。

构建产物的 `libraries` 记录实际加载的文件和源码原始字节的 `sha256`。已登记的标准库另有公开接口的 `interface_sha256`。接口摘要对去掉摘要字段后的模块描述按键排序并紧凑序列化 JSON 后计算 SHA-256。Groth16 构建另记录验证密钥原始字节的 `verification_key_sha256`。

## 5. 兼容语法

新源码采用第 2 节的规范写法。编译器仍读取下面的旧形式。

| 兼容写法 | 规范写法 |
| --- | --- |
| 独立的 `bsv-effect: name inputs -- outputs ;` | `: name ( inputs -- outputs ) … ;` |
| `work:`、`join:`、`gate:`、`split-authority:`、`recovery:` 省略最后的 `;` | 每个声明有独立的结尾 `;` |
| `independent-submit step` 或已定义的门或工作步骤 `step independent-submit` | `independent-submit: step ;` |
| `verify: transition route ;` | `relation: transition route ;`，仍用 `REQUIRE stdlib/verify.fth` |
| `groth16-verify` | `groth16-bls12-381-verify` |

固定参数声明的兼容形式按上述参数个数结束。省略终止符的规则只适用于表中的五种冒号声明。兼容的前缀 `independent-submit` 也可接受分号。新拼写 `independent-submit:` 和两种关系拼写都要求分号。Groth16 别名使用同一验证语义，构建产物按规范名记录。

## 6. 最小关系程序

```forth
REQUIRE BSV
REQUIRE stdlib/u32.fth
REQUIRE stdlib/verify.fth

: decide ( u32 -- route ) 20 cell>u32 u32< if route-review else route-settle then ;

relation: u32-inc decide ;
```

`4thgraph-circuit` 生成 Circom。`4thgraph-verify` 构建交易绑定和后端选择报告。 [完整命令](stdlib.zh-CN.md#验证路径)

## 7. P2PKH 锁定验证

创建交易输出时，绑定 `owner-hash` 并将编译得到的 `script_hex` 解码为字节，写入输出的 `scriptPubKey`。核对已有输出时，逐字节比较其 `scriptPubKey` 与同一参数下的编译结果。

花费时，节点执行输入所引用的前序输出中的 `scriptPubKey`。见证依次提供 `signature` 和 `public-key`。`check-owner` 比较 `HASH160(public-key)` 和锁中写入的 `owner-hash`，紧接的 `verify` 在不匹配时立即中止。匹配后，`check-signature` 用 `OP_CHECKSIG` 和同一把公钥验证当前花费的签名，交给末尾的 `verify`。两项都通过才满足这把锁。 [示例源码](../../src/fourthgraph/stdlib/native-p2pkh.fth)

```forth
REQUIRE BSV
bytes-param: owner-hash 20 ;

: check-owner ( bytes -- cell )
    OP_HASH160 owner-hash OP_EQUAL ;

: check-signature ( bytes bytes -- cell )
    OP_CHECKSIG ;

lock: p2pkh ( signature:bytes public-key:bytes )
    signature public-key dup
    check-owner verify
    check-signature verify ;
```

在仓库根目录运行以下命令，使用公开测试向量的公钥哈希。

```sh
4thgraph projects/p2pk-p2pkh-baseline/forth/p2pkh.fth --entry p2pkh \
  --bind-bytes owner-hash=751e76e8199196d454941c45d1b3a323f1433bd6
```

`dup` 显式复制栈顶公钥。`check-owner` 消耗副本，留下的匹配结果由第一个 `verify` 消耗。`check-signature` 消耗剩下的签名和公钥，留下最终判定所用的值。编译器将中间的 `OP_EQUAL OP_VERIFY` 合并为 `OP_EQUALVERIFY`，并让 Script 直接读取末尾的验签结果。输出的 `script_bytes` 为 `25`，指令序列为 `OP_DUP OP_HASH160 <20-byte owner-hash> OP_EQUALVERIFY OP_CHECKSIG`。

### 定宽字节编码

Script 构造入口可使用 `cell>le-bytes ( cell cell -- bytes )`：按第二个参数指定的宽度（0–8 字节）将非负的 64 位有符号 Forth cell 编码为无符号定宽小端字节；负值、无效宽度和溢出均使构建失败。该词只在构建期执行，不输出 Script 操作码。
