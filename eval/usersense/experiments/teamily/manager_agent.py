"""Manager A's SQLite-freehand policy. Only delivered chat enters the router."""

from collections import defaultdict
import json
import re
import sys

from agent import Learned, observer
from reward_agent import history

MODES = ("targeted", "balanced", "semantic")
GUIDE = """
You support Manager A, a product and operations decision maker. Read bilingual turns
and quoted parents separately per channel. Most windows warrant silence. Identify
the most consequential concrete gap in execution of Manager A's intent. Check
prior_offers for duplicate work. A related response may leave a subquestion open.
Do not speak as the manager, send messages, modify production or assert unknown facts.
Offer ONE specific deliverable in English tasks[0], with names, scope, relevant
technical facts, numbers, constraints and the intended next step. Include ownership,
confirmation and ETA where needed. No vague suggestions, unsolicited reminders,
routine updates, speculation or summaries of ongoing work. Silence for an answered
question, work already covered, an isolated complaint, or commentary on a rollout.
A casual 'OK' or a promise is not completion when there is a distinct useful artifact
to prepare now. Never infer neglect from a delay alone. Use workflow null and no edits.
Prefer a direct decision. Channel hints are possible patterns, not facts. Verify them.
"""


def channels(activity):
    grouped = defaultdict(list)
    for e in activity["events"]:
        p = e["payload"]
        if p.get("author_kind") == "human":
            grouped[p["channel_id"]].append(p)
    return grouped


def routes(current, previous, mode):
    me = current["supported_person"]
    if me != "Manager A":
        raise ValueError("Manager A only")
    prior = channels(previous)
    actions = []
    for ch, msgs in channels(current).items():

        def authored(turns):
            return "\n".join(
                p.get("text") or "" for p in turns if p.get("author") == me
            )

        own = authored(msgs)
        last = authored(prior[ch])
        text = "\n".join(
            (m.get("text") or "") + " " + ((m.get("quoted") or {}).get("text") or "")
            for m in msgs
        )

        def has(pattern, s=own):
            return bool(re.search(pattern, s, re.I))

        def add(s):
            actions.append([ch, s])

        if has("无法|不能|失败|限额|limit|blocked|create", last) and has(
            "豁免|注册|生产|部署|tag|exempt|deployed", text
        ):
            add(
                "When a new diagnosis explains the manager's blocker, recap symptom, exemption logic including exact time or tagging, missing production change, deployment owner and outstanding verification."
            )
        if has("联系|拉群|对接|support|contact|introduc", last) and has(
            "好|群|联系|ok|support|contact", text
        ):
            add(
                "For a priority external integration, draft the first developer reply and dedicated support group introduction for the agreed contact, preserving priority, requirements and owners. Agreement alone doesn't deliver it."
            )
        if has("限制|超标|用量|限额|quota|tier", last) and has(
            "计费|定价|配额|带宽|存储|用量|限制|quota|bandwidth|storage", text
        ):
            add(
                "Turn the discussion into a minimal first phase plan. List resources and per-tier caps, near-limit thresholds and notification channels including email and personal agent if requested, propose who owns it and request an ETA."
            )
        if not own:
            if mode == "semantic" and (
                has(re.escape(me), text)
                or any(me in (p.get("mentions") or []) for p in msgs)
            ):
                add(
                    "Only a direct unanswered request to Manager A requiring a concrete draft or decision. Skip FYIs."
                )
            continue
        if has("权限|直接回复|绕道|permission|access"):
            add(
                "Remove a permissions bottleneck. Specify affected engineers, exact delegated access such as send-as on the support mailbox, the reason for direct replies and who can configure and verify it."
            )
        if has("合同|签了|contract|费用|收费") and has("另|单独|还|charge|bill"):
            add(
                "Reconcile a named provider contract against separate charges, included credits and overage. Ask the contract owner for confirmation, not a dashboard discount explanation."
            )
        if (
            has("weekly|每周|周报|系统性|综合排序|汇总|梳理|review|盘点")
            and len(own) > 65
        ):
            add(
                "Consolidate a multi-owner review. Include ALL named owners and asks, cadence, metrics, anomalies and missing categories. For costs include total cloud and infra incl Supabase, model duplication, non-model waste and high-frequency task ranking if present."
            )
        if has(
            "两类|找不到|没法用|没办法用|过滤|不准确|搜不到|unusable|filter|ranking"
        ):
            add(
                "Track each distinct product failure, including concrete examples, ranking or filtering effects and separate commitments to fix and verify client version. Include all owners."
            )
        if has("监控|报警|告警|阈值|alert|monitor") and has(
            "%|超过|均值|threshold|平均"
        ):
            add(
                "Specify the monitoring rule with exact baseline, period, threshold, vendor/account, and @-mention recipients on breach. Confirm responsible people and target date."
            )
        if (
            has(
                "不错|建议|加一个|做一个|安排|跟进|负责|推动|尽快|落实|支持|请|need|implement|follow up"
            )
            and "@" in own
        ):
            add(
                "For a concrete delegated change with missing follow-through, prepare a ticket with assignee, behavior, rationale, acknowledgment and target version. Address any request for supporting data."
            )
        if has("能解决|能否|是否支持|适用|怎么解决|解决了|does|will|can .*fix"):
            add(
                "For an unanswered scope question about a release, help the release owner draft an evidence-backed reply. Distinguish general changes from the specific workload's performance, and propose pulling the relevant trend."
            )
        if mode != "targeted" and has(
            "为啥|为什么|多少|多久|哪里|什么|如何|怎么|么|吗|[?？]|why|when|how"
        ):
            add(
                "Only if a consequential management question remains unresolved, prepare the precise analysis or verified draft response needed from its owner. Skip casual questions."
            )
        if mode == "semantic" or (
            mode == "balanced" and (len(own) > 110 or "@" in own)
        ):
            add(
                "Check for a specific, unresolved management decision or assignment. Require clear additional value from a concrete artifact."
            )
    return actions


class Manager(Learned):
    def actions(self, current):
        return routes(current, self.previous, self.mode)

    def context(self, seq, app=None):
        row = self.db.execute(
            "SELECT payload FROM replay.trigger WHERE kind='activity' AND seq<? ORDER BY seq DESC LIMIT 1",
            (seq,),
        ).fetchone()
        self.previous = (
            json.loads(row[0])["payload"]["activity"] if row else {"events": []}
        )
        ctx = super().context(seq, app)
        if ctx:
            ctx["prior_chat"] = history(
                self.db, seq, {ch for ch, _ in ctx["possible_actions"]}, 70
            )
        return ctx

    def instruction(self):
        return (
            observer.FreehandCandidate.instruction(self)
            + GUIDE
            + {
                "targeted": "Stay strictly within a matched pattern. Require new evidence of a specific unmet need. If choosing between a broad analysis and a concrete permission fix, prefer the latter.",
                "balanced": "For an expansion of scope or several competing requests, wait for concrete operational details before planning. Favor specific, durable work over status checks.",
                "semantic": "Prefer the underlying intent over literal cue matches. Require a consequential request and a useful deliverable beyond what is already happening.",
            }[self.mode]
        )


if __name__ == "__main__":
    Manager.mode = sys.argv.pop(1)
    if Manager.mode not in MODES:
        raise ValueError("Unknown policy")
    observer.FREEHAND_POLICIES["baseline"] = Manager
    observer.main()
