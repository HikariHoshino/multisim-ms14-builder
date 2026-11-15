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


def netlist(ms14_path):
    """返回 {网络名: {"元件.引脚", ...}}。地元件在网表里是 _uc 开头的转义名，统一记为 0。

    网表格式：表头两条虚线之后每行是 网络、电路名、元件、引脚。电路名就是文件名，中文会转义成
    很长的 _uc 串、可能含空格或折到下一行（折行以空白开头），所以只取首列和末两列。
    一片多门的芯片按门写成 U2A、U2B，统一去掉门的字母，与 spec 里的 U2.1A 对应。"""
    out, err = run_report(ms14_path, "netlist")
    nets = {}
    dashes = 0
    for line in out.splitlines():
        if line.startswith("---"):
            dashes += 1
            continue
        f = line.split()
        if dashes < 2 or len(f) < 4 or line[0].isspace():
            continue
        comp = "0" if f[-2].startswith("_uc") else re.sub(r"^(U\d+)[A-Z]$", r"\1", f[-2])
        nets.setdefault(f[0], set()).add(comp + "." + f[-1])
    if not nets:
        raise RuntimeError("没有读到网表：\n" + (err or out)[:2000])
    return nets


def compare(nets, spec_nets):
    """按引脚集合比对（不看网络名）。芯片隐藏电源脚会自动并入 VCC/地网络，比较时去掉。"""
    def strip(s):
        return frozenset(p for p in s if not re.match(r"U\d+\.(VCC|GND)$", p))
    got = {strip(s) for s in nets.values()} - {frozenset()}
    want = {frozenset(v) for v in spec_nets.values()}
    return {"netlist_nets": len(got), "spec_nets": len(want),
            "missing": [sorted(s) for s in want - got],
            "extra": [sorted(s) for s in got - want],
            "ok": got == want}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        if not os.path.exists(sys.argv[1]):
            raise FileNotFoundError("文件不存在：" + sys.argv[1])
        spec = json.load(open(sys.argv[2], encoding="utf-8"))
        r = compare(netlist(sys.argv[1]), spec["nets"])
    except Exception as e:
        print("结论：失败。%s: %s" % (type(e).__name__, e))
        sys.exit(1)
    print(json.dumps(r, ensure_ascii=False, indent=1))
    print("结论：网表与 spec 一致" if r["ok"] else "结论：不一致，见上面 missing / extra")
    sys.exit(0 if r["ok"] else 1)
