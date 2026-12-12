"""兼容旧导入路径，实际 EDAPT 调用代码位于 mi/edapt.py。"""

from .edapt import EDAPTOnlineMI, MIPrediction

__all__ = ["EDAPTOnlineMI", "MIPrediction"]
