import unittest
import socket

from bci_xrdemo.networking import (
    choose_ip_for_peer,
    find_available_tcp_port,
    parse_ifconfig_ipv4_addrs,
)


class NetworkingTests(unittest.TestCase):
    def test_prefers_ip_in_same_subnet_as_peer(self):
        candidates = ["192.168.31.20", "10.10.20.8", "172.16.5.9"]

        selected = choose_ip_for_peer("10.10.20.99", candidates)

        self.assertEqual(selected, "10.10.20.8")

    def test_falls_back_to_first_candidate_when_no_subnet_matches(self):
        candidates = ["192.168.31.20", "10.10.20.8"]

        selected = choose_ip_for_peer("172.16.5.99", candidates)

        self.assertEqual(selected, "192.168.31.20")

    def test_parse_ifconfig_filters_container_and_loopback_interfaces(self):
        raw = """
en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST>
\tinet 192.168.31.55 netmask 0xffffff00 broadcast 192.168.31.255
lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST>
\tinet 127.0.0.1 netmask 0xff000000
docker0: flags=4163<UP,BROADCAST,RUNNING,MULTICAST>
\tinet 172.17.0.1 netmask 0xffff0000 broadcast 172.17.255.255
br-1234: flags=4099<UP,BROADCAST,MULTICAST>
\tinet 172.18.0.1 netmask 0xffff0000 broadcast 172.18.255.255
"""

        self.assertEqual(parse_ifconfig_ipv4_addrs(raw), ["192.168.31.55"])

    def test_find_available_tcp_port_uses_requested_port_when_free(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            start_port = probe.getsockname()[1]

        selected = find_available_tcp_port(start_port, host="127.0.0.1", max_attempts=2)

        self.assertEqual(selected, start_port)

    def test_find_available_tcp_port_increments_when_port_is_taken(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
            occupied.bind(("127.0.0.1", 0))
            occupied.listen(1)
            start_port = occupied.getsockname()[1]

            selected = find_available_tcp_port(
                start_port,
                host="127.0.0.1",
                max_attempts=3,
            )

        self.assertEqual(selected, start_port + 1)


if __name__ == "__main__":
    unittest.main()
