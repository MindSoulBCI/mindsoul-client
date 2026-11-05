"""Check offline replay dependencies without loading a vendor device SDK.

Use a script file rather than python -c so Windows PowerShell 5.1 cannot strip
the nested quotes in the dependency-check command.
"""
import importlib
import sys


def main():
    failed = False
    for name in ('numpy', 'scipy', 'pyedflib', 'sklearn'):
        try:
            module = importlib.import_module(name)
        except (ImportError, OSError) as error:
            failed = True
            print('Replay dependency FAILED: ' + name + ': ' + str(error), file=sys.stderr)
        else:
            print('Replay dependency OK: ' + name + ' ' + str(getattr(module, '__version__', '')))
    if failed:
        print('Run 02-setup.cmd in the project folder, then retry 08-start-replay.cmd.', file=sys.stderr)
        return 1
    print('Replay dependencies OK; no hardware SDK loaded')
    return 0


if __name__ == '__main__':
    sys.exit(main())
