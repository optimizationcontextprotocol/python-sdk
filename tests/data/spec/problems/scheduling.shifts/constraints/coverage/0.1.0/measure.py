"""scheduling.shifts constraint coverage 0.1.0: each coverage row's minimum, and maximum, of employees on a
shift type on its dates. Adds the input field `coverage`. `base` is the base module."""


def check_input(view):
    issues = []
    for i, row in enumerate(view.input.get("coverage", [])):
        view.known(issues, f"/input/coverage/{i}/shiftType", row["shiftType"], view.shift_types, "a shift type")
        for j, text in enumerate(row.get("dates", [])):
            view.within(issues, f"/input/coverage/{i}/dates/{j}", text)
        if "max" in row and row["max"] < row["min"]:
            issues.append(base.issue("MAX_BELOW_MIN", f"/input/coverage/{i}/max", "the row's max is below its min"))
    return issues


def check_needed_data(view, instances):
    if "coverage" not in view.input:
        return [base.issue("MISSING_REQUIRED_DATA", "/input/coverage", "the coverage constraint needs coverage rows")]
    return []


def measure(view, parameters):
    count = {}
    for row in view.solution["schedule"]:
        for entry in row["days"]:
            if entry["shift"] is not None:
                count[(entry["date"], entry["shift"])] = count.get((entry["date"], entry["shift"]), 0) + 1
    locations = []
    for i, row in enumerate(view.input.get("coverage", [])):
        for text in row.get("dates", [d.isoformat() for d in view.dates]):
            n = count.get((text, row["shiftType"]), 0)
            amount = max(0, row["min"] - n) + (max(0, n - row["max"]) if "max" in row else 0)
            if amount:
                locations.append({"path": f"/input/coverage/{i}", "amount": amount, "detail": {"date": text}})
    return {"violation": sum(loc["amount"] for loc in locations), "locations": locations}


METRICS = {}
