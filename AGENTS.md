# AGENTS.md — 给自动化 Agent 的操作手册

本文件写给 Codex、Claude Code、DeepSeek 等自动化编程 Agent。从第 1 节开始按顺序做，不跳步，不凭感觉改流程。

**唯一的判断规则**：`doctor.py`、`speccheck.py`、`build.py`、`netcheck.py`、`figure.py`、`restore_ws.py` 的最后一行都以 `结论：` 开头。

- `结论：成功`、`结论：spec 通过`、`结论：网表与 spec 一致`、`结论：环境可用` 才算这一步成功，接着做下一步。
- 其他任何结论，都照这一行和上面的 `错误：` 行说的去改，改完重跑这一步。
- 同一步连续失败 3 次，停下来，把最后一次的完整输出原样交给用户。

不要根据“看起来差不多”“文件已经生成了”判断成功，只看 `结论：` 这一行。

## 0. 这个项目是干什么的

输入：一份 JSON（下文叫 spec），列出一道电路题的输入开关个数、元件（芯片、门、指示灯），可选地写出每根线怎么连（`nets`）和期望的真值表（`truth`）。

输出：一个 Multisim 14 的 `.ms14` 文件。元件已经放好、摆整齐、改好名字。写了 `nets` 时线也已经连好，并且工具已经替你核对过连通性和逻辑。

你要做的：写 spec → 运行固定命令 → 看 `结论：` 行 → 最后按项目根目录《测试规范.md》用 `simtest.py` 在后台仿真确认。

## 1. 检查环境（每次开始任务时做一次）

在本目录运行：

```bash
python doctor.py
```

- `结论：环境可用` → 继续第 2 节。
- `结论：环境不可用` → 看 `失败：` 行。“Multisim 自动化接口没注册”“只能在 Windows 上运行”这类你修不了，原样告诉用户并停止；“base.ms14 与仓库版本一致”失败时运行 `git checkout -- base.ms14` 后重跑 doctor。
- `提醒：` 行不影响生成电路：没有 Pillow 只是不能导电路图，没有 pywin32 只是不能插报告。
- 出现“有 N 个残留的仿真服务进程”时运行 `python doctor.py --kill-orphans`，它只关父进程已经不在的 `/SimServer`，不会碰用户开着的 Multisim 窗口。

`python` 用哪个都行，3.8 以上即可。生成、核对只用标准库。导电路图（`figure.py image`）要 Pillow，插报告（`figure.py insert`）要 pywin32 和 Microsoft Word；当前 Python 缺这些时，换一个装了它们的 Python 运行 `figure.py`，不要 `pip install`，除非用户同意。

## 2. 文件说明

| 文件 | 作用 | 你能改吗 |
|---|---|---|
| `doctor.py` | 环境自检（第 1 节） | 不改 |
| `speccheck.py` | 不开 Multisim 检查 spec：写法、引脚名、接法、逻辑与真值表（第 3.4 节） | 不改 |
| `build.py` | 主程序：先跑 speccheck，再生成 `.ms14` 并自查 | 不改。只有用户要求调布局时，才改里面的 `LAYOUT` 常量 |
| `netcheck.py` | 让 Multisim 导出网表，与 spec 的 `nets` 比对 | 不改 |
| `figure.py` | 导出裁好的电路图；可选插进实验报告 | 不改 |
| `restore_ws.py` | 修 2026-11-13 之前生成的旧文件（第 6 节） | 不改 |
| `simtest.py` | 后台仿真测试：用 Multisim 自己生成的完整仿真网表跑瞬态分析，时序电路按 `test`、组合电路按 `truth` 逐步核对，支持全部元件（项目根目录《测试规范.md》） | 只在扩展支持范围时改，改后先用 `checkall.py` 回归 |
| `mkspec.py` | 从已有的 `.ms14`（如手工搭的电路）生成 spec 骨架，`truth`、`test` 另按题意补写 | 不改 |
| `checkall.py` | 对 `specs` 里每份 spec 找到同名电路，依次跑三道关卡并汇总；`样例_*.json` 对应 `samples/` 下的样例电路 | 不改 |
| `mslib.py` | Multisim 元件库目录：`python mslib.py 关键字` 查任意元件的 lib 和引脚名；另提供多单元元件的单元引脚映射、示例元件索引 | 不改 |
| `api_bad.json` | Multisim 接口 ReplaceComponent 放不了的系列和型号，按 `libscan.py` 全库抽样实测生成，`build.py` 遇到接口崩溃时自动追加 | 不手改 |
| `libscan.py`、`libscan.jsonl` | 全库扫描：每个系列抽 3 个型号让接口放，记录能放与崩溃 | 不改 |
| `harvest.py`、`harvest.jsonl` | 为没有样本的“符号 + 各脚叫法”组用接口放一个型号，存进 `donors/harvest/` 供同符号派生；4 个 Multisim 并行，每个只清理自己启动的进程（`msrun.PARALLEL`） | 不改 |
| `smoke.py`、`smoke.jsonl` | 批量冒烟验证：对只能移植或派生的型号各生成最小电路，跑 build、netcheck、simtest | 不改 |
| `lib_symbols.tsv` | 全库每个型号的符号键缓存（`mslib.symbols`），删掉会自动重建 | 不改 |
| `donors/` | 放手工搭好、含接口放不了的元件的 `.ms14`，`build.py` 从中移植元件 | 用户放文件 |
| `samples/` | 工具自带的回归样例电路（模拟元件、多单元等） | 不改 |
| `mcp_server.py` | MCP 服务（第 9 节） | 不改 |
| `ms14.py`、`msedit.py`、`route.py`、`msrun.py` | 文件编解码、XML 编辑、布线、调用 Multisim 的公共部分（`msrun` 管常驻会话） | 不改 |
| `msapi.ps1`、`msreport.ps1`、`msserver.ps1`、`check.ps1` | 32 位 PowerShell 调 Multisim 接口；`msserver.ps1` 是常驻会话 | 不改 |
| `wire_templates.xml` | 写连线用的 XML 模板 | **绝对不改** |
| `base.ms14` | 底板，所有元件从它派生。`build.py` 每次都核对它的哈希，被改动过就拒绝运行 | **绝对不改** |
| `specs/*.json` | 每道题的 spec | 你新建的 spec 放这里 |

## 3. 写 spec

在 `specs/` 下新建一个 UTF-8 编码的 JSON 文件，例如 `specs/my_circuit.json`。完整示例（全减器，74LS153 + 74LS00，已经在 Multisim 里仿真验证过）：

```json
{
  "switches": 3,
  "parts": [
    {"name": "U1", "role": "chip",  "lib": ["TTL", "74LS", "74LS153N"]},
    {"name": "U2", "role": "gate",  "lib": ["TTL", "74LS", "74LS00N"]},
    {"name": "D",  "role": "probe", "lib": ["Indicators", "PROBE", "PROBE_DIG_RED"]},
    {"name": "Bo", "role": "probe", "lib": ["Indicators", "PROBE", "PROBE_DIG_RED"]}
  ],
  "nets": {
    "VCC": ["VCC.VCC", "S1.3", "S2.3", "S3.3", "U1.2C1"],
    "0":   ["0.1", "S1.1", "S2.1", "S3.1", "U1.~1G", "U1.~2G", "U1.2C2"],
    "A":   ["S1.2", "U1.B"],
    "B":   ["S2.2", "U1.A"],
    "C":   ["S3.2", "U2.1A", "U2.1B", "U1.1C0", "U1.1C3", "U1.2C0", "U1.2C3"],
    "NC":  ["U2.1Y", "U1.1C1", "U1.1C2"],
    "Dn":  ["U1.1Y", "D.1"],
    "Bon": ["U1.2Y", "Bo.1"]
  },
  "truth": {
    "D":  "S1 ^ S2 ^ S3",
    "Bo": "(~S1 & (S2 | S3)) | (S2 & S3)"
  }
}
```

顶层只能有 `switches`、`parts`、`nets`、`truth`、`test`、`step` 六个键，`step` 是 test 里每个动作之间的时长，默认 `"2us"`，模拟电路按时间常数放长（如 `"100us"`）。组合电路写 `truth`（第 3.3 节）；时序电路（含触发器、计数器、移位寄存器、时钟源，或门电路接成反馈回路，如 RS 触发器）写 `test`（第 3.5 节），两者不能同时写。

### 3.1 `switches` 和 `parts`

- `switches`：输入开关（单刀双掷）的个数，0～26。生成后叫 S1、S2……，键盘切换键依次是 A、B、C……。开关不写进 `parts`。VCC 和地也不写进 `parts`，工具自动放。开关想叫别的名字（如 A、B、C），写成名字列表 `["A", "B", "C"]`，`build.py` 照名字生成，`truth` 里的 S1、S2… 依次指列表里的开关；开关两个拨向端反接（3 脚接地、1 脚接电源）只给提醒。
- `parts`：其余元件。同一种 role 按列表顺序排列。
- `name`：字母开头的英文名，不能重复（核对手工搭的电路时也接受中文名，如 `有效`）。芯片和门用 U1、U2……；指示灯直接用题目里的输出名，如 `D`、`Bo`、`Y`。不能用 `S数字`、`P数字`、`VCC`、`GND`、`0`。
- `role`：`chip`（主芯片，如 138、151、153、283、85、74、76、160、194、555）、`gate`（门电路，如 00、04、20、86）、`probe`（指示灯）、`display`（十六进制数码管）、`clock`（时钟源）、`seg7`（七段数码管）、`led`（发光二极管）、`part`（其他元件：电阻、电容、电感、晶体管、运放等）八选一。`clock` 可再写 `"freq"` 设定频率，写成 `"1Hz"`、`"1kHz"` 这样的字符串。电阻、电容、电感用 `*_VIRTUAL` 型号再写 `"value"` 设定取值，如 `"330"`、`"4.7k"`、`"10n"`。
- `lib`：Multisim 元件库的 组 / 系列 / 型号。常用的从下表照抄，表外的任何元件用 `python mslib.py 关键字` 在库目录里查（如 `python mslib.py LM555`、`python mslib.py LED_red`），输出里同时给出引脚名：

| 元件 | lib |
|---|---|
| 74LS00N 二输入与非门 | `["TTL", "74LS", "74LS00N"]` |
| 74LS02N 二输入或非门 | `["TTL", "74LS", "74LS02N"]` |
| 74LS04N 反相器 | `["TTL", "74LS", "74LS04N"]` |
| 74LS08N 二输入与门 | `["TTL", "74LS", "74LS08N"]` |
| 74LS10N 三输入与非门 | `["TTL", "74LS", "74LS10N"]` |
| 74LS11N 三输入与门 | `["TTL", "74LS", "74LS11N"]` |
| 74LS20N 四输入与非门 | `["TTL", "74LS", "74LS20N"]` |
| 74LS21N 四输入与门 | `["TTL", "74LS", "74LS21N"]` |
| 74LS27N 三输入或非门 | `["TTL", "74LS", "74LS27N"]` |
| 74LS32N 二输入或门 | `["TTL", "74LS", "74LS32N"]` |
| 74LS86N 二输入异或门 | `["TTL", "74LS", "74LS86N"]` |
| 74LS138N 3-8 线译码器 | `["TTL", "74LS", "74LS138N"]` |
| 74LS139N 2-4 线译码器 | `["TTL", "74LS", "74LS139N"]` |
| 74LS151N 8 选 1 数据选择器 | `["TTL", "74LS", "74LS151N"]` |
| 74LS153N 双 4 选 1 数据选择器 | `["TTL", "74LS", "74LS153N"]` |
| 74LS283N 4 位加法器 | `["TTL", "74LS", "74LS283N"]` |
| 74LS85N 4 位比较器 | `["TTL", "74LS", "74LS85N"]` |
| 74LS74N 双 D 触发器（上升沿） | `["TTL", "74LS", "74LS74N"]` |
| 74LS76N 双 JK 触发器（下降沿） | `["TTL", "74LS", "74LS76N"]` |
| 74LS112N 双 JK 触发器（下降沿）※ | `["TTL", "74LS", "74LS112N"]` |
| 74LS160N 同步十进制计数器 | `["TTL", "74LS", "74LS160N"]` |
| 74LS161N 同步十六进制计数器 ※ | `["TTL", "74LS", "74LS161N"]` |
| 74LS194N 双向移位寄存器 | `["TTL", "74LS", "74LS194N"]` |
| 74LS47N BCD-七段译码器（输出低电平点亮）※ | `["TTL", "74LS", "74LS47N"]` |
| 74LS148N 8-3 线优先编码器 ※ | `["TTL", "74LS", "74LS148N"]` |
| 74LS51N 与或非门 ※ | `["TTL", "74LS", "74LS51N"]` |
| 红色指示灯 | `["Indicators", "PROBE", "PROBE_DIG_RED"]` |
| 十六进制数码管（4 位输入，role 用 `display`） | `["Indicators", "HEX_DISPLAY", "DCD_HEX"]` |
| 时钟电压源（role 用 `clock`）※ | `["Sources", "SIGNAL_VOLTAGE_SOURCES", "CLOCK_VOLTAGE"]` |
| 七段数码管共阳极 / 共阴极（role 用 `seg7`） | `["Indicators", "HEX_DISPLAY", "SEVEN_SEG_COM_A"]` / `…_COM_K` |
| 电阻 / 电容 / 电感（role 用 `part`，配 `value`） | `["Basic", "RESISTOR", "RESISTOR_VIRTUAL"]` / `["Basic", "CAPACITOR", "CAPACITOR_VIRTUAL"]` / `["Basic", "INDUCTOR", "INDUCTOR_VIRTUAL"]` |
| 红色发光二极管（role 用 `led`，引脚 A 阳极、K 阴极） | `["Diodes", "LED", "LED_red"]` |
| 555 定时器（role 用 `chip`，电源脚 VCC、GND 画在符号上，照样连线） | `["Mixed", "TIMER", "LM555CN"]` |

还可以用：贴片封装（型号以 D 结尾，如 `74LS00D`，逻辑与 N 封装相同）；PROBE 系列其他颜色的指示灯；门电路、触发器同一片里的第 2 个及以后的单元，引脚写成 `U1.2A`、`U1.~2CLR`（把第 1 个单元引脚名里的 1 换成单元序号）。七段数码管的 `test` 期望值写成 a～g 各段亮灭的 7 位串，如显示 0 写 `"1111110"`。

标 ※ 的元件 speccheck 已能核对逻辑，但还没有在 Multisim 里实际生成并仿真验证过；用到时生成后必须按《测试规范.md》仿真确认，出问题把完整输出交给用户。

表外的元件用 `mslib.py` 查到的 lib 直接写，库里查不到的 speccheck 报错。没有逻辑模型的元件（电阻、555、晶体管等）speccheck 跳过逻辑核对，期望值交给 simtest 用 Multisim 仿真核对，所以这类电路必须写 `test`，期望值可以写测量项（《测试规范.md》“支持范围”）。

**元件怎么放进去**：`build.py` 先用 Multisim 接口 ReplaceComponent 放元件；接口放不了的系列和型号记在 `api_bad.json`（普通电阻电容电感、部分晶体管、光耦等 23 个系列和 25 个型号），这些元件从示例电路（Multisim 自带的示例、项目各实验的电路、`donors/` 文件夹）里找同型号的整个移植过来。示例里没有同型号时，改找符号相同、符号上各脚叫法也相同的样本型号移植，再把型号名、系列名、厂商、SPICE 模板和模型文本换成目标型号（同符号派生，数据取自元件库，2026-12-10 用 2N2369A 仿真验证）。`harvest.py` 已为没有样本的各组自动收集样本，存在 `donors/harvest/`。同符号样本没有时，再找各单元引脚叫法集合相同、符号画法不同的样本借用（仿真正确，图上符号与库里画法不同，build.py 会提示）。库里没有仿真模型的空壳型号（`mslib.no_model()`，如 FPGA、单片机和 BF908WR）当不了供体，选供体时自动排除。库模型文本开头可能带注释行，派生改模型名按行匹配。同组样本也找不到时 `build.py` 给出失败结论，请用户在 Multisim 里手工放一个该元件，保存成任意 `.ms14` 放进 `donors/` 再重跑。接口放其他元件时意外崩溃，`build.py` 把该型号记进 `api_bad.json` 后自动改用移植重来。

**门电路的规矩**：一片门电路芯片里的门按单元生成：`nets` 里用到 `U2.2A`、`U2.3Y` 时，`build.py` 自动生成 U2B、U2C 这些单元，引脚号、仿真模板按库里的单元映射填写，网表里显示为 U2B 等。用两个与非门时，既可以写同一片的 `U2.1A`、`U2.2A`，也可以在 `parts` 里放两片 74LS00N。

### 3.2 `nets`：怎么连线（可选）

不写 `nets` 就只放元件、不连线，`truth` 也不写，直接去第 4 节。

写 `nets` 时：键是网络名（随便起，只用来区分），值是这个网络连接的**全部**引脚，每个写成 `元件名.引脚名`。引脚名只从下表照抄：

| 元件 | 引脚名 |
|---|---|
| 开关 S1、S2…… | `3` 接 VCC，`1` 接地，`2` 是输出 |
| 电源 | `VCC.VCC` |
| 地 | `0.1`（元件名是数字 0，不是 GND） |
| 指示灯 | `1` |
| 所有门电路（00、02、04、08、10、11、20、21、27、32、86） | 输入 `1A` `1B`（三输入再加 `1C`，四输入再加 `1C` `1D`；04 只有 `1A`），输出 `1Y` |
| 74LS138N | 输入 `A` `B` `C`（A 是最低位），使能 `G1` `~G2A` `~G2B`；输出 `Y0`～`Y7`（低电平有效） |
| 74LS139N | 输入 `1A` `1B`，使能 `~1G`；输出 `1Y0`～`1Y3`（低电平有效） |
| 74LS151N | 数据 `D0`～`D7`，选择 `A` `B` `C`（A 是最低位），使能 `~G`；输出 `Y`、`~W`（Y 取反） |
| 74LS153N | 数据 `1C0`～`1C3`、`2C0`～`2C3`，选择 `A` `B`（A 是最低位，两组共用），使能 `~1G` `~2G`；输出 `1Y` `2Y` |
| 74LS283N | 加数 `A1`～`A4`、`B1`～`B4`（1 是最低位），进位输入 `C0`；输出 `SUM_1`～`SUM_4`、进位 `C4` |
| 74LS85N | `A0`～`A3`、`B0`～`B3`（0 是最低位），级联输入 `AGTB` `AEQB` `ALTB`；输出 `OAGTB` `OAEQB` `OALTB` |
| 74LS74N | 输入 `1D` `1CLK`，异步 `~1PR`（置 1）`~1CLR`（清零）；输出 `1Q` `~1Q` |
| 74LS76N、74LS112N | 输入 `1J` `1K` `1CLK`，异步 `~1PR` `~1CLR`；输出 `1Q` `~1Q` |
| 74LS160N、74LS161N | 预置数 `A` `B` `C` `D`（A 是最低位），使能 `ENP` `ENT`，`~LOAD` 同步置数，`~CLR` 异步清零，`CLK` 上升沿；输出 `QA`～`QD`、进位 `RCO` |
| 74LS194N | 并行输入 `A`～`D`，右移输入 `SR`（移入 QA），左移输入 `SL`（移入 QD），方式 `S1` `S0`（S1 S0 = 00 保持、01 右移、10 左移、11 置数），`~CLR` 异步清零，`CLK` 上升沿；输出 `QA`～`QD` |
| 数码管 DCD_HEX | `1`～`4`，`1` 是最低位（权 1），`4` 是最高位（权 8） |
| 74LS47N | BCD 输入 `A` `B` `C` `D`（A 是最低位），`~LT` `~RBI` `~BI/RBO`；段输出 `OA`～`OG`（低电平点亮） |
| 74LS148N | 输入 `D0`～`D7`（低电平有效，D7 优先），使能 `EI`；输出 `A2` `A1` `A0`（反码）、`GS`、`EO` |
| 74LS51N | `1A`～`1F` → `1Y` = 非(1A·1B·1C + 1D·1E·1F)；`2A`～`2D` → `2Y` = 非(2A·2B + 2C·2D) |
| 七段数码管 | 段脚 `A`～`G`，公共端 `COM` |
| 时钟源 CLOCK_VOLTAGE | `1` 是输出，`2` 必须接地 |
| 电阻、电容、电感 `*_VIRTUAL` | `1`、`2` |
| 发光二极管 LED_red 等 | `A` 阳极，`K` 阴极 |
| 555 定时器 LM555CN | `VCC` `GND` `RST` `CON` `THR` `TRI` `DIS` `OUT` |
| 表外元件 | `python mslib.py 型号` 输出的“引脚”一栏 |

名字里的 `~` 表示低电平有效（符号上画横线的脚）。数字芯片隐藏的 VCC、GND 电源脚不写，Multisim 自动接上；555 这类电源脚画在符号上的芯片照样把 `U1.VCC`、`U1.GND` 写进电源和地网络。上面第 1 条以外的接法规则只对有逻辑模型的数字元件逐条检查，模拟元件的接法由 simtest 仿真把关。

接法规则（speccheck 会逐条查）：

1. 必须有一个网络含 `VCC.VCC`，另一个网络含 `0.1`。
2. 每个开关的 `3` 放进 VCC 网络，`1` 放进地网络，`2` 放进它驱动的那个网络。
3. 每个指示灯的 `1` 都要接到某个网络。
4. 一个引脚只能出现在一个网络里；一个网络至少两个引脚。
5. 每个网络恰好一个信号源（开关输出 `2`、芯片输出、VCC 或地）。两个输出接在一起是短路；网络里只有输入脚是悬空。
6. 芯片的使能脚、用不到的数据脚明确接 VCC 或地。例如 74LS138 的 `G1` 接 VCC、`~G2A` `~G2B` 接地；74LS151 的 `~G` 接地；74LS153 的 `~1G` `~2G` 接地。没接的输入 speccheck 会按 TTL 悬空为高电平计算并给 `提醒：`。

### 3.3 `truth`：期望输出（组合电路写了 nets 就必须写）

键是每个指示灯的 `name`，一个不多一个不少。值二选一：

- **表达式**（推荐）：只能用 `S1`…`Sn`、`0`、`1`、括号和四种运算：`~` 非、`&` 与、`|` 或、`^` 异或。例如 `"S1 ^ S2 ^ S3"`、`"(~S1 & S2) | S3"`。不能用 `+`、`*`、`!`、`and`、`not`。
- **表格串**：由 `0`、`1`、`x` 组成，长度正好是 2 的开关数次方。第 k 个字符（从 0 数）是 S1…Sn 拼成二进制数 k 时的输出，**S1 是最高位**。例如 3 个开关的异或是 `"01101001"`。不会出现的输入组合写 `x`，不参与比对。

含义：开关拨到 VCC 一侧为 1，拨到地一侧为 0；指示灯亮为 1。`truth` 要从题目要求推出来（真值表或化简后的表达式），**不能**照着自己写的接线反推，否则检查形同虚设。

### 3.4 检查 spec

```bash
python speccheck.py specs/my_circuit.json
```

不开 Multisim，一两秒出结果。它查写法、引脚名、第 3.2 节的接法规则，再按芯片逻辑把每种开关组合算一遍，与 `truth` 逐行比对。

- `结论：spec 通过。逻辑核对：N 种开关组合全部与 truth 一致` → 去第 4 节。通过时还会打印一张测试表，留着第 5 节给用户用。
- `结论：spec 通过。逻辑未核对：…` → 用了表外的芯片。可以继续，但最后必须告诉用户“逻辑没有自动核对”。
- `结论：spec 有 N 处错误` → 逐条看 `错误：` 行改 spec，改完重跑。出现“逻辑不符”时，先按题目重新核对 `truth`，确认 `truth` 没错再查接线；输出里列出的那几行开关组合就是线索。

### 3.5 `test`：时序电路的逐步测试（时序电路写了 nets 就必须写）

时序电路的输出取决于之前的操作，不能用真值表，改为按顺序写出操作步骤和每步之后的期望输出。仿真开始时所有开关在接地一侧（0），触发器和计数器按 0 算。`test` 是列表，每一项是一步：

| 写法 | 含义 |
|---|---|
| `{"set": {"S1": 1, "S2": 0}, "expect": {"Q": 1}}` | 把开关拨到给定值，之后检查输出 |
| `{"pulse": "S5", "expect": {"Q": 0}}` | 开关 S5 来一个脉冲（拨到 1 再拨回 0，拨之前必须是 0），之后检查输出 |
| `{"pulse": "S3", "times": 8, "expect_each": {"Q1": [1, 0, 1, 0, 1, 0, 1, 0]}}` | 连续 8 个脉冲，列表给出每个脉冲之后的输出 |
| `{"expect": {"Q": 1}}` | 不操作，只检查 |

每一步可加 `"note": "说明文字"`，会出现在测试表里。期望值：指示灯写 0、1，数码管写 0～15，不关心写 `"x"`。示例见 `specs/实验四_4_分频电路.json`。和 `truth` 一样，`test` 的期望值必须按题意推出，不能照着接线反推。

speccheck 通过时打印逐步操作表：开头写明仿真前全部开关点到接地一侧，每个脉冲拆成“点到 1”“点回 0”两行，每行列出做完后全部开关的位置和各灯亮灭，变化处加粗。`simtest.py` 按同一份 `test` 在后台自动核对。

## 4. 生成文件

```bash
python build.py specs/my_circuit.json "完整输出路径/my_circuit.ms14"
```

运行 15～60 秒。它依次打印 `== 第 1 步`～`== 第 4 步`：检查 spec（不通过就不启动 Multisim）、Multisim 放元件、摆位置和连线、自查（元件齐全、多行文本完好）。

- `结论：成功。下一步核对连通性：python netcheck.py …` → 照着这行运行 netcheck（第 5 节）。
- `结论：成功。没写 nets，只放了元件` → 跳过 netcheck，去第 5 节第 3 步。
- `结论：没有写。… 已存在，而且不是本工具上次写出的原样` → 用户可能在 Multisim 里保存过这个文件。先问用户能否覆盖，并请用户在 Multisim 里**不保存**关掉它；用户同意后，在命令末尾加 `--force` 重跑。没有用户同意，绝不加 `--force`。
- 其他 `结论：失败。…` → 见第 6 节。

输出路径可以含中文；输出目录必须已经存在。

## 5. 核对与交付（写了 nets 时全部必做）

| 步骤 | 命令或动作 | 成功标准 |
|---|---|---|
| 1 | `python netcheck.py "输出.ms14" specs/my_circuit.json` | `结论：网表与 spec 一致` |
| 2 | 不一致时：看 `missing`（spec 有、文件里没有）和 `extra`（文件里有、spec 没有），把输出原样交给用户，不要手改文件 | — |
| 3 | 可选：`python figure.py image "输出.ms14" "电路图.png"` | `结论：成功` |
| 4 | **必做**：`python simtest.py "输出.ms14" specs/my_circuit.json`，做法与支持范围见项目根目录《测试规范.md》 | `结论：仿真结果与测试表全部一致` |

第 4 步不能省：netcheck 只证明连线与 spec 一致，speccheck 只证明 spec 的逻辑与 `truth` 一致，两者都发现不了 Multisim 自己的仿真问题。simtest 报某一步不一致时，只根据那一步定位问题。

导电路图时输出只含电路本身（四周留一格白边），已放大 3 倍，不要再自己截屏或裁图。

### 5.1 可选：把电路图插进实验报告

只在用户要写报告时做。需要 pywin32 和 Microsoft Word。

```bash
python figure.py insert "完整路径\报告.docx" "完整路径\电路图.png" --section "（五）" --nth 2 --caption "图注文字"
```

- `--section`：题目标题的开头，原样抄报告里的写法，如 `（五）`。
- `--nth`：这道题之后第几个以“电路图”结尾的小节。一道题有“1. 2.”两个小题时，第二小题的电路图就是 `--nth 2`。
- `--caption`：只在新插图时用；那里原来有图时原位替换，图注保持不变。
- 报告还没有“电路图”小节时，加 `--anchor "画出所设计的逻辑电路图"`（抄题目下提示句的开头），图放在这句后面。
- 脚本自己会做三件事：确认 `Word.Application` 指向 Microsoft Word（被 WPS 接管就拒绝）、确认报告没被别的程序打开（打开着就报错，请用户保存并关闭）、在报告旁的 `Legacy` 文件夹里留一份插图前备份。
- 输出 `替换：…` 或 `新插：…`（后面附带备份路径）和 `结论：成功` 才算成功。

### 5.2 从题目到交付的全流程

用户只给题目（或报告、指导书）时按这张表一次做完，每步满足成功标准才往下走：

| 步骤 | 做什么 | 成功标准 |
|---|---|---|
| 0 | `python doctor.py` | `结论：环境可用` |
| 1 | 读题，定输入（开关）和输出（指示灯）变量，从题意推出真值表或表达式；选芯片，用题目指定的型号 | 真值表覆盖全部输入组合 |
| 2 | 推出每个芯片引脚接什么，写成 spec（第 3 节，含 `nets` 和 `truth`） | — |
| 3 | `python speccheck.py spec.json` | `结论：spec 通过。逻辑核对：…全部与 truth 一致` |
| 4 | `python build.py spec.json 输出.ms14` | `结论：成功` |
| 5 | `python netcheck.py 输出.ms14 spec.json` | `结论：网表与 spec 一致` |
| 6 | 可选：`python figure.py image 输出.ms14 电路图.png`，再按 5.1 插报告 | 见 5.1 |
| 7 | `python simtest.py 输出.ms14 spec.json`，见《测试规范.md》 | `结论：仿真结果与测试表全部一致` |

第 1、2 步是设计，需要你自己推导；第 3～7 步全是固定命令。

## 6. 出错了怎么办

先找输出里的 `结论：` 行，按下表处理。表里没有的情况，把完整输出原样交给用户。

| 现象 | 原因 | 处理 |
|---|---|---|
| speccheck 的各种 `错误：` | spec 写错 | 照每条 `错误：` 的提示改 spec，重跑 speccheck |
| `替换到 parts 第 N 项 … 时接口崩溃` | 那一项的 `lib` 在库里不存在 | 对照 3.1 的表改那一项；表里没有就问用户 |
| `找不到引脚 X（… 的引脚有：…）` | 表外芯片的引脚名写错 | 从括号里给出的引脚名中选正确的，改 spec |
| `开关太多` / `指示灯太多，A 纸放不下` | 图纸放不下 | 告诉用户，不要改图纸尺寸 |
| `自动布线走不通（…）` | 已经自动换过多种布线顺序仍走不通 | 门电路的输入可以互换：把报错网络所接的那个门的输入脚分配换个顺序（如 `1A` 与 `1B` 对调），speccheck 通过后重跑 build；还不行就告诉用户 |
| `工具内部错误` | 工具本身的问题 | 不要自己修，把完整输出交给用户 |
| `base.ms14 被改动过` | 底板被改 | 在本目录运行 `git checkout -- base.ms14`，重跑 |
| `生成结果里有 N 处多行文本被压平` 或 `元件 … 对不上` | 工具本身的问题 | 不要自己修，把完整输出交给用户 |
| netcheck 结论“不一致” | 布线有误 | 把 netcheck 输出原样交给用户，不要手改文件 |
| 用户说仿真报 `Invalid subckt definition`、`Unmatched ".ENDS"`、`gminsteps` 等 SPICE 错误，开关拨不动 | 2026-11-13 之前生成的旧文件，属性里的多行文本被压成了单行（第 8 节第 7 条） | 优先用 build.py 重新生成；必须保留旧文件时运行 `python restore_ws.py 旧文件.ms14 还原后.ms14 base.ms14`（可再加一份含同类芯片、能正常仿真的电路作参考），看到 `结论：成功` 才算成功 |
| 命令超过 5 分钟没有结束，或 doctor 报残留进程 | Multisim 接口卡住 | 结束命令，运行 `python doctor.py --kill-orphans`，重跑一次；还不行就告诉用户 |

## 7. 绝对不要做的事

1. **不要同时运行两个会调 Multisim 的命令**（build.py、netcheck.py、figure.py image、simtest.py、mkspec.py、checkall.py、libscan.py、harvest.py、smoke.py、check.ps1、msreport.ps1），**包括别的会话里的**。每个命令结束时会关掉运行期间新出现的 Multisim 进程，并行运行会互相关掉对方，接口随之崩溃，build.py 还会把无辜的型号记进 `api_bad.json`、`.written.json` 也会被交替写乱（2026-12-10 两个会话混跑时出过这事）。一个跑完再跑下一个；开跑前先确认没有 multisim.exe 进程。
2. **不要在没有用户同意时加 `--force`**，也不要先删掉输出文件来绕过覆盖检查。
3. **不要强制结束用户自己开着的 Multisim 窗口**。需要清残留只用 `python doctor.py --kill-orphans`。
4. **不要修改 `base.ms14`、`wire_templates.xml` 和任何脚本**。需要的功能没有，就告诉用户。唯一例外是 `simtest.py`：按项目根目录《测试规范.md》扩展支持范围时可以修改，改后先用已确认正确的电路验证。
5. **不要用 `ReplaceComponent` 直接替换芯片，不要自己另写调用 Multisim 接口的脚本**。只能替换开关类占位，替换芯片会让接口崩溃；COM 方法的返回值必须先赋给变量再用；接口放不了的系列（`api_bad.json`）改用元件移植。`build.py` 已经按这些规矩做好。
6. **不要在 spec 里写坐标**。位置由 `build.py` 计算；要调布局，只改 `build.py` 里的 `LAYOUT` 常量，并告诉用户改了哪个值。
7. **不要手工往 XML 里写连线或改生成的文件**。要改连线就改 spec 重新生成。
8. **不要改图纸尺寸**。用户只用默认 A 纸。
9. **不要照着接线反推 `truth`**。`truth` 必须来自题目要求。
10. **不要用 WPS 打开或处理报告**，只用 Microsoft Word。

## 8. 原理速览（排查疑难问题时再读）

1. `.ms14` = 签名 `MSMCompressedElectronicsWorkbenchXML` + 总大小头 + 若干块；每块是 PKWARE DCL implode 压缩的 XML，块头写着解压/压缩大小。`python ms14.py decode a.ms14 a.xml` 可以解出来看。
2. 每个元件在 XML 里由三部分组成：`Elements` 下的 `CiComponent`（逻辑元件）、若干 `CiPort`（引脚），以及 `Components/CODComposite/Objects` 下的符号图形（`CIITSymbolComp` 或开关用的 `CIITAnimationSymbolComp`），彼此用数字 ID 互相引用。`msedit.clone` 复制元件时会把这些 ID 全部换新。
3. 元件的符号、引脚、仿真模型都来自 Multisim 的元件库，手写不现实，所以由 Multisim 的 `ReplaceComponent` 填进来。
4. 开关符号带 `OrientationFlip=2`，替换出来的元件会继承这个翻转，所以占位在替换前先扶正、把该标志清零。开关自己保留 `OrientationFlip=2`，那是它的正常朝向。
5. 普通元件的位置写在符号自身的 `Transformer-M20/M21` 上；开关符号没有自身变换，位置分散在各子对象上，以 `CIITSymbolBorderRect` 为基准移动。
6. 连线：`route.py` 在 9 单位网格上布线（A*，拐弯代价高、交叉代价低），多引脚网络长成斯坦纳树、在 T 形分叉处放结点；逐个网络贪心布线，某个网络被先走的线堵死时，`build.py` 把它排到最前面整张图重布；VCC 和地先为每列开关各拉一条竖直总线再水平接到每个开关。`msedit.wire_net` 按 `wire_templates.xml` 写出每条线（`CIITLinkComp`，点列 + 两端外部引脚）、结点（`CODPinComp`）、网标和网络（`CiNode`），并在引脚连接器与外部引脚的 `ConnectList` 里双向登记。
7. 多行属性值：元件仿真模型（`.SUBCKT … .ENDS`）、开关交互模型（`* !!!BEGIN-INTERACT`）、仿真设置（`list{IsEnabled:long{0}` 换行 `gminsteps:long{10}` …）都是多行文本，Multisim 把换行原样写在属性值里。按 XML 标准，解析器会把属性里的每个换行、回车、制表符换成一个空格，写回后 SPICE 把多行语句当成一行解析而报错。`msedit.Circuit` 解析前已把属性里的这三种字符转义成 `&#10;` 等，写回时再还原成原始字符，与 Multisim 自己保存的格式一致。`base.ms14` 曾在这项修正之前被写回过，83 处这类文本被压平，2026-11-13 已用 `restore_ws.py` 从完好的文件找回（去掉空白后内容与修复前完全相同）。规范化是一个字符换一个空格，“压平后的样子”与原文一一对应，所以能精确还原。为防再次发生，`build.py` 写出前检查结果里有没有被压平的文本，并核对 `base.ms14` 的哈希。
8. 部分中文文件名会让 Multisim 接口抛 `AccessViolationException`，PowerShell 直接崩溃、来不及清理，留下无窗口的 `/SimServer` 进程。`msrun.py` 因此先把文件复制成英文名再交给 Multisim，运行结束后由 Python 关掉本次新出现的 Multisim 进程。`lib` 在库里不存在时接口也是这样崩溃，`build.py` 据已经替换成功的占位推断是哪一项。
9. 覆盖保护：`build.py` 把每次写出的文件路径和哈希记在本目录的 `.written.json`。输出文件已存在时，哈希与记录相同才直接覆盖；不同说明文件在别处被保存过，需要 `--force`。
10. 元件移植：`msedit.adopt` 把示例电路里的元件连同引脚、符号整个搬进来，全部 ID 换新，元件的所属电路（`Circuit`）改指本电路，仿真模型（`CiModel`，电路级对象）本电路有同名的就共用，没有就一起搬进来挂到 `CiCircuit` 的模型列表。所属电路不改指时文件能打开、能导网表，但 Multisim 关闭文件时访问越界崩溃。取值由 `msapi.ps1` 的 `VAL` 行调接口 `RLCValue` 设定。
11. 多单元元件：一片芯片的第 2 个及以后的单元在文件里是一个独立元件，端口仍叫 1A、1B……，单元身份只记在 RefDes 管理器的记录里：编号与第 1 个单元相同，`IRSection` 写单元字母，`IRSectionID` 写单元序号，`SpiceTemplate` 换成该单元的引脚名和实例后缀，`PinOrderIR`、`PinNumbersIR` 写该单元的引脚名和物理引脚号。引脚名和引脚号取自库里的 `SYS_MAPPING_COMP_SYMBOL`（各单元引脚名）和 `SYS_MAPPING_COMP_PACKAGE`（按元件 `Pinout` 逻辑顺序给出的物理引脚号），由 `mslib.sections` 查询并缓存；推导规则已用项目里手工搭的电路逐项核对（引脚 41 处、模板 14 处全部一致）。
12. 常驻会话：`msserver.ps1` 启动一次 Multisim，之后逐条执行 `netlist`、`deck`、`sim` 命令，`msrun.call` 驱动它。导网表和导仿真网表用会话 main，跑仿真用会话 sim：同一个 Multisim 跑过原生仿真后，再跑命令行瞬态分析会卡死。会话中途崩溃时自动换新会话重做一次，每个会话只关自己启动的进程。

## 9. MCP 服务

`mcp_server.py` 把本工具包成 stdio MCP 服务，只用 Python 标准库。注册（Claude Code）：

```bash
claude mcp add ms14gen -- python 完整路径/ms14gen/mcp_server.py
```

其他客户端（Codex、DeepSeek 等）按各自的 MCP 配置方式，命令写 `python`，参数写 `mcp_server.py` 的完整路径。工具出错时返回 `isError: true` 和完整输出，判断规则与命令行相同。

| 工具 | 参数 | 对应 |
|---|---|---|
| `doctor` | `kill_orphans` | 第 1 节 |
| `check_spec` | `spec` | 第 3.4 节 |
| `build_circuit` | `spec`、`output`、`overwrite` | 第 4 节；`overwrite=true` 等于 `--force`，只在用户同意后传 |
| `check_connectivity` | `ms14`、`spec` | 第 5 节第 1 步，返回 `ok` 为 true 才算一致 |
| `export_netlist` | `ms14` | 导出网表 |
| `export_image` | `ms14`、`output` | 导出整页 PNG |
| `export_figure` | `ms14`、`output` | 第 5 节第 3 步 |
| `insert_figure` | `docx`、`png`、`section`、`nth`、`caption`、`anchor` | 第 5.1 节 |
| `list_components` | `ms14` | 打开文件列出元件 |
| `restore_ws` | `ms14`、`output`、`refs` | 第 6 节修旧文件 |
| `decode_ms14` / `encode_ms14` | 输入、`output` | `.ms14` 与 XML 互转 |

所有路径用完整路径。调 Multisim 的工具每次 15～60 秒，第 7 节的规矩照样适用，同样不能并行调用。
