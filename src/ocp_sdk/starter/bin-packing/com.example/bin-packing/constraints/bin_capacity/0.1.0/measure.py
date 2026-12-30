"""com.example/bin-packing constraint bin_capacity 0.1.0: each bin's load at most the bin capacity. `base` is the base
module."""

from math import fsum

SATISFIED_WITHIN = 1e-9  # the constraint's satisfiedWithin: a bin over by no more is not a place where it is broken


def measure(view, parameters):
    capacity = view.input["binCapacity"]
    locations = [{"path": f"/solution/bins/{b}", "amount": base.number(load - capacity)}
                 for b, load in enumerate(view.loads) if load - capacity > SATISFIED_WITHIN]
    return {"violation": base.number(fsum(place["amount"] for place in locations)), "locations": locations}


METRICS = {}
