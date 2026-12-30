"""scheduling.shifts objective minimize_workload_spread 0.1.0: the metric workload_spread, the most hours any
employee works minus the fewest. `base` is the base module."""


def workload_spread(view, parameters):
    hours = base.hours_per_employee(view)
    return {"value": max(hours.values()) - min(hours.values()), "reason": None}


METRICS = {"workload_spread": workload_spread}
