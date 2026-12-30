"""scheduling.shifts base 0.3.0: the input's employees, shift types, horizon, fixed entries and history; the
solution's schedule; the rules. Python standard library only.

Times are local clock times without a time zone: every date has 24 hours. A shift belongs to the date it
starts on; one that ends at or before its start time ends the next day.
"""

import datetime
import itertools


def issue(code, path, message, rule=None):
    found = {"code": code, "path": path, "message": message}
    if rule:
        found["rule"] = rule
    return found


def day(text):
    return datetime.date.fromisoformat(text)


def clock(text):
    hours, minutes = text.split(":")
    return int(hours) * 60 + int(minutes)


class View:
    """The input as parts read it; after check_solution, the solution too."""

    def __init__(self, problem):
        self.input = problem
        self.start, self.end = day(problem["horizon"]["start"]), day(problem["horizon"]["end"])
        self.dates = [self.start + datetime.timedelta(days=n) for n in range((self.end - self.start).days + 1)]
        self.employees = {e["id"] for e in problem["employees"]}
        self.shift_types = {s["id"] for s in problem["shiftTypes"]}
        self.solution = None
        self._worked = None

    def known(self, issues, path, value, names, what):
        if value is not None and value not in names:
            issues.append(issue("UNKNOWN_REFERENCE", path, f"{value} is not {what} in the input"))

    def within(self, issues, path, text):
        if not self.start <= day(text) <= self.end:
            issues.append(issue("DATE_OUT_OF_RANGE", path, f"{text} is outside the horizon"))

    def worked(self):
        """Each employee's shifts, history first, in time order: start and end in minutes, the path, the date."""
        if self._worked is None:
            self._worked = worked(self.input, self.solution)
        return self._worked


def check_input(problem):
    """What the schema cannot say about the base's fields: duplicates, references and dates."""
    issues = []
    for kind in ("employees", "shiftTypes"):
        seen = set()
        for i, item in enumerate(problem[kind]):
            if item["id"] in seen:
                issues.append(issue("DUPLICATE_ID", f"/input/{kind}/{i}/id", f"{item['id']} appears twice in {kind}"))
            seen.add(item["id"])
    if day(problem["horizon"]["end"]) < day(problem["horizon"]["start"]):
        issues.append(issue("DATE_OUT_OF_RANGE", "/input/horizon/end", "the horizon ends before it starts"))
        return issues, None
    view = View(problem)
    for list_name in ("fixed", "history"):
        pairs = set()
        for i, row in enumerate(problem.get(list_name, [])):
            path = f"/input/{list_name}/{i}"
            view.known(issues, f"{path}/employee", row["employee"], view.employees, "an employee")
            view.known(issues, f"{path}/shift", row["shift"], view.shift_types, "a shift type")
            if list_name == "history":
                if day(row["date"]) >= view.start:
                    issues.append(issue("DATE_OUT_OF_RANGE", f"{path}/date", f"{row['date']} is not before the horizon"))
            else:
                view.within(issues, f"{path}/date", row["date"])
            if (row["employee"], row["date"]) in pairs:
                issues.append(issue("DUPLICATE_ENTRY", path, f"a second entry for {row['employee']} on {row['date']}"))
            pairs.add((row["employee"], row["date"]))
    return issues, view


def check_employees(view, parameters, path):
    """A part's `employees` parameter names employees of the input."""
    return [issue("UNKNOWN_REFERENCE", f"{path}/employees/{j}", f"{name} is not an employee in the input")
            for j, name in enumerate(parameters.get("employees", [])) if name not in view.employees]


def in_scope(parameters, name):
    chosen = parameters.get("employees", [])
    return not chosen or name in chosen


# --- The solution and the rules ----------------------------------------------------------------

def check_solution(view, solution):
    """The rules: every employee and date once, known IDs, no overlap, fixed entries held."""
    problem = view.input
    issues = []
    employees = [e["id"] for e in problem["employees"]]
    dates = [d.isoformat() for d in view.dates]
    rows = {}
    for r, row in enumerate(solution["schedule"]):
        if row["employee"] not in employees:
            issues.append(issue("UNKNOWN_REFERENCE", f"/solution/schedule/{r}/employee", f"{row['employee']} is not an employee in the input", "known_ids_only"))
            continue
        if row["employee"] in rows:
            issues.append(issue("RULE_BROKEN", f"/solution/schedule/{r}", f"a second row for {row['employee']}", "each_employee_each_date_once"))
            continue
        rows[row["employee"]] = r
        listed = [entry["date"] for entry in row["days"]]
        if listed != dates:
            j = next((j for j, (a, b) in enumerate(zip(listed, dates)) if a != b), None)
            if j is not None:
                issues.append(issue("RULE_BROKEN", f"/solution/schedule/{r}/days/{j}", f"expected {dates[j]} here", "each_employee_each_date_once"))
            else:
                issues.append(issue("RULE_BROKEN", f"/solution/schedule/{r}/days", f"expected the horizon's {len(dates)} dates", "each_employee_each_date_once"))
        for j, entry in enumerate(row["days"]):
            if entry["shift"] is not None and entry["shift"] not in view.shift_types:
                issues.append(issue("UNKNOWN_REFERENCE", f"/solution/schedule/{r}/days/{j}/shift", f"{entry['shift']} is not a shift type in the input", "known_ids_only"))
    for i, name in enumerate(employees):
        if name not in rows:
            issues.append(issue("RULE_BROKEN", f"/input/employees/{i}", f"{name} has no row", "each_employee_each_date_once"))
    if issues:
        return issues

    for name, shifts_worked in worked(problem, solution).items():
        for earlier, later in zip(shifts_worked, shifts_worked[1:]):
            if later["start"] < earlier["end"] and later["path"]:
                issues.append(issue("RULE_BROKEN", later["path"], f"{name}'s shift starts before the previous one ends", "no_overlapping_shifts"))
    for i, fixed in enumerate(problem.get("fixed", [])):
        r = rows[fixed["employee"]]
        j = dates.index(fixed["date"])
        if solution["schedule"][r]["days"][j]["shift"] != fixed["shift"]:
            issues.append(issue("RULE_BROKEN", f"/solution/schedule/{r}/days/{j}", f"fixed by /input/fixed/{i}", "fixed_assignments_held"))
    if not issues:
        view.solution = solution
        view.rows = rows
    return issues


def worked(problem, solution):
    """Each employee's shifts, history first, in time order: start and end in minutes, the path, the date."""
    kinds = {s["id"]: (clock(s["start"]), clock(s["end"])) for s in problem["shiftTypes"]}

    def shift(date_text, kind, path):
        start, end = kinds[kind]
        base = day(date_text).toordinal() * 1440
        return {"start": base + start, "end": base + end + (1440 if end <= start else 0),
                "minutes": end - start + (1440 if end <= start else 0), "path": path, "date": day(date_text)}

    out = {e["id"]: [] for e in problem["employees"]}
    for h in problem.get("history", []):
        if h["shift"] is not None:
            out[h["employee"]].append(shift(h["date"], h["shift"], None))
    for r, row in enumerate(solution["schedule"]):
        for j, entry in enumerate(row["days"]):
            if entry["shift"] is not None:
                out[row["employee"]].append(shift(entry["date"], entry["shift"], f"/solution/schedule/{r}/days/{j}"))
    for shifts in out.values():
        shifts.sort(key=lambda s: s["start"])
    return out


def hours_per_employee(view):
    return {name: sum(s["minutes"] for s in shifts if s["path"]) / 60 for name, shifts in view.worked().items()}


def solutions(view):
    """Every solution of the input's shape, the rules unchecked: each employee, on each date of the horizon, has
    the day off or works one of the shift types. The definition check calls it to try every solution of a small
    input; the Evaluator never does."""
    employees = [e["id"] for e in view.input["employees"]]
    dates = [d.isoformat() for d in view.dates]
    choices = [None] + [s["id"] for s in view.input["shiftTypes"]]
    for cells in itertools.product(choices, repeat=len(employees) * len(dates)):
        yield {"schedule": [{"employee": name, "days": [{"date": date, "shift": cells[k * len(dates) + j]}
                                                        for j, date in enumerate(dates)]}
                            for k, name in enumerate(employees)]}


METRICS = {}
