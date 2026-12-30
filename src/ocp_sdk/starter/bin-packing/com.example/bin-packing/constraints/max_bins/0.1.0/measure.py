"""com.example/bin-packing constraint max_bins 0.1.0: the plan uses at most `limit` bins, a limit on the plan as a
whole, located at the list of bins. `base` is the base module."""


def measure(view, parameters):
    over = len(view.solution["bins"]) - parameters["limit"]
    locations = [{"path": "/solution/bins", "amount": over}] if over > 0 else []
    return {"violation": max(over, 0), "locations": locations}


METRICS = {}
