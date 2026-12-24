# Agent 架构变更复算

只在 Agent 架构变更或多组件试算时使用。上版若有特征依据，先从方案提取原有判断，再只修改有新证据的特征。完整选型变化用本技能 [scripts/reselect.py](../scripts/reselect.py) 从标准输入读取 JSON。before 和 changes 中的键都是特征 ID，值均为含 value、evidence 的对象。before 应包含上版全量，示例仅展示两个键。

```json
{"before":{"auto_completion":{"value":"unknown","evidence":"尚未确定如何检验图片"},"multi_step":{"value":"no","evidence":"本次只需一次渲染"}},"changes":{"auto_completion":{"value":"yes","evidence":"交付前自动比对色块"}}}
```

运行 `python3 "<技能目录>/scripts/reselect.py" -`。结果包含合并判断、缺失的历史特征、决策变化及完整选型表。缺失的历史值需优先从原表与证据恢复，不能把缺失当成 no 或因缺失覆盖旧结论。资料不足时只作暂定对比。初次选型用 select_components.py。无 Python 时按 [组件规则第 7 节](components.md) 对比前后两次结果，包括 s15 的间接改变。局部选型问题只分析指向的组件，不为此生成完整表。


只试算时到差异和影响说明为止。正式更新时返回[迭代规则](iterate.md)核对文档范围和版本。
