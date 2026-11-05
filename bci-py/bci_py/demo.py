import sys

from bci_py.handlers import handle_request
from bci_py.runtime import run_once, run_stream


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "once"
    if mode == "huiren-diagnose":
        from bci_py.huiren_diagnostic import main as diagnose
        diagnose(sys.argv[2:])
        return
    if mode == "once":
        run_once()
        return
    if mode == "stream":
        run_stream()
        return
    raise SystemExit(f"unsupported mode: {mode}")
