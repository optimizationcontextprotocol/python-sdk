"""routing.vehicles constraint weight_capacity 0.1.0: each route's total visit weight within its vehicle's
weight capacity. `base` is the base module."""

check_parameters = base.no_parameters("weight_capacity")


def measure(view, parameters):
    return base.capacity(view, "weight")


METRICS = {}
