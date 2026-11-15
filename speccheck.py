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


def _85(v):
    a = sum(v["A%d" % i] << i for i in range(4))
    b = sum(v["B%d" % i] << i for i in range(4))
    if a != b:
        return {"OAGTB": int(a > b), "OAEQB": 0, "OALTB": int(a < b)}
    if v["AEQB"]:
        return {"OAGTB": 0, "OAEQB": 1, "OALTB": 0}
    return {"OAGTB": 1 - v["ALTB"], "OAEQB": 0, "OALTB": 1 - v["AGTB"]}


# 型号: (输入引脚, 输出引脚, 逻辑)。引脚名取自 Multisim 14.3 元件库的符号（74LS 库带 N 的版本）。
# 门电路芯片放进电路后只是其中一个门，引脚固定为 1A、1B…、1Y；要用几个门就在 parts 里放几个。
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
}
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
ROLE_LIB = {"probe": PROBE_LIB, "display": DISPLAY_LIB, "clock": CLOCK_LIB}
ROLE_NAME = {"probe": "指示灯", "display": "数码管", "clock": "时钟源"}
ROLES = ("chip", "gate", "probe", "display", "clock")
LIMIT = 200


def _model(lb):
    return lb[2] if lb[2] in CHIPS or lb[2] in SEQ else None


def _ins_outs(m):
    if m in CHIPS:
        return CHIPS[m][0], CHIPS[m][1]
    return SEQ[m].ins, SEQ[m].outs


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
        self.state = {n: SEQ[lb[2]].init for n, lb in lib.items() if lb[2] in SEQ}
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
                m = lb[2]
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
                if lb[2] not in SEQ:
                    continue
                q = SEQ[lb[2]]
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
        return self.get(name, "1")


def check(spec):
    """返回 (错误列表, 提醒列表, 逻辑核对说明, 给用户的测试表文本)。"""
    err, warn = [], []
    n = spec.get("switches")
    if not isinstance(n, int) or not 1 <= n <= 26:
        return ["switches 必须是 1～26 的整数"], warn, "", ""
    parts = spec.get("parts")
    if not isinstance(parts, list) or not parts:
        return ["parts 必须是非空列表"], warn, "", ""
    switches = ["S%d" % (i + 1) for i in range(n)]
    lib, role_of = {}, {}
    for i, p in enumerate(parts):
        where = "parts 第 %d 项" % (i + 1)
        if not isinstance(p, dict) or set(p) - {"name", "role", "lib", "section", "freq"}:
            err.append("%s 只能有 name、role、lib 三个键（时钟源可以再加 freq）" % where)
            continue
        name, role, lb = p.get("name"), p.get("role"), p.get("lib")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name):
            err.append("%s 的 name 必须是字母开头的英文名，如 U1、D、Bo" % where)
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
            if role == r and lb != rl:
                err.append("%s（%s）是%s，lib 应写成 %s" % (where, name, ROLE_NAME[r], json.dumps(rl)))
            if role != r and lb == rl:
                err.append("%s（%s）是%s，role 应为 %s" % (where, name, ROLE_NAME[r], r))
        if "freq" in p and (role != "clock" or not re.fullmatch(r"\d+(\.\d+)?(Hz|kHz)", str(p["freq"]))):
            err.append("%s（%s）的 freq 只给时钟源用，写成 \"1Hz\"、\"10Hz\"、\"1kHz\" 这样" % (where, name))
        if lb[2] + "N" in CHIPS or lb[2] + "N" in SEQ:
            err.append("%s（%s）的型号应写成 %sN（74LS 一律用带 N 的版本）" % (where, name, lb[2]))
        elif role in ("chip", "gate") and not _model(lb):
            warn.append("%s 的型号 %s 不在已知表里：引脚名和逻辑都没法预先核对，型号和引脚名必须向用户确认"
                        % (name, lb[2]))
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
        if lb == PROBE_LIB:
            pins[name] = {"1"}
        elif lb == DISPLAY_LIB:
            pins[name] = {"1", "2", "3", "4"}
        elif lb == CLOCK_LIB:
            pins[name] = {"1", "2"}
        elif m:
            pins[name] = set(_ins_outs(m)[0]) | set(_ins_outs(m)[1])
        else:
            pins[name] = None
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
                hint = ""
                m = _model(lib.get(comp, ["", "", ""]))
                if m and (m in CHIPS and CHIPS[m][1] == ["1Y"] or m in SEQ and "1Q" in SEQ[m].outs):
                    hint = "；门电路、触发器只能用第 1 个单元，要更多就在 parts 里再加一个同型号的元件"
                err.append("网络 %s 里的 %s：%s 没有引脚 %s，可用的有 %s%s"
                           % (net, r, comp, pin, " ".join(sorted(pins[comp])), hint))
                continue
            if r in where:
                err.append("%s 同时出现在网络 %s 和 %s 里，一个引脚只能属于一个网络" % (r, where[r], net))
            where[r] = net
    if err:
        return err, warn, "", ""

    vcc, gnd = where.get("VCC.VCC"), where.get("0.1")
    if vcc is None or gnd is None:
        err.append("必须有一个网络含 VCC.VCC（电源），另一个网络含 0.1（地）")
    elif vcc == gnd:
        err.append("VCC.VCC 和 0.1 在同一个网络 %s 里，电源短路" % vcc)
    for s in switches:
        if where.get(s + ".3") != vcc:
            err.append("%s.3 必须放进电源网络 %s" % (s, vcc))
        if where.get(s + ".1") != gnd:
            err.append("%s.1 必须放进地网络 %s" % (s, gnd))
        if s + ".2" not in where:
            err.append("%s.2（开关输出）没有接到任何网络" % s)
    clocks = [nm for nm, lb in lib.items() if lb == CLOCK_LIB]
    for nm, lb in lib.items():
        if lb == PROBE_LIB and nm + ".1" not in where:
            err.append("指示灯 %s 的 %s.1 没有接到任何网络" % (nm, nm))
        if lb == DISPLAY_LIB and not any("%s.%d" % (nm, i) in where for i in range(1, 5)):
            err.append("数码管 %s 的 1～4 脚都没有接线" % nm)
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
        if comp in lib and role_of[comp] in ("chip", "gate") and not m:
            drive = None        # 未知芯片：分不清输入输出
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
    outputs = [p["name"] for p in parts if p["role"] in ("probe", "display")]
    unknown = [c for c, lb in lib.items() if role_of[c] in ("chip", "gate") and not _model(lb) and
               any(r.startswith(c + ".") for r in where)]
    sequential = bool(clocks) or any(lb[2] in SEQ for lb in lib.values()) or _has_loop(lib, where, src)
    if sequential and truth is not None:
        return ["这是时序电路（有触发器、计数器、时钟或反馈回路），不能用 truth，要写 test（写法见 speccheck.py 开头）"], \
            warn, "", ""
    if not sequential and test is not None and truth is not None:
        return ["truth 和 test 只能写一个"], warn, "", ""
    if truth is None and test is None:
        return ["写了 nets 就必须写 %s，给出期望输出（写法见 speccheck.py 开头）" % ("test" if sequential else "truth")], \
            warn, "", ""
    if unknown:
        return err, warn, "逻辑未核对：%s 没有逻辑模型。逻辑改为人工代入，最终以用户在 Multisim 里的仿真为准" \
            % " ".join(unknown), ""
    driver_of = {net: next(r for r, d in lst if d) for net, lst in src.items()}
    sources = [s + ".2" for s in switches] + [c + ".1" for c in clocks]
    if truth is not None:
        return _check_truth(spec, truth, n, switches, outputs, lib, where, driver_of, sources, warn)
    return _check_test(test, switches, clocks, outputs, lib, where, driver_of, sources, warn)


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


def _check_truth(spec, truth, n, switches, outputs, lib, where, driver_of, sources, warn):
    if not isinstance(truth, dict) or set(truth) != set(outputs):
        miss = sorted(set(outputs) - set(truth if isinstance(truth, dict) else {}))
        extra = sorted(set(truth if isinstance(truth, dict) else {}) - set(outputs))
        return ["truth 的键必须正好是全部指示灯 %s；缺 %s，多 %s" % (outputs, miss or "无", extra or "无")], warn, "", ""
    if any(lib[o] == DISPLAY_LIB for o in outputs):
        return ["组合电路里用了数码管，truth 没法表示它，改用 test 逐步写期望的数字"], warn, "", ""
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
    if err:
        return err, warn, "", ""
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
        head = ["S%d(键%s)" % (i + 1, "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[i]) for i in range(n)] + outputs
        lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
        for bits, got in table:
            lines.append("| " + " | ".join(map(str, bits)) + " | " + " | ".join(str(got[p]) for p in outputs) + " |")
        text = "在 Multisim 里逐行测试用的表（开关拨到 VCC 一侧为 1，指示灯亮为 1）：\n" + "\n".join(lines)
    return [], warn, "逻辑核对：%d 种开关组合全部与 truth 一致" % rows, text


def _check_test(test, switches, clocks, outputs, lib, where, driver_of, sources, warn):
    if not isinstance(test, list) or not test:
        return ["test 必须是非空列表，每一项是一步操作（写法见 speccheck.py 开头）"], warn, "", ""
    keys = {"set", "pulse", "times", "expect", "expect_each", "note"}
    err = []
    for i, st in enumerate(test, 1):
        if not isinstance(st, dict) or set(st) - keys or not ({"set", "pulse"} & set(st)) and "expect" not in st:
            err.append("test 第 %d 步只能有 set、pulse、times、expect、expect_each、note 这些键，且要有 set、pulse 或 expect"
                       % i)
            continue
        if "set" in st and (not isinstance(st["set"], dict) or any(k not in switches or st["set"][k] not in (0, 1)
                                                                   for k in st["set"])):
            err.append("test 第 %d 步的 set 写成 {\"S1\": 0, \"S2\": 1}，只能设开关，值只能是 0 或 1" % i)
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
            if not isinstance(e, dict) or set(e) - set(outputs):
                err.append("test 第 %d 步的 %s 只能写指示灯或数码管 %s" % (i, k, outputs))
                continue
            for o, v in e.items():
                vals = v if k == "expect_each" else [v]
                if k == "expect_each" and (not isinstance(v, list) or len(v) != t):
                    err.append("test 第 %d 步 expect_each 里 %s 要写成长度为 times=%d 的列表" % (i, o, t))
                    break
                top = 15 if lib[o] == DISPLAY_LIB else 1
                if any(x != "x" and (type(x) is not int or not 0 <= x <= top) for x in vals):
                    err.append("test 第 %d 步 %s 的期望值只能是 0～%d 的整数或 \"x\"" % (i, o, top))
                    break
        if "expect_each" in st and "pulse" not in st:
            err.append("test 第 %d 步的 expect_each 只配合 pulse 用" % i)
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
        return str(v) if lib[o] == DISPLAY_LIB else ("亮" if v else "灭")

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
            if v != "x" and sim.read(o) != v:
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
    if not isinstance(spec, dict) or set(spec) - {"switches", "parts", "nets", "truth", "test"}:
        print("结论：spec 顶层只能有 switches、parts、nets、truth、test 五个键")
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
