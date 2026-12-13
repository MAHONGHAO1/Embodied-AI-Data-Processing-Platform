# 隔离示例：ROS 2 MCAP 单传感器切片

这是一个独立于多话题轨迹工作流的最小单传感器解析示例：从 ROS 2 `.mcap` 文件中读取单一 `/sensor/value` topic（`std_msgs/msg/Float64`），输出带来源 SHA-256、采样计数、时间戳摘要与间隔异常列表的 JSON。

> **说明**：主项目 `pyproject.toml` 的 `[formats]` 与 `[all]` 可选依赖集现已直接内置 `mcap` 与 `mcap-ros2-support`，无需单独手动安装第三方 requirements。若要直接对完整多话题机器人 ROS 2 `.mcap` 数据集（含 `JointState`、多路相机 `CompressedImage`/`Image`、`PoseStamped`）做质检、可视化清洗或导出 LeRobot v3.0，请直接使用主命令 `robodata check --data-root <mcap路径>` 或 `robodata open <mcap路径>`。

## 本单传感器示例的适用边界

- 随仓附带的 `tests/fixtures/ros2_mcap/synthetic_float64.mcap` 由 `make_fixture.py` 合成生成，仅用于回归测试，不代表真机采集数据，也不证明硬件时钟同步。
- 本脚本 `sensor_slice.py` 仅针对 `std_msgs/msg/Float64`（CDR 编码）做单通道 `log_time` 纳秒序列核验（`log_time_order=False` 按物理写入顺序读取，标记重复/倒退时间与 `> 1.5×` 中位间隔 gap）。

## 安装与运行

使用主仓库锁定的 `[formats]` 或 `[all]` 环境即可开箱运行：

```powershell
uv sync --locked --extra all
uv run --locked --extra all python examples/ros2_mcap/sensor_slice.py `
  tests/fixtures/ros2_mcap/synthetic_float64.mcap `
  --topic /sensor/value `
  --output work/ros2-synthetic-mcap-report.json
```

生成新的合成单通道 `.mcap` 测试样本：

```powershell
uv run --locked --extra all python examples/ros2_mcap/make_fixture.py `
  work/sensor.mcap --count 5 --interval-ns 50000000
```

检查自己的 `std_msgs/msg/Float64` MCAP 文件：

```powershell
uv run --locked --extra all python examples/ros2_mcap/sensor_slice.py `
  C:\data\robot_sensor.mcap --topic /sensor/value --output work/sensor-report.json
```

运行对应单元测试：

```powershell
uv run --locked --extra all python -m pytest tests/test_ros2_mcap_example.py -q
```

## 预期输出

内置合成 fixture 解码得到 `5` 条消息、`50,000,000 ns` 中位采样间隔、`0` 条时间异常，并在报告中记录输入文件 SHA-256。
