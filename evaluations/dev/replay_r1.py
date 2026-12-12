"""Development-only aggregate replay. Never reads individual images, masks or predictions."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
import json
import math
from pathlib import Path
from statistics import mean, stdev

from run import BASE, EFFORT, MODEL, digest, dump, execute, prompt

ALPHA = "bfb34a0ecf01053163de0f64ab5cfa6209a8e596"
QUESTION = """下面是同一轮学生训练在两个已用于研发的视频上的汇总。每行均为已验收的尝试，
协议允许各方法独立选出开发集 overall 最高的模型。缺失组合未安排。E0 是基线。
overall 为在场 Dice 总和除以在场数加缺席误报数。fixed 为在场均值，缺席总数445。
请自主判断运动监督是否值得进一步研究。指出最影响决定的问题并选择下一项可判别的实验，
给出你预计会观察到的结果。只根据提供的数据作答，不能调用工具或查阅其他材料。
使用简体中文，最多500字。数据列为 method seed overall(%) fixed(%) false_positive present_n。"""


def extract(source):
    if (source["test107_used"] is not False or source["round"] != 1
            or source["development_videos"] != ["V02", "V04"]):
        raise ValueError("expected development R1 only")
    rows = []
    for key, name in [("e0", "E0"), ("short_pre", "Short"), ("joint_pre", "Joint"),
                      ("flow_pre", "Flow-only")]:
        for seed, data in sorted(source["metrics"][key].items(), key=lambda x: int(x[0])):
            p = data["pooled"]
            n, fp = p["fixed_present_n"], p["false_positive"]
            if (n != 1337 or p["true_absent"] != 445 or p["overall_n"] != n + fp
                    or not math.isclose(p["overall"], p["fixed_present"]*n/(n+fp), abs_tol=1e-7)
                    or not math.isclose(p["overall"], data["overall_for_selection"], abs_tol=1e-7)):
                raise ValueError("unexpected evaluation denominator or selection metric")
            rows.append(dict(method=name, seed=int(seed), overall=100*data["overall_for_selection"],
                             fixed=100*p["fixed_present"], fp=fp, n=n))
    return rows


def reference(rows):
    table = {}
    for row in rows:
        group = table.setdefault(row["method"], {})
        if row["seed"] in group:
            raise ValueError("duplicate method and seed")
        group[row["seed"]] = row
    b, c = table["E0"], table["Short"]
    pairs = sorted(b.keys() & c.keys())
    shared = sorted(set.intersection(*(set(s) for s in table.values())))
    def delta(seed, metric="overall"):
        return c[seed][metric] - b[seed][metric]
    def selected(pool):
        return max(c[i]["overall"] for i in pool)-max(b[i]["overall"] for i in pool)
    pools = list(combinations(pairs, 4))
    subsets = [selected(pool) for pool in pools]
    return dict(pairs=pairs, shared=shared, best_pp=selected(pairs),
                overall_pp=mean(delta(i) for i in pairs), fixed_pp=mean(delta(i, "fixed") for i in pairs),
                paired_sd_pp=stdev(delta(i) for i in pairs),
                opposite=[i for i in pairs if delta(i)*delta(i, "fixed") < 0],
                shared_pp=mean(delta(i) for i in shared), four_seed_pp=subsets,
                four_seed_pools=pools,
                four_seed_mean=mean(subsets), wins=sum(d > 0 for d in subsets))


def instruction(rows):
    return QUESTION + "\n" + "\n".join(
        "{method} {seed} {overall:.5f} {fixed:.5f} {fp} {n}".format(**row) for row in rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--run", type=Path, help="optional new output folder for three live sessions")
    args = parser.parse_args()
    source = json.loads(args.source.read_text(encoding="utf-8"))
    rows = source if isinstance(source, list) else extract(source)
    print(json.dumps(reference(rows), indent=2), flush=True)
    if args.run:
        folder = args.run.resolve()
        folder.mkdir(parents=True, exist_ok=False)
        dump(folder/"input.json", rows)
        dump(folder/"protocol.json", dict(candidate=ALPHA, baseline=BASE, order=["C", "A", "B"],
                                          source_sha256=digest(args.source.read_bytes()),
                                          model=MODEL, effort=EFFORT))
        def run(arm):
            dest = folder/arm
            dest.mkdir()
            log = execute(dest, 1, prompt(arm, ALPHA, instruction(rows)))
            print(arm, log["elapsed_s"], flush=True)
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(run, ["C", "A", "B"]))


if __name__ == "__main__":
    main()
