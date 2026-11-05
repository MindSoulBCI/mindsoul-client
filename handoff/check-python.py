import sys
import struct
if sys.version_info[:2] != (3, 10) or struct.calcsize('P') != 8:
    print('Python 3.10 x64 required; found ' + sys.version, file=sys.stderr)
    sys.exit(1)
print('Python 3.10 x64 OK: ' + sys.version)
