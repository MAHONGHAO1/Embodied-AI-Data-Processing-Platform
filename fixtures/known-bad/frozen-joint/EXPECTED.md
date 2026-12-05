# 整条任务关节状态死锁静止

全部 8 帧 observation.state 完全保持同一组常数，模拟编码器死锁或未开启遥操空录。

应当命中的判据：

- `signal_non_static`

实测（`python scripts/make_known_bad.py` 自动记录，任务状态 `issues`）：

- `signal_non_static`

这个目录是故意做坏的，不是采集缺陷样本。判据来源见 `docs/RULES.md`。
