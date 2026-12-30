"""routing.vehicles constraint volume_capacity 0.1.0: each route's total visit volume within its vehicle's
volume capacity. Adds the input fields `vehicles/-/capacity/volume` and `visits/-/demand/volume`. `base` is
the base module."""

check_parameters = base.no_parameters("volume_capacity")


def check_needed_data(view, instances):
    issues = []
    for i, vehicle in enumerate(view.input["vehicles"]):
        if "volume" not in vehicle["capacity"]:
            issues.append(base.issue("MISSING_REQUIRED_DATA", f"/input/vehicles/{i}/capacity/volume",
                                     "volume_capacity needs every vehicle's volume capacity"))
    for i, visit in enumerate(view.input["visits"]):
        if "volume" not in visit["demand"]:
            issues.append(base.issue("MISSING_REQUIRED_DATA", f"/input/visits/{i}/demand/volume",
                                     "volume_capacity needs every visit's volume"))
    return issues


def measure(view, parameters):
    return base.capacity(view, "volume")


METRICS = {}
