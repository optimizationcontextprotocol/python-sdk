"""com.example/max_hours_per_week 0.1.0, a vendor constraint on scheduling.shifts ^0.3.0: the hours each
employee works in each seven-date block, at most a limit. The limit is the employee's own, read from the vendor
data key `com.example/maxWeeklyHours`, or else the parameter `hours`. A vendor part adds no input field: its
data sits under its own key in the base's vendor data slots. `base` is the base module."""

KEY = "com.example/maxWeeklyHours"


def check_parameters(view, parameters, path):
    return base.check_employees(view, parameters, path)


def measure(view, parameters):
    weeks = [view.dates[k:k + 7] for k in range(0, len(view.dates), 7)]
    worked = view.worked()
    locations = []
    for employee in view.input["employees"]:
        if not base.in_scope(parameters, employee["id"]):
            continue
        limit = (employee.get("vendorData") or {}).get(KEY, parameters["hours"])
        shifts = [s for s in worked[employee["id"]] if s["path"]]
        for week in weeks:
            hours = sum(s["minutes"] for s in shifts if week[0] <= s["date"] <= week[-1]) / 60
            if hours > limit:
                locations.append({"path": f"/solution/schedule/{view.rows[employee['id']]}", "amount": hours - limit,
                                  "detail": {"from": week[0].isoformat(), "to": week[-1].isoformat()}})
    return {"violation": sum(loc["amount"] for loc in locations), "locations": locations}


METRICS = {}
