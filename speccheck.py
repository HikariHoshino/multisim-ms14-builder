"""不开 Multisim 检查 spec：先查写法，再按芯片逻辑把每种开关组合算一遍，与 truth 逐行比对。

用法：python speccheck.py spec.json
最后一行以“结论：”开头。退出码 0 = 可以交给 build.py；1 = 有错误，按列出的每一条改 spec 后重跑。
build.py 开头会自动调用这里，不通过就不启动 Multisim。

truth 写法（写了 nets 就必须写 truth）：键是每个指示灯的名字，值二选一：
  表格串："01101001"，长度 = 2 的开关数次方，第 k 个字符是 S1…Sn 组成二进制数 k 时的输出，S1 是最高位；
          不会出现的组合写 x。
  表达式："S1 ^ S2 ^ S3"，只能用 S1…Sn、0、1、括号和 ~（非）、&（与）、|（或）、^（异或）。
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
PROBE_LIB = ["Indicators", "PROBE", "PROBE_DIG_RED"]
ROLES = ("chip", "gate", "probe")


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


def check(spec):
    """返回 (错误列表, 提醒列表, 逻辑核对说明, 测试表行列表)。"""
    err, warn = [], []
    n = spec.get("switches")
    if not isinstance(n, int) or not 1 <= n <= 26:
        return ["switches 必须是 1～26 的整数"], warn, "", []
    parts = spec.get("parts")
    if not isinstance(parts, list) or not parts:
        return ["parts 必须是非空列表"], warn, "", []
    switches = ["S%d" % (i + 1) for i in range(n)]
    lib = {}
    for i, p in enumerate(parts):
        where = "parts 第 %d 项" % (i + 1)
        if not isinstance(p, dict) or set(p) - {"name", "role", "lib", "section"}:
            err.append("%s 只能有 name、role、lib 三个键" % where)
            continue
        name, role, lb = p.get("name"), p.get("role"), p.get("lib")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name):
            err.append("%s 的 name 必须是字母开头的英文名，如 U1、D、Bo" % where)
            continue
        if name in lib or name in switches or name in ("VCC", "0", "GND") or re.fullmatch(r"S\d+|P\d+", name):
            err.append("%s 的 name %s 重复或与开关、电源、地、占位的名字冲突" % (where, name))
        if role not in ROLES:
            err.append("%s（%s）的 role 必须是 chip、gate、probe 之一" % (where, name))
        if not (isinstance(lb, list) and len(lb) == 3 and all(isinstance(x, str) and x for x in lb)):
            err.append("%s（%s）的 lib 必须是三个非空字符串 [组, 系列, 型号]" % (where, name))
            continue
        if lb[2] in CHIPS and lb != ["TTL", "74LS", lb[2]]:
            err.append("%s（%s）的 lib 应写成 [\"TTL\", \"74LS\", \"%s\"]" % (where, name, lb[2]))
        if role == "probe" and lb != PROBE_LIB:
            err.append("%s（%s）是指示灯，lib 应写成 %s" % (where, name, json.dumps(PROBE_LIB)))
        if role != "probe" and lb == PROBE_LIB:
            err.append("%s（%s）是指示灯，role 应为 probe" % (where, name))
        if lb[2] + "N" in CHIPS:
            err.append("%s（%s）的型号应写成 %sN（74LS 一律用带 N 的版本）" % (where, name, lb[2]))
        elif role in ("chip", "gate") and lb[2] not in CHIPS:
            warn.append("%s 的型号 %s 不在已知表里：引脚名和逻辑都没法预先核对，型号和引脚名必须向用户确认"
                        % (name, lb[2]))
        lib[name] = lb
    if err:
        return err, warn, "", []
    nets, truth = spec.get("nets"), spec.get("truth")
    if nets is None:
        if truth is not None:
            err.append("写了 truth 却没写 nets：truth 只在自动连线时用")
        return err, warn, "没写 nets，只放元件不连线，逻辑不核对", []
    if not isinstance(nets, dict) or not nets:
        return ["nets 必须是 {网络名: [\"元件.引脚\", ...]} 形式的非空对象"], warn, "", []

    # 每个元件有哪些引脚；未知型号为 None（不核对引脚名）
    pins = {s: {"1", "2", "3"} for s in switches}
    pins.update({"VCC": {"VCC"}, "0": {"1"}})
    for name, lb in lib.items():
        if lb == PROBE_LIB:
            pins[name] = {"1"}
        elif lb[2] in CHIPS:
            pins[name] = set(CHIPS[lb[2]][0]) | set(CHIPS[lb[2]][1])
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
                if lib.get(comp, ["", "", ""])[2] in CHIPS and CHIPS[lib[comp][2]][1] == ["1Y"]:
                    hint = "；门电路只能用第 1 个门，要更多门就在 parts 里再加一个同型号的元件"
                err.append("网络 %s 里的 %s：%s 没有引脚 %s，可用的有 %s%s"
                           % (net, r, comp, pin, " ".join(sorted(pins[comp])), hint))
                continue
            if r in where:
                err.append("%s 同时出现在网络 %s 和 %s 里，一个引脚只能属于一个网络" % (r, where[r], net))
            where[r] = net
    if err:
        return err, warn, "", []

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
    for name, lb in lib.items():
        if lb == PROBE_LIB and name + ".1" not in where:
            err.append("指示灯 %s 的 %s.1 没有接到任何网络" % (name, name))
    # 每个网络恰好一个信号源：电源、地、开关输出、芯片输出
    src = {}
    for r, net in where.items():
        comp, pin = r.split(".")
        drive = r in ("VCC.VCC", "0.1") or (comp in switches and pin == "2") or \
            (comp in lib and lib[comp][2] in CHIPS and pin in CHIPS[lib[comp][2]][1])
        if comp in lib and lib[comp][2] not in CHIPS and lib[comp] != PROBE_LIB:
            drive = None        # 未知芯片：分不清输入输出
        src.setdefault(net, []).append((r, drive))
    for net, lst in src.items():
        drivers = [r for r, d in lst if d]
        unknown = any(d is None for r, d in lst)
        if len(drivers) > 1:
            err.append("网络 %s 有 %d 个信号源 %s，输出接在一起会短路" % (net, len(drivers), " ".join(drivers)))
        elif not drivers and not unknown:
            err.append("网络 %s 没有信号源（只有输入脚和指示灯，没有开关输出、芯片输出、电源或地）" % net)
    if err:
        return err, warn, "", []
    for name, lb in lib.items():
        if lb[2] in CHIPS:
            loose = [p for p in CHIPS[lb[2]][0] if name + "." + p not in where]
            if loose and len(loose) < len(CHIPS[lb[2]][0]):
                warn.append("%s 的输入 %s 没接，TTL 悬空按高电平算；不用的使能脚、数据脚最好明确接 VCC 或地"
                            % (name, " ".join(loose)))
            elif loose:
                warn.append("%s 的输入全都没接，这个元件没有用上" % name)

    # 逻辑核对
    probes = [p["name"] for p in parts if p["role"] == "probe"]
    if not isinstance(truth, dict):
        return ["写了 nets 就必须写 truth，给每个指示灯写出期望输出（写法见 speccheck.py 开头）"], warn, "", []
    if set(truth) != set(probes):
        miss, extra = sorted(set(probes) - set(truth)), sorted(set(truth) - set(probes))
        return ["truth 的键必须正好是全部指示灯 %s；缺 %s，多 %s" % (probes, miss or "无", extra or "无")], warn, "", []
    rows = 1 << n
    want = {}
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
        return err, warn, "", []
    unknown = [c for c, lb in lib.items() if lb != PROBE_LIB and lb[2] not in CHIPS and
               any(r.startswith(c + ".") for r in where)]
    if unknown:
        return err, warn, "逻辑未核对：%s 没有逻辑模型。第 5 步改为人工代入，最终以用户在 Multisim 里的仿真为准" \
            % " ".join(unknown), []
    driver_of = {net: next(r for r, d in lst if d) for net, lst in src.items()}
    table, bad = [], []
    for k in range(rows):
        bits = [(k >> (n - 1 - i)) & 1 for i in range(n)]
        val = {"VCC.VCC": 1, "0.1": 0}
        val.update({s + ".2": bits[i] for i, s in enumerate(switches)})
        for _ in range(4 * len(lib) + 4):
            changed = False
            for name, lb in lib.items():
                if lb[2] not in CHIPS:
                    continue
                ins, outs, f = CHIPS[lb[2]]
                v = {p: val.get(driver_of[where[name + "." + p]]) if name + "." + p in where else 1 for p in ins}
                if None in v.values():
                    continue
                for p, y in f(v).items():
                    if val.get(name + "." + p) != y:
                        val[name + "." + p] = y
                        changed = True
            if not changed:
                break
        else:
            return ["开关组合 %s 时电路一直在变（有反馈回路），组合逻辑里不应出现" % _bits(bits)], warn, "", []
        got = {}
        for p in probes:
            y = val.get(driver_of[where[p + ".1"]])
            if y is None:
                return ["指示灯 %s 的输入算不出来，检查它所在网络的信号源" % p], warn, "", []
            got[p] = y
            w = want[p](bits)
            if w is not None and w != y:
                bad.append("  S1…S%d = %s：%s 期望 %d，按接线算出 %d" % (n, _bits(bits), p, w, y))
        table.append((bits, got))
    if bad:
        return ["逻辑不符 %d 处（spec 的接线或 truth 推错了，先核对真值表，再查接线）：" % len(bad)] + bad[:12], \
            warn, "", table
    return err, warn, "逻辑核对：%d 种开关组合全部与 truth 一致" % rows, table


def _row(bits):
    return int("".join(map(str, bits)), 2)


def _bits(bits):
    return "".join(map(str, bits))


def test_table(spec, table):
    """给用户在 Multisim 里逐行测试用的表：开关按切换键标注。"""
    n = spec["switches"]
    probes = [p["name"] for p in spec["parts"] if p["role"] == "probe"]
    head = ["S%d(键%s)" % (i + 1, "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[i]) for i in range(n)] + probes
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for bits, got in table:
        lines.append("| " + " | ".join(map(str, bits)) + " | " + " | ".join(str(got[p]) for p in probes) + " |")
    return "\n".join(lines)


def main(path):
    try:
        spec = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError) as e:
        print("结论：读不了 spec（%s）" % e)
        return 1
    if not isinstance(spec, dict) or set(spec) - {"switches", "parts", "nets", "truth"}:
        print("结论：spec 顶层只能有 switches、parts、nets、truth 四个键")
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
    if table and len(table) <= 64:
        print("在 Multisim 里逐行测试用的表（开关拨到 VCC 一侧为 1，指示灯亮为 1）：")
        print(test_table(spec, table))
    print("结论：spec 通过。" + logic)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1]))
