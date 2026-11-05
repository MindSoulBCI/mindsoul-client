"""Source-tree wrapper for the same diagnostic shipped in the portable sidecar."""
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'bci-py'))
from bci_py.huiren_diagnostic import main
if __name__=='__main__':main(root=ROOT)
