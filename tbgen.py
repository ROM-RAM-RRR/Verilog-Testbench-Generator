#!/usr/bin/env python3
"""TBGen v1.0 - Testbench Generator from Description"""

import os, re, json, math, argparse, pickle
from pathlib import Path
from typing import List, Dict
from collections import Counter
from datetime import datetime


class InterfaceExtractor:
    """从Verilog代码提取接口信息"""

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
            if direction == 'input':
                result['inputs'].append(port_info)
            elif direction == 'output':
                result['outputs'].append(port_info)
            elif direction == 'inout':
                result['inouts'].append(port_info)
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
    """LLM调用封装"""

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


class VerilogRAG:
    """Verilog RAG检索系统"""

    def __init__(self, dataset_dir: str, is_tb: bool = False, cache_dir: str = "cache"):
        self.dataset_dir = Path(dataset_dir)
        self.is_tb = is_tb
        self.cache_dir = Path(cache_dir)
        self.documents = []
        self.vocabulary = set()
        self.idf_scores = {}
        self.tfidf_vectors = {}

    def _get_cache_path(self) -> Path:
        suffix = "tb" if self.is_tb else "rtl"
        return self.cache_dir / f"rag_{suffix}.pkl"

    def save_cache(self):
        self.cache_dir.mkdir(exist_ok=True)
        cache_path = self._get_cache_path()
        cache_data = {
            'documents': self.documents,
            'vocabulary': self.vocabulary,
            'idf_scores': self.idf_scores,
            'tfidf_vectors': self.tfidf_vectors,
            'timestamp': datetime.now().isoformat()
        }
        with open(cache_path, 'wb') as f:
            pickle.dump(cache_data, f)
        print(f"[Cache] Saved to {cache_path}")

    def load_cache(self) -> bool:
        cache_path = self._get_cache_path()
        if not cache_path.exists():
            return False
        try:
            with open(cache_path, 'rb') as f:
                cache_data = pickle.load(f)
            self.documents = cache_data['documents']
            self.vocabulary = cache_data['vocabulary']
            self.idf_scores = cache_data['idf_scores']
            self.tfidf_vectors = cache_data['tfidf_vectors']
            print(f"[Cache] Loaded {len(self.documents)} docs from cache ({cache_path.name})")
            return True
        except Exception as e:
            print(f"[Cache] Load failed: {e}")
            return False

    def load_documents(self, use_cache: bool = True) -> int:
        if use_cache and self.load_cache():
            return len(self.documents)

        self.documents = []
        subdir = "testbench" if self.is_tb else "rtl"
        raw_dir = self.dataset_dir / subdir / "raw"
        if not raw_dir.exists():
            return 0

        tb_keywords = ['_tb', 'tb_', 'test_', '_test', 'testbench']

        for file_path in raw_dir.iterdir():
            if not file_path.is_file():
                continue
            is_tb_file = any(kw in file_path.name.lower() for kw in tb_keywords)
            if self.is_tb and not is_tb_file:
                continue
            if not self.is_tb and is_tb_file:
                continue
            if not file_path.suffix in ['.v', '.sv', '.vh', '.svh']:
                continue

            try:
                with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                    content = f.read()

                if not self.is_tb:
                    module_match = re.search(r'\bmodule\s+(\w+)', content)
                    if not module_match:
                        continue
                    module_name = module_match.group(1)
                else:
                    module_name = None

                self.documents.append({
                    'id': len(self.documents),
                    'file': file_path.name,
                    'path': str(file_path),
                    'content': content,
                    'module_name': module_name,
                    'tokens': self._tokenize(content)
                })
            except:
                pass

        self._build_index()
        if self.documents:
            self.save_cache()

        return len(self.documents)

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
            self.load_documents()

        query_tokens = self._tokenize(query)
        query_vector = self._compute_tfidf(query_tokens)

        scores = [(doc_id, self._cosine_similarity(query_vector, doc_vector)) for doc_id, doc_vector in self.tfidf_vectors.items()]
        scores.sort(key=lambda x: x[1], reverse=True)

        results = []
        for doc_id, score in scores[:top_k]:
            doc = self.documents[doc_id]
            results.append({
                'file': doc['file'],
                'module_name': doc['module_name'],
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


class TestbenchRAG:
    """专用于Testbench检索的RAG系统 - 双通道检索"""

    def __init__(self, base_rag: 'VerilogRAG'):
        self.base_rag = base_rag
        self._ensure_loaded()

    def _ensure_loaded(self):
        if not self.base_rag.documents:
            self.base_rag.load_documents()

    def retrieve_by_interface(self, ports: Dict, top_k: int = 3) -> List[Dict]:
        """基于接口结构的检索"""
        target_in = len(ports.get('inputs', []))
        target_out = len(ports.get('outputs', []))

        results = []
        for doc in self.base_rag.documents:
            dut_match = re.search(r'(\w+)\s+u_\w+\s*\([^)]+\)', doc['content'])
            if not dut_match:
                continue
            score = 1.0 / (1 + abs(target_in - 2) + abs(target_out - 1))
            results.append({
                'file': doc['file'],
                'content': doc['content'],
                'score': score,
                'dut_module': dut_match.group(1)
            })

        results.sort(key=lambda x: x['score'], reverse=True)
        return results[:top_k]

    def _fusion_ranking(self, semantic_results: List[Dict], structural_results: List[Dict], k: int = 60) -> List[Dict]:
        doc_scores = {}
        for rank, doc in enumerate(semantic_results, 1):
            key = doc['file']
            score = 1.0 / (k + rank)
            doc_scores[key] = doc_scores.get(key, 0) + score
            doc['fusion_source'] = 'semantic'

        for rank, doc in enumerate(structural_results, 1):
            key = doc['file']
            score = 1.0 / (k + rank)
            doc_scores[key] = doc_scores.get(key, 0) + score
            doc['fusion_source'] = 'structural'

        merged = {}
        for doc in semantic_results + structural_results:
            key = doc['file']
            if key not in merged:
                merged[key] = doc
                merged[key]['fusion_score'] = doc_scores.get(key, 0)

        sorted_results = sorted(merged.values(), key=lambda x: x.get('fusion_score', 0), reverse=True)
        for doc in sorted_results:
            doc.pop('fusion_source', None)
        return sorted_results

    def retrieve(self, rtl_content: str, requirement: str, top_k: int = 3) -> List[Dict]:
        # 通道1：语义检索
        semantic_results = self.base_rag.retrieve(requirement, top_k=top_k * 2)
        # 通道2：接口结构检索
        ports = InterfaceExtractor.extract_ports(rtl_content)
        structural_results = self.retrieve_by_interface(ports, top_k=top_k * 2)
        # 融合排序
        fused_results = self._fusion_ranking(semantic_results, structural_results)
        return fused_results[:top_k]


class TestPlanGenerator:
    """测试计划生成器"""

    def __init__(self, llm: 'LLMGenerator'):
        self.llm = llm

    def generate(self, rtl_content: str, tb_examples: List[Dict]) -> Dict:
        ports = InterfaceExtractor.extract_ports(rtl_content)
        interface_prompt = InterfaceExtractor.generate_interface_prompt(rtl_content)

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
    """Testbench生成器主类"""

    def __init__(self, dataset_dir: str, provider: str = "minimax", cache_dir: str = "cache"):
        print("[TBGen v1.0] Initializing...")
        self.rtl_rag = VerilogRAG(dataset_dir, is_tb=False, cache_dir=cache_dir)
        self.tb_rag = VerilogRAG(dataset_dir, is_tb=True, cache_dir=cache_dir)
        rtl_count = self.rtl_rag.load_documents()
        tb_count = self.tb_rag.load_documents()
        print(f"[TBGen v1.0] RTL: {rtl_count}, TB: {tb_count}")

        try:
            self.llm = LLMGenerator(provider)
            print("[TBGen v1.0] LLM ready")
        except Exception as e:
            print(f"[TBGen v1.0] LLM error: {e}")
            self.llm = None

        self.testbench_rag = TestbenchRAG(self.tb_rag)
        if self.llm:
            self.testplan_gen = TestPlanGenerator(self.llm)
        else:
            self.testplan_gen = None

        print("[TBGen v1.0] Ready")

    def generate(self, requirement: str, output_dir: str = "output") -> Dict:
        """
        根据功能描述生成Testbench

        Args:
            requirement: 模块功能描述，如 "32-bit ALU with add/sub/mul"
            output_dir: 输出目录

        Returns:
            生成结果字典
        """
        print(f"\n{'='*60}")
        print(f"TB Generation: {requirement}")
        print(f"{'='*60}")

        # Step 1: 通过RAG检索相似RTL，获取接口定义
        print("\n[1/4] RAG retrieving similar RTL for interface...")
        rtl_refs = self.rtl_rag.retrieve(requirement, top_k=3)

        if not rtl_refs:
            return {"error": "No similar RTL found in database"}

        print(f"  Found {len(rtl_refs)} similar RTL files:")
        for r in rtl_refs:
            print(f"    - {r['file']} (score: {r['score']})")

        # 使用检索到的RTL提取接口
        rtl_content = rtl_refs[0]['content']
        interface_prompt = InterfaceExtractor.generate_interface_prompt(rtl_content)
        ports = InterfaceExtractor.extract_ports(rtl_content)

        if not interface_prompt:
            return {"error": "Failed to extract interface from retrieved RTL"}

        print(f"\n  -> Using interface from: {rtl_refs[0]['file']}")
        print(f"  Module: {ports['module_name']}")
        print(f"  Inputs: {len(ports['inputs'])}, Outputs: {len(ports['outputs'])}")
        print(f"\n  Interface:\n{interface_prompt}")

        # Step 2: RAG检索相关TB作为参考
        print("\n[2/4] RAG retrieving similar TBs...")
        tb_refs = self.tb_rag.retrieve(f"testbench for {ports['module_name']} {requirement}", top_k=3)
        print(f"  Found {len(tb_refs)} similar TB files:")
        for r in tb_refs:
            print(f"    - {r['file']} (score: {r['score']})")

        # 双通道TB检索
        tb_refs_fused = []
        try:
            tb_refs_fused = self.testbench_rag.retrieve(rtl_content, requirement, top_k=3)
            print(f"  Fused TB refs: {len(tb_refs_fused)}")
        except Exception as e:
            print(f"  Note: Dual-channel retrieval skipped ({e})")

        # Step 3: 生成测试计划
        test_plan = {}
        if self.testplan_gen and tb_refs_fused:
            print("\n[3/4] Generating Test Plan...")
            test_plan = self.testplan_gen.generate(rtl_content, tb_refs_fused)
            if test_plan.get('error'):
                print(f"  Warning: {test_plan['error']}")
            else:
                tc_count = len(test_plan.get('test_cases', []))
                print(f"  Test Plan: {tc_count} test cases")
                print(f"  Clock: {test_plan.get('clock_strategy', 'N/A')}, Reset: {test_plan.get('reset_strategy', 'N/A')}")

        # Step 4: 调用LLM生成TB
        print("\n[4/4] LLM generating Testbench...")
        gen_tb = ""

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

        if self.llm and interface_prompt:
            print("  Calling LLM...")
            gen_tb = self.llm.generate_testbench(tb_requirement, interface_prompt)
            print(f"  ✓ TB: {len(gen_tb)} chars")

        # 构建结果
        result = {
            'requirement': requirement,
            'rtl_source_ref': rtl_refs[0]['file'],
            'interface_prompt': interface_prompt,
            'module_name': ports['module_name'],
            'ports': ports,
            'tb_refs': [r['file'] for r in tb_refs],
            'tb_refs_fused': [{'file': r['file'], 'score': r.get('fusion_score', r.get('score', 0))} for r in tb_refs_fused],
            'test_plan': test_plan,
            'generated_tb': gen_tb,
            'timestamp': datetime.now().isoformat()
        }

        # 保存结果
        Path(output_dir).mkdir(exist_ok=True)
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')

        with open(f"{output_dir}/result_{ts}.json", 'w') as f:
            json.dump(result, f, indent=2, ensure_ascii=False)

        if gen_tb and not gen_tb.startswith("// LLM"):
            tb_filename = f"tb_{ports['module_name']}_{ts}.v" if ports['module_name'] else f"tb_{ts}.v"
            with open(f"{output_dir}/{tb_filename}", 'w') as f:
                f.write(gen_tb)
            print(f"\n  Saved: {output_dir}/{tb_filename}")

        # 打印生成的TB预览
        if gen_tb and not gen_tb.startswith("// LLM"):
            print("\n" + "="*40)
            print("Generated Testbench Preview:")
            print("="*40)
            print(gen_tb[:1500] + "..." if len(gen_tb) > 1500 else gen_tb)

        return result


def interactive_mode(tbgen: TBGenerator):
    print("\n" + "="*60)
    print("TBGen Interactive Mode - Enter 'quit' to exit")
    print("="*60)
    while True:
        req = input("\nModule description: ").strip()
        if req.lower() in ['quit', 'exit', 'q']:
            break
        if req:
            tbgen.generate(req)


def main():
    parser = argparse.ArgumentParser(description='TBGen v1.0 - Testbench Generator')
    parser.add_argument('--requirement', '-r', default='32-bit ALU', help='Module description/requirement')
    parser.add_argument('--dataset', default='database', help='Database directory')
    parser.add_argument('--provider', default='minimax', help='LLM provider')
    parser.add_argument('--cache-dir', default='cache', help='Cache directory')
    parser.add_argument('--no-cache', action='store_true', help='Disable cache and rebuild index')
    parser.add_argument('--output-dir', default='output', help='Output directory')
    args = parser.parse_args()

    print("=" * 60)
    print("TBGen v1.0 - Testbench Generator")
    print("=" * 60)

    tbgen = TBGenerator(args.dataset, args.provider, args.cache_dir)

    if args.no_cache:
        print("[Cache] Rebuilding index (no-cache mode)...")
        tbgen.rtl_rag.load_documents(use_cache=False)
        tbgen.tb_rag.load_documents(use_cache=False)

    tbgen.generate(args.requirement, args.output_dir)

    print("\n" + "="*60)
    print("Tip: Run with --requirement '-r \"description\"' or use interactive mode")
    print("="*60)


if __name__ == "__main__":
    main()
