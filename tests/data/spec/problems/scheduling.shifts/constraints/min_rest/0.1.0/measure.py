"""scheduling.shifts constraint min_rest 0.1.0: the minutes of rest between the end of one shift and the start
of the next, history included. `base` is the base module."""


def check_parameters(view, parameters, path):
    return base.check_employees(view, parameters, path)


def measure(view, parameters):
    locations = []
    for name, shifts in view.worked().items():
        if not base.in_scope(parameters, name):
            continue
        for earlier, later in zip(shifts, shifts[1:]):
            short = parameters["minutes"] - (later["start"] - earlier["end"])
            if later["path"] and short > 0:
                locations.append({"path": later["path"], "amount": short})
    return {"violation": sum(loc["amount"] for loc in locations), "locations": locations}


METRICS = {}
