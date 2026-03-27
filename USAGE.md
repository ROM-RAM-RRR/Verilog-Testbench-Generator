# TBGEN 项目使用指南

## 项目结构

```
tbgen/
├── tbgen.py              # 主入口：TB生成器
├── deepv-rag-v4.5-tb.py  # RAG模型（可选）
├── config.json           # 配置文件
├── eval/                  # 评测相关
│   ├── run_full_eval.py  # 全量评测脚本
│   ├── full_eval/        # 评测结果目录
│   └── tb_eval_report.md # 测试报告示例
├── verilog-eval/         # verilogEVAL数据集
└── database/             # 数据库目录
```

---

## 快速开始

### 1. 生成 Testbench

```bash
# 基本用法
python3 tbgen.py --help

# 生成TB（需要指定RTL文件）
python3 tbgen.py --rtl path/to/your/rtl.v
```

### 2. 运行评测

```bash
cd eval

# 全量评测（编译+仿真+覆盖率）
python3 run_full_eval.py

# 查看结果
cat full_eval/full_eval_results.json
```

---

## 评测指标说明

| 指标 | 说明 |
|------|------|
| **编译通过率** | TB+DUT能否通过iverilog编译 |
| **仿真通过率** | 仿真是否能正常运行 |
| **行覆盖率** | 代码行被执行的比例 |
| **分支覆盖率** | if/else等分支被执行的比例 |

---

## 调试技巧

### 1. 单独测试某个RTL

```python
from eval.run_full_eval import compile_single

result = compile_single((
    'full_eval/rtl/Prob038_count15.v',  # RTL路径
    'full_eval/tb/tb_DUT_Prob038_count15.v',  # TB路径
    'DUT_Prob038_count15',  # 模块名
    'full_eval/rtl'  # 工作目录
))

print(f"编译: {result.compile_success}")
print(f"仿真: {result.sim_success}")
print(f"行覆盖: {result.line_coverage}%")
```

### 2. 查看中间文件

```bash
# 查看生成的TB
ls eval/full_eval/tb/

# 查看RTL文件
ls eval/full_eval/rtl/

# 查看覆盖率工作目录
ls eval/full_eval/rtl/coverage/<RTL_NAME>/
```

### 3. 手动运行verilator

```bash
# 编译RTL为C++
verilator --cc --coverage-line -y /path/to/rtl_dir rtl_file.v

# 编译为库
cd obj_dir && make -f V<module>.mk

# 手动运行仿真查看输出
./sim
```

### 4. 调试覆盖率问题

覆盖率文件位置：
```
eval/full_eval/rtl/coverage/<RTL_NAME>/vl_work/coverage.dat
```

查看覆盖率数据：
```bash
cat eval/full_eval/rtl/coverage/DUT_Prob038_count15/vl_work/coverage.dat
```

---

## 常见问题

### Q: 编译失败怎么办？
A: 检查错误类型
- `syntax_error`: TB语法错误
- `port_mismatch`: 端口不匹配
- `undeclared`: 信号未声明

### Q: 覆盖率很低？
A: 可能原因：
- TB激励不够充分
- 时钟没有正确切换
- RTL路径未覆盖

### Q: 评测运行很慢？
A: 覆盖率收集耗时较长，可以考虑：
- 减少并行数
- 只测试部分RTL

---

## 相关文件

- 论文: `2509.08416v1.pdf` - verilogEVAL论文
- 配置: `config.json` - 项目配置
- 结果: `eval/full_eval/full_eval_results.json` - 评测结果JSON