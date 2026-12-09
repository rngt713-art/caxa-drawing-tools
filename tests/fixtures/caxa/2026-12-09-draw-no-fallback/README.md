# 2026-12-09 文件代号回退离线夹具

该目录是可提交到公开仓库的合成只读快照，用于复现“CAXA 界面有文件代号，但
`IEAPDrawingEntity.DrawNo` 返回空”时的重复 Drawing 问题。夹具不包含真实
PDF/EXB/DWG、账号、密码或数据库文件。

关键数据：

- Part `44305` 下有两个 Drawing：`35759` 和 `36221`。
- 两条文档的 `draw_no` 均为空，`drawno` 均为 `01.21.01.SFD2-17`。
- `35759` 使用中文全角括号；`36221` 使用英文半角括号，并在“钣金”后多一个
  空格。
- `task-timeline.json` 固化 2026-12-09 的现场任务顺序。`09:41` 任务生成
  `36221/a.1` 和流程 `16488`；`09:44`、`09:59` 两次取消均未新增 Drawing，
  且禁止重传。

对应回归：

```powershell
python -m unittest discover -s tests -p "test_fixture_bridge.py" -v
```
