"""用 Multisim 导出网表，与 spec 的 nets 逐个网络比对，确认自动连线的连通性。

用法：python netcheck.py 文件.ms14 spec.json
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import msrun  # noqa: E402

PS32 = msrun.PS32


def run_report(ms14_path, *args):
    # 先复制成英文名再交给 Multisim，部分中文文件名会让接口崩溃
    res = msrun.run_ps("msreport.ps1", msrun.ascii_copy(os.path.abspath(ms14_path)), *args)
    return res.stdout, res.stderr


def decode_uc(s):
    """还原 Multisim 的中文转义：_uc 后跟一位十六进制的字数，再跟每字 4 位十六进制码，如 _uc267096548 → 有效。"""
    def rep(m):
        n = int(m.group(1), 16)
        h = m.group(2)
        return "".join(chr(int(h[i:i + 4], 16)) for i in range(0, 4 * n, 4)) + h[4 * n:]
    return re.sub(r"_uc([0-9a-f])([0-9a-f]*)", lambda m: rep(m) if len(m.group(2)) >= 4 * int(m.group(1), 16)
                  else m.group(0), s)


GROUND_NAMES = ("地线", "0", "GND", "GROUND")


def netlist(ms14_path):
    """返回 {网络名: {"元件.引脚", ...}}。元件名里的中文转义还原成中文；地元件（中文版里叫“地线”）统一记为 0。

    网表格式：表头两条虚线之后每行是 网络、电路名、元件、引脚。电路名就是文件名，中文会转义成
    很长的 _uc 串、可能含空格或折到下一行（折行以空白开头），所以只取首列和末两列。
    一片多门的芯片按门写成 U2A、U2B，统一去掉门的字母，与 spec 里的 U2.1A 对应。"""
    out = msrun.call("main", "netlist", msrun.ascii_copy(os.path.abspath(ms14_path)))
    nets = {}
    dashes = 0
    for line in out.splitlines():
        if line.startswith("---"):
            dashes += 1
            continue
        f = line.split()
        if dashes < 2 or len(f) < 4 or line[0].isspace():
            continue
        name = decode_uc(f[-2])
        comp = "0" if name in GROUND_NAMES else re.sub(r"^(U\d+)[A-Z]$", r"\1", name)
        nets.setdefault(f[0], set()).add(comp + "." + f[-1])
    if not nets:
        raise RuntimeError("没有读到网表：\n" + out[:2000])
    return nets


def compare(nets, spec_nets):
    """按引脚集合比对（不看网络名）。芯片隐藏电源脚会自动并入 VCC/地网络，比较时两边都去掉
    （555 这类电源脚画在符号上的芯片，spec 里照样写 U1.VCC、U1.GND 连线，比较时同样去掉）。"""
    def strip(s):
        return frozenset(p for p in s if not re.match(r"U\d+\.(VCC|GND)$", p))
    got = {strip(s) for s in nets.values()} - {frozenset()}
    want = {strip(v) for v in spec_nets.values()} - {frozenset()}
    return {"netlist_nets": len(got), "spec_nets": len(want),
            "missing": [sorted(s) for s in want - got],
            "extra": [sorted(s) for s in got - want],
            "ok": got == want}


def main(ms14_path, spec_path):
    try:
        if not os.path.exists(ms14_path):
            raise FileNotFoundError("文件不存在：" + ms14_path)
        spec = json.load(open(spec_path, encoding="utf-8"))
        r = compare(netlist(ms14_path), spec["nets"])
    except Exception as e:
        print("结论：失败。%s: %s" % (type(e).__name__, e))
        return 1
    print(json.dumps(r, ensure_ascii=False, indent=1))
    print("结论：网表与 spec 一致" if r["ok"] else "结论：不一致，见上面 missing / extra")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1], sys.argv[2]))
