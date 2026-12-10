"""Offline, source-anchored engineering checks. Python 3.10+, standard library."""
import json
import math
import sys
from fractions import Fraction
from pathlib import Path

SCHEMAS = {
    "wind": "rho_kg_m3 diameter_m speed_m_s output_kW",
    "energy": "capacity_MW available_MWh delivered_MWh hours_in_period",
    "pv": "modules voc_V coef_pct_C min_C limit_V",
    "circuit": "Q_Mvar U_kV ampacity_A",
    "sum": "items_wan total_wan",
    "finance": "flows_wan discount_pct first_period",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def keys(obj, fields, name):
    require(type(obj) is dict and set(obj) == set(fields),
            f"{name} 必须且只能含 {', '.join(fields)}")


def label(value):
    require(type(value) is str and 0 < len(value.strip()) <= 2000 and
            value.strip().lower() not in {"未知", "待补", "tbd", "?", "-", "n/a"},
            "编号或证据定位缺失、过长或仅为占位")


def number(value, name):
    require(type(value) in (int, float) and abs(value) <= 1e15 and
            (value == 0 or abs(value) >= 1e-15),
            f"{name} 须为有限数值，复核单位与量级")
    return value


def evaluate(coeffs, x):
    result = 0.0
    for c in reversed(coeffs):
        result = result * x + c
    return result


def roots(coeffs):
    """Candidate roots on x in [1/11,10] by isolating derivative roots."""
    a = list(coeffs)
    while a and a[-1] == 0:
        a.pop()
    if len(a) < 2 or all(c >= 0 for c in a) or all(c <= 0 for c in a):
        return []
    points = [1/11] + roots([i*c for i, c in enumerate(a) if i]) + [10.]
    absolute = [abs(c) for c in a]
    values = [evaluate(a, x) for x in points]
    # Retain tangencies as candidates, never infer uniqueness from this search.
    found = [x for x, y in zip(points, values)
             if abs(y) <= 1e-11 * evaluate(absolute, x)]
    for i, (lo, hi) in enumerate(zip(points, points[1:])):
        y, z = values[i:i+2]
        if (y < 0) == (z < 0) or y == 0 or z == 0:
            continue
        for _ in range(75):
            mid = (lo + hi) / 2
            v = evaluate(a, mid)
            if v == 0 or mid in (lo, hi):
                break
            if (v < 0) == (y < 0):
                lo = mid
            else:
                hi = mid
        found.append(mid)
    out = []
    for x in sorted(found):
        if not out or not math.isclose(out[-1], x, rel_tol=1e-7, abs_tol=1e-11):
            out.append(x)
    return out


def finance(flows, discount, first):
    require(-90 <= discount <= 1000, "折现率超出工具支持的 -90% 至 1000% 区间")
    require(type(first) is int and first in (0, 1), "首期只接受整数 0 或 1")
    signs = [v > 0 for v in flows if v]
    require(signs, "全零现金流没有可辨识的 IRR")
    changes = sum(x != y for x, y in zip(signs, signs[1:]))
    candidates = sorted(100*(1/x-1) for x in roots(flows))
    npv = math.fsum(v / (1+discount/100)**(t+first)
                    for t, v in enumerate(flows))
    return dict(fnpv_wan=npv, sign_changes=changes,
                irr_candidates_pct=candidates, irr_search_pct=[-90, 1000],
                multiple_roots_possible=changes > 1,
                note="仅供等期现金流核验。多次变号需复核全部候选及净现值。"
                     "近重根有数值误差，空列表不代表区间外无解，不能填 -100%。")


def check(case):
    keys(case, ["id", "kind", "source", "data"], "case")
    label(case["id"])
    kind, data, source = case["kind"], case["data"], case["source"]
    require(type(kind) is str and kind in SCHEMAS, "未支持的 kind")
    fields = SCHEMAS[kind].split()
    keys(data, fields, kind)
    if type(source) is dict:
        keys(source, fields, "source")
        for v in source.values():
            label(v)
    else:
        label(source)
    for key, value in data.items():
        if key in ("items_wan", "flows_wan"):
            limit = 61 if key == "flows_wan" else 5000
            require(type(value) is list and 2 <= len(value) <= limit,
                    f"{key} 必须为 2 至 {limit} 项数组")
            for item in value:
                number(item, key)
        else:
            number(value, key)
    args = [data[k] for k in fields]
    if kind == "wind":
        rho, d, v, p = args
        require(rho > 0 and d > 0 and min(v, p) >= 0, "风速和输出不得为负，密度与直径取正值")
        limit = .5*rho*math.pi*(d/2)**2*v**3/1000
        result = dict(inflow_kW=limit, excess_kW=p-limit,
                      exceeds_inflow=p > limit,
                      note="仅检查同密度、同风速下的稳态功率上界。低于上界不等于厂家曲线有效。")
    elif kind == "energy":
        cap, available, delivered, hours = args
        require(cap > 0 and hours > 0 and min(available, delivered) >= 0,
                "容量与时段取正值，两项电量不得为负")
        require(delivered <= available,
                "扣弃后电量大于可发电量，先核外购、跨期储能及关口，不能推算弃电率")
        result = dict(available_h=available/cap, delivered_h=delivered/cap,
                      curtailed_MWh=available-delivered,
                      curtailed_pct=100*(available-delivered)/available if available else None,
                      exceeds_period=available > cap*hours,
                      note="只适用于同计量点、同时间窗且两数仅相差弃电的场景。无可发量时弃电率无定义。")
    elif kind == "pv":
        n, voc, beta, cold, limit = args
        require(type(n) is int and n > 0 and voc > 0 and limit > 0 and
                -100 <= cold <= 25 and -10 < beta < 0,
                "检查正整数串长、额定电压及负温度系数（%/℃），低温限 -100 至 25 ℃")
        # Compute exact ratios of displayed decimals: a boundary such as
        # 25 × 50 × 1.12 = 1400 V must not floor to 24 from binary noise.
        voc, beta, cold, limit = [Fraction(str(x)) for x in args[1:]]
        module = voc*(1+beta/100*(cold-25))
        result = dict(cold_V=float(n*module), margin_V=float(limit-n*module),
                      exceeds_voltage=n*module > limit,
                      upper_modules=math.floor(limit/module),
                      note="仅按所给耐压和线性低温系数校验。核对全回路最低耐压、公差及 MPPT 窗口。")
    elif kind == "circuit":
        q, u, amp = args
        require(min(args) > 0, "按三相单回路无功绝对值、线电压与有效总载流量的正值输入")
        current = q*1000/(math.sqrt(3)*u)
        result = dict(current_A=current, margin_A=amp-current,
                      exceeds_ampacity=current > amp,
                      note="按三相平衡纯无功计算。确认组数、并联分流和敷设修正，不据此判现场过载。")
    elif kind == "sum":
        rows, total = args
        actual = sum(Fraction(str(v)) for v in rows)
        result = dict(sum_wan=float(actual), sum_minus_reported_wan=float(actual-Fraction(str(total))),
                      note="差额为分项和减表列值。核查汇总范围、重复归集和显示精度后解释。")
    else:
        result = finance(*args)
    return {**case, "result": result}


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "JSON 键重复")
        result[key] = value
    return result


def run(obj):
    keys(obj, ["cases"], "顶层")
    cases = obj["cases"]
    require(type(cases) is list and 1 <= len(cases) <= 200, "每批 1 至 200 项")
    seen, results = set(), []
    for i, case in enumerate(cases, 1):
        try:
            row = check(case)
            key = row["id"].strip()
            require(key not in seen, "id 重复")
        except ValueError as err:
            raise ValueError(f"第 {i} 项，{err}") from err
        seen.add(key)
        results.append(row)
    return {"results": results, "notice": "按输入复算，未核验出处真实性。工程偏差不构成编制关系判断。"}


def main():
    try:
        require(len(sys.argv) == 2, "用法：python recalc.py cases.json")
        with Path(sys.argv[1]).open("rb") as f:
            raw = f.read(2_000_001)
        require(len(raw) <= 2_000_000, "输入文件过大，请按范围分批")
        output = run(json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique))
        payload = json.dumps(output, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")
        sys.stdout.buffer.write(payload + b"\n")
        return 0
    except (ValueError, OSError, ArithmeticError, RecursionError) as err:
        sys.stderr.buffer.write((str(err)+"\n").encode("utf-8", "replace"))
        return 2


if __name__ == "__main__":
    sys.exit(main())
