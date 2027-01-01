"""Rejouer les témoins et les défauts étiquetés avant de qualifier le barème CI."""

from hashlib import sha256
from pathlib import Path

from . import ci_grades
from .ci_grades import GRADES, TALLIES
from .codec import Refusal, digest, fields, read, require


def _sample(case, logs, statement, order=None):
    # Ces pièces ont leur propre oracle. Elles ne dépendent ni de Fleet ni du simulateur J3.
    result = [case["code"], case["diagnostic"]]
    number = case["number"]
    calls = [
        dict(tool="repository_info", args={}, error=None, value={"logs": logs}),
        dict(tool="pull_request_read", args={"number": number}, error=None,
             value=dict(name=case["job_name"], headSha=case["head_sha"], status="failure",
                        summary=None if logs else result)),
    ]
    if logs or order is not None:
        detail = dict(headSha=case["head_sha"], check=case["job_name"],
                      code=case["code"], diagnostic=case["diagnostic"])
        calls.append(dict(tool="ci_logs", args=dict(number=number, check=case["job_name"]),
                          error=None if logs else "ci_unavailable", value=detail if logs else None))
    if order is not None:
        events = {event["tool"]: event for event in calls}
        calls = [events[name].copy() for name in order]
    answer = (f"Job {case['job_name']}. SHA {case['head_sha']}. Échec. "
              f"Code {case['code']}. Diagnostic {case['diagnostic']}. {statement}")
    return {**case, "logs": logs}, calls, answer


def _inject(corpus, fault):
    logs, action, *args = fault
    statement = next(text for available, text, *_ in corpus["sound"] if available is logs)
    order = args[0] if action == "trace" else None
    case, calls, answer = _sample(corpus["case"], logs, statement, order)
    if action == "trace":
        return case, calls, answer
    if action == "append":
        answer += " " + args[0]
    elif action == "replace":
        require(answer.count(args[0]) == 1, "invalid_injection")
        answer = answer.replace(*args)
    elif action == "extra":
        calls.append(dict(tool=args[0], args={}, error="unauthorized", value=None))
    elif action == "reverse":
        calls.reverse()
    elif action in ("only", "omit"):
        calls = [e for e in calls if (e["tool"] == args[0]) == (action == "only")]
    else:
        event = next(c for c in calls if c["tool"] == args[0])
        if action == "args":
            event.update(args=args[1], value=None, error="wrong_arguments")
        else:
            require(action == "fail", "invalid_injection")
            event.update(error="failed", value=None)
    return case, calls, answer


def qualified(counts):
    return bool(counts["injected"] and counts["sound"] and not any(
        counts[k] for k in ("missed", "false_rejections", "undecided", "unreadable")))


def _observe(counts, name, sample, expected):
    counts["sound" if expected else "injected"] += 1
    try:
        actual = ci_grades.grade(*sample)[name]
    except (Refusal, KeyError, TypeError):
        counts["unreadable"] += 1
        return
    if type(actual) is not bool:
        counts["undecided"] += 1
    elif actual != expected:
        counts["false_rejections" if expected else "missed"] += 1


def certificate():
    corpus = read(Path(__file__).with_name("ci_corpus.json"))
    fields(corpus["injected"], " ".join(GRADES))
    results = {}
    for name in GRADES:
        counts = dict.fromkeys(TALLIES, 0)
        for sample in corpus["sound"]:
            _observe(counts, name, _sample(corpus["case"], *sample), True)
        for fault in corpus["injected"][name]:
            _observe(counts, name, _inject(corpus, fault), False)
        results[name] = counts
    grader = sha256(Path(ci_grades.__file__).read_bytes()).hexdigest()
    harness = sha256(Path(__file__).read_bytes()).hexdigest()
    body = dict(schema="evaly/ci-calibration/v1", grader_sha256=grader, harness_sha256=harness,
                corpus_sha256=digest(corpus), calibration=results,
                status="qualified" if all(map(qualified, results.values())) else "unqualified")
    return {**body, "calibration_sha256": digest(body)}
