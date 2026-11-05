"""Interface SDK 模拟器测试."""
import os
import sys

# 添加当前目录到 sys.path，以便导入 interface
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from interface import Interface


def test_sdk():
    """测试 SDK 模拟器."""
    print("创建 Interface 实例...")
    sdk = Interface()
    
    print("设置算法...")
    sdk.set_algorithm({"algorithm": "CSP_LDA", "channels": ["C3", "Cz", "C4"]})
    
    print("连接设备...")
    sdk.connect_device()
    
    print("检查连接状态...")
    print(f"  is_device_connect: {sdk.is_device_connect()}")
    
    print("获取阻抗...")
    impedance = sdk.get_device_impedance()
    print(f"  阻抗值数量: {len(impedance)}")
    print(f"  阻抗值示例: {list(impedance.items())[:3]}")
    
    print("读取数据...")
    data = sdk.read_device_data(100)
    print(f"  数据形状: {data.shape}")
    
    print("启动分类...")
    sdk.start_classify()
    
    print("查询算法状态...")
    for i in range(5):
        finished = sdk.is_algorithm_finished()
        print(f"  第{i+1}次查询: {finished}")
        if finished:
            result = sdk.get_algorithm_output()
            print(f"  分类结果: {result}")
            break
    
    print("训练模型...")
    sdk.train_mi_model("/path/to/data.bdf")
    
    print("断开设备...")
    sdk.disconnect_device()
    
    print(f"  is_device_connect: {sdk.is_device_connect()}")
    
    # 检查日志文件
    log_file = os.path.join(os.path.dirname(__file__), "sdk_simulator.log")
    if os.path.exists(log_file):
        print(f"\n日志文件内容:")
        with open(log_file, "r", encoding="utf-8") as f:
            print(f.read())
    else:
        print("日志文件不存在")


if __name__ == "__main__":
    test_sdk()
