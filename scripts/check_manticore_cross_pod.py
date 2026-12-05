"""Run on the named client Pod; a server-local request cannot satisfy this check."""
import argparse
import os
from urllib.parse import urlparse
import socket
from pathlib import Path
import httpx
import psutil

from openalex_api.config import atomic_json, config
from openalex_api.earth_control import read_json
from openalex_api.earth_delivery import check

parser = argparse.ArgumentParser()
parser.add_argument("--client-ip", required=True, help="Actual IPv4 address of the remote client Pod")
parser.add_argument("--cases", required=True)
parser.add_argument("--output", required=True)
parser.add_argument("--base-url", default="http://127.0.0.1:8088")
args = parser.parse_args()
addresses = {a.address for values in psutil.net_if_addrs().values() for a in values if a.family == socket.AF_INET}
if args.client_ip not in addresses:
    raise SystemExit("Run this command in client Pod " + args.client_ip + "; this host is not that client.")
server = {a[4][0] for a in socket.getaddrinfo(urlparse(args.base_url).hostname, None, socket.AF_INET)}
if server & addresses or any(a.startswith("127.") for a in server):
    raise SystemExit("A server-local request cannot qualify cross-Pod access.")
headers = {"X-API-Key": os.environ["OPENALEX_API_KEY"]} if os.environ.get("OPENALEX_API_KEY") else {}
fixture = read_json(Path(args.cases))
with httpx.Client(trust_env=False, timeout=20, headers=headers) as client:
    response = client.get(args.base_url + "/status")
    response.raise_for_status()
    if response.json().get("search_build") != fixture["search_build"]:
        raise SystemExit("Server is not serving the fixture's search build; use its current qualification/cases.json.")
report = check(args.cases, args.output, args.base_url, "all", headers=headers)
report.update(cross_pod_tested=True, client_ip=args.client_ip, search_build=fixture["search_build"])
atomic_json(Path(args.output) / "acceptance.json", report)
print({"passed": report["passed"], "cross_pod_tested": True, "output": args.output})
raise SystemExit(0 if report["passed"] else 1)
