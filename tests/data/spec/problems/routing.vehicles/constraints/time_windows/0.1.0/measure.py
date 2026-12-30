"""routing.vehicles constraint time_windows 0.1.0: each service within its visit's time window. Adds the
input field `visits/-/timeWindow`. `base` is the base module."""

check_parameters = base.no_parameters("time_windows")
check_input = base.check_window("visits", "timeWindow")


def measure(view, parameters):
    places = []
    for r, route in enumerate(view.solution["routes"]):
        for s, stop in enumerate(route["stops"]):
            window = view.visits[stop["visit"]].get("timeWindow")
            if not window:
                continue
            start = base.when(stop["start"])
            early = (base.when(window["start"]) - start).total_seconds()
            late = (start + view.service(stop["visit"]) - base.when(window["end"])).total_seconds()
            amount = max(early, 0) + max(late, 0)
            if amount > 0:
                places.append({"path": f"/solution/routes/{r}/stops/{s}", "amount": amount})
    return base.measured(places)


METRICS = {}
