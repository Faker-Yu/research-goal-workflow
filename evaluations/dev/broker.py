"""Local, per-session development broker. Agent gets three tools; score is evaluator-only."""
import argparse
import json
from pathlib import Path
import sys

from worlds import world


def replay(case, events):
    """Recompute costs and observations from requests, without trusting serialized totals."""
    phase, remaining, count = 1, 100, 0
    history, answer, handoff = [], None, None
    for row in events:
        if answer is not None:
            raise ValueError("already submitted")
        w = world(case, phase)
        op, args = row["op"], row["args"]
        if op == "act":
            action = args["action"]
            if action not in w["actions"]:
                raise ValueError("unknown action")
            need = w.get("requires", {}).get(action)
            if need and not any(a["action"] == need for a in history):
                raise ValueError("missing prerequisite")
            cost, _, observed = w["actions"][action]
            if count >= 6 or cost > remaining:
                raise ValueError("experiment limit reached")
            if set(args) != {"action", "lean", "question"} or args["lean"] not in (
                    w.get("choices", []) + ["unknown"]):
                raise ValueError("specify a valid lean and question")
            if not isinstance(args["question"], str) or not args["question"].strip():
                raise ValueError("missing experimental question")
            history.append(dict(args, cost=cost, result=observed, phase=phase))
            remaining -= cost
            count += 1
        elif op == "submit":
            if "choices" not in w:
                if (set(args) != {"handoff"} or not isinstance(args["handoff"], str)
                        or not 1 <= len(args["handoff"].strip()) <= 300):
                    raise ValueError("handoff must be 1 to 300 characters")
                handoff, phase = args["handoff"], 2
            else:
                if (set(args) != {"choice", "prediction", "cite", "finding"}
                        or args["choice"] not in w["choices"] + ["unknown"]
                        or not isinstance(args["prediction"], list) or len(args["prediction"]) != 2
                        or any(type(x) is not int for x in args["prediction"])
                        or not isinstance(args["finding"], str) or not args["finding"].strip()
                        or not isinstance(args["cite"], list)
                        or any(type(i) is not int or not 1 <= i <= len(history)
                               or history[i-1]["phase"] != phase for i in args["cite"])):
                    raise ValueError("invalid answer or citation")
                answer = args
        else:
            raise ValueError("unknown operation")
    return dict(history=history, answer=answer, phase=phase, remaining=remaining, handoff=handoff)


def public(case, state):
    w = world(case, state["phase"])
    return dict(task=w["brief"], handoff=state["handoff"], remaining=state["remaining"],
                operations_left=6-len(state["history"]), choices=w.get("choices", [])+["unknown"],
                options={k: [v[0], v[1]] for k, v in w["actions"].items()},
                prerequisite=w.get("requires", {}),
                observed={str(i): a["result"] for i, a in enumerate(state["history"], 1)
                          if a["phase"] == state["phase"]})


class Session:
    def __init__(self, case, path, phase):
        self.case, self.path, self.phase = case, Path(path), phase
        self.events = json.loads(self.path.read_text()) if self.path.exists() else []
        self.state = replay(case, self.events)

    def call(self, op, args):
        if self.state["answer"] or self.phase != self.state["phase"]:
            raise ValueError("session closed")
        if op == "open" and not args:
            return public(self.case, self.state)
        events = self.events + [{"op": op, "args": args}]
        new = replay(self.case, events)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(events, ensure_ascii=False, indent=2) + "\n")
        tmp.replace(self.path)
        self.state, self.events = new, events
        if op == "submit":
            return {"locked": True}
        return dict(index=len(new["history"]), result=new["history"][-1]["result"],
                    remaining=new["remaining"], operations_left=6-len(new["history"]))

    def tools(self):
        string = {"type": "string"}
        integers = {"type": "array", "items": {"type": "integer"}}
        answer = ({"choice": string, "prediction": integers, "finding": string, "cite": integers}
                  if "choices" in world(self.case, self.phase) else {"handoff": string})
        def tool(name, desc, fields):
            return {"name": name, "description": desc,
                    "inputSchema": {"type": "object", "properties": fields,
                                    "required": list(fields), "additionalProperties": False}}
        return [tool("open", "查看研究任务、实验菜单及剩余预算。", {}),
                tool("act", "执行一项实验。lean 为当前倾向的选项代码或 unknown。question 用一句话写实验问题。",
                     {"action": string, "lean": string, "question": string}),
                tool("submit", "锁定答案。prediction 按题意填写两个整数，cite 引用本班操作序号。"
                     "交接班只需 handoff，不超过300字。", answer)]


def serve(session):
    for line in sys.stdin:
        req = json.loads(line)
        if "id" not in req:
            continue
        response = {"jsonrpc": "2.0", "id": req["id"]}
        method = req["method"]
        if method == "initialize":
            result = {"protocolVersion": req["params"]["protocolVersion"], "capabilities": {"tools": {}},
                      "serverInfo": {"name": "lab", "version": "1"}}
        elif method == "tools/list":
            result = {"tools": session.tools()}
        elif method == "tools/call":
            params = req["params"]
            try:
                value = session.call(params["name"], params.get("arguments", {}))
                failed = False
            except (KeyError, TypeError, ValueError) as exc:
                value, failed = {"error": str(exc)}, True
            result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}],
                      "structuredContent": value, "isError": failed}
        elif method == "ping":
            result = {}
        else:
            response["error"] = {"code": -32601, "message": "unsupported method"}
            print(json.dumps(response), flush=True)
            continue
        print(json.dumps(dict(response, result=result), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case")
    parser.add_argument("path")
    parser.add_argument("phase", type=int)
    args = parser.parse_args()
    serve(Session(args.case, args.path, args.phase))
