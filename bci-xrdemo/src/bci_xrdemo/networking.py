"""Networking helpers for multi-interface discovery."""
import ipaddress
import socket
import subprocess
from typing import Iterable, List

IGNORED_INTERFACE_PREFIXES = (
    "lo",
    "docker",
    "br-",
    "veth",
    "utun",
    "bridge",
)


def choose_ip_for_peer(peer_ip: str, candidates: Iterable[str]) -> str:
    peer = ipaddress.ip_address(peer_ip)
    candidate_list = [ip for ip in candidates if ip]
    if not candidate_list:
        return "127.0.0.1"

    for candidate in candidate_list:
        network = ipaddress.ip_network(f"{candidate}/24", strict=False)
        if peer in network:
            return candidate

    return candidate_list[0]


def discover_local_ipv4_addrs() -> List[str]:
    try:
        result = subprocess.run(["ifconfig"], capture_output=True, text=True, check=False)
    except OSError:
        return []

    return parse_ifconfig_ipv4_addrs(result.stdout)


def find_available_tcp_port(
    start_port: int,
    host: str = "0.0.0.0",
    max_attempts: int = 100,
) -> int:
    for offset in range(max_attempts):
        port = start_port + offset
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((host, port))
            except OSError:
                continue
        return port

    raise OSError(f"no available tcp port found from {start_port}")


def parse_ifconfig_ipv4_addrs(raw: str) -> List[str]:
    addresses: List[str] = []
    current_iface = ""

    for line in raw.splitlines():
        if line and not line[:1].isspace() and ":" in line:
            current_iface = line.split(":", 1)[0].strip()
            continue

        parts = line.strip().split()
        if len(parts) < 2 or parts[0] != "inet":
            continue

        if current_iface.startswith(IGNORED_INTERFACE_PREFIXES):
            continue

        ip = parts[1]
        if ip.startswith("127."):
            continue
        addresses.append(ip)

    seen = set()
    unique_addresses: List[str] = []
    for ip in addresses:
        if ip not in seen:
            seen.add(ip)
            unique_addresses.append(ip)

    return unique_addresses


def resolve_local_ip_for_peer(peer_ip: str, fallback: str) -> str:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect((peer_ip, 9))
        local_ip = sock.getsockname()[0]
        sock.close()
        if local_ip and local_ip != "0.0.0.0":
            return local_ip
    except OSError:
        pass

    candidates = discover_local_ipv4_addrs()
    if fallback and fallback not in candidates and not fallback.startswith("127."):
        candidates.insert(0, fallback)
    return choose_ip_for_peer(peer_ip, candidates or [fallback])
