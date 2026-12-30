"""scheduling.shifts constraint max_consecutive_working_days 0.1.0: the longest run of dates worked, history
included. `base` is the base module."""

import datetime


def check_parameters(view, parameters, path):
    return base.check_employees(view, parameters, path)


def measure(view, parameters):
    dates = view.dates
    locations = []
    for name, shifts in view.worked().items():
        if not base.in_scope(parameters, name):
            continue
        working = {s["date"] for s in shifts}
        last_path = {s["date"]: s["path"] for s in shifts if s["path"]}
        for d in dates:
            if d not in working or (d + datetime.timedelta(days=1) in working and d != dates[-1]):
                continue
            length = 0
            while d - datetime.timedelta(days=length) in working:
                length += 1
            if length > parameters["days"]:
                locations.append({"path": last_path[d], "amount": length - parameters["days"]})
    return {"violation": sum(loc["amount"] for loc in locations), "locations": locations}


METRICS = {}
