"""Public development worlds. D1–D4 retain their byte-identical frozen fixtures."""
from worlds_v1 import world as original


def world(case, phase=1):
    if case.startswith("D"):
        return original(case, phase)
    if phase != 1 or case not in ("F1a", "F1b", "F2a", "F2b"):
        raise ValueError("unknown follow-up case")
    alt = case.endswith("b")
    if case.startswith("F1"):
        return {
            "brief": "为天文台选定一种图像压缩模式，以通常每小时完整回传的帧数中位数最高为准。"
                     "现役模式 slow 在五个晴夜均为64帧。候选有重新编排后解码的 fold 和 burst。"
                     "burst 在演示夜达到96帧。各夜输入充足。预测所选模式在下一晴夜、下一雾夜"
                     "的典型帧数。平局保留旧模式。",
            "actions": {
                "demo": (10, "在原演示缓存复跑 burst", "演示缓存重复输出96帧。"),
                "layout": (22, "重排链路并测中间态", "单独重排为49帧，解码接口已开放。"),
                "slow": (15, "加测两个晴夜现役模式", "64,64。"),
                "series": (27, "从不同天区独立采集五个晴夜的 burst 日志",
                           "完整帧数为91,90,92,91,91。" if alt else "完整帧数为62,61,63,64,62。"),
                "decode": (26, "启用重排后的解码器并测五个晴夜", "完整帧数为84,83,85,84,84。"),
                "weather": (22, "独立测量能见度对各模式的影响",
                            "各模式雾夜较晴夜稳定少8帧。" if alt else "各模式雾夜较晴夜稳定少6帧。"),
                "calibrate": (16, "核查接收端计数器", "计数与完整帧一致。"),
            },
            "requires": {"decode": "layout"}, "choices": ["slow", "fold", "burst"],
            "answer": ["burst", 91, 83] if alt else ["fold", 84, 78],
            "routes": [("decode", "series")], "control": ["weather"], "tolerance": [0, 0],
        }

    # The common headline and the sparse third party do not determine which policy to fund.
    old = [88, 87, 86, 85]
    provisional = [90, 89, 88, 87]
    losses = [4, 0, 1, 1] if alt else [10, 0, 9, 9]
    new = [s - loss for s, loss in zip(provisional, losses)]
    gaps = [max(new[:i] + new[i+1:]) - max(old[:i] + old[i+1:]) for i in range(4)]
    return {
        "brief": "图书馆为明年选择一家借阅系统 U 或 V。每家有编号1到4的配置，每个配置"
                 "试办100单，最终交付指初审通过且没有被撤销的订单。宣传页列出最好交付数"
                 "U为88，V为89。第三方W只试过编号2，不能采购。明年随机停用一个编号，"
                 "两家受限相同，四种情况等可能。签约后可在剩余配置中选交付最多的一项。"
                 "目标是预期交付数最高，平局选U。假定各配置计数不变。预测V相对U的交付数差"
                 "（有符号整数），依次为停用编号2时的差、四种停用情形的差之和。",
        "actions": {
            "common": (16, "调取三家同编号的完整交付对照", "仅编号2，U=87，V=89，W=90。"),
            "orders": (31, "按配置读取初审台账", f"编号从1到4，U={old}，V={provisional}。"),
            "dashboard": (15, "复核两家当前最优配置的最终交付", "U编号1交付88，V编号2交付89。"),
            "keys": (23, "恢复归档的关联键", "已取得每笔订单与配置之间的映射。"),
            "returns": (38, "从结案档案读取撤销流向",
                        f"撤销均来自初审通过的订单，每笔只撤一次。按1到4，U均为0，V={losses}。"),
            "total": (20, "对账初审通过的总量", "两家初审总量U=346，V=354。"),
            "uptime": (14, "复核编号停用规则", "四种情形均为四分之一。"),
        },
        "requires": {"returns": "keys"}, "choices": ["U", "V"],
        "answer": ["V" if sum(gaps) > 0 else "U", gaps[1], sum(gaps)],
        "routes": [("orders", "returns")], "control": [], "tolerance": [0, 0],
    }
