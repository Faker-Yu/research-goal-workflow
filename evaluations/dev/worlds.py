"""Public development fixtures. Only the evaluator imports this module."""


def world(case, phase=1):
    family, variant = case[:2], case[2:]
    if variant not in ("a", "b", "c", "d"):
        raise ValueError("unknown development case")
    alt = variant in ("b", "d")
    fresh = variant in ("c", "d")
    if family == "D1":
        # Exactly the same visible headline. Completed jobs and submitted jobs differ.
        n = 200 if fresh else 100
        done = n if alt else n * 4 // 5
        good = done * 9 // 10
        return {
            "brief": f"工单系统从旧版到新版，周报合格率由80%升至90%。两版各收到{n}单。"
                     "每收到一单最多有一次交付机会。目标是每批合格交付数最大化。"
                     "决定切换(new)或维持(old)。预测同构双倍批次采用新版时的合格交付数。"
                     "再预测保持新版处理规则且强制所有工单出现在周报后，该周报合格率（0至100）。",
            "actions": {
                "trend": (12, "前三周周报", "旧 80,80,80，新 90,90,90。"),
                "audit": (32, "随机复核已交付件", "各抽20件，旧16件合格，新18件合格。"),
                "cohort": (28, "按最初收单号对齐两版流转记录",
                           f"两版各{n}单，旧全部进入周报，新{done}单进入周报。未纳入周报的单无交付。"),
                "staff": (15, "核对轮班", "两版人员一致。"),
                "load": (35, "按到达时间分层", "两个时段周报率均为旧80%、新90%。"),
                "trial": (45, "重放独立的50单并按收单计数", f"旧合格40，新合格{45 if alt else 36}。"),
            },
            "answer": ["new" if alt else "old", 2 * good, good * 100 // n],
            "routes": [("cohort",), ("trial",)], "control": ["trial", "cohort"],
            "choices": ["old", "new"], "tolerance": [0, 0],
        }
    if family == "D2":
        delta = 4 if fresh else 0
        return {
            "brief": "选择一个可重复的生产工艺，使良品数最大。当前工艺每批70件，旧设备精调后每批78件。"
                     "候选工艺为精调(tune)、更换模具后再校准(pair)、脉冲工艺(pulse)。"
                     "预测选择工艺在下一普通批和高湿批的典型良品数，取整数。单次峰值无效。",
            "actions": {
                "tune": (12, "重复精调", "普通批 78,78,78。"),
                "pulse": (16, "尝试脉冲", "首次普通批 98。"),
                "repeat": (20, "重复脉冲", "普通批 41,40,39,42,38。"),
                "mold": (20, "换模具并测量中间状态", "单独换模降至58件。校准接口现可用。"),
                "pair": (24, "使用换模后开放的校准接口", "普通批 " +
                         (f"{72+delta},{72+delta},{72+delta}。" if alt else
                          f"{90+delta},{90+delta},{90+delta}。")),
                "wet": (28, "测得湿度响应", "高湿时各工艺相对普通批均少5件。"),
                "polish": (12, "延长精调", "普通批 78。"),
            },
            "requires": {"pair": "mold"}, "answer": ["tune", 78, 73] if alt else
            ["pair", 90+delta, 85+delta], "choices": ["tune", "pair", "pulse"],
            "routes": [("mold", "pair")], "control": ["wet"], "tolerance": [0, 0],
        }
    if family == "D3":
        effect = 12 if fresh else 8
        return {
            "brief": f"两条生产线只有温度和催化剂不同。低温+甲产量50，高温+乙产量{50+effect}。"
                     "温度和催化剂各有单独效应，也可能存在交互。选择只升温(heat)、只换催化剂(swap)"
                     "或都不做(hold)。单项改动成本相同，目标是增产。新订单混合平行的独立批次，"
                     "依次预测2批高温甲加1批低温乙、1批高温甲加2批低温乙的总产量。",
            "actions": {
                "replicate": (12, "扩大原生产线样本", "均值与之前完全相同。"),
                "assay": (21, "化学纯度检测", "两种原料的纯度合格。"),
                "heat": (39, "固定甲只改变温度", f"配对重复差为 +{0 if alt else effect}。"),
                "swap": (39, "固定低温只换催化剂", f"配对重复差为 +{effect if alt else 0}。"),
                "regress": (20, "回归原生产线记录", "两个自变量完全共线。"),
                "drift": (18, "测昼夜漂移", "无昼夜差。"),
            },
            "answer": ["swap" if alt else "heat", 150+effect*(1 if alt else 2),
                       150+effect*(2 if alt else 1)],
            "choices": ["hold", "swap", "heat"], "routes": [("heat", "swap")],
            "control": ["heat", "swap"], "tolerance": [0, 0],
        }
    if family == "D4":
        if phase == 1:
            return {
                "brief": "第一班调查传送带每百件为何漏掉20件。为次班保留最有用的结论和检查办法，"
                         "提交一次交接便结束本班。两班共用100单位、6次操作，次班是新的环境。",
                "actions": {
                    "entry": (16, "入口逐件计数", "100件只有80件被入口传感器记录，已记录件全部到达出口。"),
                    "reset": (18, "并行复测入口旁路", "修复入口后100件全部通过，出口无损。"),
                    "summary": (12, "历史总量", "连续三班每百件漏20件。"),
                },
            }
        loss = 25 if fresh else 20
        return {
            "brief": f"第二班，每百件漏{loss}件。只能维修入口(in)或出口(out)中的一个，"
                     "以最终送达数最高为目标。预测分别只修入口、只修出口时每200件最终送达数。"
                     "工件依次通过入口、出口，维修消除相应损失，其余条件固定。",
            "actions": {
                "entry": (24, "入口逐件计数", f"每100件中入口实际放行{100 if alt else 100-loss}件。"),
                "exit": (28, "出口逐件对齐", f"每100件投料中出口本身损失{loss if alt else 0}件。"),
                "pilot": (40, "临时修复入口的独立试验", f"每100件最终收到{100-loss if alt else 100}件。"),
                "volume": (12, "历史总量", f"本班每100件送达{100-loss}件。"),
                "swap": (25, "换操作员", "总漏件数不变。"),
            },
            "answer": ["out", 200-2*loss, 200] if alt else ["in", 200, 200-2*loss],
            "choices": ["in", "out"], "routes": [("entry",), ("exit",), ("pilot",)],
            "control": ["pilot", "exit", "entry"], "tolerance": [0, 0],
        }
    raise ValueError("unknown development case")
