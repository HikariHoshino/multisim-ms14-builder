"""后台仿真测试：不开 Multisim 窗口，用 Multisim 自己的仿真引擎按 spec 的 test 逐步核对电路。

做法：先让 Multisim 对电路本身跑一小段原生仿真，再用命令行 listing expand 导出它自己生成的完整网表。
任何元件（74 系列和 CMOS 芯片、电阻、电容、LED、555、运放、二极管、晶体管、继电器……）的模型都由
Multisim 自己写进这份网表，脚本不登记任何型号。在这份网表上只做三处改动：
  开关：把单刀双掷开关内部的控制电压换成按测试步骤变化的分段线性电压，开关照常在两个触点之间切换；
  时钟源和 test 里设定电压的电源：把波形换成分段线性电压；
  输出：需要读的网络是纯数字节点时加数模接口引出，需要读电流的引脚串一个 0 V 电压源当电流表。
改好的网表经 MultisimCircuit.DoCommandLine 交给同一个仿真引擎运行。

用法：python simtest.py 电路.ms14 spec.json

时序电路和模拟电路按 spec 的 test 逐步核对；组合电路把 truth 按格雷码顺序展开成逐行测试（每步只拨一个开关），
全部输入组合都跑一遍。test 的写法见 speccheck.py 开头，模拟量用 V(元件.引脚)、I(元件.引脚)、F(元件.引脚)。
"""
import bisect
import html
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ms14  # noqa: E402
import msrun  # noqa: E402
import netcheck  # noqa: E402
import speccheck  # noqa: E402

SEGS = "ABCDEFG"   # 七段数码管的段引脚
HIGH = 2.5         # 数字指示灯、数码管的高电平门限（V）


def _txt(v):
    v = html.unescape(v).replace("\r", "")
    if v.startswith("&UNI"):                    # 含中文的字符串存成 &UNI + _uc 转义
        return netcheck.decode_uc(v[4:])
    return v[4:] if v.startswith("&ASC") else v


def components(ms14_path):
    """从 .ms14 的 XML 里取每个元件自身的属性：位号、型号、网表模板、模型名、模型文本，保留原始换行。

    元件属性里第一组字符串依次是 系列、型号、系列、模型名、…、模型文本（第 6 项）；一片多门芯片的每个门
    是一个独立元件，位号相同，模板里写成 a%p_a、a%p_b，引脚是该门自己的 1A、2A……"""
    x = ms14.decode(open(ms14_path, "rb").read())
    if isinstance(x, bytes):
        x = x.decode("utf-8", "replace")
    # 位号管理器：键是元件内部名（LocalName，多门芯片再接放置时的门字母），值是画面上的位号和该门的网表模板。
    # 用户在 Multisim 里改过位号或把几个门并进同一片（U4A 改成 U2B）时，内部名不变，位号和模板以这里为准。
    refdes = {}
    for m in re.finditer(r'<CIRToInfoMapItem CIRKey="&amp;ASC([^"]*)">\s*<RefDesInfo ([^>]*)>', x):
        a = dict(re.findall(r'(\w+)="([^"]*)"', m.group(2)))
        num = int(a.get("IRNumber", "-1"))
        refdes[m.group(1)] = (_txt(a.get("IRPrefix", "")) + (str(num) if num >= 0 else ""),
                              _txt(a.get("SpiceTemplate", "")).strip())
    for k in list(refdes):
        if len(k) > 1 and k[-1].isalpha() and k[:-1] not in refdes:
            refdes[k[:-1]] = refdes[k]
    out = []
    for m in re.finditer(r'<CiComponent Class="CiComponent" LocalName="&amp;ASC([^"]*)"(.*?)</CiComponent>', x, re.S):
        body = m.group(2)
        t = re.search(r'<CiaSpiceTmpltExprt Class="CiaSpiceTmpltExprt" String="([^"]*)"', body)
        s = re.search(r'<CiaCollString Class="CiaCollString">\s*<strings>(.*?)</strings>', body, re.S)
        v = [_txt(a) for a in re.findall(r'<Item Value="([^"]*)"', s.group(1))] if s else []
        v += [""] * (15 - len(v))
        ref, tmpl = refdes.get(m.group(1), (m.group(1), ""))
        out.append({"ref": ref, "local": m.group(1), "type": v[1], "tmpl": tmpl or (_txt(t.group(1)).strip() if t else ""),
                    "mname": v[3], "mtext": v[5], "lib": [v[14], v[0], v[1]]})
    return out


def truth_test(spec):
    """组合电路：把 truth 按格雷码顺序展开成 test，每步只拨一个开关，标签是 S1…Sn 的取值。"""
    sw = speccheck.switch_names(spec)
    n = len(sw)
    want = {}
    for o, t in spec["truth"].items():
        if re.fullmatch(r"[01xX]+", t):
            want[o] = lambda b, t=t: t[speccheck._row(b)]
        else:
            f = speccheck._expr(t, n)
            want[o] = lambda b, f=f: f(b)
    steps, prev = [], None
    for k in range(1 << n):
        g = k ^ (k >> 1)
        bits = [(g >> (n - 1 - i)) & 1 for i in range(n)]
        st = {"label": speccheck._bits(bits),
              "expect": {o: ("x" if f(bits) in ("x", "X") else int(f(bits))) for o, f in want.items()}}
        if prev is not None:
            st["set"] = {sw[i]: bits[i] for i in range(n) if bits[i] != prev[i]}
        steps.append(st)
        prev = bits
    return steps


def deck(local, work):
    """Multisim 为这个电路生成的完整网表，按行返回（不含标题和 .end）。"""
    cmd, log = os.path.join(work, "deck.cir"), os.path.join(work, "deck.log")
    open(cmd, "w", encoding="ascii").write("listing expand\necho deck-done\n")
    state = msrun.call("main", "deck", local, cmd, log, "1e-6")
    text = open(log, errors="replace").read() if os.path.exists(log) else ""
    lines, prev = [], None
    for raw in text.splitlines():
        if raw == prev:          # 日志里每行网表连写两遍
            continue
        prev = raw
        m = re.match(r"\s*\d+ : (.*)$", raw)
        if m and m.group(1).strip().lower() != ".end":
            lines.append(m.group(1).rstrip())
    if not lines:
        raise RuntimeError("Multisim 没有生成网表（%s）：%s" % (state.strip(), text[-1500:] or "没有日志"))
    return lines


def _tokens(line):
    return line.replace("[", " ").replace("]", " ").split()


def top_instances(lines):
    """顶层（不在 .subckt 里）的元件实例：{实例名: 行号}。"""
    depth, out = 0, {}
    for i, l in enumerate(lines):
        t = l.split()
        if not t:
            continue
        k = t[0].lower()
        if k == ".subckt":
            depth += 1
        elif k == ".ends":
            depth -= 1
        elif depth == 0 and k[0] not in ".*":
            out.setdefault(k, i)
    return out


def find_inst(insts, ref, prefix=None):
    """元件 ref 在网表里的实例行号。实例名是类型字母加小写位号，多门芯片再接 _a、_b……；中文位号是 _uc 转义。"""
    want, out = ref.lower(), []
    for name, i in insts.items():
        if prefix and name[0] != prefix:
            continue
        rest = netcheck.decode_uc(name[1:]).lower()
        if rest == want or re.fullmatch(re.escape(want) + r"_[a-z]", rest):
            out.append(i)
    return out


def node(net):
    return net.lower()


def _pwl(pts, tstop):
    out, last = [], None
    for t, v in pts:
        if last is None:
            out.append((0.0, v))
        elif v != last:
            out += [(t, last), (t + 1e-9, v)]
        last = v
    out.append((tstop, last))
    return "pwl(%s)" % " ".join("%.9g %.6g" % p for p in out)


def schedule(spec, T):
    """把 test 展开成 (动作时间表, 采样点列表, 结束时刻)。动作时间表 [(时刻, {输入: 值})]；
    采样点 (时刻, 窗口起点, 步骤标签, 期望 dict)。时钟源和开关一样按脉冲驱动；wait 让时间往前走，不动输入。"""
    cur = {s: 0 for s in speccheck.switch_names(spec)}
    cur.update({p["name"]: 0 for p in spec["parts"] if p["role"] == "clock"})
    for st in spec["test"]:                 # 被设定电压的电源，开始就取它第一次设定的值
        for k, v in st.get("set", {}).items():
            cur.setdefault(k, v)
    events = [(0.0, dict(cur))]
    samples = []
    t = 0.0

    def act(changes):
        nonlocal t
        t += T
        cur.update(changes)
        events.append((t, dict(cur)))

    for i, st in enumerate(spec["test"], 1):
        lab = st.get("label", str(i))
        t0 = t
        if "set" in st:
            act(st["set"])
        if "pulse" in st:
            for k in range(st.get("times", 1)):
                act({st["pulse"]: 1})
                act({st["pulse"]: 0})
                if "expect_each" in st:
                    samples.append((t + T * 0.9, t, "%s-%d" % (lab, k + 1),
                                    {o: v[k] for o, v in st["expect_each"].items()}))
        if "wait" in st:
            t += speccheck.si(st["wait"])
            if "expect" in st:
                samples.append((t, t0 + 0.2 * (t - t0), lab, st["expect"]))
        elif "expect" in st:
            samples.append((t + T * 0.9, t, lab, st["expect"]))
    return events, samples, t + T


class Deck:
    """在 Multisim 生成的网表上改输入、加监测。"""

    def __init__(self, spec, nets, lines):
        self.spec, self.lines = spec, list(lines)
        self.insts = top_instances(self.lines)
        self.pin_net = {p: n for n, ps in nets.items() for p in ps}
        self.vcc = next((n for n, ps in nets.items() if "VCC.VCC" in ps), None)
        self.extra, self.saves, self.reads = [], [], {}
        self.analog = {x.lower() for l in self.lines if l.split() and l.split()[0][0].lower() not in "a.*"
                       for x in _tokens(l)[1:]}
        self.nodes = {x.lower() for l in self.lines for x in _tokens(l)[1:]}

    def drive(self, events, tstop):
        switches = speccheck.switch_names(self.spec)
        parts = {p["name"]: p for p in self.spec["parts"]}
        for s in sorted({k for _, cur in events for k in cur}):
            series = [(t, cur[s]) for t, cur in events]
            if s in switches:
                self._switch(s, series, tstop)
                continue
            hit = find_inst(self.insts, s, "v")
            if len(hit) != 1:
                raise ValueError("网表里找不到电压源 %s（test 里设定或脉冲驱动的元件必须是开关或电压源）" % s)
            t = self.lines[hit[0]].split()
            k = 5.0 if s in parts and parts[s]["role"] == "clock" else 1.0
            self.lines[hit[0]] = "%s %s %s %s" % (t[0], t[1], t[2], _pwl([(tt, v * k) for tt, v in series], tstop))

    def _switch(self, s, series, tstop):
        # Multisim 的单刀双掷开关是一个子电路：电压源 v2 经 20 Ω 驱动两个电流控制开关，v2 为 0 时 2 脚接 1 脚，
        # 为 5 V 时 2 脚接 3 脚。spec 里 1 表示拨到 VCC 一侧，1 脚接 VCC 的（反接）就反过来
        hit = find_inst(self.insts, s, "x")
        if len(hit) != 1:
            raise ValueError("网表里找不到开关 %s 的实例" % s)
        t = self.lines[hit[0]].split()
        sub = (t[t.index("params:") - 1] if "params:" in t else t[-1]).lower()
        inv = self.vcc is not None and self.pin_net.get(s + ".1") == self.vcc
        k = next((i for i, l in enumerate(self.lines) if l.lower().split()[:2] == [".subckt", sub]), None)
        j = k
        while j is not None and j + 1 < len(self.lines) and self.lines[j + 1].split()[:1] != [".ends"]:
            j += 1
            if re.match(r"v2 \S+ \S+ dc ", self.lines[j], re.I):
                a, b = self.lines[j].split()[1:3]
                self.lines[j] = "v2 %s %s %s" % (a, b, _pwl([(tt, 5.0 if v != inv else 0.0) for tt, v in series],
                                                             tstop))
                return
        raise ValueError("开关 %s 的仿真模型认不出（子电路 %s 里没有控制电压 v2）" % (s, sub))

    def volt(self, ref):
        """引脚 ref 所在网络的电压在结果文件里的变量名；接地返回 "0"，没接线返回 None。"""
        net = self.pin_net.get(ref)
        if net is None:
            return None
        nd = node(net)
        if nd in ("0", "gnd"):
            return "0"
        key = "V:" + nd
        if key not in self.reads:
            if nd in self.analog:
                self.reads[key] = nd
            elif nd in self.nodes:
                m = "simtest_mon%d" % len(self.reads)
                self.extra.append("a%s [%s] [%s] simtest_dac" % (m, nd, m))
                self.extra.append("r%s %s 0 1meg" % (m, m))
                self.reads[key] = m
            else:
                raise ValueError("网表里没有 %s 所在的网络 %s" % (ref, net))
            self.saves.append("$" + self.reads[key])
        return self.reads[key]

    def amp(self, ref):
        """流进引脚 ref 的电流：在引脚和网络之间串一个 0 V 电压源，读它的支路电流。"""
        comp, pin = ref.split(".", 1)
        net = self.pin_net.get(ref)
        if net is None:
            raise ValueError("%s 没接线，读不了电流" % ref)
        nd, key = node(net), "I:" + ref
        if key in self.reads:
            return self.reads[key]
        hit = find_inst(self.insts, comp)
        if len(hit) != 1:
            raise ValueError("网表里找不到元件 %s 的实例，读不了电流" % comp)
        t = self.lines[hit[0]].split()
        pos = [i for i, x in enumerate(t[1:], 1) if x.lower() == nd]
        if len(pos) == 1:
            m = "simtest_am%d" % len(self.reads)
            t[pos[0]] = m
            self.lines[hit[0]] = " ".join(t)
            self.extra.append("v%s %s %s dc 0" % (m, nd, m))
            self.reads[key] = "v" + m
        else:
            # Multisim 已经在这个引脚上串了测电流用的 pinvoltage 电压源（正端接网络、负端接引脚）
            src = [l.split()[0].lower() for l in self.lines if l.lower().startswith("v" + comp.lower() + ".pinvoltage")
                   and l.split()[1].lower() == nd]
            if len(src) != 1:
                raise ValueError("%s 有几个引脚接在同一个网络 %s 上，分不出流进 %s 的电流" % (comp, net, pin))
            self.reads[key] = src[0]
        self.saves.append(self.reads[key] + "#branch")
        return self.reads[key]

    def text(self):
        extra = list(self.extra)
        # 数字芯片的接口子电路接在隐含的数字电源 vcc、数字地 gnd 上，Multisim 原生仿真时在幕后把它们接好，
        # 导出的网表里没有这两句，这里补上（电路里已有 VCC 电源符号时 vcc 由它供电）
        driven = {l.split()[1].lower() for l in self.lines if l[:1].lower() == "v" and len(l.split()) > 2}
        if "gnd" in self.nodes:
            extra.append("vsimtest_gnd gnd 0 dc 0")
        if "vcc" in self.nodes and "vcc" not in driven:
            extra.append("vsimtest_vcc vcc 0 dc 5")
        if any(l.startswith("asimtest_") for l in extra):
            extra.append(".model simtest_dac dac_bridge(out_low=0 out_high=5 out_undef=2.5)")
        return "** simtest **\n" + "\n".join(self.lines + extra) + "\n.end\n"


MEAS = re.compile(r"^([VIF])\((.+)\)$")


def outputs(spec, d):
    """每个要核对的输出怎么读：{名字: (类型, [读数句柄])}。"""
    out = {}
    parts = {p["name"]: p for p in spec["parts"]}
    keys = {k for st in spec["test"] for e in ("expect", "expect_each") for k in st.get(e, {})}
    for name in sorted(keys):
        p = parts.get(name)
        if p is not None and p["role"] == "probe":
            out[name] = ("logic", [d.volt(name + ".1")])
        elif p is not None and p["role"] == "display":
            out[name] = ("hex", [d.volt("%s.%d" % (name, k)) for k in range(1, 5)])
        elif p is not None and p["role"] == "seg7":
            # 段亮不亮看流过的电流：数码管各段是发光二极管，段脚电压随驱动方式变化，阈值靠不住
            out[name] = ("seg7", [d.amp("%s.%s" % (name, k)) if d.pin_net.get("%s.%s" % (name, k)) else None
                                  for k in SEGS])
        elif p is not None and p["role"] == "led":
            out[name] = ("led", [d.amp(name + "." + speccheck.led_anode(p["lib"]))])
        else:
            m = MEAS.match(name)
            kind, args = m.group(1), [a.strip() for a in m.group(2).split(",")]
            out[name] = (kind, [d.amp(args[0])] if kind == "I" else [d.volt(a) for a in args])
    return out


def run(text, saves, tstop, tmax, work):
    cir, raw, log, cmd = (os.path.join(work, f) for f in ("net.cir", "raw.tmp", "log.txt", "cmd.cir"))
    open(cir, "w", encoding="utf-8").write(text)
    vs = " ".join(saves)   # 节点电压写作 $节点名，支路电流写作 电压源名#branch；写 V(节点) 会报找不到
    # 仿真命令行把路径里的反斜杠当转义符（\t 变成制表符），所以命令文件里一律写正斜杠
    open(cmd, "w", encoding="ascii").write(
        'source "%s"\nbegin-scope page Transient Analysis\nsave %s\niplot %s\n'
        "DigitalThreshold 2.500000 2.500000\nset inertialdelay\n"
        "tran -env-options %g %g 0 %g\nif-error end-scope audit-log-show\n"
        'write-and-destroy-iplot "%s"\nend-scope\necho sim-done\n'
        % (cir.replace("\\", "/"), vs, vs, tmax, tstop, tmax, raw.replace("\\", "/")))
    state = msrun.call("sim", "sim", cmd, log, raw, "600")
    if not os.path.exists(raw):
        lg = open(log, errors="replace").read() if os.path.exists(log) else ""
        raise RuntimeError("仿真没有产生结果（%s）：\n%s" % (state.strip(), lg[-3000:]))
    return raw


def parse_raw(raw):
    """结果文件分若干段：模拟量一段（每个时间点先写序号和时间，随后逐个写各变量的值）；Multisim 当成数字节点的
    网络各自一段（DigitalFlags: Yes，每行“时间, 逻辑状态, 强度”，只在状态变化时记一行，时间轴各自独立）。
    返回 {变量名小写: (时间列表, 数值列表)}，逻辑状态折算成 0 V / 5 V。"""
    txt = open(raw, errors="replace").read()
    out = {}
    for block in txt.split("Plotname:")[1:]:
        head, _, body = block.partition("Values:")
        names = [n.lower() for n in re.findall(r"^\t\d+\t\S+\t\S+\t(\S+)$", head, re.M)]
        if not names:
            continue
        if "DigitalFlags: Yes" in head:
            t, v = [], []
            for line in body.strip().splitlines():
                f = [x.strip() for x in line.split(",")]
                if len(f) >= 2 and f[0]:
                    t.append(float(f[0]))
                    v.append(5.0 * float(f[1]))
            for n in names[1:]:
                out[n] = (t, v)
            continue
        vals, nv = body.split(), len(names)
        cols = [[] for _ in range(nv)]
        for k in range(0, len(vals) - nv, nv + 1):      # 每个时间点：序号，随后 nv 个值
            for j in range(nv):
                cols[j].append(float(vals[k + 1 + j]))
        for j, n in enumerate(names[1:], 1):
            out[n] = (cols[0], cols[j])
        out.setdefault("time", (cols[0], cols[0]))
    return out


class Wave:
    def __init__(self, data):
        self.data = data
        self.t = data.get("time", ([], []))[0]

    def col(self, h):
        for cand in (h, "v(%s)" % h, "i(%s)" % h, "%s#branch" % h):
            if cand in self.data:
                return self.data[cand]
        raise KeyError("结果文件里没有 %s（有：%s）" % (h, " ".join(list(self.data)[:20])))

    def at(self, h, t):
        if h == "0":
            return 0.0
        ts, c = self.col(h)
        return c[max(bisect.bisect_right(ts, t) - 1, 0)]

    def freq(self, h, t0, t1):
        """窗口内上升穿越中间电平的次数折算成频率。"""
        if h == "0":
            return 0.0
        ts, c = self.col(h)
        i0, i1 = bisect.bisect_left(ts, t0), bisect.bisect_right(ts, t1)
        seg = c[i0:i1]
        if len(seg) < 3 or max(seg) - min(seg) < 0.1:
            return 0.0
        mid = (max(seg) + min(seg)) / 2
        ups = [ts[i0 + i] for i in range(1, len(seg)) if seg[i - 1] < mid <= seg[i]]
        return (len(ups) - 1) / (ups[-1] - ups[0]) if len(ups) >= 2 else 0.0


def evaluate(wave, outs, t, t0):
    got = {}
    for o, (kind, hs) in outs.items():
        if kind == "logic":
            got[o] = None if hs[0] is None else int(wave.at(hs[0], t) > HIGH)
        elif kind == "hex":
            got[o] = sum((int(wave.at(h, t) > HIGH) if h else 0) << i for i, h in enumerate(hs))
        elif kind == "seg7":
            # 共阳极、共阴极都按段电流判断，电流方向不论；没接线的段不亮
            got[o] = "".join("1" if h and abs(wave.at(h, t)) > speccheck.LED_ON else "0" for h in hs)
        elif kind == "led":
            got[o] = int(wave.at(hs[0], t) > speccheck.LED_ON)
        elif kind == "V":
            got[o] = wave.at(hs[0], t) - (wave.at(hs[1], t) if len(hs) > 1 else 0.0)
        elif kind == "I":
            got[o] = wave.at(hs[0], t)
        else:
            got[o] = wave.freq(hs[0], t0, t)
    return got


def matches(want, got):
    """数字量要求相等；模拟量写成数时允许 ±5%，写成 [下限, 上限] 时落在区间里。"""
    if want == "x":
        return True
    if isinstance(want, list):
        return want[0] <= got <= want[1]
    if isinstance(got, float):
        return abs(got - want) <= 0.05 * abs(want) + 1e-9
    return got == want


def fmt(v):
    return "%.4g" % v if isinstance(v, float) else str(v)


def main(ms14_path, spec_path):
    spec = json.load(open(spec_path, encoding="utf-8"))
    if "test" not in spec and "truth" not in spec:
        print("结论：失败。spec 既没有 test 也没有 truth，没有可核对的期望输出")
        return 1
    if "test" not in spec:
        spec["test"] = truth_test(spec)
    T = speccheck.si(spec.get("step", "2us"))
    work = msrun.ascii_dir()
    local = os.path.join(work, "c.ms14")
    shutil.copyfile(ms14_path, local)
    try:
        nets = netcheck.netlist(local)
        lines = deck(local, work)
    except RuntimeError as e:
        print("结论：失败。Multisim 导不出网表，电路文件可能是空的或仿真不了：%s" % str(e)[:300])
        return 1
    events, samples, tstop = schedule(spec, T)
    d = Deck(spec, nets, lines)
    try:
        d.drive(events, tstop)
        outs = outputs(spec, d)
    except ValueError as e:
        print("结论：失败。" + str(e))
        return 1
    try:
        raw = run(d.text(), d.saves, tstop, T / 100, work)
    except RuntimeError as e:
        print(e)
        print("结论：失败。Multisim 没有产生仿真结果，工作目录 " + work)
        return 1
    wave = Wave(parse_raw(raw))
    bad, n, rows = [], 0, []
    for t, t0, label, exp in samples:
        got = evaluate(wave, outs, t, t0)
        rows.append((label, got))
        for o, v in exp.items():
            if v == "x":
                continue
            n += 1
            if not matches(v, got[o]):
                bad.append("步骤 %s：%s 期望 %s，仿真得到 %s" % (label, o, v, fmt(got[o])))
    print("工作目录：" + work)
    print("仿真点数 %d，核对 %d 个输出值" % (len(wave.t), n))
    for label, got in rows:
        print("  %-6s %s" % (label, " ".join("%s=%s" % (k, fmt(v)) for k, v in got.items())))
    for b in bad:
        print("错误：" + b)
    print("结论：" + ("仿真结果与测试表全部一致" if not bad else "有 %d 处不一致" % len(bad)))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1], sys.argv[2]))
