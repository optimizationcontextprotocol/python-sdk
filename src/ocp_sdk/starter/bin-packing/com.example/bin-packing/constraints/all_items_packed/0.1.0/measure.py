"""com.example/bin-packing constraint all_items_packed 0.1.0: every item in a bin. A soft instance's penalty is the
unpacked items' penalties. Adds the input fields `currency` and `items/-/unpackedPenalty`, and the metric
unpacked_penalty. `base` is the base module."""

from math import fsum


def unpacked_penalty(view):
    return base.number(fsum(item.get("unpackedPenalty", 0) for _, item in view.unpacked))


def measure(view, parameters):
    locations = [{"path": f"/input/items/{i}", "amount": 1} for i, _ in view.unpacked]
    return {"violation": len(locations), "locations": locations}


def penalty(view, parameters, measured):
    return unpacked_penalty(view)


METRICS = {"unpacked_penalty": lambda view, parameters: {"value": unpacked_penalty(view), "reason": None}}
