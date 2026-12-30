"""routing.vehicles constraint shifts 0.1.0: each route within its vehicle's shift, from departure to the return
to the depot. Adds the input field `vehicles/-/shift`. `base` is the base module."""

check_parameters = base.no_parameters("shifts")
check_input = base.check_window("vehicles", "shift")


def measure(view, parameters):
    places = []
    for r, route in enumerate(view.solution["routes"]):
        shift = view.vehicles[route["vehicle"]].get("shift")
        if not shift:
            continue
        early = (base.when(shift["start"]) - base.when(route["departure"])).total_seconds()
        late = (view.route_return(route) - base.when(shift["end"])).total_seconds()
        for bound, amount in (("start", early), ("end", late)):
            if amount > 0:
                places.append({"path": f"/solution/routes/{r}", "amount": amount, "detail": {"shiftBound": bound}})
    return base.measured(places)


METRICS = {}
