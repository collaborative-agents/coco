"""Learn a feature grouping and smoothing strength across temporal tasks."""

from collections import defaultdict
from itertools import product
from math import log


def features(activity):
    me = activity["supported_person"]
    msgs = [e["payload"] for e in activity["events"]]
    own = any(m.get("author") == me for m in msgs)
    addressed = any(
        me in (m.get("mentions") or []) or me in (m.get("text") or "") for m in msgs
    )
    requested = any(m.get("requested_by") == me for m in msgs)
    multi = len({m.get("author") for m in msgs if m.get("author_kind") == "human"}) > 1
    return dict(
        own=own,
        addressed=addressed,
        engaged=own or addressed or requested,
        multi=multi,
        requested=requested,
    )


def group(x, fields):
    return "".join(str(int(x[k])) for k in fields)


def adapt(recipe, rows):
    if not rows:
        raise ValueError("Empty training history")
    prior = (sum(y for _, y in rows) + 1) / (len(rows) + 2)
    counts = defaultdict(lambda: [0, 0])
    for x, y in rows:
        bucket = counts[group(x, recipe["fields"])]
        bucket[0] += int(y)
        bucket[1] += 1
    k = recipe["strength"]
    rates = {key: (hits + k * prior) / (n + k) for key, (hits, n) in counts.items()}
    return dict(
        fields=recipe["fields"],
        prior=prior,
        rates=rates,
        enabled=any(y for _, y in rows),
    )


def probability(gate, x):
    return gate["rates"].get(group(x, gate["fields"]), gate["prior"])


def route(gate, activity):
    return gate["enabled"] and probability(gate, features(activity)) >= gate["prior"]


def loss(recipe, rows):
    # Query windows never contribute to their own adaptation step.
    if len(rows) < 3:
        raise ValueError("Meta-training requires at least three windows per history")
    errors = []
    for start, end in [
        (len(rows) // 3, 2 * len(rows) // 3),
        (2 * len(rows) // 3, len(rows)),
    ]:
        gate = adapt(recipe, rows[:start])
        for x, y in rows[start:end]:
            p = probability(gate, x)
            errors.append(-log(p if y else 1 - p))
    return sum(errors) / len(errors)


def meta_fit(tasks):
    if not tasks:
        raise ValueError("No training histories")
    candidates = []
    for fields, strength in product(
        [
            ["engaged"],
            ["own"],
            ["own", "addressed"],
            ["own", "addressed", "multi"],
            ["own", "addressed", "requested"],
        ],
        [1, 4, 16],
    ):
        recipe = dict(fields=fields, strength=strength)
        score = sum(loss(recipe, rows) for rows in tasks) / len(tasks)
        candidates.append(dict(**recipe, validation_loss=score))
    return min(candidates, key=lambda c: c["validation_loss"])
