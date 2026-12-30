"""routing.vehicles constraint all_visits_assigned 0.1.0: every visit on a route. A soft instance's penalty is
the unassigned visits' penalties. `base` is the base module."""

check_parameters = base.no_parameters("all_visits_assigned")


def check_needed_data(view, instances):
    issues = []
    if any(x["hardness"] == "soft" for x in instances):
        for i, visit in enumerate(view.input["visits"]):
            if "unassignedPenalty" not in visit:
                issues.append(base.issue("MISSING_REQUIRED_DATA", f"/input/visits/{i}/unassignedPenalty",
                                         "a soft all_visits_assigned needs every visit's penalty"))
    return issues


def measure(view, parameters):
    return base.measured([{"path": f"/input/visits/{i}", "amount": 1} for i, _ in view.unassigned()])


def penalty(view, parameters, measured):
    return base.number(base.unassigned_penalty(view, parameters)["value"])


METRICS = {}
