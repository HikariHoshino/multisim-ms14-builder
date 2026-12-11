"""不开 Multisim 检查 spec：先查写法和接法，再按芯片逻辑仿真，与期望输出逐行比对。

用法：python speccheck.py spec.json
最后一行以“结论：”开头。退出码 0 = 可以交给 build.py；1 = 有错误，按列出的每一条改 spec 后重跑。
build.py 开头会自动调用这里，不通过就不启动 Multisim。

写了 nets 就必须写期望输出：组合电路写 truth，时序电路（有触发器、计数器、移位寄存器、时钟源或反馈回路）写 test。

truth：键是每个指示灯的名字，值二选一：
  表格串："01101001"，长度 = 2 的开关数次方，第 k 个字符是 S1…Sn 组成二进制数 k 时的输出，S1 是最高位；
          不会出现的组合写 x。
  表达式："S1 ^ S2 ^ S3"，只能用 S1…Sn、0、1、括号和 ~（非）、&（与）、|（或）、^（异或）。

test：一个列表，按顺序一步步操作，每步之后核对输出。每一步是下面之一，都可以带 expect 和 note（说明文字）：
  {"set": {"S1": 0, "S2": 1}, "expect": {"Q": 1}}       同时拨这几个开关
  {"pulse": "S3", "expect": {"Q": 0}}                   开关 S3 从 0 拨到 1 再拨回 0，即一个完整脉冲
  {"pulse": "CLK", "times": 3, "expect_each": {"H": [1, 2, 3]}}
                                                        时钟源或开关连续来 times 个脉冲，expect_each 给出每个脉冲后的值
  {"expect": {"H": 0}}                                  不操作，只核对
  上升沿触发的芯片在“拨到 1”那一下动作，下降沿触发的（74LS76N、74LS112N）在“拨回 0”那一下动作。
  上电时所有触发器、计数器按 0 计算；Multisim 里上电状态可能不同，所以 test 第一步最好先清零或置数。
  expect 里指示灯写 0/1，数码管写 0～15 的整数（它显示的十六进制数），不关心的写 "x"。
开关拨到 VCC 一侧为 1，拨到地一侧为 0；指示灯亮为 1。

含模拟元件或没有逻辑模型的元件（role 为 part、led，或型号不在逻辑表里的芯片）时，逻辑核对跳过，只查写法和接法，
期望值交给 simtest.py 用 Multisim 实际仿真核对。这时 test 还可以用：
  {"wait": "10ms", "expect": {...}}                    不动输入，让时间往前走一段再核对（等电容充电、等振荡起来）
  {"set": {"V1": 3.3}}                                 把电压源 V1 设成 3.3 V（V1 是 parts 里的电压源）
  expect 的键除了指示灯、数码管、LED，还可以写测量：
    "V(R1.2)"         R1 的 2 脚对地电压（V）       "V(R1.1,R1.2)"  两个引脚之间的电压
    "I(LED1.A)"       流进 LED1 的 A 脚的电流（A）  "F(U1.OUT)"     这一步时间窗内 U1 的 OUT 脚信号频率（Hz）
  测量的期望值写数（允许 ±5%）或 [下限, 上限]。LED 的期望值写 0/1，流过的电流超过 LED_ON 算亮。
spec 顶层可以写 "step": "1ms"，是每个开关动作之间的时间，默认 "2us"；模拟电路要按时间常数放长。
"""
import ast
import json
import re
import sys


def _gate(n, f):
    ins = ["1" + "ABCD"[i] for i in range(n)]
    return ins, ["1Y"], lambda v: {"1Y": f([v[p] for p in ins])}


def _nand(a): return 1 - all(a)
def _and(a): return int(all(a))
def _nor(a): return 1 - any(a)
def _or(a): return int(any(a))


def _138(v):
    on = v["G1"] and not v["~G2A"] and not v["~G2B"]
    k = v["C"] * 4 + v["B"] * 2 + v["A"]
    return {"Y%d" % i: 0 if on and i == k else 1 for i in range(8)}


def _139(v):
    k = v["1B"] * 2 + v["1A"]
    return {"1Y%d" % i: 0 if not v["~1G"] and i == k else 1 for i in range(4)}


def _151(v):
    y = 0 if v["~G"] else v["D%d" % (v["C"] * 4 + v["B"] * 2 + v["A"])]
    return {"Y": y, "~W": 1 - y}


def _153(v):
    k = "%d" % (v["B"] * 2 + v["A"])
    return {"1Y": 0 if v["~1G"] else v["1C" + k], "2Y": 0 if v["~2G"] else v["2C" + k]}


def _283(v):
    s = sum((v["A%d" % i] + v["B%d" % i]) << (i - 1) for i in range(1, 5)) + v["C0"]
    out = {"SUM_%d" % i: (s >> (i - 1)) & 1 for i in range(1, 5)}
    out["C4"] = (s >> 4) & 1
    return out


def _51(v):
    return {"1Y": 1 - (v["1A"] & v["1B"] & v["1C"] | v["1D"] & v["1E"] & v["1F"]),
            "2Y": 1 - (v["2A"] & v["2B"] | v["2C"] & v["2D"])}


def _148(v):
    """8-3 线优先编码器，输入输出都低电平有效，D7 优先级最高。"""
    if v["EI"]:
        return {"A2": 1, "A1": 1, "A0": 1, "GS": 1, "EO": 1}
    k = next((i for i in range(7, -1, -1) if not v["D%d" % i]), None)
    if k is None:
        return {"A2": 1, "A1": 1, "A0": 1, "GS": 1, "EO": 0}
    return {"A2": 1 - (k >> 2 & 1), "A1": 1 - (k >> 1 & 1), "A0": 1 - (k & 1), "GS": 0, "EO": 1}


# 74LS47 显示 0～15 时各段（a～g）是否点亮，取自 Multisim 74LS47 模型的真值表；输出低电平点亮
_SEG47 = ["1111110", "0110000", "1101101", "1111001", "0110011", "1011011", "0011111", "1110000",
          "1111111", "1110011", "0001101", "0011001", "0100011", "1001011", "0001111", "0000000"]


def _47(v):
    k = v["D"] * 8 + v["C"] * 4 + v["B"] * 2 + v["A"]
    if not v["~BI/RBO"]:
        on = "0000000"
    elif not v["~LT"]:
        on = "1111111"
    elif not v["~RBI"] and k == 0:
        on = "0000000"
    else:
        on = _SEG47[k]
    return {"O" + s: 1 - int(b) for s, b in zip("ABCDEFG", on)}


def _85(v):
    a = sum(v["A%d" % i] << i for i in range(4))
    b = sum(v["B%d" % i] << i for i in range(4))
    if a != b:
        return {"OAGTB": int(a > b), "OAEQB": 0, "OALTB": int(a < b)}
    if v["AEQB"]:
        return {"OAGTB": 0, "OAEQB": 1, "OALTB": 0}
    return {"OAGTB": 1 - v["ALTB"], "OAEQB": 0, "OALTB": 1 - v["AGTB"]}


# 型号: (输入引脚, 输出引脚, 逻辑)。引脚名取自 Multisim 14.3 元件库的符号（74LS 库带 N 的版本）。
# 门电路、触发器这里只写第 1 个单元（1A、1B…、1Y）；同一片的其他单元（2A、2Y……）按 SECTIONS 自动展开。
CHIPS = {
    "74LS00N": _gate(2, _nand), "74LS02N": _gate(2, _nor), "74LS04N": _gate(1, lambda a: 1 - a[0]),
    "74LS08N": _gate(2, _and), "74LS10N": _gate(3, _nand), "74LS11N": _gate(3, _and),
    "74LS20N": _gate(4, _nand), "74LS21N": _gate(4, _and), "74LS27N": _gate(3, _nor),
    "74LS32N": _gate(2, _or), "74LS86N": _gate(2, lambda a: a[0] ^ a[1]),
    "74LS138N": (["A", "B", "C", "G1", "~G2A", "~G2B"], ["Y%d" % i for i in range(8)], _138),
    "74LS139N": (["1A", "1B", "~1G"], ["1Y%d" % i for i in range(4)], _139),
    "74LS151N": (["D%d" % i for i in range(8)] + ["A", "B", "C", "~G"], ["Y", "~W"], _151),
    "74LS153N": (["1C%d" % i for i in range(4)] + ["2C%d" % i for i in range(4)] + ["A", "B", "~1G", "~2G"],
                 ["1Y", "2Y"], _153),
    "74LS283N": (["A%d" % i for i in range(1, 5)] + ["B%d" % i for i in range(1, 5)] + ["C0"],
                 ["SUM_%d" % i for i in range(1, 5)] + ["C4"], _283),
    "74LS85N": (["A%d" % i for i in range(4)] + ["B%d" % i for i in range(4)] + ["AGTB", "AEQB", "ALTB"],
                ["OAGTB", "OAEQB", "OALTB"], _85),
    "74LS47N": (["A", "B", "C", "D", "~LT", "~RBI", "~BI/RBO"], ["O" + s for s in "ABCDEFG"], _47),
    "74LS148N": (["EI"] + ["D%d" % i for i in range(8)], ["A2", "A1", "A0", "GS", "EO"], _148),
    "74LS51N": (["1A", "1B", "1C", "1D", "1E", "1F", "2A", "2B", "2C", "2D"], ["1Y", "2Y"], _51),
}
# 一片里有几个相同单元：第 k 个单元的引脚名把第 1 个单元引脚名里的第一个 1 换成 k（1A→2A，~1CLR→~2CLR）
SECTIONS = {"74LS00N": 4, "74LS02N": 4, "74LS04N": 6, "74LS08N": 4, "74LS10N": 3, "74LS11N": 3, "74LS20N": 2,
            "74LS21N": 2, "74LS27N": 3, "74LS32N": 4, "74LS86N": 4, "74LS139N": 2,
            "74LS74N": 2, "74LS76N": 2, "74LS112N": 2}


def _sec(pin, k):
    return pin.replace("1", str(k), 1)
class Seq:
    """时序芯片：clk 引脚在 edge（1 上升沿，0 下降沿）时按 nxt 更新状态；asyn 处理异步清零、置位；out 给出输出。"""
    def __init__(self, ins, outs, clk, edge, init, nxt, asyn, out):
        self.ins, self.outs, self.clk, self.edge, self.init = ins, outs, clk, edge, init
        self.nxt, self.asyn, self.out = nxt, asyn, out


def _ff_asyn(s, v):
    if not v["~1PR"] and v["~1CLR"]:
        return 1
    if not v["~1CLR"] and v["~1PR"]:
        return 0
    return s


def _ff_out(s, v):
    if not v["~1PR"] and not v["~1CLR"]:
        return {"1Q": 1, "~1Q": 1}
    return {"1Q": s, "~1Q": 1 - s}


def _jk(s, v):
    j, k = v["1J"], v["1K"]
    return s if not j and not k else 0 if not j else 1 if not k else 1 - s


def _cnt(mod):
    def nxt(s, v):
        if not v["~LOAD"]:
            return v["D"] * 8 + v["C"] * 4 + v["B"] * 2 + v["A"]
        if v["ENP"] and v["ENT"]:
            return 0 if s == mod - 1 else (s + 1) % 16
        return s
    return nxt


def _cnt_out(mod):
    return lambda s, v: {"QA": s & 1, "QB": (s >> 1) & 1, "QC": (s >> 2) & 1, "QD": (s >> 3) & 1,
                         "RCO": int(bool(v["ENT"]) and s == mod - 1)}


def _194(s, v):
    a, b, c, d = s
    mode = v["S1"] * 2 + v["S0"]
    if mode == 1:                                   # 右移：SR → QA → QB → QC → QD
        return (v["SR"], a, b, c)
    if mode == 2:                                   # 左移：SL → QD → QC → QB → QA
        return (b, c, d, v["SL"])
    if mode == 3:
        return (v["A"], v["B"], v["C"], v["D"])
    return s


_CNT_IN = ["A", "B", "C", "D", "ENP", "ENT", "~LOAD", "~CLR", "CLK"]
_FF_IN = ["~1PR", "~1CLR", "1CLK"]
SEQ = {
    "74LS74N": Seq(["1D"] + _FF_IN, ["1Q", "~1Q"], "1CLK", 1, 0, lambda s, v: v["1D"], _ff_asyn, _ff_out),
    "74LS76N": Seq(["1J", "1K"] + _FF_IN, ["1Q", "~1Q"], "1CLK", 0, 0, _jk, _ff_asyn, _ff_out),
    "74LS112N": Seq(["1J", "1K"] + _FF_IN, ["1Q", "~1Q"], "1CLK", 0, 0, _jk, _ff_asyn, _ff_out),
    "74LS160N": Seq(_CNT_IN, ["QA", "QB", "QC", "QD", "RCO"], "CLK", 1, 0, _cnt(10),
                    lambda s, v: 0 if not v["~CLR"] else s, _cnt_out(10)),
    "74LS161N": Seq(_CNT_IN, ["QA", "QB", "QC", "QD", "RCO"], "CLK", 1, 0, _cnt(16),
                    lambda s, v: 0 if not v["~CLR"] else s, _cnt_out(16)),
    "74LS194N": Seq(["A", "B", "C", "D", "SL", "SR", "S0", "S1", "~CLR", "CLK"], ["QA", "QB", "QC", "QD"], "CLK", 1,
                    (0, 0, 0, 0), _194, lambda s, v: (0, 0, 0, 0) if not v["~CLR"] else s,
                    lambda s, v: dict(zip(["QA", "QB", "QC", "QD"], s))),
}
PROBE_LIB = ["Indicators", "PROBE", "PROBE_DIG_RED"]
DISPLAY_LIB = ["Indicators", "HEX_DISPLAY", "DCD_HEX"]
CLOCK_LIB = ["Sources", "SIGNAL_VOLTAGE_SOURCES", "CLOCK_VOLTAGE"]
SEG7_LIB = ["Indicators", "HEX_DISPLAY", "SEVEN_SEG_COM_A"]
ROLE_LIB = {"probe": PROBE_LIB, "display": DISPLAY_LIB, "clock": CLOCK_LIB, "seg7": SEG7_LIB}
ROLE_NAME = {"probe": "指示灯", "display": "数码管", "clock": "时钟源", "seg7": "七段数码管"}
ROLES = ("chip", "gate", "probe", "display", "clock", "seg7", "led", "part")
OUT_ROLES = ("probe", "display", "seg7", "led")
SEG7_PINS = ["A", "B", "C", "D", "E", "F", "G"]
LIMIT = 200
LED_ON = 1e-3       # LED 电流超过 1 mA 算亮


def si(v):
    """带国际单位制前缀的数："10ms"→0.01，"4.7k"→4700，"2us"→2e-6；数字原样返回。写错时抛 ValueError。"""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    m = re.fullmatch(r"\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*(meg|[fpnuµmkMG]?)[a-zA-ZΩ]*\s*", str(v))
    if not m:
        raise ValueError("认不出的数值 %r" % v)
    k = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "": 1, "k": 1e3, "meg": 1e6,
         "M": 1e6, "G": 1e9}[m.group(2)]
    return float(m.group(1)) * k


def led_anode(lb):
    """LED 的阳极引脚名：库里的 LED 引脚是 A、K。"""
    pins = _lib_pins(lb) or []
    return next((p for p in pins if p.startswith("A")), "A")


_CATALOG = None


def _lib_pins(lb):
    """元件库目录里这个 lib 的引脚名列表（去重保序）；库目录不可用返回 None，库里没有返回 []。"""
    global _CATALOG
    if _CATALOG is None:
        try:
            import mslib
            _CATALOG = {tuple(r[:3]): r[3] for r in mslib.catalog()}
        except Exception:
            _CATALOG = {}
    if not _CATALOG:
        return None
    pins = _CATALOG.get(tuple(lb))
    return list(dict.fromkeys(pins)) if pins is not None else []


def _role_ok(role, lb):
    """lib 是否属于这个显示、时钟角色。指示灯接受 PROBE 系列的各种颜色，七段数码管接受共阳极、共阴极。"""
    if role == "probe":
        return lb[:2] == ["Indicators", "PROBE"]
    if role == "seg7":
        return lb[:2] == ["Indicators", "HEX_DISPLAY"] and lb[2] in ("SEVEN_SEG_COM_A", "SEVEN_SEG_COM_K")
    if role == "led":
        return "LED" in lb[2].upper() and set(_lib_pins(lb) or ["A", "K"]) == {"A", "K"}
    return lb == ROLE_LIB[role]


def _model(lb):
    """逻辑模型的型号。贴片封装（D 结尾）与 N 封装逻辑、引脚相同，按 N 计算。"""
    m = lb[2][:-1] + "N" if lb[2].endswith("D") else lb[2]
    return m if m in CHIPS or m in SEQ else None


def _ins_outs(m):
    if m in CHIPS:
        return CHIPS[m][0], CHIPS[m][1]
    return SEQ[m].ins, SEQ[m].outs


def _all_pins(m):
    """含同一片其他单元的全部引脚名。"""
    ins, outs = _ins_outs(m)
    k = SECTIONS.get(m, 1)
    return {_sec(p, s) for p in ins + outs for s in range(1, k + 1)} if k > 1 else set(ins + outs)


def _expr(text, n):
    """把 truth 表达式编译成函数 f(bits) -> 0/1，bits[i] 是 S(i+1)。"""
    tree = ast.parse(text, mode="eval")
    for node in ast.walk(tree):
        ok = isinstance(node, (ast.Expression, ast.BinOp, ast.UnaryOp, ast.BitAnd, ast.BitOr, ast.BitXor,
                               ast.Invert, ast.Load))
        ok |= isinstance(node, ast.Name) and re.fullmatch(r"S([1-9]\d*)", node.id) and int(node.id[1:]) <= n
        ok |= isinstance(node, ast.Constant) and node.value in (0, 1) and type(node.value) is int
        if not ok:
            raise ValueError("表达式里有不允许的写法：%s" % ast.dump(node)[:60])

    def ev(node, bits):
        if isinstance(node, ast.Expression):
            return ev(node.body, bits)
        if isinstance(node, ast.Name):
            return bits[int(node.id[1:]) - 1]
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.UnaryOp):
            return 1 - ev(node.operand, bits)
        a, b = ev(node.left, bits), ev(node.right, bits)
        return {ast.BitAnd: a & b, ast.BitOr: a | b, ast.BitXor: a ^ b}[type(node.op)]
    return lambda bits: ev(tree, bits)


class Unstable(Exception):
    pass


class Sim:
    """事件驱动的逻辑仿真。组合部分逐个元件反复求值直到稳定（逐个求值能让与非门锁存器停在确定状态）；
    稳定后检查各时序芯片的时钟边沿，所有有边沿的芯片先用边沿前的输入算出次态，再一起更新，
    与同步电路“同一时刻采样”一致；更新后再传播，直到没有新的边沿。上电时所有触发器、计数器为 0。"""

    def __init__(self, lib, where, driver_of, sources):
        self.lib, self.where, self.driver_of = lib, where, driver_of
        self.val = {"VCC.VCC": 1, "0.1": 0}
        self.val.update({s: 0 for s in sources})
        self.state = {n: SEQ[_model(lb)].init for n, lb in lib.items() if _model(lb) in SEQ}
        self.last = {}
        self.settle()

    def get(self, name, pin, floating=1):
        r = name + "." + pin
        if r not in self.where:
            return floating                     # TTL 输入悬空按高电平
        return self.val.get(self.driver_of[self.where[r]], 0)

    def _ins(self, name, ins):
        return {p: self.get(name, p) for p in ins}

    def propagate(self):
        for _ in range(LIMIT):
            changed = False
            for name, lb in self.lib.items():
                m = _model(lb)
                if m in CHIPS:
                    out = CHIPS[m][2](self._ins(name, CHIPS[m][0]))
                elif m in SEQ:
                    q, v = SEQ[m], self._ins(name, SEQ[m].ins)
                    self.state[name] = q.asyn(self.state[name], v)
                    out = q.out(self.state[name], v)
                else:
                    continue
                for p, y in out.items():
                    if self.val.get(name + "." + p) != y:
                        self.val[name + "." + p] = y
                        changed = True
            if not changed:
                return
        raise Unstable()

    def settle(self):
        for _ in range(LIMIT):
            self.propagate()
            fire = {}
            for name, lb in self.lib.items():
                if _model(lb) not in SEQ:
                    continue
                q = SEQ[_model(lb)]
                c = self.get(name, q.clk)
                prev = self.last.get(name, c)
                self.last[name] = c
                if prev != c and c == q.edge:
                    fire[name] = q.nxt(self.state[name], self._ins(name, q.ins))
            if not fire:
                return
            self.state.update(fire)
        raise Unstable()

    def drive(self, ref, value):
        self.val[ref] = value
        self.settle()

    def read(self, name):
        lb = self.lib[name]
        if lb == DISPLAY_LIB:
            return sum(self.get(name, str(i), 0) << (i - 1) for i in range(1, 5))
        if _role_ok("seg7", lb):           # 各段亮灭写成 abcdefg；共阳极段脚低电平亮，没接线的段不亮
            on = 0 if lb[2].endswith("_A") else 1
            return "".join("1" if self.get(name, p, None) == on else "0" for p in SEG7_PINS)
        return self.get(name, "1")


NAME_RE = r"[^\W\d_]\w*"        # 字母（含中文）开头，后跟字母、数字、下划线


def switch_names(spec):
    """开关的名字。switches 写整数 n 时是 S1～Sn；写名字列表时（手工搭的电路开关叫 A、B、C 等）按列表，
    truth 表达式里的 S1、S2… 依次指列表里的第 1、2… 个开关。"""
    sw = spec.get("switches")
    return list(sw) if isinstance(sw, list) else ["S%d" % (i + 1) for i in range(sw)]


def check(spec):
    """返回 (错误列表, 提醒列表, 逻辑核对说明, 给用户的测试表文本)。"""
    err, warn = [], []
    n = spec.get("switches")
    if isinstance(n, list):
        if not 1 <= len(n) <= 26 or len(set(n)) != len(n) or                 not all(isinstance(x, str) and re.fullmatch(NAME_RE, x) for x in n):
            return ["switches 写成列表时是 1～26 个不重复的开关名，如 [\"A\", \"B\", \"C\"]"], warn, "", ""
        n = len(n)
    elif not isinstance(n, int) or isinstance(n, bool) or not 0 <= n <= 26:
        return ["switches 必须是 0～26 的整数，或开关名列表"], warn, "", ""
    parts = spec.get("parts")
    if not isinstance(parts, list) or not parts:
        return ["parts 必须是非空列表"], warn, "", ""
    switches = switch_names(spec)
    lib, role_of = {}, {}
    for i, p in enumerate(parts):
        where = "parts 第 %d 项" % (i + 1)
        if not isinstance(p, dict) or set(p) - {"name", "role", "lib", "section", "freq", "value"}:
            err.append("%s 只能有 name、role、lib、section、freq、value 这些键" % where)
            continue
        name, role, lb = p.get("name"), p.get("role"), p.get("lib")
        if not isinstance(name, str) or not re.fullmatch(NAME_RE, name):
            err.append("%s 的 name 必须是字母或中文开头，如 U1、D、Bo、有效" % where)
            continue
        if name in lib or name in switches or name in ("VCC", "0", "GND") or re.fullmatch(r"S\d+|P\d+", name):
            err.append("%s 的 name %s 重复或与开关、电源、地、占位的名字冲突" % (where, name))
        if role not in ROLES:
            err.append("%s（%s）的 role 必须是 %s 之一" % (where, name, "、".join(ROLES)))
        if not (isinstance(lb, list) and len(lb) == 3 and all(isinstance(x, str) and x for x in lb)):
            err.append("%s（%s）的 lib 必须是三个非空字符串 [组, 系列, 型号]" % (where, name))
            continue
        if _model(lb) and lb != ["TTL", "74LS", lb[2]]:
            err.append("%s（%s）的 lib 应写成 [\"TTL\", \"74LS\", \"%s\"]" % (where, name, lb[2]))
        for r, rl in ROLE_LIB.items():
            if role == r and not _role_ok(r, lb):
                err.append("%s（%s）是%s，lib 应写成 %s" % (where, name, ROLE_NAME[r], json.dumps(rl)))
            if role != r and _role_ok(r, lb):
                err.append("%s（%s）是%s，role 应为 %s" % (where, name, ROLE_NAME[r], r))
        if "freq" in p and (role != "clock" or not re.fullmatch(r"\d+(\.\d+)?(Hz|kHz)", str(p["freq"]))):
            err.append("%s（%s）的 freq 只给时钟源用，写成 \"1Hz\"、\"10Hz\"、\"1kHz\" 这样" % (where, name))
        if "value" in p:
            try:
                si(p["value"])
            except ValueError:
                err.append("%s（%s）的 value 写成 \"1k\"、\"10uF\"、\"4.7kΩ\" 这样的数值" % (where, name))
        if _lib_pins(lb) == []:
            err.append("%s（%s）的 lib %s 在 Multisim 元件库里找不到，用 python mslib.py 关键字 查准组、系列、型号"
                       % (where, name, json.dumps(lb, ensure_ascii=False)))
        if lb[2] + "N" in CHIPS or lb[2] + "N" in SEQ:
            err.append("%s（%s）的型号应写成 %sN（74LS 一律用带 N 的版本）" % (where, name, lb[2]))
        elif role in ("chip", "gate") and not _model(lb):
            warn.append("%s 的型号 %s 没有逻辑模型：逻辑核对跳过，以 simtest.py 的仿真为准" % (name, lb[2]))
        lib[name], role_of[name] = lb, role
    if err:
        return err, warn, "", ""
    nets, truth, test = spec.get("nets"), spec.get("truth"), spec.get("test")
    if nets is None:
        if truth is not None or test is not None:
            err.append("写了 truth 或 test 却没写 nets：它们只在自动连线时用")
        return err, warn, "没写 nets，只放元件不连线，逻辑不核对", ""
    if not isinstance(nets, dict) or not nets:
        return ["nets 必须是 {网络名: [\"元件.引脚\", ...]} 形式的非空对象"], warn, "", ""

    # 每个元件有哪些引脚；未知型号为 None（不核对引脚名）
    pins = {s: {"1", "2", "3"} for s in switches}
    pins.update({"VCC": {"VCC"}, "0": {"1"}})
    for name, lb in lib.items():
        m = _model(lb)
        if role_of[name] == "probe":
            pins[name] = {"1"}
        elif role_of[name] == "display":
            pins[name] = {"1", "2", "3", "4"}
        elif role_of[name] == "seg7":
            pins[name] = set(SEG7_PINS) | {"COM"}
        elif role_of[name] == "clock":
            pins[name] = {"1", "2"}
        elif m:
            pins[name] = _all_pins(m)
        else:
            lp = _lib_pins(lb)
            pins[name] = set(lp) if lp else None
    where = {}
    for net, refs in nets.items():
        if not isinstance(refs, list) or len(refs) < 2:
            err.append("网络 %s 至少要有两个引脚" % net)
            continue
        for r in refs:
            if not isinstance(r, str) or r.count(".") != 1:
                err.append("网络 %s 里的 %r 不是“元件.引脚”的写法" % (net, r))
                continue
            comp, pin = r.split(".")
            if comp == "GND":
                err.append("网络 %s 里的 %s：地的元件名是 0，引脚 1，写成 0.1" % (net, r))
                continue
            if comp not in pins:
                err.append("网络 %s 里的 %s：没有元件 %s（开关只有 %s）" % (net, r, comp, "～".join(switches[::max(1, n - 1)])))
                continue
            if pins[comp] is not None and pin not in pins[comp]:
                err.append("网络 %s 里的 %s：%s 没有引脚 %s，可用的有 %s"
                           % (net, r, comp, pin, " ".join(sorted(pins[comp]))))
                continue
            if r in where:
                err.append("%s 同时出现在网络 %s 和 %s 里，一个引脚只能属于一个网络" % (r, where[r], net))
            where[r] = net
    if err:
        return err, warn, "", ""
    # 同一片里第 k 个单元当成独立元件“U1#k”计算，引脚名换回第 1 个单元的写法（U1.2A → U1#2.1A）
    for name, lb in list(lib.items()):
        m = _model(lb)
        if m not in SECTIONS:
            continue
        base = set(_ins_outs(m)[0] + _ins_outs(m)[1])
        for k in range(2, SECTIONS[m] + 1):
            back = {_sec(p, k): p for p in base}
            hit = [r for r in where if r.split(".")[0] == name and r.split(".")[1] in back]
            if not hit:
                continue
            vn = "%s#%d" % (name, k)
            lib[vn], role_of[vn] = lb, role_of[name]
            for r in hit:
                where["%s.%s" % (vn, back[r.split(".")[1]])] = where.pop(r)
        if not any(r.split(".")[0] == name for r in where) and any(r.startswith(name + "#") for r in where):
            del lib[name], role_of[name]        # 只用了第 2 个以后的单元时，第 1 个单元不算进来

    vcc, gnd = where.get("VCC.VCC"), where.get("0.1")
    if gnd is None or (vcc is None and switches):
        err.append("必须有一个网络含 0.1（地）；有开关时还要有一个网络含 VCC.VCC（电源）")
    elif vcc == gnd:
        err.append("VCC.VCC 和 0.1 在同一个网络 %s 里，电源短路" % vcc)
    for s in switches:
        if (where.get(s + ".3"), where.get(s + ".1")) == (gnd, vcc):
            warn.append("%s 的 3 脚接地、1 脚接电源，与生成的电路相反；拨到 VCC 一侧仍记为 1，只是仿真开始时开关停在 VCC 一侧"
                        % s)
            continue
        if where.get(s + ".3") != vcc:
            err.append("%s.3 必须放进电源网络 %s" % (s, vcc))
        if where.get(s + ".1") != gnd:
            err.append("%s.1 必须放进地网络 %s" % (s, gnd))
        if s + ".2" not in where:
            err.append("%s.2（开关输出）没有接到任何网络" % s)
    clocks = [nm for nm, lb in lib.items() if lb == CLOCK_LIB]
    for nm, lb in lib.items():
        if role_of[nm] == "probe" and nm + ".1" not in where:
            err.append("指示灯 %s 的 %s.1 没有接到任何网络" % (nm, nm))
        if role_of[nm] == "display" and not any("%s.%d" % (nm, i) in where for i in range(1, 5)):
            err.append("数码管 %s 的 1～4 脚都没有接线" % nm)
        if role_of[nm] == "seg7" and not any("%s.%s" % (nm, p) in where for p in SEG7_PINS):
            err.append("七段数码管 %s 的 A～G 段脚都没有接线" % nm)
        if lb == CLOCK_LIB:
            if where.get(nm + ".2") != gnd:
                err.append("时钟源 %s 的 %s.2 必须放进地网络 %s" % (nm, nm, gnd))
            if nm + ".1" not in where:
                err.append("时钟源 %s 的输出 %s.1 没有接到任何网络" % (nm, nm))
    # 每个网络恰好一个信号源：电源、地、开关输出、时钟输出、芯片输出
    src = {}
    for r, net in where.items():
        comp, pin = r.split(".")
        m = _model(lib.get(comp, ["", "", ""]))
        drive = r in ("VCC.VCC", "0.1") or (comp in switches and pin == "2") or \
            (comp in clocks and pin == "1") or (m is not None and pin in _ins_outs(m)[1])
        if comp in lib and (role_of[comp] in ("chip", "gate") and not m or role_of[comp] in ("part", "led")):
            drive = None        # 没有逻辑模型的元件：分不清输入输出
        if comp in clocks and pin == "2":
            drive = False
        src.setdefault(net, []).append((r, drive))
    for net, lst in src.items():
        drivers = [r for r, d in lst if d]
        unknown = any(d is None for r, d in lst)
        if len(drivers) > 1:
            err.append("网络 %s 有 %d 个信号源 %s，输出接在一起会短路" % (net, len(drivers), " ".join(drivers)))
        elif not drivers and not unknown:
            err.append("网络 %s 没有信号源（只有输入脚和指示灯，没有开关输出、芯片输出、电源或地）" % net)
    if err:
        return err, warn, "", ""
    for name, lb in lib.items():
        m = _model(lb)
        if m:
            ins = _ins_outs(m)[0]
            loose = [p for p in ins if name + "." + p not in where]
            if loose and len(loose) < len(ins):
                warn.append("%s 的输入 %s 没接，TTL 悬空按高电平算；不用的使能脚、数据脚、清零置位脚最好明确接 VCC 或地"
                            % (name, " ".join(loose)))
            elif loose:
                warn.append("%s 的输入全都没接，这个元件没有用上" % name)

    # 逻辑核对
    outputs = [p["name"] for p in parts if p["role"] in OUT_ROLES]
    unknown = [c for c, lb in lib.items() if (role_of[c] in ("chip", "gate") and not _model(lb) or
                                              role_of[c] in ("part", "led")) and any(r.startswith(c + ".") for r in where)]
    sequential = bool(clocks) or any(_model(lb) in SEQ for lb in lib.values()) or _has_loop(lib, where, src)
    if unknown:
        sequential = False      # 有没有记忆、振荡分不出来，truth 和 test 都允许
    if sequential and truth is not None:
        return ["这是时序电路（有触发器、计数器、时钟或反馈回路），不能用 truth，要写 test（写法见 speccheck.py 开头）"], \
            warn, "", ""
    if not sequential and test is not None and truth is not None:
        return ["truth 和 test 只能写一个"], warn, "", ""
    if truth is None and test is None:
        return ["写了 nets 就必须写 %s，给出期望输出（写法见 speccheck.py 开头）" % ("test" if sequential else "truth")], \
            warn, "", ""
    if unknown:
        if truth is not None:
            err = _parse_truth(truth, n, outputs, lib)[0]
        else:
            err = _test_format(test, switches, clocks, outputs, lib, pins, where)
        return err, warn, "逻辑核对跳过：%s 没有逻辑模型，期望值由 simtest.py 用 Multisim 仿真核对" \
            % " ".join(unknown), ""
    driver_of = {net: next(r for r, d in lst if d) for net, lst in src.items()}
    sources = [s + ".2" for s in switches] + [c + ".1" for c in clocks]
    if truth is not None:
        return _check_truth(spec, truth, n, switches, outputs, lib, where, driver_of, sources, warn)
    return _check_test(test, switches, clocks, outputs, lib, where, driver_of, sources, warn, pins)


def _has_loop(lib, where, src):
    """组合元件之间有没有反馈回路（如两个与非门交叉接成的 RS 触发器）。"""
    nets_in, nets_out = {}, {}
    for r, net in where.items():
        comp, pin = r.split(".")
        m = _model(lib.get(comp, ["", "", ""]))
        if m in CHIPS:
            (nets_out if pin in CHIPS[m][1] else nets_in).setdefault(comp, set()).add(net)
    edges = {c: {d for d in nets_in if nets_out.get(c, set()) & nets_in[d]} for c in nets_out}
    state = {}

    def dfs(c):
        state[c] = 1
        for d in edges.get(c, ()):
            if state.get(d) == 1 or (d not in state and dfs(d)):
                return True
        state[c] = 2
        return False
    return any(c not in state and dfs(c) for c in edges)


def _parse_truth(truth, n, outputs, lib):
    """检查 truth 的写法，返回 (错误列表, {输出: 期望函数})。"""
    if not isinstance(truth, dict) or set(truth) != set(outputs):
        miss = sorted(set(outputs) - set(truth if isinstance(truth, dict) else {}))
        extra = sorted(set(truth if isinstance(truth, dict) else {}) - set(outputs))
        return ["truth 的键必须正好是全部指示灯、LED %s；缺 %s，多 %s" % (outputs, miss or "无", extra or "无")], {}
    if any(lib[o] == DISPLAY_LIB or _role_ok("seg7", lib[o]) for o in outputs):
        return ["组合电路里用了数码管，truth 没法表示它，改用 test 逐步写期望的数字或各段亮灭"], {}
    if n == 0:
        return ["没有开关时不能写 truth，改用 test"], {}
    rows, err, want = 1 << n, [], {}
    for p, t in truth.items():
        if not isinstance(t, str):
            err.append("truth 里 %s 的值必须是字符串" % p)
        elif re.fullmatch(r"[01xX]+", t) and len(t) == rows:
            want[p] = lambda bits, t=t: (None if t[_row(bits)] in "xX" else int(t[_row(bits)]))
        elif re.fullmatch(r"[01xX]+", t):
            err.append("truth 里 %s 的表格串长度是 %d，应为 2 的 %d 次方 = %d" % (p, len(t), n, rows))
        else:
            try:
                want[p] = _expr(t, n)
            except (SyntaxError, ValueError) as e:
                err.append("truth 里 %s 的表达式写错了：%s" % (p, e))
    return err, want


def _check_truth(spec, truth, n, switches, outputs, lib, where, driver_of, sources, warn):
    err, want = _parse_truth(truth, n, outputs, lib)
    if err:
        return err, warn, "", ""
    rows = 1 << n
    table, bad = [], []
    for k in range(rows):
        bits = [(k >> (n - 1 - i)) & 1 for i in range(n)]
        try:
            sim = Sim(lib, where, driver_of, sources)
            for i, s in enumerate(switches):
                sim.val[s + ".2"] = bits[i]
            sim.settle()
        except Unstable:
            return ["开关组合 %s 时电路一直在变（有反馈回路），组合逻辑里不应出现" % _bits(bits)], warn, "", ""
        got = {p: sim.read(p) for p in outputs}
        for p in outputs:
            w = want[p](bits)
            if w is not None and w != got[p]:
                bad.append("  S1…S%d = %s：%s 期望 %d，按接线算出 %d" % (n, _bits(bits), p, w, got[p]))
        table.append((bits, got))
    if bad:
        return ["逻辑不符 %d 处（spec 的接线或 truth 推错了，先核对真值表，再查接线）：" % len(bad)] + bad[:12], \
            warn, "", ""
    text = ""
    if rows <= 64:
        head = (["S%d(键%s)" % (i + 1, "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[i]) for i in range(n)]
                if switches[0] == "S1" else list(switches)) + outputs
        lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
        for bits, got in table:
            lines.append("| " + " | ".join(map(str, bits)) + " | " + " | ".join(str(got[p]) for p in outputs) + " |")
        text = "在 Multisim 里逐行测试用的表（开关拨到 VCC 一侧为 1，指示灯亮为 1）：\n" + "\n".join(lines)
    return [], warn, "逻辑核对：%d 种开关组合全部与 truth 一致" % rows, text


MEAS_RE = re.compile(r"^([VIF])\((.+)\)$")


def _meas_ok(key, pins, where):
    """测量键 V(元件.引脚[,元件.引脚])、I(元件.引脚)、F(元件.引脚) 的写法和引脚是否成立。"""
    m = MEAS_RE.match(key)
    if not m:
        return False
    args = [a.strip() for a in m.group(2).split(",")]
    if len(args) > (2 if m.group(1) == "V" else 1):
        return False
    for a in args:
        comp, _, pin = a.partition(".")
        if comp not in pins or (pins[comp] is not None and pin not in pins[comp]) or a not in where:
            return False
    return True


def _test_format(test, switches, clocks, outputs, lib, pins, where):
    """test 的写法：每步的键、开关和电源的设定值、期望值的类型。返回错误列表。"""
    if not isinstance(test, list) or not test:
        return ["test 必须是非空列表，每一项是一步操作（写法见 speccheck.py 开头）"]
    keys = {"set", "pulse", "times", "expect", "expect_each", "note", "wait", "label"}
    err = []
    for i, st in enumerate(test, 1):
        if not isinstance(st, dict) or set(st) - keys or not ({"set", "pulse", "wait"} & set(st)) and "expect" not in st:
            err.append("test 第 %d 步只能有 set、pulse、times、wait、expect、expect_each、note 这些键，"
                       "且要有 set、pulse、wait 或 expect" % i)
            continue
        if "set" in st:
            bad = not isinstance(st["set"], dict) or not st["set"]
            for k, v in (st["set"].items() if not bad else []):
                if k in switches:
                    bad |= v not in (0, 1) or type(v) is not int
                else:
                    bad |= k not in lib or k in clocks or isinstance(v, bool) or not isinstance(v, (int, float))
            if bad:
                err.append("test 第 %d 步的 set 写成 {\"S1\": 0, \"S2\": 1}：开关的值是 0 或 1；"
                           "parts 里的电压源可以设成电压值（V），如 {\"V1\": 3.3}" % i)
        if "wait" in st:
            try:
                if si(st["wait"]) <= 0:
                    raise ValueError
            except ValueError:
                err.append("test 第 %d 步的 wait 写成 \"10ms\"、\"2s\" 这样的正的时长" % i)
        if "pulse" in st and st["pulse"] not in switches + clocks:
            err.append("test 第 %d 步的 pulse 只能是开关（如 S3）或时钟源 %s" % (i, clocks or "（没有时钟源）"))
        if "set" in st and "pulse" in st:
            err.append("test 第 %d 步 set 和 pulse 分成两步写" % i)
        t = st.get("times", 1)
        if not isinstance(t, int) or t < 1 or ("times" in st and "pulse" not in st):
            err.append("test 第 %d 步的 times 只配合 pulse 用，是正整数" % i)
        for k in ("expect", "expect_each"):
            e = st.get(k)
            if e is None:
                continue
            if not isinstance(e, dict) or any(o not in outputs and not _meas_ok(o, pins, where) for o in e):
                err.append("test 第 %d 步的 %s 只能写指示灯、数码管、LED %s，或 V(元件.引脚)、I(元件.引脚)、"
                           "F(元件.引脚) 这样的测量（引脚要接了线）" % (i, k, outputs))
                continue
            for o, v in e.items():
                vals = v if k == "expect_each" else [v]
                if k == "expect_each" and (not isinstance(v, list) or len(v) != t):
                    err.append("test 第 %d 步 expect_each 里 %s 要写成长度为 times=%d 的列表" % (i, o, t))
                    break
                if o not in outputs:
                    if any(x != "x" and not (isinstance(x, (int, float)) and not isinstance(x, bool) or
                                             isinstance(x, list) and len(x) == 2 and
                                             all(isinstance(y, (int, float)) for y in x) and x[0] <= x[1])
                           for x in vals):
                        err.append("test 第 %d 步 %s 的期望值写数（允许 ±5%%）、[下限, 上限] 或 \"x\"" % (i, o))
                        break
                    continue
                if _role_ok("seg7", lib[o]):
                    if any(x != "x" and not (isinstance(x, str) and re.fullmatch(r"[01]{7}", x)) for x in vals):
                        err.append("test 第 %d 步 %s 是七段数码管，期望值写成 a～g 各段亮灭的 7 位串，如 \"1111110\"（显示 0）"
                                   % (i, o))
                        break
                    continue
                top = 15 if lib[o] == DISPLAY_LIB else 1
                if any(x != "x" and (type(x) is not int or not 0 <= x <= top) for x in vals):
                    err.append("test 第 %d 步 %s 的期望值只能是 0～%d 的整数或 \"x\"" % (i, o, top))
                    break
        if "expect_each" in st and "pulse" not in st:
            err.append("test 第 %d 步的 expect_each 只配合 pulse 用" % i)
    return err


def _check_test(test, switches, clocks, outputs, lib, where, driver_of, sources, warn, pins):
    err = _test_format(test, switches, clocks, outputs, lib, pins, where)
    if err:
        return err, warn, "", ""
    try:
        sim = Sim(lib, where, driver_of, sources)
    except Unstable:
        return ["上电时电路一直在变（反馈回路振荡）"], warn, "", ""
    bad, rows = [], []

    def state():
        return [sim.val[s + ".2"] for s in switches]

    def show(o):
        v = sim.read(o)
        return str(v) if lib[o] == DISPLAY_LIB or _role_ok("seg7", lib[o]) else ("亮" if v else "灭")

    def row(label, op, note):
        rows.append((label, op, note, state(), {o: show(o) for o in outputs}))

    for i, st in enumerate(test, 1):
        note = st.get("note", "")
        try:
            if "set" in st:
                ch = [(s, v) for s, v in st["set"].items() if sim.val[s + ".2"] != v]
                for s, v in st["set"].items():
                    sim.val[s + ".2"] = v
                sim.settle()
                row(str(i), "，".join("%s 点到 %d" % (s, v) for s, v in ch) or "不动", note)
            elif "pulse" in st:
                ref = st["pulse"] + (".2" if st["pulse"] in switches else ".1")
                if sim.val[ref]:
                    bad.append("  第 %d 步：%s 当前是 1，pulse 要求它先是 0（先用 set 拨回 0）" % (i, st["pulse"]))
                    break
                t = st.get("times", 1)
                sub = 2 * t if st["pulse"] in switches else t
                tag = (lambda k: "%d%s" % (i, "abcdefghijklmnopqrstuvwxyz"[k])) if 1 < sub <= 26 else \
                    (lambda k: "%d-%d" % (i, k + 1)) if sub > 1 else (lambda k: str(i))
                for k in range(t):
                    sim.drive(ref, 1)
                    if st["pulse"] in switches:
                        row(tag(2 * k), "%s 点到 1" % st["pulse"], note if k == 0 else "")
                    sim.drive(ref, 0)
                    for o, seq in st.get("expect_each", {}).items():
                        if seq[k] != "x" and sim.read(o) != seq[k]:
                            bad.append("  第 %d 步第 %d 个脉冲后：%s 期望 %s，按接线算出 %s" % (i, k + 1, o, seq[k], sim.read(o)))
                    if st["pulse"] in switches:
                        row(tag(2 * k + 1), "%s 点回 0" % st["pulse"], "")
                    else:
                        row(tag(k), "%s 第 %d 个脉冲后" % (st["pulse"], k + 1), note if k == 0 else "")
            else:
                row(str(i), "不动", note)
        except Unstable:
            bad.append("  第 %d 步：电路一直在变（反馈回路振荡）" % i)
            break
        for o, v in st.get("expect", {}).items():
            if o in outputs and v != "x" and sim.read(o) != v:
                bad.append("  第 %d 步后：%s 期望 %s，按接线算出 %s" % (i, o, v, sim.read(o)))
    if bad:
        return ["逻辑不符 %d 处（spec 的接线或 test 推错了，先按题意核对 test，再查接线）：" % len(bad)] + bad[:12], \
            warn, "", ""
    head = ["步骤", "鼠标操作", "做完后 " + " ".join(switches)] + outputs + ["说明"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    prev = None
    for label, op, note, sw, got in rows:
        cells = [("**%s**" % got[o]) if prev and prev[o] != got[o] else got[o] for o in outputs]
        lines.append("| %s | %s | %s | %s | %s |" % (label, op, " ".join(map(str, sw)), " | ".join(cells), note))
        prev = got
    text = ("在 Multisim 里逐步测试用的表。全程用鼠标点击开关，点一下刀片翻到另一边；刀片接上方 VCC 触点为 1，"
            "接下方接地触点为 0。“做完后”一列是这一行做完后各开关应在的位置，每行做完都对照一遍；"
            "加粗的是这一行发生变化的灯或数码管。\n"
            "仿真前：先把 %s 全部点到接地一侧（0），再开始仿真，全程不要停止仿真，从第 1 行按顺序往下做。\n"
            % "、".join(switches) + "\n".join(lines))
    return [], warn, "逻辑核对：test 的 %d 步全部与按接线算出的结果一致" % len(test), text


def _key(s):
    return "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[int(s[1:]) - 1]


def _row(bits):
    return int("".join(map(str, bits)), 2)


def _bits(bits):
    return "".join(map(str, bits))


def main(path):
    try:
        spec = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError) as e:
        print("结论：读不了 spec（%s）" % e)
        return 1
    if not isinstance(spec, dict) or set(spec) - {"switches", "parts", "nets", "truth", "test", "step"}:
        print("结论：spec 顶层只能有 switches、parts、nets、truth、test、step 这些键")
        return 1
    try:
        if si(spec.get("step", "2us")) <= 0:
            raise ValueError
    except ValueError:
        print("结论：step 写成 \"2us\"、\"1ms\" 这样的正的时长")
        return 1
    err, warn, logic, table = check(spec)
    for w in warn:
        print("提醒：" + w)
    for e in err:
        print(e if e.startswith("  ") else "错误：" + e)
    if err:
        print("结论：spec 有 %d 处错误，改好后重跑 python speccheck.py"
              % sum(1 for e in err if not e.startswith("  ")))
        return 1
    if table:
        print(table)
    print("结论：spec 通过。" + logic)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1]))
