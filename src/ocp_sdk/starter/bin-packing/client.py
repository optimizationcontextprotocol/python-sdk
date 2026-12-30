"""Call a com.example/bin-packing server, then check its answer with your own copy of the Problem Definition.

    python client.py http://127.0.0.1:8765 definitions
"""

import sys

from ocp_sdk import Client, definition_for
from ocp_sdk.http_binding import HttpTransport

server, definitions = sys.argv[1], sys.argv[2]
client = Client(HttpTransport(server))
capability = client.get_capability()

problem = {
    "binCapacity": 10,
    "currency": "EUR",
    "items": [{"id": i, "weight": w, "unpackedPenalty": 4} for i, w in zip("abcdefg", [6, 5, 4, 3, 2, 7, 12])],
}
selection = {
    "objectives": [{"id": "minimize_bins_used", "weight": 1}],
    "constraints": [
        {"id": "bin_capacity", "hardness": "hard"},
        {"id": "all_items_packed", "hardness": "soft", "weight": 10},
        {"id": "max_bins", "hardness": "hard", "parameters": {"limit": 4}},
    ],
}
request = Client.solve_request(capability, input=problem, selection=selection, time_limit_ms=2000)
result = client.solve(request)
print(result["status"], result["combinedObjective"], result["solution"])

package = definition_for(capability, definitions)  # your copy, checked against the digest the server serves
report = client.verify(result, package, request)
print("every number confirmed" if report.ok else report.contradicted)
