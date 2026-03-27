#!/usr/bin/env python3
"""DeepV RAG v4.5 - Testbench Generator Only (No RTL RAG)"""

import os, re, json, math, argparse, pickle
from pathlib import Path
from typing import List, Dict, Optional
from collections import Counter
from datetime import datetime


class InterfaceExtractor:
    @staticmethod
    def extract_ports(content: str) -> Dict:
        result = {'module_name': None, 'parameters': [], 'inputs': [], 'outputs': [], 'inouts': []}
        match = re.search(r'\bmodule\s+(\w+)', content)
        if match:
            result['module_name'] = match.group(1)
        for m in re.finditer(r'parameter\s+(\w+)\s*=\s*([^;,\)]+)', content):
            result['parameters'].append({'name': m.group(1), 'value': m.group(2).strip()})
        port_pattern = r'\b(input|output|inout)\b\s*(?:reg\s+)?(?:signed\s+)?(?:\[([^\]]+)\])?\s*\b(\w+)\b'
        for m in re.finditer(port_pattern, content):
            direction, width, name = m.group(1), m.group(2) or '1', m.group(3)
            if name in ['reg', 'wire', 'logic', 'signed']:
                continue
            port_info = {'name': name, 'width': width.strip()}
            if direction == 'input': result['inputs'].append(port_info)
            elif direction == 'output': result['outputs'].append(port_info)
            elif direction == 'inout': result['inouts'].append(port_info)
        return result

    @staticmethod
    def generate_interface_prompt(content: str) -> str:
        ports = InterfaceExtractor.extract_ports(content)
        if not ports['module_name']:
            return ""
        lines = [f"Module: {ports['module_name']}", ""]
        if ports['parameters']:
            lines.append("Parameters:")
            for p in ports['parameters']:
                lines.append(f"  parameter {p['name']} = {p['value']};")
            lines.append("")
        if ports['inputs']:
            lines.append("Inputs:")
            for p in ports['inputs']:
                lines.append(f"  input [{p['width']}] {p['name']};")
            lines.append("")
        if ports['outputs']:
            lines.append("Outputs:")
            for p in ports['outputs']:
                lines.append(f"  output [{p['width']}] {p['name']};")
            lines.append("")
        return "\n".join(lines)


class LLMGenerator:
    def __init__(self, provider: str = "minimax"):
        self.provider = provider
        self.api_key = self._load_api_key()
        self.model = 'MiniMax-M2.5' if provider == 'minimax' else 'deepseek-chat'

    def _load_api_key(self) -> str:
        config_paths = [
            Path.home() / ".nanobot" / "instances" / "nanobot-1" / "config.json",
            Path.home() / ".nanobot" / "config.json",
            Path("config.json")
        ]
        for path in config_paths:
            if path.exists():
                try:
                    with open(path, 'r') as f:
                        config = json.load(f)
                    key = config.get('providers', {}).get(self.provider, {}).get('apiKey')
                    if key:
                        return key
                except:
                    pass
        env_key = os.getenv(f"{self.provider.upper()}_API_KEY")
        if env_key:
            return env_key
        raise ValueError(f"API Key not found for {self.provider}")

    def generate_testbench(self, requirement: str, interface_prompt: str) -> str:
        system = "You are a professional Verilog verification engineer. Generate Testbench based on the interface definition. Output code only."
        user = f"Requirement: {requirement}\n\nInterface:\n{interface_prompt}\n\nGenerate Testbench:"
        return self._call_api(system, user)

    def _call_api(self, system: str, user: str) -> str:
        import requests

        url = "https://api.minimax.chat/v1/text/chatcompletion_v2"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user}
            ],
            "temperature": 0,
            "max_tokens": 4096
        }

        try:
            response = requests.post(url, headers=headers, json=payload, timeout=300)
            response.raise_for_status()
            result = response.json()

            if 'choices' in result and len(result['choices']) > 0:
                return result['choices'][0]['message']['content']
            elif 'base_resp' in result and result['base_resp'].get('status_code') != 0:
                return f"// LLM Error: {result['base_resp'].get('status_msg', 'Unknown error')}"
            else:
                return f"// LLM Error: Unexpected response format"

        except requests.exceptions.Timeout:
            return "// LLM Error: Request timeout"
        except requests.exceptions.RequestException as e:
            return f"// LLM Error: {e}"
        except Exception as e:
            return f"// LLM Error: {e}"


class TestbenchRAG:
    """Testbench检索系统"""

    def __init__(self, dataset_dir: str, cache_dir: str = "cache"):
        self.dataset_dir = Path(dataset_dir)
        self.cache_dir = Path(cache_dir)
        self.documents = []
        self.vocabulary = set()
        self.idf_scores = {}
        self.tfidf_vectors = {}
        self._load_or_build_index()

    def _get_cache_path(self) -> Path:
        return self.cache_dir / "rag_tb.pkl"

    def _load_or_build_index(self):
        cache_path = self._get_cache_path()
        if cache_path.exists():
            try:
                with open(cache_path, 'rb') as f:
                    cache_data = pickle.load(f)
                self.documents = cache_data['documents']
                self.vocabulary = cache_data['vocabulary']
                self.idf_scores = cache_data['idf_scores']
                self.tfidf_vectors = cache_data['tfidf_vectors']
                print(f"[Cache] Loaded {len(self.documents)} TB docs from cache")
                return
            except Exception as e:
                print(f"[Cache] Load failed: {e}")

        # Build index
        self.documents = []
        raw_dir = self.dataset_dir / "testbench" / "raw"
        if not raw_dir.exists():
            print("[Warning] No testbench database found")
            return

        for file_path in raw_dir.iterdir():
            if not file_path.is_file():
                continue
            if file_path.suffix not in ['.v', '.sv', '.vh', '.svh']:
                continue
            try:
                with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                    content = f.read()
                self.documents.append({
                    'id': len(self.documents),
                    'file': file_path.name,
                    'path': str(file_path),
                    'content': content,
                    'tokens': self._tokenize(content)
                })
            except:
                pass

        self._build_index()

        if self.documents:
            self.cache_dir.mkdir(exist_ok=True)
            with open(cache_path, 'wb') as f:
                pickle.dump({
                    'documents': self.documents,
                    'vocabulary': self.vocabulary,
                    'idf_scores': self.idf_scores,
                    'tfidf_vectors': self.tfidf_vectors,
                }, f)
            print(f"[Cache] Saved TB index to {cache_path}")

    def _tokenize(self, text: str) -> List[str]:
        return re.findall(r'\b[a-z_][a-z0-9_]*\b', text.lower())

    def _build_index(self):
        self.vocabulary = set()
        doc_freq = Counter()
        for doc in self.documents:
            unique_tokens = set(doc['tokens'])
            self.vocabulary.update(unique_tokens)
            for token in unique_tokens:
                doc_freq[token] += 1

        n_docs = len(self.documents)
        self.idf_scores = {token: math.log((n_docs + 1) / (freq + 1)) + 1 for token, freq in doc_freq.items()}

        self.tfidf_vectors = {}
        for doc in self.documents:
            self.tfidf_vectors[doc['id']] = self._compute_tfidf(doc['tokens'])

    def _compute_tfidf(self, tokens: List[str]) -> Dict[str, float]:
        tf = Counter(tokens)
        total = len(tokens)
        return {token: (count / total if total > 0 else 0) * self.idf_scores.get(token, 0) for token, count in tf.items()}

    def retrieve(self, query: str, top_k: int = 3) -> List[Dict]:
        if not self.documents:
            return []

        query_tokens = self._tokenize(query)
        query_vector = self._compute_tfidf(query_tokens)

        scores = [(doc_id, self._cosine_similarity(query_vector, doc_vector)) for doc_id, doc_vector in self.tfidf_vectors.items()]
        scores.sort(key=lambda x: x[1], reverse=True)

        results = []
        for doc_id, score in scores[:top_k]:
            doc = self.documents[doc_id]
            results.append({
                'file': doc['file'],
                'content': doc['content'],
                'score': round(score, 4)
            })
        return results

    def _cosine_similarity(self, vec1: Dict, vec2: Dict) -> float:
        all_tokens = set(vec1.keys()) | set(vec2.keys())
        dot_product = sum(vec1.get(t, 0) * vec2.get(t, 0) for t in all_tokens)
        norm1 = math.sqrt(sum(v ** 2 for v in vec1.values()))
        norm2 = math.sqrt(sum(v ** 2 for v in vec2.values()))
        if norm1 == 0 or norm2 == 0:
            return 0.0
        return dot_product / (norm1 * norm2)


class TestPlanGenerator:
    """测试计划生成器"""

    def __init__(self, llm: 'LLMGenerator'):
        self.llm = llm

    def generate(self, interface_prompt: str, tb_examples: List[Dict]) -> Dict:
        if not interface_prompt:
            return {"error": "Failed to extract interface"}

        prompt = self._build_prompt(interface_prompt, tb_examples)
        response = self.llm._call_api(
            system="You are a verification engineer. Generate a detailed test plan in JSON format. Output JSON only, no explanations.",
            user=prompt
        )
        return self._parse_response(response)

    def _build_prompt(self, interface_prompt: str, tb_examples: List[Dict]) -> str:
        examples_text = ""
        for i, ex in enumerate(tb_examples[:2], 1):
            examples_text += f"\n### Example {i}: {ex.get('file', 'unknown')}\n"
            examples_text += "```verilog\n"
            examples_text += ex.get('content', '')[:1500]
            examples_text += "\n```\n"

        prompt = f"""Given the following RTL interface:

{interface_prompt}

Reference testbench examples:
{examples_text}

Generate a comprehensive test plan in JSON format with the following structure:
{{
  "module_name": "module_name_from_interface",
  "test_cases": [
    {{
      "name": "test_<feature>",
      "type": "functional|edge|stress|random",
      "description": "brief description of the test",
      "stimulus": {{
        "inputs": [{{"signal": "a", "value": "8'h05", "time": "t=100"}}]
      }},
      "expected": {{
        "outputs": [{{"signal": "result", "value": "8'h08", "time": "t=150"}}]
      }},
      "coverage_points": ["point1", "point2"]
    }}
  ],
  "clock_strategy": "internal|external",
  "reset_strategy": "async_low|async_high|sync_low|sync_high"
}}

Output JSON only, no extra text:"""
        return prompt

    def _parse_response(self, response: str) -> Dict:
        json_pattern = r'\{[\s\S]*\}'
        match = re.search(json_pattern, response)
        if match:
            try:
                return json.loads(match.group())
            except json.JSONDecodeError as e:
                return {"error": f"JSON parse error: {e}", "raw": response}
        return {"error": "No JSON found", "raw": response}


class TBGenerator:
    """Testbench生成系统 - 只生成TB，不检索RTL"""

    def __init__(self, dataset_dir: str = "database", provider: str = "minimax", cache_dir: str = "cache"):
        print("[TBGen v4.5] Initializing...")
        self.dataset_dir = dataset_dir
        self.cache_dir = cache_dir
        self.tb_rag = TestbenchRAG(dataset_dir, cache_dir)
        try:
            self.llm = LLMGenerator(provider)
            print("[TBGen v4.5] LLM ready")
        except Exception as e:
            print(f"[TBGen v4.5] LLM error: {e}")
            self.llm = None

        if self.llm:
            self.testplan_gen = TestPlanGenerator(self.llm)
        else:
            self.testplan_gen = None

        print("[TBGen v4.5] Ready")


def generate_tb(
    agent: TBGenerator,
    requirement: str,
    interface_prompt: str = "",
    output_dir: str = "output",
    log_dir: str = "logs"
) -> Dict:
    """
    生成Testbench
    用户提供:
    - requirement: 模块功能描述
    - interface_prompt: 接口定义（可选，由外部系统提供）
    - output_dir: 输出文件夹
    - log_dir: 日志文件夹
    """
    print(f"\n{'='*60}")
    print(f"TB-Only Mode: Generate Testbench")
    print(f"{'='*60}")
    print(f"[Input] Requirement: {requirement}")

    # 检查interface是否为空
    if not interface_prompt:
        print("\n[Warning] No interface provided, will generate TB without interface info")
        ports = {'module_name': None, 'inputs': [], 'outputs': [], 'parameters': []}
    else:
        ports = InterfaceExtractor.extract_ports(interface_prompt)
        print(f"  Module: {ports['module_name']}")
        print(f"  Inputs: {len(ports['inputs'])}, Outputs: {len(ports['outputs'])}")
        print(f"\n  Interface:\n{interface_prompt}")

    # Step 1: RAG检索相关TB作为参考
    print("\n[1/3] RAG retrieving similar TBs...")
    query = f"testbench for {ports['module_name']} {requirement}"
    tb_refs = agent.tb_rag.retrieve(query, top_k=3)
    print(f"  TB refs: {len(tb_refs)}")
    for r in tb_refs:
        print(f"    - {r['file']} (score: {r['score']})")

    # Step 2: 生成测试计划
    test_plan = {}
    if agent.testplan_gen and tb_refs:
        print("\n[2/3] Generating Test Plan...")
        test_plan = agent.testplan_gen.generate(interface_prompt, tb_refs)
        if test_plan.get('error'):
            print(f"  Warning: {test_plan['error']}")
        else:
            tc_count = len(test_plan.get('test_cases', []))
            print(f"  Test Plan: {tc_count} test cases")
            print(f"  Clock: {test_plan.get('clock_strategy', 'N/A')}, Reset: {test_plan.get('reset_strategy', 'N/A')}")

    # Step 3: 调用LLM生成TB
    print("\n[3/3] LLM generating Testbench...")
    gen_tb = ""

    # 构建LLM prompt
    if interface_prompt:
        tb_requirement = f"""Generate a comprehensive Testbench for the following module:

Module Description: {requirement}

Required Interface:
{interface_prompt}

Please generate a complete, synthesizable Verilog testbench that:
1. Instantiates the DUT with the correct interface
2. Generates appropriate clock and reset signals
3. Includes comprehensive test cases covering:
   - Basic functional tests
   - Edge cases
   - Typical usage scenarios
4. Displays results clearly"""
    else:
        tb_requirement = f"""Generate a comprehensive Testbench for a module with the following description:

{requirement}

Please generate a complete Verilog testbench that:
1. Creates a reasonable DUT interface based on the module description
2. Generates appropriate clock and reset signals
3. Includes comprehensive test cases covering:
   - Basic functional tests
   - Edge cases
   - Typical usage scenarios
4. Displays results clearly"""

    if agent.llm:
        print("  Calling LLM...")
        # 无论是否有interface都调用LLM
        llm_interface = interface_prompt if interface_prompt else "Module interface not specified"
        gen_tb = agent.llm.generate_testbench(tb_requirement, llm_interface)
        print(f"  ✓ TB: {len(gen_tb)} chars")
    else:
        print("  [Error] LLM not available")

    # 构建结果
    result = {
        'mode': 'tb_only',
        'requirement': requirement,
        'interface_prompt': interface_prompt,
        'module_name': ports['module_name'],
        'ports': ports,
        'tb_refs': [r['file'] for r in tb_refs],
        'test_plan': test_plan,
        'generated_tb': gen_tb,
        'timestamp': datetime.now().isoformat()
    }

    # 创建输出和日志目录
    Path(output_dir).mkdir(exist_ok=True)
    Path(log_dir).mkdir(exist_ok=True)
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')

    # 保存JSON结果
    with open(f"{output_dir}/tb_result_{ts}.json", 'w') as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    # 保存日志
    log_content = f"""# TB Generation Log - {ts}
# Requirement: {requirement}
# Module: {ports['module_name']}
# Interface provided: {'Yes' if interface_prompt else 'No'}
# TB refs found: {len(tb_refs)}

## Process Log
1. Interface check: {'OK' if interface_prompt else 'Warning: No interface provided'}
2. RAG retrieval: Found {len(tb_refs)} similar TBs
3. Test plan generation: {'OK' if test_plan and not test_plan.get('error') else 'Skipped or Failed'}
4. LLM generation: {'OK' if gen_tb and not gen_tb.startswith('// LLM') else 'Failed'}

## Generated Testbench
```
{gen_tb}
```
"""
    with open(f"{log_dir}/tb_log_{ts}.txt", 'w') as f:
        f.write(log_content)
    print(f"  Log saved: {log_dir}/tb_log_{ts}.txt")

    # 保存生成的TB文件
    if gen_tb and not gen_tb.startswith("// LLM"):
        tb_filename = f"tb_{ports['module_name']}_{ts}.v" if ports['module_name'] else f"tb_{ts}.v"
        with open(f"{output_dir}/{tb_filename}", 'w') as f:
            f.write(gen_tb)
        print(f"  TB saved: {output_dir}/{tb_filename}")

    # 打印生成的TB预览
    if gen_tb and not gen_tb.startswith("// LLM"):
        print("\n" + "="*40)
        print("Generated Testbench Preview:")
        print("="*40)
        print(gen_tb[:1500] + "..." if len(gen_tb) > 1500 else gen_tb)

    return result


def interactive_mode(agent: TBGenerator, output_dir: str = "output", log_dir: str = "logs"):
    print("\n" + "="*60)
    print("Interactive Mode - Enter 'quit' to exit")
    print("Enter requirement first, then optionally enter interface")
    print(f"Output dir: {output_dir}, Log dir: {log_dir}")
    print("="*60)
    while True:
        print("\n" + "-"*40)
        requirement = input("Requirement: ").strip()
        if requirement.lower() in ['quit', 'exit', 'q']:
            break
        if not requirement:
            continue

        interface_prompt = input("Interface (press Enter to skip): ").strip()
        if not interface_prompt:
            print("[Warning] No interface provided, will generate TB without interface info")

        generate_tb(agent, requirement, interface_prompt, output_dir, log_dir)


def main():
    parser = argparse.ArgumentParser(description='DeepV TB Generator v4.5 (No RTL RAG)')
    parser.add_argument('--requirement', '-r', default='', help='Module description/requirement')
    parser.add_argument('--interface', '-i', default='', help='Interface definition (Verilog module interface)')
    parser.add_argument('--file', '-f', type=str, help='RTL file path to extract interface from')
    parser.add_argument('--dataset', default='database')
    parser.add_argument('--provider', default='minimax')
    parser.add_argument('--cache-dir', default='cache')
    parser.add_argument('--no-cache', action='store_true')
    parser.add_argument('--output-dir', default='output', help='Output directory for generated TB files')
    parser.add_argument('--log-dir', default='logs', help='Log directory')
    parser.add_argument('--interactive', '-it', action='store_true', help='Interactive mode')
    args = parser.parse_args()

    print("=" * 60)
    print("DeepV TB Generator v4.5 (No RTL RAG)")
    print(f"Output: {args.output_dir}, Logs: {args.log_dir}")
    print("=" * 60)

    # 创建输出和日志目录
    Path(args.output_dir).mkdir(exist_ok=True)
    Path(args.log_dir).mkdir(exist_ok=True)

    agent = TBGenerator(args.dataset, args.provider, args.cache_dir)

    if args.interactive:
        interactive_mode(agent, args.output_dir, args.log_dir)
        return

    # 检查参数 - requirement是必须的，interface可选
    if not args.requirement:
        if args.file:
            # 从文件读取requirement
            try:
                with open(args.file, 'r') as f:
                    rtl_content = f.read()
                ports = InterfaceExtractor.extract_ports(rtl_content)
                args.requirement = f"Module {ports['module_name']}"
                args.interface = InterfaceExtractor.generate_interface_prompt(rtl_content)
            except Exception as e:
                print(f"Error reading file: {e}")
                return
        else:
            print("Error: --requirement is required")
            print("Example: python deepv-rag-v4.5-tb.py -r '32-bit ALU'")
            print("        python deepv-rag-v4.5-tb.py -r '32-bit ALU' -i 'Module: alu_32\\n  input [31:0] a;\\n  input [31:0] b;\\n  output [31:0] result;'")
            return

    # 如果指定了文件但没有interface，从文件读取interface
    if args.file and not args.interface:
        try:
            with open(args.file, 'r') as f:
                rtl_content = f.read()
            args.interface = InterfaceExtractor.generate_interface_prompt(rtl_content)
        except Exception as e:
            print(f"Warning: Could not read interface from file: {e}")

    generate_tb(agent, args.requirement, args.interface, args.output_dir, args.log_dir)


if __name__ == "__main__":
    main()
