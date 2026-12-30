"""scheduling.shifts constraint max_shifts_per_week 0.1.0: shifts in each block of seven dates from the start of
the horizon. `base` is the base module."""


def check_parameters(view, parameters, path):
    return base.check_employees(view, parameters, path)


def measure(view, parameters):
    dates = view.dates
    weeks = [dates[k:k + 7] for k in range(0, len(dates), 7)]
    schedule = view.solution["schedule"]
    locations = []
    for employee in view.input["employees"]:
        if not base.in_scope(parameters, employee["id"]):
            continue
        r = view.rows[employee["id"]]
        working = {entry["date"] for entry in schedule[r]["days"] if entry["shift"] is not None}
        for week in weeks:
            n = sum(1 for d in week if d.isoformat() in working)
            if n > parameters["shifts"]:
                locations.append({"path": f"/solution/schedule/{r}", "amount": n - parameters["shifts"],
                                  "detail": {"from": week[0].isoformat(), "to": week[-1].isoformat()}})
    return {"violation": sum(loc["amount"] for loc in locations), "locations": locations}


METRICS = {}
