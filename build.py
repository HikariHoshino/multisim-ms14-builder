"""按 JSON 描述生成放好元件的 ms14，坐标按固定规则自动计算；写了 nets 时自动布局并连线。

用法：python build.py spec.json 输出.ms14 [--force]
输出文件已存在、又不是本工具上次写出的原样时拒绝覆盖（用户可能在 Multisim 里保存过），确认可以覆盖后加 --force。
开头先跑 speccheck.py，不通过就不启动 Multisim；写完后自查多行文本，最后一行以“结论：”开头。
spec.json 只写有哪些元件，不写坐标：
{
  "switches": 3,                      # 输入开关个数 0～26，切换键依次为 A、B、C……；也可写名字列表如 ["A", "B"]
  "parts": [
    {"name": "U1", "role": "chip",  "lib": ["TTL", "74LS", "74LS153N"]},
    {"name": "U2", "role": "gate",  "lib": ["TTL", "74LS", "74LS00N"]},
    {"name": "R1", "role": "part",  "lib": ["Basic", "RESISTOR", "RESISTOR_VIRTUAL"], "value": "1k"},
    {"name": "D",  "role": "probe", "lib": ["Indicators", "PROBE", "PROBE_DIG_RED"]}
  ],
  "nets": {"A": ["S1.2", "U1.A"], ...},  # 可选，每个网络列出全部引脚，写法见 AGENTS.md 3.2
  "truth": {"D": "S1 ^ S2 ^ S3"}        # 写了 nets 就必须写 truth 或 test，写法见 speccheck.py
}
role：chip 主芯片，gate 门电路，clock 时钟源，part 其他元件（电阻、电容、晶体管、555 等），probe 指示灯，
led 发光二极管，display 带译码的数码管，seg7 七段数码管。lib 可以是 Multisim 库里的任何元件（python mslib.py 关键字 查）。
元件放置：先交给 Multisim 接口 ReplaceComponent；接口放不了的系列（api_bad.json，如普通电阻电容电感、部分晶体管）
从示例电路里把同型号元件整个移植过来（mslib.donors），value 用接口 RLCValue 设定。
一片里有几个单元的门和触发器（74LS00N 的 4 个与非门、74LS74N 的 2 个触发器），nets 里用到第 2 个及以后的单元时
（如 U2.2A、U2.~2PR）自动生成该单元（U2B……），引脚和仿真模板按库里的单元映射填写。
布局常量见下方 LAYOUT，规则写在项目说明文档的“文件构建规范”里；有 nets 时改用 arrange_wired 的 A 纸布局。
"""
import copy
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ms14  # noqa: E402
import msedit  # noqa: E402
import mslib  # noqa: E402
import msrun  # noqa: E402
import restore_ws  # noqa: E402
import route  # noqa: E402
import speccheck  # noqa: E402

# 底板被改动过，生成的文件就可能仿真不了（见 AGENTS.md 第 8 节第 7 条）。确实要换底板时同步更新这个值
BASE_SHA256 = "5efa0330dd41c7d867e89519f863211ee9b816837a2a0e200ee5366a8d9bba0b"
WRITTEN = os.path.join(HERE, ".written.json")   # 本工具写出过的文件及其哈希，用来判断用户是否保存过
API_BAD = os.path.join(HERE, "api_bad.json")    # ReplaceComponent 放不了的系列（组|系列）和型号（组|系列|型号）
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"

LAYOUT = {
    "grid": 9,
    "vcc": (54, 54),          # VCC 符号原点
    "sw_x": 243,              # 开关边框右下角 x
    "sw_y0": 252,             # 第一个开关边框右下角 y
    "sw_step": 99,            # 开关固定间距
    "col_gap": 36,            # 开关列到芯片列的水平间隔
    "chip_y": 153,            # 芯片顶部 y
    "chip_gap": 108,          # 芯片之间的水平间隔
    "row_gap": 54,            # 芯片底部到门电路行的垂直间隔
    "gate_gap": 36,           # 门电路之间的水平间隔
    "probe_gap": 117,         # 最右元件到指示灯列的水平间隔
    "probe_step": 81,         # 指示灯固定间距
}


def snap(v):
    g = LAYOUT["grid"]
    return int(round(v / g)) * g


def origin(c, name):
    t = c.graphic_of(c.components()[name])[0]
    if "Transformer-M20" in t.attrib:
        return float(t.attrib["Transformer-M20"]), float(t.attrib["Transformer-M21"])
    br = next(e for e in t.iter("CIITSymbolBorderRect"))
    return float(br.attrib["Transformer-M20"]), float(br.attrib["Transformer-M21"])


def place(c, name, x, y):
    x0, y0 = origin(c, name)
    c.move(name, snap(x) - x0, snap(y) - y0)


def rename(c, old, new):
    comp = c.components()[old][0]
    comp.attrib["LocalName"] = "&ASC" + new
    for e in c.root.iter():
        if e.attrib.get("Output") == "&ASC" + old:
            e.attrib["Output"] = "&ASC" + new
        rd = e.attrib.get("RefDes", "")
        tag = "!0" + old + "!0"
        if tag in rd:
            rd = rd.replace(tag, "!0" + new + "!0")
            e.attrib["RefDes"] = rd
            e.attrib["RefDesStrSize"] = str(len(rd.replace("&ASC", "")))
            e.attrib["Prefix"] = "&ASC" + new
            e.attrib["Number"] = "0"


def set_key(c, name, key):
    """开关切换键：CiComponent 参数表的第一个字符串，以及符号上“键 = X”的文字。"""
    it = c.components()[name]
    it[0].find(".//CiaParamList/strings/Item").attrib["Value"] = "&ASC" + key
    for e in c.graphic_of(it).iter("CIITSymTextCompValue"):
        e.attrib["Output"] = re.sub(r"= \w ", "= %s " % key, e.attrib["Output"])


def set_freq(c, name, freq):
    """时钟源频率：参数表第 2 项（parameters 存带 SI 前缀的写法如 1k，doubles 存去掉前缀的数），以及符号上的数值文字。"""
    num = freq[:-3] if freq.endswith("kHz") else freq[:-2]
    it = c.components()[name]
    pl = it[0].find(".//CiaParamList")
    pl.find("parameters")[1].attrib["Value"] = "&ASC" + num + ("k" if freq.endswith("kHz") else "")
    pl.find("doubles")[1].attrib["Value"] = num
    for e in c.graphic_of(it).iter("CIITSymTextCompValue"):
        e.attrib["Output"] = re.sub(r"^&ASC[\d.]+k?Hz", "&ASC" + freq, e.attrib["Output"])


def geometry(c):
    """{元件名: ({引脚名: (PortID, 连接器 Item, x, y)}, 本体矩形)}"""
    ports = {it.get("CiID"): it[0].get("LocalName").replace("&ASC", "")
             for it in c.elements.findall("Item[@Class='CiPort']")}
    geo = {}
    for name, it in c.components().items():
        pins, rect = route.symbol_geometry(c.graphic_of(it))
        geo[name] = ({ports[pid]: (pid, conn, x, y) for pid, conn, x, y in pins if pid in ports}, rect)
    return geo


def put_pin(c, name, pin, x, y):
    """移动元件，使它的引脚 pin 落在 (x, y)。"""
    _, _, px, py = geometry_of(c, name)[0][pin]
    c.move(name, snap(x - px), snap(y - py))


def geometry_of(c, name):
    ports = {it.get("CiID"): it[0].get("LocalName").replace("&ASC", "")
             for it in c.ports_of(c.components()[name])}
    pins, rect = route.symbol_geometry(c.graphic_of(c.components()[name]))
    return {ports[pid]: (pid, conn, x, y) for pid, conn, x, y in pins if pid in ports}, rect


def display_extent(c, name):
    """元件连同名字、数值、切换键标签在内的显示范围。"""
    g = c.graphic_of(c.components()[name])
    return route.extent(geometry_of(c, name)[1], route.label_boxes(g))


SHEET = (20, 20, 940, 700)      # A 纸（960×720）图框内边界


def arrange_wired(c, spec):
    """要连线时的布局（必须放进默认 A 纸）：
    开关一列放不下就分两列，第二列下错 3 格，让第一列的输出线从第二列两个开关之间穿过；
    芯片和门竖排一列；指示灯在芯片右侧，放不下一行就分上下两行。"""
    G, L = LAYOUT["grid"], LAYOUT
    parts, nets = spec["parts"], spec["nets"]
    switches = speccheck.switch_names(spec)
    x0, y0, x1, y1 = SHEET
    place(c, "VCC", *L["vcc"])
    vx, vy = geometry_of(c, "VCC")[0]["VCC"][2:]
    # 开关：引脚 3 在上（接 VCC）、引脚 1 在下（接地）、引脚 2 是输出
    pitch, shift = 9 * G, 3 * G
    top = vy + 2 * G
    cap = int((y1 - 9 * G - top) // pitch) + 1        # 最下面还要放接地符号
    n = len(switches)
    cols = [switches] if n <= cap else [switches[:(n + 1) // 2], switches[(n + 1) // 2:]]
    if len(cols[-1]) > cap:
        sys.exit("结论：失败。开关太多，A 纸放不下：%d 个" % n)
    px = vx + 4 * G
    if switches:
        for ci, col in enumerate(cols):
            for i, s in enumerate(col):
                put_pin(c, s, "3", px, top + ci * shift + i * pitch)
            px = geometry_of(c, col[0])[0]["2"][2] + 6 * G
        last = geometry_of(c, cols[0][-1])[0]["1"][3]
    else:
        last = top
    put_pin(c, "0", "1", vx + G, last + 3 * G)
    # 芯片和门按信号流向分列：吃芯片输出的门放在芯片右边一列，其余的门（如给芯片供反变量的反相器）
    # 放在开关和芯片之间一列；有芯片时芯片一列，各列竖直居中，列与列之间留走线通道
    sw_right = max([geometry_of(c, s)[0]["2"][2] for s in switches] or [vx + 4 * G])
    chips = [p["name"] for p in parts if p["role"] == "chip"]
    # 时钟源、电阻电容等其他元件、发光二极管和门一样按信号流向放
    gates = [p["name"] for p in parts if p["role"] in ("gate", "clock", "part", "led")]
    chip_out = set()
    for ch in chips:
        pins, rect = geometry_of(c, ch)
        chip_out |= {(ch, n) for n, v in pins.items() if v[2] >= rect[2]}
    post = [g for g in gates if any(
        any((o, q) in chip_out for o, q in (r.split(".", 1) for r in refs)) and any(r.startswith(g + ".") for r in refs)
        for refs in nets.values())] if chips else []
    pre = [g for g in gates if g not in post]

    def links(a, b):
        """a、b 两组元件之间直接相连的网络数，决定中间走线通道的宽度。"""
        return sum(1 for refs in nets.values()
                   if any(r.split(".", 1)[0] in a for r in refs) and any(r.split(".", 1)[0] in b for r in refs))

    def channel(n):
        # 每根线一条竖道，再加芯片引脚门口保留的 2 格；线少时也至少留 8 格，否则拐不开
        return max(n + 2, 8) * G

    def vpins(s):
        """上下边有引脚（如触发器的 ~PR、~CLR）；隐藏的电源脚不算。"""
        pins, rect = geometry_of(c, s)
        return any(v[3] <= rect[1] or v[3] >= rect[3] for k, v in pins.items() if k not in ("VCC", "GND"))

    n_sig = sum(1 for refs in nets.values() if any(r.split(".", 1)[1] == "2" and r.split(".", 1)[0] in switches
                                                   for r in refs))
    right = sw_right
    for col, n in ((pre, n_sig), (chips, n_sig + links(pre, chips)), (post, links(chips, post))):
        if not col:
            continue
        cx = right + channel(n)
        exts = {s: display_extent(c, s) for s in col}
        # 上下相邻的两个元件中有一个上下边有引脚时，两个引脚面对面，中间留 6 格走线通道，否则 2 格
        gaps = [6 * G if vpins(a) or vpins(b) else 2 * G for a, b in zip(col, col[1:])] + [0]
        total = sum(e[3] - e[1] for e in exts.values()) + sum(gaps)
        y = max(y0 + 2 * G, (y0 + y1 - total) / 2)
        for s, gap in zip(col, gaps):
            e, rect = exts[s], geometry_of(c, s)[1]
            c.move(s, snap(cx - rect[0]), snap(y - e[1]))
            e = display_extent(c, s)
            right = max(right, e[2])
            y = e[3] + gap
    # 指示灯：按驱动线从上到下排序；上面一行引脚朝下、线从下方直上接入；下面一行线从侧面接入
    probes = [p["name"] for p in parts if p["role"] == "probe"]
    displays = [p["name"] for p in parts if p["role"] in ("display", "seg7")]
    if not probes and not displays:
        return
    drive = {}
    for refs in nets.values():
        names = [r.split(".", 1) for r in refs]
        for comp, pin in names:
            if comp in probes or comp in displays:
                ys = [geometry_of(c, o)[0][p][3] for o, p in names if o not in probes + displays]
                drive[comp] = min(ys + [drive.get(comp, 1e9)]) if ys else drive.get(comp, 0)
    top = min(drive.get(p, y1) for p in probes + displays) - 3 * G
    x_end = right + 2 * G
    if probes:
        x_end = place_probes(c, probes, drive, right, top, x1)
    # 数码管：排在指示灯右边。带译码的数码管引脚都在底边，引脚与指示灯引脚同高，线从下方接入；
    # 七段数码管顶边与指示灯引脚同高
    for d in sorted(displays, key=lambda p: drive.get(p, 0)):
        e = display_extent(c, d)
        if "4" in geometry_of(c, d)[0]:
            put_pin(c, d, "4", x_end + 2 * G + geometry_of(c, d)[0]["4"][2] - e[0], top)
        else:
            c.move(d, snap(x_end + 2 * G - e[0]), snap(top - e[1]))
        x_end = display_extent(c, d)[2]
        if x_end > x1:
            sys.exit("结论：失败。数码管放不下，A 纸太窄：%d 个" % len(displays))


def place_probes(c, probes, drive, right, top, x1):
    """指示灯按驱动线从上到下排序；上面一行引脚朝下、线从下方直上接入；下面一行线从侧面接入。返回占到的最右 x。"""
    G = LAYOUT["grid"]
    order = sorted(probes, key=lambda p: drive.get(p, 0))
    e = display_extent(c, probes[0])
    ppx, ppy = geometry_of(c, probes[0])[0]["1"][2:]
    w, off_x = e[2] - e[0], ppx - e[0]
    step = -(-(w + G) // G) * G
    start = right + 2 * G
    per_row = int((x1 - start - w) // step) + 1
    if len(order) <= per_row:
        rows = [order]
    else:
        half = (len(order) + 1) // 2
        rows = [order[:half], order[half:][::-1]]
        if len(rows[0]) > per_row:
            sys.exit("结论：失败。指示灯太多，A 纸放不下：%d 个" % len(order))
    ys = [drive[p] for p in order]
    for k, p in enumerate(rows[0]):
        put_pin(c, p, "1", start + off_x + k * step, top)
    if len(rows) > 1:
        low = max(ys) + 2 * G + (ppy - e[1])
        for k, p in enumerate(rows[1]):
            put_pin(c, p, "1", start + off_x + k * step, low)
    return max(display_extent(c, p)[2] for p in probes)


def wire_all(c, nets, switches):
    """按 spec 的 nets 自动连线。nets: {网络名: ["元件.引脚", ...]}，引脚名用 Multisim 端口名。
    逐个网络贪心布线，先走的线可能把后走的网络堵死；某个网络走不通时把它排到最前面，整张图重新布，
    直到全部走通，最后才写进 XML。"""
    geo = geometry(c)
    labels = [b for it in c.components().values() for b in route.label_boxes(c.graphic_of(it))]
    for refs in nets.values():
        for ref in refs:
            comp, pin = ref.split(".", 1)
            if comp not in geo or pin not in geo[comp][0]:
                sys.exit("结论：失败。找不到引脚 %s（%s 的引脚有：%s）" % (ref, comp, sorted(geo.get(comp, ({},))[0])))
    first, tried = [], set()
    while True:
        try:
            plans = plan_wires(geo, labels, nets, first, switches)
            break
        except RuntimeError as e:
            net = getattr(e, "net", None)
            key = tuple([net] + [n for n in first if n != net])
            if net is None or key in tried or len(tried) > 3 * len(nets):
                sys.exit("结论：失败。自动布线走不通（%s）。门电路的输入可以互换：把这个门各输入脚接的信号换个顺序"
                         "（如 1A 与 1B 对调），speccheck 通过后重跑；还不行就告诉用户" % e)
            tried.add(key)
            first = list(key)
    for net, pins, links, juncs in plans:
        c.wire_net(net, pins, links, juncs)


def plan_wires(geo, labels, nets, first, switches):
    """布全部网络，返回 [(网络, {(x, y): (PortID, 连接器)}, 连线, 结点)]；first 里的网络优先布，switches 是开关名。"""
    r = route.Router([g[1] for g in geo.values()], labels)
    resolved = {}
    for net, refs in nets.items():
        lst = []
        for ref in refs:
            comp, pin = ref.split(".", 1)
            pid, conn, x, y = geo[comp][0][pin]
            lst.append((x, y, pid, conn, r.add_pin(x, y, geo[comp][1], net, reserve=comp.startswith("U")), comp))
        lst.sort(key=lambda p: (p[0], p[1]))      # 从最左边的引脚开始长
        resolved[net] = lst

    def span(net):
        xs = [p[0] for p in resolved[net]]
        ys = [p[1] for p in resolved[net]]
        return max(xs) - min(xs) + max(ys) - min(ys)

    # 先走电源和地（在开关左侧形成竖干线），再走芯片之间的线（最难绕），最后走开关出来的线；同类按跨度从短到长
    def order(n):
        if n.upper() in ("VCC", "0", "GND"):
            return 0
        return 2 if any(p[5] in switches for p in resolved[n]) else 1

    # 电源干线：每列开关一根，先把所有网络、所有列的干线都画好，再把其余各列的干线接回第一列
    rails = {}
    for net in nets:
        lst = resolved[net]
        src = next((p[4] for p in lst if p[5] in ("VCC", "0")), None)
        taps = [p[4] for p in lst if p[5] in switches and r.pin_dir[p[4]] == (-1, 0)]
        if not (src and taps):
            continue
        groups = {}
        for t in taps:
            groups.setdefault(t[0], []).append(t)
        xs = sorted(groups)
        off = xs[0] - src[0]
        pre = route.rail(r, net, src[0], groups[xs[0]], src)
        if not pre:
            continue
        tree, ends = {q for e in pre for q in e}, []
        for gx in xs[1:]:
            e2 = route.rail(r, net, gx - off, groups[gx])
            if e2:
                pre |= e2
                trunk = sorted({q for e in e2 for q in e if q[0] == gx - off}, key=lambda q: q[1])
                ends.append((trunk[0], (0, -1)) if src[1] < trunk[0][1] else (trunk[-1], (0, 1)))
        rails[net] = (src, pre, tree, ends)

    # 开关出来的线跨度大的先走，先占通道外侧，短线在里面；之前走不通的网络排最前
    def rank(n):
        return (first.index(n) if n in first else len(first), order(n), -span(n) if order(n) == 2 else span(n))

    plans = []
    for net in sorted(nets, key=rank):
        lst = resolved[net]
        cells = [p[4] for p in lst]
        pre = None
        if net in rails:
            src, pre, tree, ends = rails[net]
            cells.remove(src)
            cells.insert(0, src)
            for end, d in ends:
                r.pin_dir[end] = d
                path = r.connect(net, end, tree)
                del r.pin_dir[end]
                r.commit(net, path)
                pre |= set(zip(path, path[1:]))
                tree |= set(path)
            tree |= {q for e in pre for q in e}
        edges = route.route_net(r, net, cells, pre)
        links, juncs = route.tree_to_links(edges, {p[4] for p in lst})
        plans.append((net, {(p[0], p[1]): (p[2], p[3]) for p in lst}, links, juncs))
    return plans


class ApiCrash(Exception):
    """ReplaceComponent 换到 parts[k] 时 Multisim 崩溃。"""
    def __init__(self, k, detail):
        super().__init__(detail)
        self.k = k


def api_bad():
    try:
        return set(json.load(open(API_BAD, encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def needs_donor(lib, bad):
    return "|".join(lib[:2]) in bad or "|".join(lib) in bad


def kin_donor(lib, donors):
    """示例电路里没有 lib 这个型号时，找一个符号相同、符号上各脚叫法相同的样本型号来派生，同系列的优先。
    仿真模板按引脚名接线，库里引脚的逻辑顺序（如 C B E 与 E B C）不影响。找不到返回 None。"""
    syms, key = mslib.symbols(), "|".join(lib)
    if key not in syms:
        return None
    empty = mslib.no_model()                 # 没有仿真模型的空壳型号不能当样本
    donors = [d for d in donors if d not in empty]
    kin = [d for d in donors if syms.get(d) == syms[key]]
    if not kin:
        # 退一步：符号图形不同、但每个单元的引脚叫法完全相同（如带内置电阻的三极管与普通三极管都是 C B E）。
        # 仿真模板按引脚名接线，仿真结果正确，只是图上画的是样本的符号
        sig = lambda v: [sorted(sec.split(":", 1)[1].split()) for sec in v.split(",")]
        kin = [d for d in donors if d in syms and sig(syms[d]) == sig(syms[key])]
        if kin:
            print("  %s 没有同符号的样本，借用引脚叫法相同的样本，图上符号与库里的画法不同" % " / ".join(lib))
    kin.sort(key=lambda d: d.split("|")[:2] != lib[:2])
    return kin[0].split("|") if kin else None


def replace_parts(c, parts, adopted):
    """把扶正后的开关占位交给 Multisim 换成真实元件，设定 value；adopted 是已从示例电路移植过来、不用替换的占位。
    返回 {占位名: 新名字} 和新电路。"""
    tmp = msrun.ascii_dir()
    stage1, stage2, table = (os.path.join(tmp, f) for f in ("s1.ms14", "s2.ms14", "rep.txt"))
    open(stage1, "wb").write(ms14.encode(c.tobytes()))
    todo = [i for i in range(len(parts)) if "P%d" % (i + 1) not in adopted]
    with open(table, "w", encoding="ascii") as f:
        for i in todo:
            f.write("P%d|%s|%s\n" % (i + 1, parts[i].get("section", ""), "|".join(parts[i]["lib"])))
        for i, p in enumerate(parts):
            if "value" in p:
                f.write("VAL|P%d|%r\n" % (i + 1, speccheck.si(p["value"])))
    res = msrun.run_ps("msapi.ps1", stage1, stage2, table)
    print(res.stdout)
    mapping = dict(re.findall(r"^(P\d+) -> (\S+)", res.stdout, re.M))
    if not os.path.exists(stage2):
        # 接口放不了这个元件（系列不支持，或库里没有）时直接崩溃（AccessViolationException），前面换成功的占位已经打印出来
        k = next((i for i in todo if "P%d" % (i + 1) not in mapping), None)
        first = next((ln.strip() for ln in (res.stdout + res.stderr).splitlines() if "Exception" in ln), "无异常信息")
        raise ApiCrash(k, first[:300])
    bad = ["P%d（%s）" % (i + 1, " / ".join(parts[i]["lib"])) for i in todo if "P%d" % (i + 1) not in mapping]
    if bad:
        sys.exit("结论：失败。这些元件在 Multisim 库里找不到，lib 写错了：" + "，".join(bad))
    bad = re.findall(r"^VAL (P\d+) ERR (.*)$", res.stdout, re.M)
    if bad:
        sys.exit("结论：失败。这些元件设定不了 value（只有电阻、电容、电感这类有单一取值的元件能设）：" +
                 "，".join("%s %s" % (parts[int(k[1:]) - 1]["name"], why.strip()) for k, why in bad))
    for i in range(len(parts)):
        mapping.setdefault("P%d" % (i + 1), "P%d" % (i + 1))
    return mapping, msedit.Circuit(ms14.decode(open(stage2, "rb").read()))


def place_parts(base, spec):
    """底板上放好开关和全部元件，返回改好名字的电路。接口放不了的元件从示例电路移植；
    接口意外崩溃时把这个型号记进 api_bad.json，改用示例元件重来。"""
    parts, switches = spec["parts"], speccheck.switch_names(spec)
    for _ in range(len(parts) + 1):
        bad = api_bad()
        donors = None
        c = msedit.Circuit(ms14.decode(open(base, "rb").read()))
        for n in [n for n in c.components() if n.startswith("U")]:
            c.delete(n)
        adopted = set()
        for i, p in enumerate(parts):
            ph = "P%d" % (i + 1)
            if needs_donor(p["lib"], bad):
                donors = donors if donors is not None else mslib.donors()
                src, kin = donors.get("|".join(p["lib"])), None
                if not src:
                    kin = kin_donor(p["lib"], donors)
                    src = donors.get("|".join(kin)) if kin else None
                if not src:
                    sys.exit("结论：失败。%s（%s）Multisim 接口放不了，示例电路里也没有这个型号。请用户在 Multisim 里手工放一个"
                             "这个元件，保存成任意 ms14 放进 %s，再重跑 build.py" % (p["name"], " / ".join(p["lib"]),
                                                                       mslib.DONOR_DIR))
                print("%s 从示例电路 %s 移植（原名 %s）" % (p["name"], os.path.basename(src[0]), src[1]))
                d = msedit.Circuit(ms14.decode(open(src[0], "rb").read()))
                dangling = c.adopt(d, src[1], ph)
                if dangling:
                    sys.exit("结论：失败。从 %s 移植 %s 时有引用找不到：%s" % (src[0], src[1], sorted(dangling)[:5]))
                if kin:
                    print("  同符号派生：%s → %s" % (" / ".join(kin), " / ".join(p["lib"])))
                    try:
                        c.retarget(ph, (kin, mslib.model(kin)), (p["lib"], mslib.model(p["lib"])))
                    except ValueError as e:
                        sys.exit("结论：失败。%s（%s）不能从 %s 派生：%s" % (p["name"], " / ".join(p["lib"]), " / ".join(kin), e))
                adopted.add(ph)
                continue
            # 占位从开关克隆后转正，替换出来的元件才是库里的原始朝向和默认标签位置
            c.clone("S1", ph)
            c.rotate180(ph)
            # 开关的 OrientationFlip=2，替换出来的元件会继承这个翻转，占位上必须清零
            c.graphic_of(c.components()[ph])[0].attrib["OrientationFlip"] = "0"
        # 底板里 S2、S3 的内部结构和标签偏移与 S1 不一致，一律删掉，改由 S1 克隆
        c.delete("S2")
        c.delete("S3")
        for i, n in enumerate(switches):
            if n != "S1":
                c.clone("S1", n)
                set_key(c, n, LETTERS[i])
        if "S1" in switches:
            set_key(c, "S1", LETTERS[switches.index("S1")])
        try:
            mapping, c = replace_parts(c, parts, adopted)
        except ApiCrash as e:
            if e.k is None:
                sys.exit("Multisim 报错：%s\n结论：失败。接口崩溃，崩溃前所有元件都已换好，原因不明" % e)
            lib = parts[e.k]["lib"]
            if not mslib.exists(lib):
                sys.exit("Multisim 报错：%s\n结论：失败。parts 第 %d 项 %s 的 lib %s 在库里不存在，用 python mslib.py 关键字 "
                         "查准组、系列、型号三个名字" % (e, e.k + 1, parts[e.k]["name"], lib))
            print("接口放不了 %s，记入 api_bad.json，改用示例元件重来" % " / ".join(lib))
            json.dump(sorted(bad | {"|".join(lib)}), open(API_BAD, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            continue
        if "S1" not in switches:
            c.delete("S1")
        for i, p in enumerate(parts):
            n = mapping["P%d" % (i + 1)]
            if n != p["name"]:
                rename(c, n, p["name"])
            if p.get("freq"):
                set_freq(c, p["name"], p["freq"])
        return c
    sys.exit("结论：失败。接口反复崩溃")


def section_template(tpl, a_pins, k_pins, k):
    """由第 1 个单元的仿真模板推出第 k 个单元的：引脚名逐个换成该单元的，实例名后缀 _a 换成对应字母。"""
    m = dict(zip(a_pins, k_pins))
    pat = "|".join(re.escape(p) for p in sorted(m, key=len, reverse=True))
    tpl = re.sub(r"(%%t|;)(%s)(?=[?\s\]:]|$)" % pat, lambda x: x.group(1) + m[x.group(2)], tpl)
    return tpl.replace("%p_a", "%p_" + LETTERS[k].lower(), 1)


def add_sections(c, spec):
    """nets 里用到多单元元件第 2 个及以后的单元时，克隆该元件作为这个单元，并照 Multisim 的存法改写它的
    RefDes 记录（同一个编号、单元字母、单元序号、仿真模板、单元引脚名和物理引脚号）。
    返回给布局、连线用的 spec：parts 加上这些单元元件，nets 里它们的引脚换成第 1 个单元的引脚名（1A、1B……），
    单元元件的端口沿用的就是这套名字。"""
    if not spec.get("nets"):
        return spec
    parts, nets = list(spec["parts"]), spec["nets"]
    taken = {p["name"] for p in parts} | set(speccheck.switch_names(spec)) | {"VCC", "0"}
    used = {}
    for refs in nets.values():
        for r in refs:
            comp, _, pin = r.partition(".")
            used.setdefault(comp, set()).add(pin)
    pmap = {}
    for p in spec["parts"]:
        if p["name"] not in used:
            continue
        secs = mslib.sections(p["lib"])
        if len(secs) < 2:
            continue
        for k in sorted({k for k, (pins, _) in enumerate(secs) if used[p["name"]] & set(pins)} - {0}):
            local = next(n for n in (p["name"] + LETTERS[k], p["name"] + "_" + LETTERS[k]) if n not in taken)
            taken.add(local)
            entry = next(e for e in c.root.iter("CIRToInfoMapItem")
                         if e.find(".//RefDesInfoData") is not None
                         and "!0%s!0" % p["name"] in e.find(".//RefDesInfoData").attrib.get("RefDes", ""))
            c.clone(p["name"], local)
            new = copy.deepcopy(entry)
            new.attrib["CIRKey"] = "&ASC" + local + entry.attrib["CIRKey"][-1]
            ri, rd = new.find(".//RefDesInfo"), new.find(".//RefDesInfoData")
            ri.attrib["IRSection"] = "&ASC" + LETTERS[k]
            ri.attrib["IRSectionID"] = str(k)
            ri.attrib["SpiceTemplate"] = section_template(ri.attrib["SpiceTemplate"], secs[0][0], secs[k][0], k)
            ref = rd.attrib["RefDes"].replace("!0%s!0" % p["name"], "!0%s!0" % local)
            rd.attrib.update(RefDes=ref, RefDesStrSize=str(len(ref.replace("&ASC", ""))), Prefix="&ASC" + local,
                             Number="0")
            idx = [secs[0][0].index(i.attrib["PinNameCIR"][4:]) for i in new.iter("PinOrderCIRItem")]
            for item, j in zip(new.iter("PinOrderIRItem"), idx):
                item.attrib["PinNameIR"] = "&ASC" + secs[k][0][j]
            for item, j in zip(new.iter("PinNumbersIRItem"), idx):
                item.attrib["PinNumberIR"] = "&ASC" + secs[k][1][j]
            next(c.root.iter("CIRToInfoMap")).append(new)
            for e in c.graphic_of(c.components()[local]).iter("CIITSymTextCompName"):
                e.attrib["Output"] = "&ASC" + p["name"] + LETTERS[k]
            parts.append(dict(p, name=local))
            for qa, qk in zip(secs[0][0], secs[k][0]):
                pmap["%s.%s" % (p["name"], qk)] = "%s.%s" % (local, qa)
    nets = {n: [pmap.get(r, r) for r in refs] for n, refs in nets.items()}
    return dict(spec, parts=parts, nets=nets)


def sha256(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def written_log():
    try:
        return json.load(open(WRITTEN, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def main(spec_path, out_path, force=False):
    out_path = os.path.abspath(out_path)
    print("== 第 1 步：检查 spec（speccheck.py）")
    if speccheck.main(spec_path):
        sys.exit(1)
    spec = json.load(open(spec_path, encoding="utf-8"))
    logic = speccheck.check(spec)[2]
    odd = [n for n in speccheck.switch_names(spec) + [p["name"] for p in spec["parts"]] if not n.isascii()]
    if odd:
        sys.exit("结论：失败。build.py 生成的元件名只能用英文字母、数字和下划线：%s" % "，".join(odd))
    base = os.path.join(HERE, "base.ms14")
    if sha256(base) != BASE_SHA256:
        sys.exit("结论：失败。base.ms14 被改动过，生成的文件可能仿真不了。"
                 "在本目录运行 git checkout -- base.ms14 恢复后重跑")
    if not os.path.isdir(os.path.dirname(out_path)):
        sys.exit("结论：失败。输出目录不存在：%s" % os.path.dirname(out_path))
    log = written_log()
    if os.path.exists(out_path) and not force and log.get(os.path.normcase(out_path)) != sha256(out_path):
        sys.exit("结论：没有写。%s 已存在，而且不是本工具上次写出的原样（用户可能在 Multisim 里保存过）。"
                 "先问用户能否覆盖，并请用户在 Multisim 里不保存关掉它；得到同意后加 --force 重跑" % out_path)
    print("== 第 2 步：调用 Multisim 放入元件（约 15～60 秒）")
    c = place_parts(base, spec)
    full = add_sections(c, spec)
    print("== 第 3 步：摆位置%s" % ("、自动连线" if spec.get("nets") else ""))
    arrange(c, full)
    data = ms14.encode(c.tobytes())
    print("== 第 4 步：自查")
    xml = ms14.decode(data)
    flat = restore_ws.flat_values(xml)
    if flat:
        sys.exit("结论：失败。生成结果里有 %d 处多行文本被压平，Multisim 会仿真报错。没有写出文件。"
                 "这是工具本身的问题，把这段输出原样交给用户" % len(flat))
    names = list(msedit.Circuit(xml).components())
    want = ["VCC", "0"] + speccheck.switch_names(spec) + [p["name"] for p in full["parts"]]
    if sorted(names) != sorted(want):
        sys.exit("结论：失败。生成结果的元件 %s 与 spec 的 %s 对不上。没有写出文件" % (names, want))
    open(out_path, "wb").write(data)
    log[os.path.normcase(out_path)] = sha256(out_path)
    json.dump(log, open(WRITTEN, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("written", out_path, names)
    print("元件齐全；多行文本完好；" + logic)
    if spec.get("nets"):
        print("结论：成功。下一步核对连通性：python netcheck.py \"%s\" \"%s\"" % (out_path, os.path.abspath(spec_path)))
    else:
        print("结论：成功。没写 nets，只放了元件，连线交给用户")


def arrange(c, spec):
    """摆位置（位置是绝对计算的，可对已摆好的电路重复调用），有 nets 时再连线。"""
    if spec.get("nets"):
        arrange_wired(c, spec)
        wire_all(c, spec["nets"], set(speccheck.switch_names(spec)))
        return
    parts = spec["parts"]
    switches = speccheck.switch_names(spec)
    L = LAYOUT
    # 开关：固定列、固定间距；都由 S1 克隆，标签相对位置天然一致
    for i, n in enumerate(switches):
        place(c, n, L["sw_x"], L["sw_y0"] + i * L["sw_step"])
    last_sw_y = L["sw_y0"] + (len(switches) - 1) * L["sw_step"]
    place(c, "VCC", *L["vcc"])
    place(c, "0", L["vcc"][0], last_sw_y)
    # 芯片：开关列右侧，从左到右一行
    x = L["sw_x"] + L["col_gap"]
    right, bottom = x, L["chip_y"]
    for p in parts:
        if p["role"] == "chip":
            w, h = c.size(p["name"])
            place(c, p["name"], x, L["chip_y"])
            right, bottom = max(right, x + w), max(bottom, L["chip_y"] + h)
            x += w + L["chip_gap"]
    # 门电路：芯片下方一行
    x, gy = L["sw_x"] + L["col_gap"], bottom + L["row_gap"]
    for p in parts:
        if p["role"] in ("gate", "clock", "part", "led"):
            w, h = c.size(p["name"])
            place(c, p["name"], x, gy)
            right = max(right, x + w)
            x += w + L["gate_gap"]
    # 指示灯：最右一列，固定间距
    k = 0
    for p in parts:
        if p["role"] in ("probe", "display", "seg7"):
            place(c, p["name"], right + L["probe_gap"], L["chip_y"] + k * L["probe_step"])
            k += 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    args = [a for a in sys.argv[1:] if a != "--force"]
    if len(args) != 2:
        sys.exit("用法：python build.py spec.json 输出.ms14 [--force]")
    try:
        main(args[0], args[1], "--force" in sys.argv[1:])
    except Exception:
        import traceback
        traceback.print_exc(file=sys.stdout)
        print("结论：失败。工具内部错误，没有写出文件。把完整输出原样交给用户")
        sys.exit(1)
