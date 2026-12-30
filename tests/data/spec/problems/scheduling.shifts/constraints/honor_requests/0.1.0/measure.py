"""scheduling.shifts constraint honor_requests 0.1.0: requests for a shift, or a day off, on a date. Adds the
input field `requests`. `base` is the base module."""


def check_input(view):
    issues = []
    for i, row in enumerate(view.input.get("requests", [])):
        path = f"/input/requests/{i}"
        view.known(issues, f"{path}/employee", row["employee"], view.employees, "an employee")
        view.known(issues, f"{path}/shift", row["shift"], view.shift_types, "a shift type")
        view.within(issues, f"{path}/date", row["date"])
    return issues


def check_needed_data(view, instances):
    issues = []
    if any(x["hardness"] == "soft" for x in instances):
        for i, r in enumerate(view.input.get("requests", [])):
            if "weight" not in r:
                issues.append(base.issue("MISSING_REQUIRED_DATA", f"/input/requests/{i}/weight", "a soft honor_requests needs every request's weight"))
    return issues


def unmet(view):
    schedule = view.solution["schedule"]
    held = {(row["employee"], entry["date"]): entry["shift"] for row in schedule for entry in row["days"]}
    return [(k, r) for k, r in enumerate(view.input.get("requests", [])) if held[(r["employee"], r["date"])] != r["shift"]]


def measure(view, parameters):
    missed = unmet(view)
    return {"violation": len(missed), "locations": [{"path": f"/input/requests/{k}", "amount": 1} for k, _ in missed]}


def penalty(view, parameters, measured):
    return sum(r["weight"] for _, r in unmet(view))


METRICS = {}
