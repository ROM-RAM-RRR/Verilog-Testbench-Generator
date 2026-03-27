#!/usr/bin/env python3
"""
全量RTL评测脚本
对verilogEVAL中的所有RTL进行自动化评测
"""

import os
import sys
import re
import json
import subprocess
import time
from pathlib import Path
from typing import Dict, List, Tuple
from dataclasses import dataclass
import concurrent.futures
import threading

# 进度锁
progress_lock = threading.Lock()
progress_count = 0


@dataclass
class EvalResult:
    """单个评测结果"""
    rtl_name: str
    rtl_file: str
    compile_success: bool
    error_type: str
    error_msg: str
    warning_count: int = 0


@dataclass
class EvalResult:
    """单个评测结果"""
    rtl_name: str
    rtl_file: str
    compile_success: bool
    error_type: str
    error_msg: str
    warning_count: int = 0
    sim_success: bool = False
    sim_output: str = ""
    line_coverage: float = 0.0
    branch_coverage: float = 0.0


def compile_single(args) -> EvalResult:
    """编译单个RTL+TB，并运行仿真和收集覆盖率"""
    global progress_count

    rtl_file, tb_file, rtl_name, work_dir = args

    # 确保work_dir是Path对象
    work_dir = Path(work_dir)

    iverilog_path = "iverilog"
    output_file = f"/tmp/tb_eval_{rtl_name}.vvp"
    coverage_dir = work_dir / "coverage" / rtl_name
    coverage_dir.mkdir(parents=True, exist_ok=True)

    # ========================================
    # 第一步：编译（带覆盖率）
    # ========================================
    cmd = [
        iverilog_path,
        "-g2012",          # 启用SystemVerilog
        "-o", output_file,
        "-s", "tb",
        "-cover",         # 启用覆盖率
        rtl_file,
        tb_file
    ]

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30
        )

        stderr = result.stderr.lower()
        error_count = stderr.count(' error:')
        warning_count = stderr.count(' warning:')

        compile_success = error_count == 0

        # 分类错误
        if compile_success:
            error_type = "success"
        elif "has already been declared" in stderr:
            error_type = "duplicate_decl"
        elif "is not declared" in stderr:
            error_type = "undeclared"
        elif "port mismatch" in stderr:
            error_type = "port_mismatch"
        elif "syntax error" in stderr:
            error_type = "syntax_error"
        elif "expecting" in stderr or "unexpected" in stderr:
            error_type = "syntax_error"
        else:
            error_type = "other"

        error_msg = result.stderr[:500] if result.stderr else ""

        # 如果编译失败，直接返回
        if not compile_success:
            with progress_lock:
                progress_count += 1
                print(f"[{progress_count}] {rtl_name}: ✗ compile ({error_type})", flush=True)
            return EvalResult(
                rtl_name=rtl_name,
                rtl_file=rtl_file,
                compile_success=False,
                error_type=error_type,
                error_msg=error_msg,
                warning_count=warning_count
            )

        # ========================================
        # 第二步：运行仿真
        # ========================================
        sim_success = False
        sim_output = ""
        try:
            sim_result = subprocess.run(
                ["vvp", output_file],
                capture_output=True,
                text=True,
                timeout=60
            )
            sim_output = sim_result.stdout + sim_result.stderr
            # 仿真成功：没有error关键字
            sim_success = "error" not in sim_output.lower() or sim_result.returncode == 0
        except subprocess.TimeoutExpired:
            sim_output = "Simulation timeout"
        except Exception as e:
            sim_output = str(e)

        # ========================================
        # 第三步：收集覆盖率（verilator）
        # ========================================
        line_cov = 0.0
        branch_cov = 0.0

        try:
            vl_work_dir = coverage_dir / "vl_work"
            vl_work_dir.mkdir(parents=True, exist_ok=True)

            # 1. 使用verilator编译为C++（带覆盖率）
            rtl_base = rtl_name.replace("DUT_", "")
            # 使用-y选项指定模块搜索路径（目录为RTL文件所在目录）
            rtl_dir = Path(rtl_file).parent
            vl_cmd = [
                "verilator",
                "--cc",
                "--coverage-line",
                "--Mdir", str(vl_work_dir),
                "-y", str(rtl_dir),  # 使用-y指定搜索路径
                rtl_file  # 只需要文件名
            ]
            vl_result = subprocess.run(
                vl_cmd,
                capture_output=True,
                text=True,
                timeout=60
            )

            if vl_result.returncode != 0:
                # 打印错误信息用于调试
                print(f"verilator error: {vl_result.stderr[:200]}", file=sys.stderr)
                raise Exception("verilator compile failed")

            # 2. 编译为库（makefile在vl_work_dir下）
            make_result = subprocess.run(
                ["make", "-f", f"V{rtl_base}.mk"],
                capture_output=True,
                timeout=120,
                cwd=str(vl_work_dir)  # makefile在vl_work_dir下
            )

            if make_result.returncode != 0:
                print(f"make error: {make_result.stderr[:200]}", file=sys.stderr)
                raise Exception("make failed")

            # 3. 创建wrapper并链接
            testbench_cpp = vl_work_dir / "test.cpp"
            # 使用相对路径（相对于cwd，即vl_work_dir）
            # 注意：verilator生成的模型需要手动切换时钟
            testbench_cpp.write_text(f'''#include "verilated.h"
#include "verilated_cov.h"
#include "V{rtl_base}.h"

int main(int argc, char** argv) {{
    VerilatedContext* context = new VerilatedContext;
    context->commandArgs(argc, argv);

    V{rtl_base}* top = new V{rtl_base}(context);

    // 运行仿真（100个周期，每个周期包含时钟的上升和下降沿）
    // 注意：需要在时钟上升沿和下降沿都eval才能正确触发always @(posedge clk)块
    for (int i = 0; i < 100; i++) {{
        top->clk = 0;
        top->eval();
        top->clk = 1;
        top->eval();
    }}

    // 保存覆盖率（使用相对路径，相对于cwd）
    context->coveragep()->write("coverage.dat");

    top->final();
    delete top;
    delete context;
    return 0;
}}
''')

            # 4. 编译wrapper
            link_result = subprocess.run([
                "g++", "-o", str(vl_work_dir / "sim"),
                str(testbench_cpp),
                f"-I{vl_work_dir}", "-I/usr/share/verilator/include",
                f"{vl_work_dir}/libV{rtl_base}.a",
                f"{vl_work_dir}/libverilated.a",
                "-lpthread"
            ], capture_output=True, timeout=60)

            if link_result.returncode != 0:
                # 链接失败不是致命错误，跳过覆盖率
                print(f"  COVERAGE WARN: link failed, skipping coverage", file=sys.stderr)
                line_cov = 0.0
                branch_cov = 0.0
            else:
                # 5. 运行仿真（使用cwd确保覆盖率文件写到正确目录）
                sim_result = subprocess.run(
                    [str((coverage_dir / "vl_work" / "sim").resolve())],
                    capture_output=True,
                    timeout=60,
                    cwd=str(vl_work_dir)
                )

                # 6. 解析覆盖率
                cov_file = vl_work_dir / "coverage.dat"
                try:
                    if cov_file.exists():
                        content = cov_file.read_text()
                        # 解析格式: C '<metadata>' count
                        lines = content.split('\n')
                        line_hits = 0
                        branch_hits = 0
                        line_total = 0
                        branch_total = 0

                        for line in lines:
                            if not line.startswith("C "):
                                continue
                            # 格式: C '...v_line...' 0 或 C '...v_branch...' 0
                            if 'v_line' in line:
                                line_total += 1
                                parts = line.split("' ")
                                if len(parts) >= 2:
                                    count_str = parts[-1].strip()
                                    try:
                                        count = int(count_str)
                                        if count > 0:
                                            line_hits += 1
                                    except:
                                        pass
                            elif 'v_branch' in line:
                                branch_total += 1
                                parts = line.split("' ")
                                if len(parts) >= 2:
                                    count_str = parts[-1].strip()
                                    try:
                                        count = int(count_str)
                                        if count > 0:
                                            branch_hits += 1
                                    except:
                                        pass

                        line_cov = (line_hits / line_total * 100) if line_total > 0 else 0
                        branch_cov = (branch_hits / branch_total * 100) if branch_total > 0 else 0
                except Exception as e:
                    print(f"  COVERAGE WARN: parse error: {e}", file=sys.stderr)
                    line_cov = 0.0
                    branch_cov = 0.0

        except Exception as e:
            # 覆盖率收集失败，设为0
            print(f"  COVERAGE ERROR: {e}", file=sys.stderr)
            pass

    except subprocess.TimeoutExpired:
        compile_success = False
        error_type = "timeout"
        error_msg = "Compile timeout"
        warning_count = 0
    except Exception as e:
        compile_success = False
        error_type = "exception"
        error_msg = str(e)[:200]
        warning_count = 0

    # 更新进度
    with progress_lock:
        progress_count += 1
        status = "✓" if compile_success and sim_success else "✗"
        print(f"[{progress_count}] {rtl_name}: {status} (compile={compile_success}, sim={sim_success}, cov={line_cov:.1f}%)", flush=True)

    return EvalResult(
        rtl_name=rtl_name,
        rtl_file=rtl_file,
        compile_success=compile_success,
        error_type=error_type,
        error_msg=error_msg,
        warning_count=warning_count,
        sim_success=sim_success,
        sim_output=sim_output[:500] if sim_output else "",
        line_coverage=line_cov,
        branch_coverage=branch_cov
    )


def main():
    # 配置
    rtl_source_dir = Path("../verilog-eval/dataset_code-complete-iccad2023")
    output_dir = Path("full_eval")
    output_dir.mkdir(exist_ok=True)

    # 创建工作目录
    work_rtl_dir = output_dir / "rtl"
    work_tb_dir = output_dir / "tb"
    work_rtl_dir.mkdir(exist_ok=True)
    work_tb_dir.mkdir(exist_ok=True)

    # 收集所有RTL文件
    rtl_files = list(rtl_source_dir.glob("*_ref.sv"))
    print(f"找到 {len(rtl_files)} 个RTL文件")

    # Verilog/SystemVerilog 关键字
    verilog_keywords = {
        'logic', 'wire', 'reg', 'int', 'bit', 'byte', 'shortint',
        'longint', 'shortreal', 'string', 'chandle', 'event',
        'module', 'endmodule', 'input', 'output', 'inout',
        'assign', 'always', 'initial', 'begin', 'end',
        'if', 'else', 'case', 'endcase', 'for', 'while', 'do',
        'posedge', 'negedge', 'wait', 'fork', 'join',
        'nand', 'nor', 'xor', 'xnor', 'not', 'and', 'or'
    }

    def safe_var_name(name: str) -> str:
        if name.lower() in verilog_keywords:
            return f"sig_{name}"
        return name

    # 处理每个RTL并生成TB
    tasks = []
    skipped = 0

    for rtl_path in rtl_files:
        base_name = rtl_path.stem.replace('_ref', '')
        rtl_name = f"DUT_{base_name}"

        # 读取RTL内容
        rtl_content = rtl_path.read_text()

        # 替换模块名
        rtl_content_modified = re.sub(r'module\s+RefModule', f'module {rtl_name}', rtl_content)

        # 保存修改后的RTL
        rtl_dest = work_rtl_dir / f"{base_name}.v"
        rtl_dest.write_text(rtl_content_modified)

        # 提取端口
        input_ports = re.findall(r'input\s+(?:logic\s+)?(?:\[(\d+):(\d+)\]\s+)?(\w+)', rtl_content_modified)

        # 提取output - 分两种情况
        output_with_type = re.findall(r'output\s+(logic|reg|var)\s+(?:\[(\d+):(\d+)\]\s+)?(\w+)', rtl_content_modified)
        output_simple = re.findall(r'output\s+(?!logic|reg|var)(?:\[(\d+):(\d+)\]\s+)?(\w+)', rtl_content_modified)

        output_ports = [(w2, w3, name) for t, w2, w3, name in output_with_type]
        output_ports += [(w1, w2, name) for w1, w2, name in output_simple]

        # 收集端口名
        port_names = set()
        for w1, w2, name in input_ports + output_ports:
            port_names.add(name)

        has_clk = 'clk' in port_names
        has_reset = 'reset' in port_names

        # 生成TB
        tb_template = '''`timescale 1ns/1ps

module tb();

'''

        if has_clk:
            tb_template += '''  // Clock
  reg clk = 0;
  always #5 clk = ~clk;

'''

        if has_reset:
            tb_template += '''  // Reset
  reg reset = 0;

'''

        tb_template += '  // DUT signals\n'

        # 声明输入信号
        for w1, w2, name in input_ports:
            if name in ['clk', 'reset']:
                continue
            if w1 and w2:
                tb_template += f'  reg [{w1}:{w2}] {name} = 0;\n'
            else:
                tb_template += f'  reg {name} = 0;\n'

        # 声明输出信号
        output_sigs = []
        for w1, w2, name in output_ports:
            safe_name = safe_var_name(name)
            output_sigs.append((w1, w2, name, safe_name))
            if w1 and w2:
                tb_template += f'  wire [{w1}:{w2}] {safe_name};\n'
            else:
                tb_template += f'  wire {safe_name};\n'

        # 实例化DUT
        tb_template += f'''
  {rtl_name} dut (
'''
        for w1, w2, name in input_ports:
            safe_name = safe_var_name(name)
            tb_template += f'    .{name}({safe_name}),\n'
        for i, (w1, w2, name, safe_name) in enumerate(output_sigs):
            if i == len(output_sigs) - 1:
                tb_template += f'    .{name}({safe_name})\n'
            else:
                tb_template += f'    .{name}({safe_name}),\n'
        tb_template += '  );\n'

        # 测试激励
        test_inputs = [(name, safe_var_name(name)) for _, _, name in input_ports if name not in ['clk', 'reset']]
        tb_template += f'''
  // Test stimulus
  initial begin
    $display("TB: Testing {rtl_name}");
'''
        # 复位序列
        if has_reset:
            tb_template += f'''
    // Reset sequence
    reset = 1;
    @(posedge clk);
    #1;
    reset = 0;
    @(posedge clk);
'''
        else:
            # 没有时钟时使用延时
            tb_template += '''
    // Small delay for stabilization
    #10;
'''

        # 输入激励：遍历多种输入组合
        if test_inputs:
            # 对每个输入进行多样化测试
            for orig_name, safe_name in test_inputs:
                # 根据是否有时钟选择合适的时间控制
                if has_clk:
                    tb_template += f'''
    // Test {orig_name}
    {safe_name} = 0;
    @(posedge clk);
    #1;
    {safe_name} = 1;
    @(posedge clk);
    #1;
    {safe_name} = 0;
    @(posedge clk);
'''
                else:
                    tb_template += f'''
    // Test {orig_name}
    {safe_name} = 0;
    #10;
    {safe_name} = 1;
    #10;
    {safe_name} = 0;
    #10;
'''
        else:
            tb_template += '''
    // No additional inputs to test
    #10;
'''

        # 运行额外周期观察行为
        if has_clk:
            tb_template += '''
        // Run for more cycles to observe behavior
        repeat(10) @(posedge clk);
'''
        else:
            tb_template += '''
        // Run for more time to observe behavior
        #100;
'''

        tb_template += '''
    $display("TB: Test completed");
    $finish;
  end

  // Monitor outputs (only if there's a clock)
'''
        if has_clk:
            tb_template += '''
  always @(posedge clk) begin
    $display("Time=%t", $time);
  end
'''
        else:
            tb_template += '''
  // No clock, so no edge-triggered monitoring
'''

        tb_template += '''
endmodule
'''

        tb_dest = work_tb_dir / f"tb_{rtl_name}.v"
        tb_dest.write_text(tb_template)

        tasks.append((str(rtl_dest), str(tb_dest), rtl_name, work_rtl_dir))

    print(f"准备评测: {len(tasks)} 个测试")

    # 并行编译测试
    global progress_count
    progress_count = 0

    print("\n开始评测...\n")

    start_time = time.time()

    # 使用多线程加速
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(compile_single, tasks))

    elapsed = time.time() - start_time

    # 统计结果
    total = len(results)
    compile_success = sum(1 for r in results if r.compile_success)
    sim_success = sum(1 for r in results if r.sim_success)
    failed = total - compile_success
    total_warnings = sum(r.warning_count for r in results)

    # 计算平均覆盖率
    cov_results = [r for r in results if r.line_coverage > 0 or r.branch_coverage > 0]
    avg_line_cov = sum(r.line_coverage for r in cov_results) / len(cov_results) if cov_results else 0
    avg_branch_cov = sum(r.branch_coverage for r in cov_results) / len(cov_results) if cov_results else 0

    # 错误类型统计
    error_types = {}
    for r in results:
        if not r.compile_success:
            error_types[r.error_type] = error_types.get(r.error_type, 0) + 1

    # 打印结果
    print("\n" + "="*60)
    print("全量评测结果汇总")
    print("="*60)
    print(f"\n总测试数: {total}")
    print(f"编译成功: {compile_success} ({compile_success/total*100:.1f}%)")
    print(f"仿真通过: {sim_success} ({sim_success/total*100:.1f}%)")
    print(f"编译失败: {failed} ({failed/total*100:.1f}%)")
    print(f"总警告数: {total_warnings}")
    print(f"平均行覆盖率: {avg_line_cov:.1f}%")
    print(f"平均分支覆盖率: {avg_branch_cov:.1f}%")
    print(f"耗时: {elapsed:.1f}秒")

    if error_types:
        print(f"\n--- 错误类型分布 ---")
        for err_type, count in sorted(error_types.items(), key=lambda x: -x[1]):
            print(f"  {err_type}: {count}")

    # 保存详细结果
    output_data = {
        "summary": {
            "total": total,
            "compile_success": compile_success,
            "sim_success": sim_success,
            "failed": failed,
            "compile_rate": compile_success / total * 100,
            "sim_rate": sim_success / total * 100,
            "total_warnings": total_warnings,
            "avg_line_coverage": avg_line_cov,
            "avg_branch_coverage": avg_branch_cov,
            "elapsed_seconds": elapsed,
            "error_types": error_types
        },
        "results": [
            {
                "rtl_name": r.rtl_name,
                "compile_success": r.compile_success,
                "sim_success": r.sim_success,
                "error_type": r.error_type,
                "warning_count": r.warning_count,
                "line_coverage": r.line_coverage,
                "branch_coverage": r.branch_coverage,
                "error_msg": r.error_msg,
                "sim_output": r.sim_output
            }
            for r in results
        ]
    }

    output_file = output_dir / "full_eval_results.json"
    with open(output_file, 'w') as f:
        json.dump(output_data, f, indent=2, ensure_ascii=False)

    print(f"\n详细结果已保存到: {output_file}")


if __name__ == '__main__':
    main()
