# TBGen - Verilog Testbench Generator & Evaluator

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.8+-blue" alt="Python">
  <img src="https://img.shields.io/badge/License-MIT-green" alt="License">
</p>

TBGen 是一个用于生成 Verilog Testbench 并进行自动化评测的工具。基于 verilogEVAL 数据集，支持编译、仿真和覆盖率分析。

## 功能特性

- 📝 自动生成 Testbench
- ✅ 自动化编译评测 (iverilog)
- 🎮 自动化仿真测试 (vvp)
- 📊 代码覆盖率分析 (verilator)
- 🔄 支持 SystemVerilog

## 项目结构

```
tbgen/
├── tbgen.py                    # TB生成器主程序
├── eval/
│   ├── run_full_eval.py       # 全量评测脚本
│   ├── full_eval/             # 评测结果目录
│   └── coverage_10samples.json
├── verilog-eval/              # verilogEVAL数据集
├── database/                  # 数据库目录
├── config.json                # 配置文件
├── USAGE.md                   # 使用指南
└── README.md                  # 本文件
```

## 快速开始

### 环境要求

- Python 3.8+
- iverilog (Icarus Verilog)
- verilator

### 安装

```bash
# 克隆仓库
git clone https://github.com/yourusername/tbgen.git
cd tbgen

# 安装依赖 (如需要)
pip install -r requirements.txt
```

### 生成 Testbench

```bash
python3 tbgen.py -r "一个4位计数器模块"
```

### 运行评测

```bash
cd eval
python3 run_full_eval.py
```

## 评测指标

| 指标 | 说明 |
|------|------|
| 编译成功率 | RTL+TB通过iverilog编译的比例 |
| 仿真成功率 | 仿真运行无错误的比例 |
| 行覆盖率 | 代码行被执行的比例 |
| 分支覆盖率 | if/else等分支被执行的比例 |

## 评测结果

基于 verilogEVAL 数据集的 156 个测试用例：

| 指标 | 结果 |
|------|------|
| 编译成功率 | 100% |
| 仿真成功率 | 100% |
| 平均行覆盖率 | ~51% (10样本) |
| 平均分支覆盖率 | ~20% (10样本) |

## 使用指南

详细使用说明请参考 [USAGE.md](USAGE.md)

```bash
# 单独测试某个模块
python3 -c "
from eval.run_full_eval import compile_single
result = compile_single((
    'full_eval/rtl/Prob038_count15.v',
    'full_eval/tb/tb_DUT_Prob038_count15.v',
    'DUT_Prob038_count15',
    'full_eval/rtl'
))
print(f'编译: {result.compile_success}')
print(f'仿真: {result.sim_success}')
print(f'行覆盖: {result.line_coverage}%')
"
```

## 局限性

1. **当前TB为零输入响应**：只提供时钟信号，未施加多样化输入
2. **覆盖率有限**：简单组合逻辑模块覆盖率较低
3. **功能验证未实现**：仅验证可运行，未验证功能正确性

## 参考

- [verilogEVAL论文](2509.08416v1.pdf)
- [Icarus Verilog](https://iverilog.org/)
- [Verilator](https://www.veripool.org/verilator/)

## 许可证

MIT License