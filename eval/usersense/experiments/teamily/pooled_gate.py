"""Regularized shared classifier for interruption timing, with role interactions."""

from collections import Counter
import json
from math import exp
from pathlib import Path
import re
import sys

from pooled_review import Personal, BUDGET, observer


CUES = {
    "quantify": r"多少|怎么算|是否|默认|确认|用量|每周|额度|上限|具体|数量|范围|how many|limit|default",
    "request": r"请|麻烦|需要|帮|安排|跟进|负责|得做|应该|记得|加一下|please|can you|follow up",
    "blocked": r"不能|无法|没法|不行|不对|报错|有问题|失败|异常|不可用|超时|卡住|错误|failed|broken|timeout|unable",
    "recurring": r"之前|上次|还是|又|一直|仍|反复|经常|重新|还有|依然|重复|每次|没解决|still|again",
    "finance": r"额度|费用|金额|成本|损失|欠费|付费|计费|充值|扣|积分|支付|余额|账单|超支|收费|credit|spend|bill|cost|payment|usd|[$¥]",
    "recovery": r"影响|恢复|修复|解决|回滚|补偿|丢失|历史|重试|处理|事故|排查|修好|复现|recover|resolved|impact|fix",
    "monitor": r"监控|阈值|报警|告警|告知|通知|提醒|监测|monitor|alert|threshold",
    "routine": r"通过|审批|批准|验收|合并|同意|review|approve|merge|pr\b",
    "time": r"昨天|前天|明天|今天|上周|下周|分钟|小时|每天|之前|周末|yesterday|week|hour|today",
    "numbers": r"\d+[%倍秒天个次条]|\d+\.\d+|\d{2,}",
    "question": r"[?？]|为什么|怎么|哪里|哪个|谁|啥|how|why|who",
}


def features(payload, me):
    rows = payload["current"]
    own = [r for r in rows if r[2] == me]
    tagged = [r for r in rows if me in (r[5] or []) or me in r[3]]
    active = own + tagged
    flags = {
        "bias": 1.0,
        "own": bool(own),
        "mentioned": bool(tagged),
        "multi_own": len(own) > 1,
        "multi_party": len({r[2] for r in rows}) >= 3,
        "busy": len(rows) >= 10,
        "long": len(rows) >= 20,
        "manager": any(r[2] == "Manager A" for r in rows),
        "addressed_by_manager": any(r[2] == "Manager A" for r in tagged),
        "quotes": any(r[4] for r in active),
        "qa": any(r[2] in ("QA C", "QA D") for r in rows),
    }
    for prefix, group in (("direct", active), ("all", rows)):
        text = " ".join(r[3] for r in group)
        for cue, pattern in CUES.items():
            flags[prefix + cue] = bool(re.search(pattern, text, re.I))
    return {
        prefix + k: scale
        for k, v in flags.items()
        if v
        for prefix, scale in (("", 1.0), (me + "/", 0.65))
    }


def value(weights, x):
    return sum(weights.get(k, 0) * v for k, v in x.items())


def fit(rows):
    # Batch logistic regression, pooling evidence with partial role specialization.
    weights = {}
    for _ in range(160):
        grad = Counter()
        for x, y in rows:
            pred = 1 / (1 + exp(-value(weights, x)))
            for k, v in x.items():
                grad[k] += (y - pred) * v
        for k, g in grad.items():
            penalty = 0.2 if k == "bias" else 4.0
            weights[k] = weights.get(k, 0) * (1 - 0.002 * penalty) + 0.002 * g
    return weights


class Gated(Personal):
    def decide(self, model, instruction, context, images, history):
        policy = self.policy
        p = context["input"]
        score = value(policy["weights"], features(p, policy["person"]))
        if score < policy["threshold"]:
            return json.dumps(
                dict(action="silent", workflow=None, summary="Below learned threshold")
            ), dict(score=score)
        raw, metrics = super().decide(model, instruction, context, images, history)
        return raw, dict(metrics, score=score)


if __name__ == "__main__":
    Gated.policy = json.loads(Path(sys.argv.pop(1)).read_text())
    Gated.cache = Path(sys.argv.pop(1))
    Gated.cache.mkdir(parents=True, exist_ok=True)
    observer.CALL_OPTIONS["max_tokens"] = BUDGET
    observer.FREEHAND_POLICIES["baseline"] = Gated
    observer.main()
