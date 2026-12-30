"""scheduling.shifts objective minimize_labor_cost 0.1.0: the metric labor_cost, each employee's hours worked
times their hourly cost. Adds the input fields `currency` and `employees/-/hourlyCost`. `base` is the base
module."""


def check_needed_data(view, objectives):
    return [base.issue("MISSING_REQUIRED_DATA", f"/input/employees/{i}/hourlyCost", "minimize_labor_cost needs every employee's hourly cost")
            for i, e in enumerate(view.input["employees"]) if "hourlyCost" not in e]


def labor_cost(view, parameters):
    hours = base.hours_per_employee(view)
    costs = {e["id"]: e.get("hourlyCost") for e in view.input["employees"]}
    missing = [name for name, cost in costs.items() if cost is None]
    if missing:
        return {"value": None, "reason": f"no hourly cost for {', '.join(missing)}"}
    return {"value": sum(hours[n] * costs[n] for n in hours), "reason": None}


METRICS = {"labor_cost": labor_cost}
