# 单帧状态瞬态毛刺跳变

第 4 帧第 0 关节瞬变到 12.5 后下一帧立即跳回正常轨迹，模拟通信错包或编码器毛刺。

应当命中的判据：

- `signal_step_spike`

实测（`python scripts/make_known_bad.py` 自动记录，任务状态 `issues`）：

- `signal_step_spike`

这个目录是故意做坏的，不是采集缺陷样本。判据来源见 `docs/RULES.md`。
