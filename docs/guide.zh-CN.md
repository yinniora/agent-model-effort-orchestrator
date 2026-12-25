# 使用指南

要求 macOS 或 Linux，Python 3.11 及以上。示例使用临时目录和虚构型号，无需账户。

```sh
python3 -B examples/demo.py
python3 -B bin/agent-model-brief --flow quick
python3 -B bin/agent-model-brief --flow product,architecture
```

`quick` 表示当前工作可以直接完成。涉及多个领域的项目会先进入独立设计。规划命令只给出下一步，不会调用模型、派发任务或提交作业。

## 查看本机候选

```sh
python3 bin/agent-model-brief --host t3 --items --focus code --json
python3 bin/agent-model-brief --host orca --items --focus reasoning
```

一个 Item 对应宿主、提供方实例、准确型号和推理档位。能力表和成本表按同一个 ID 查询。宿主没有提供推理开关时显示为固定档 `-`，与明确提供的 `none` 分开。

先从本轮验收要求判断是否胜任。可比数据不足或多个专项互有胜负时，明确写出取舍。只有质量相当才比较成本。没有价格时保留未知，额度按池共享。核心判断仍须由合格的具名模型承担。

## 按任务验收条件选择

先用 `--recommend --focus code` 看全池质量与成本对照。普通执行可在实际需要委派的 `--flow` 上使用 `--auto`，不传型号和档位。仅在事先已有明确充分条件时追加 `--sufficient`，不可根据想选的型号倒推分数。自动选择只返回请求参数，不启动任务。

核心判断与独审仍需明确选定。单选遗漏有竞争力的便宜组合时，可把该组合作为对照，或用 `--tradeoff` 解释额外投入的必要性。详见[参数说明](usage.md#full-pool-recommendation)。

## 本地数据

真实目录命令会读取本机配置、额度和运行记录，Orca 适配器还可能执行已安装的命令行工具。不要公开原始输出。仓库不提供账户配置、任务记录或第三方榜单数据。需要接入自行获准使用的数据时，参考[本地输入与记录格式](usage.md)。在公开问题中请仅使用虚构样本。
