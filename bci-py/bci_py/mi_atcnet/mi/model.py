"""加载随包 ATCNet；隔离第三方 models 命名空间，避免与宿主客户端冲突。"""
import importlib
import importlib.util
import sys
from pathlib import Path


def build_atcnet(device='cpu'):
    package_path=Path(__file__).resolve().parents[1]/'third_party'/'EDAPT'/'models'
    namespace='_mindsoul_edapt_models_v1'
    if namespace not in sys.modules:
        spec=importlib.util.spec_from_file_location(namespace,package_path/'__init__.py',submodule_search_locations=[str(package_path)])
        module=importlib.util.module_from_spec(spec)
        sys.modules[namespace]=module
        spec.loader.exec_module(module)
    ATCNet=importlib.import_module(namespace+'.atcnet').ATCNet
    return ATCNet(n_chans=22,n_outputs=3,n_times=1000).to(device)
