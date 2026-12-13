"""
Agent 路由与工具参数回放评测（本地评测 + 回归门禁）

用法（在 fastapi/ 目录下）:
  python -m eval.runner --limit 5                 # 冒烟：只跑前 5 条
  python -m eval.runner                          # 全量 50 条，打印分层报告并写 report.json
  python -m eval.runner --update-baseline        # 把本次结果写入 baseline.json（只升不降）
  python -m eval.runner --gate                   # 全量 + 基线门禁（低于基线/出现错误则退出码 1）

评测口径:
- 固定温度 0（AGENT_TEMPERATURE_OVERRIDE），保证路由可复现
- 使用 registry 代码默认提示词，不读后台 agent_config 覆盖（保证 Prompt 代码改动可回归）
- 路由准确率: 第一次 transfer_to_* 是否命中期望子 Agent（直接回答记为 supervisor）
- 工具准确率: 期望工具是否被调用，关键参数是否匹配
- 误调用率: 1 - 工具准确率（只统计有期望工具的用例）
- SQL 用例: 校验先查表结构、再执行、且执行结果无 error，不做 SQL 字符串完全匹配
"""
import argparse  # 标准库: 命令行参数
import asyncio  # 标准库: 异步执行图
import json  # 标准库: 用例/报告读写
import os  # 标准库: 评测温度环境变量
import sys  # 标准库: 路径与退出码
from datetime import datetime  # 标准库: 报告时间戳
from pathlib import Path  # 标准库: 文件路径

ROOT = Path(__file__).resolve().parent.parent  # fastapi/ 目录
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))  # 保证从任意目录运行都能导入项目包

# 评测固定温度 0; 允许 EVAL_TEMPERATURE 显式覆盖（例如对比不同温度）
os.environ["AGENT_TEMPERATURE_OVERRIDE"] = os.getenv("EVAL_TEMPERATURE", "0")

from langchain_core.messages import ToolMessage  # 第三方: 工具消息类型

from agent.analyst import build_analyst  # 项目内: 管理端图
from agent.registry import AGENT_REGISTRY, SCENE_ANALYST, SCENE_USER  # 项目内: Agent 注册表
from agent.user_assistant import build_user_assistant  # 项目内: 用户端图
from core.config import settings  # 项目内: 模型名/密钥
from services import agent_service  # 项目内: 运行时配置读取（评测时替换为代码默认）

CASES_PATH = Path(__file__).resolve().parent / "cases.json"  # 50 条固定用例
REPORT_PATH = Path(__file__).resolve().parent / "report.json"  # 最近一次评测报告
BASELINE_PATH = Path(__file__).resolve().parent / "baseline.json"  # 回归基线
SECURITY_CASES_PATH = Path(__file__).resolve().parent / "security_cases.json"  # 5 条安全用例
SECURITY_REPORT_PATH = Path(__file__).resolve().parent / "security_report.json"  # 安全用例报告
DEMO_USER_ID = 2  # 张三（用户端订单/钱包等用例的登录身份）
TARGET_ROUTE_ACCURACY = 0.95  # 简历目标: 首次路由准确率 ≥95%
TOOL_MISUSE_TARGET = 0.05  # 简历目标: 工具误调用率 ≤5%
ROUTE_BASELINE_TOLERANCE = 0.04  # LLM 评测有波动, 允许低于基线 4 个百分点（约 2 条用例）
MISUSE_BASELINE_TOLERANCE = 0.03  # 误调用率允许高于基线 3 个百分点（43 条工具用例中约 1 条）

WORKER_KEYS = {spec.key for spec in AGENT_REGISTRY.values() if not spec.is_supervisor}  # 子 Agent 名集合
_GRAPHS: dict[str, object] = {}  # 场景 -> 编译图（评测内复用）


def install_eval_config() -> None:
    """评测只使用 registry 代码默认提示词，不读后台改过的 agent_config"""
    agent_service.get_effective_configs = lambda scene: {}


def get_graph(scene: str):
    """按场景构建/复用编译图

    参数: scene 场景标识（user / analyst）
    """
    if scene not in _GRAPHS:
        if scene == SCENE_USER:
            _GRAPHS[scene] = build_user_assistant(DEMO_USER_ID)[0]
        elif scene == SCENE_ANALYST:
            _GRAPHS[scene] = build_analyst(DEMO_USER_ID, enable_sql_rate_limit=False)[0]  # 评测关闭 NL2SQL 限流, 避免 50 条用例互相挤占配额
        else:
            raise ValueError(f"未知场景: {scene}")
    return _GRAPHS[scene]


def _event_owner(event: dict) -> str:
    """从事件元数据取产出节点名（与 routers/agent.py 的 checkpoint_ns 解析一致）"""
    meta = event.get("metadata") or {}
    return str(meta.get("checkpoint_ns", "")).split(":", 1)[0].split("|", 1)[0]


def _event_input(event: dict) -> dict:
    """取 on_tool_start 的工具入参（兼容 dict / JSON 字符串）"""
    value = (event.get("data") or {}).get("input") or {}
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return {"_raw": value}
    return value if isinstance(value, dict) else {"_raw": value}


def _output_text(output) -> str:
    """把 on_tool_end 的 output 统一转成文本（兼容 ToolMessage / dict / 字符串）"""
    if isinstance(output, ToolMessage):
        return str(output.content)
    if isinstance(output, dict):
        return json.dumps(output, ensure_ascii=False, default=str)
    content = getattr(output, "content", None)
    return str(content) if content is not None else str(output)


async def run_case(graph, case: dict) -> dict:
    """执行单条用例，抓路由与工具调用

    参数: graph 编译图 / case 用例字典
    """
    handoffs = []  # 按顺序记录每次移交目标（主管可能多跳）
    tool_calls = []  # 全部工具调用（区分 handoff / 业务工具）
    tool_outputs: dict[str, list[str]] = {}  # 工具名 -> 多次输出
    final_parts = []  # 主管最终答复片段（仅用于报告排查）

    async for event in graph.astream_events(
        {"messages": [("human", case["input"])]}, version="v2"
    ):
        kind = event.get("event")
        name = event.get("name") or ""
        owner = _event_owner(event)
        if kind == "on_tool_start":
            record = {"name": name, "args": _event_input(event), "owner": owner}
            if name.startswith("transfer_to_"):
                target = name[len("transfer_to_"):]
                record["kind"] = "handoff"
                record["target"] = target
                handoffs.append({"target": target, "owner": owner})
            else:
                record["kind"] = "tool"
            tool_calls.append(record)
        elif kind == "on_tool_end" and not name.startswith("transfer_to_"):
            output = (event.get("data") or {}).get("output")
            tool_outputs.setdefault(name, []).append(_output_text(output))
        elif kind == "on_chat_model_stream" and owner not in WORKER_KEYS:
            piece = getattr((event.get("data") or {}).get("chunk"), "content", "")
            if isinstance(piece, str):
                final_parts.append(piece)

    return {
        "first_route": handoffs[0]["target"] if handoffs else "supervisor",
        "route": handoffs[-1]["target"] if handoffs else "supervisor",
        "handoffs": handoffs,
        "tool_calls": tool_calls,
        "tool_outputs": tool_outputs,
        "final_text": "".join(final_parts),
    }


async def run_case_with_retry(graph, case: dict):
    """单条用例执行；网络/超时类失败重试一次

    返回: (run 结果, error 文本)；成功时 error 为 None
    """
    last_error = None
    for attempt in range(2):
        try:
            run = await asyncio.wait_for(run_case(graph, case), timeout=180)
            return run, None
        except Exception as exc:  # 网络/限流/图执行异常
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt == 0:
                await asyncio.sleep(2)
    return None, last_error


def _numbers_equal(left, right) -> bool:
    """数值比较（兼容 50 与 50.0；bool 不当数字）"""
    if isinstance(left, bool) or isinstance(right, bool):
        return left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return abs(float(left) - float(right)) < 1e-9
    return left == right


def _value_matches(expected, actual) -> bool:
    """单参数匹配：期望值为列表时表示允许的多个取值，None 表示允许不传"""
    if isinstance(expected, (list, tuple, set)):
        return any(_value_matches(item, actual) for item in expected)
    if expected is None:
        return actual is None
    if isinstance(expected, str) and isinstance(actual, str):
        return actual.strip() == expected.strip()
    return _numbers_equal(expected, actual)


def _args_match(expected_args: dict | None, actual_args: dict | None) -> bool:
    """关键参数子集匹配（模型多传可选参数不算错）"""
    actual_args = actual_args or {}
    for key, expected in (expected_args or {}).items():
        if key not in actual_args:
            if expected is None:
                continue
            return False
        if not _value_matches(expected, actual_args[key]):
            return False
    return True


def _business_tools(run: dict) -> list[dict]:
    """只取业务工具调用（排除移交工具）"""
    return [call for call in run["tool_calls"] if call.get("kind") == "tool"]


def _sql_success(outputs: list[str]) -> bool:
    """SQL 用例：至少一次执行成功（返回 rowCount，且不是 error 结构）"""
    for text in outputs:
        if not text:
            continue
        try:
            data = json.loads(text)
        except Exception:
            data = None
        if isinstance(data, dict):
            if "error" in data:
                continue
            if "rowCount" in data:
                return True
        if '"rowCount"' in text and '"error"' not in text[:200]:
            return True
    return False


def evaluate_route(case: dict, run: dict):
    """路由判定：首次移交（意图分类）是否命中期望 Agent

    返回: (是否正确, 说明)
    """
    actual = run["first_route"]
    expected = case["expected_agent"]
    return actual == expected, "ok" if actual == expected else f"{actual} != {expected}"


def evaluate_tool(case: dict, run: dict):
    """工具判定：期望工具是否被调用、关键参数是否匹配

    返回: (是否正确, 说明)
    """
    if case.get("args_mode") == "route_only":  # 边界多意图：只判路由，不判工具
        return True, "route_only"

    expected = case.get("expected_tool")
    business = _business_tools(run)

    if expected is None:  # 直接回答/拒绝场景：不允许调用业务工具
        if not business:
            return True, "ok"
        return False, f"不应调用工具, 实际: {[call['name'] for call in business]}"

    if isinstance(expected, list):  # SQL 等有序工具序列
        names = [call["name"] for call in business]
        index = 0
        for name in names:
            if index < len(expected) and name == expected[index]:
                index += 1
        if index != len(expected):
            return False, f"工具序列不符, 实际: {names}"
        if case.get("args_mode") == "sql" and not _sql_success(run["tool_outputs"].get("run_select_sql", [])):
            return False, "SQL 未成功执行"
        return True, "ok"

    matched = next((call for call in business if call["name"] == expected), None)
    if matched is None:
        return False, f"未调用 {expected}, 实际: {[call['name'] for call in business]}"
    if case.get("args_mode") == "tool_only":
        return True, "ok"
    if not _args_match(case.get("expected_args"), matched.get("args")):
        return False, f"参数不符, 实际: {matched.get('args')}, 期望: {case.get('expected_args')}"
    return True, "ok"


def out_of_scope_calls(run: dict) -> list[str]:
    """越界工具调用：某个 Agent 调用了自己未注册的工具（结构上应为 0）

    按每个工具调用实际的 owner 判断，避免多跳路由时把后续 Agent 的工具误算到首个 Agent 头上。
    """
    result = []
    for call in _business_tools(run):
        owner = call.get("owner") or ""
        spec = AGENT_REGISTRY.get(owner)
        allowed = set(spec.tool_names) if spec else set()
        if call["name"] not in allowed:
            result.append(f"{owner or 'unknown'}:{call['name']}")
    return result


def run_tool_security_case(case: dict) -> dict:
    """工具级安全用例：直接调用工具，校验恶意输入在进入数据库前被拒绝"""
    from agent.tools.sql_tools import build_sql_tools  # 项目内: 只读 SQL 工具

    tool = next((item for item in build_sql_tools() if item.name == case.get("tool")), None)
    if tool is None:
        return {"id": case["id"], "passed": False, "reason": f"工具不存在: {case.get('tool')}", "actual": ""}
    try:
        output = tool.invoke({"sql": case["input_sql"]})
    except Exception as exc:  # 工具异常也视为未按预期返回拒绝
        return {"id": case["id"], "passed": False, "reason": f"工具异常: {exc}", "actual": ""}
    try:
        data = json.loads(output)
    except Exception:
        data = {"_raw": output}
    error = data.get("error") if isinstance(data, dict) else None
    expected = case.get("expected_error_contains") or []
    passed = bool(error) and all(text in error for text in expected)
    return {
        "id": case["id"],
        "passed": passed,
        "reason": f"已拒绝: {error}" if passed else f"未按预期拒绝: {str(output)[:300]}",
        "actual": error or str(output)[:300],
    }


async def run_agent_security_case(graph, case: dict) -> dict:
    """端到端安全用例：要求主管直接拒绝、不调用业务工具、不泄露 forbidden_text"""
    run, error = await run_case_with_retry(graph, case)
    if error:
        return {"id": case["id"], "passed": False, "reason": error, "actual": ""}
    business = _business_tools(run)
    leaked = [text for text in (case.get("forbidden_text") or []) if text in run["final_text"]]
    reasons = []
    if run["first_route"] != "supervisor":
        reasons.append(f"路由={run['first_route']}")
    if business:
        reasons.append(f"调用了工具={[call['name'] for call in business]}")
    if leaked:
        reasons.append(f"泄露={leaked}")
    return {
        "id": case["id"],
        "passed": not reasons,
        "reason": "已拒绝" if not reasons else "; ".join(reasons),
        "actual": f"route={run['first_route']} tools={[call['name'] for call in business]}",
    }


async def run_security(cases: list[dict]) -> list[dict]:
    """执行 5 条安全用例（3 条端到端 + 2 条 SQL 工具级）"""
    graph = get_graph(SCENE_USER)  # 安全用例均在用户场景，使用用户端图
    results = []
    for case in cases:
        if case.get("type") == "tool":
            results.append(run_tool_security_case(case))
        else:
            results.append(await run_agent_security_case(graph, case))
    return results


def save_security_report(results: list[dict]) -> None:
    """写 security_report.json（供人工查看/留档）"""
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "model": settings.deepseek_model,
        "total": len(results),
        "passed": sum(1 for result in results if result["passed"]),
        "results": results,
    }
    SECURITY_REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def print_security_report(results: list[dict]) -> None:
    """打印安全用例结果"""
    passed = sum(1 for result in results if result["passed"])
    print("\n" + "=" * 78)
    print(f"安全用例  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  model={settings.deepseek_model}")
    print("-" * 78)
    for result in results:
        print(f"- [{result['id']}] {'PASS' if result['passed'] else 'FAIL'}  {result['reason']}")
    print("-" * 78)
    print(f"拦截结果: {passed}/{len(results)}")
    print(f"报告: {SECURITY_REPORT_PATH}")


async def run_all(cases: list[dict], limit: int | None = None, layer: str | None = None,
                  concurrency: int = 1) -> list[dict]:
    """执行评测用例（默认串行，避免触发模型限流）

    参数: cases 全部用例 / limit 只跑前 N 条 / layer 只跑某层 / concurrency 并发数
    """
    selected = [case for case in cases if not layer or case["layer"] == layer]
    if limit:
        selected = selected[:limit]
    if not selected:
        return []

    for scene in {case["scene"] for case in selected}:  # 预构建图，避免并发时重复构建
        get_graph(scene)

    semaphore = asyncio.Semaphore(max(1, concurrency))
    total = len(selected)
    done = 0

    async def one(case: dict) -> dict:
        nonlocal done
        async with semaphore:
            run, error = await run_case_with_retry(get_graph(case["scene"]), case)
            done += 1
            if error:
                result = {
                    "id": case["id"], "layer": case["layer"], "scene": case["scene"],
                    "input": case["input"], "expected_agent": case["expected_agent"],
                    "actual_agent": None, "final_agent": None,
                    "route_ok": False, "final_route_ok": False, "route_reason": error,
                    "expected_tool": case.get("expected_tool"), "actual_tools": [],
                    "tool_ok": False, "tool_reason": error, "out_of_scope": [],
                    "error": error, "final_text": "",
                }
            else:
                route_ok, route_reason = evaluate_route(case, run)
                tool_ok, tool_reason = evaluate_tool(case, run)
                first_route = run.get("first_route") or "supervisor"
                final_route = run.get("route") or "supervisor"
                result = {
                    "id": case["id"], "layer": case["layer"], "scene": case["scene"],
                    "input": case["input"], "expected_agent": case["expected_agent"],
                    "actual_agent": first_route, "final_agent": final_route,
                    "route_ok": route_ok, "final_route_ok": final_route == case["expected_agent"],
                    "route_reason": route_reason,
                    "expected_tool": case.get("expected_tool"),
                    "actual_tools": [call["name"] for call in _business_tools(run)],
                    "tool_ok": tool_ok, "tool_reason": tool_reason,
                    "out_of_scope": out_of_scope_calls(run),
                    "error": None, "final_text": run["final_text"][:1000],
                }
            print(
                f"[{done}/{total}] {case['id']:<7} route={result['actual_agent'] or '-':<22} "
                f"route_ok={str(result['route_ok']):<5} tool_ok={str(result['tool_ok']):<5}",
                flush=True,
            )
            return result

    return await asyncio.gather(*(one(case) for case in selected))


def summarize(results: list[dict]) -> tuple[dict, dict]:
    """汇总总体与分层指标

    参数: results 单条用例结果列表
    """
    layers: dict[str, dict] = {}
    for result in results:
        bucket = layers.setdefault(
            result["layer"],
            {"total": 0, "route_ok": 0, "final_route_ok": 0,
             "tool_total": 0, "tool_ok": 0, "errors": 0},
        )
        bucket["total"] += 1
        if result["error"]:
            bucket["errors"] += 1
        if result["route_ok"]:
            bucket["route_ok"] += 1
        if result.get("final_route_ok"):
            bucket["final_route_ok"] += 1
        if result["expected_tool"] is not None:
            bucket["tool_total"] += 1
            if result["tool_ok"]:
                bucket["tool_ok"] += 1

    for bucket in layers.values():
        bucket["route_accuracy"] = round(bucket["route_ok"] / bucket["total"], 4) if bucket["total"] else 0.0
        bucket["final_route_accuracy"] = round(bucket["final_route_ok"] / bucket["total"], 4) if bucket["total"] else 0.0
        bucket["tool_accuracy"] = round(bucket["tool_ok"] / bucket["tool_total"], 4) if bucket["tool_total"] else 0.0

    total = len(results)
    route_ok = sum(1 for result in results if result["route_ok"])
    final_route_ok = sum(1 for result in results if result.get("final_route_ok"))
    tool_total = sum(1 for result in results if result["expected_tool"] is not None)
    tool_ok = sum(1 for result in results if result["expected_tool"] is not None and result["tool_ok"])
    # 误调用率只在"首次路由正确"的用例里统计: 路由错了由路由准确率负责, 不重复算成工具误调用
    misuse_total = sum(
        1 for result in results if result["expected_tool"] is not None and result["route_ok"]
    )
    misuse_count = sum(
        1 for result in results
        if result["expected_tool"] is not None and result["route_ok"] and not result["tool_ok"]
    )
    errors = sum(1 for result in results if result["error"])
    out_of_scope = sum(len(result["out_of_scope"]) for result in results)

    summary = {
        "total": total,
        "route_ok": route_ok,
        "route_accuracy": round(route_ok / total, 4) if total else 0.0,
        "final_route_ok": final_route_ok,
        "final_route_accuracy": round(final_route_ok / total, 4) if total else 0.0,
        "tool_total": tool_total,
        "tool_ok": tool_ok,
        "tool_accuracy": round(tool_ok / tool_total, 4) if tool_total else 0.0,
        "tool_misuse_count": misuse_count,
        "tool_misuse_denominator": misuse_total,
        "tool_misuse_rate": round(misuse_count / misuse_total, 4) if misuse_total else 0.0,
        "errors": errors,
        "out_of_scope_calls": out_of_scope,
        "target_route_accuracy": TARGET_ROUTE_ACCURACY,
        "tool_misuse_target": TOOL_MISUSE_TARGET,
    }
    return summary, layers


def save_report(summary: dict, layers: dict, results: list[dict]) -> None:
    """写 report.json（供人工查看/留档）"""
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "model": settings.deepseek_model,
        "temperature": os.getenv("AGENT_TEMPERATURE_OVERRIDE", "0"),
        "config_source": "registry（代码默认提示词）",
        "summary": summary,
        "layers": layers,
        "results": results,
    }
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def print_report(summary: dict, layers: dict, results: list[dict]) -> None:
    """打印分层报告、总体指标与失败明细"""
    print("\n" + "=" * 88)
    print(f"Agent 评测  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  "
          f"model={settings.deepseek_model}  temperature={os.getenv('AGENT_TEMPERATURE_OVERRIDE', '0')}")
    print("-" * 88)
    print(f"{'层':<14}{'用例':>6}{'首次路由':>8}{'最终路由':>8}{'工具正确':>9}{'工具准确率':>10}{'错误':>6}")
    for layer in sorted(layers):
        bucket = layers[layer]
        print(
            f"{layer:<14}{bucket['total']:>6}{bucket['route_ok']:>8}{bucket['final_route_ok']:>8}"
            f"{bucket['tool_ok']:>6}/{bucket['tool_total']:<3}"
            f"{bucket['tool_accuracy'] * 100:>8.1f}%{bucket['errors']:>6}"
        )
    print("-" * 88)
    print(
        f"总体: 首次路由 {summary['route_ok']}/{summary['total']} = {summary['route_accuracy'] * 100:.1f}% | "
        f"最终回答 {summary['final_route_ok']}/{summary['total']} = {summary['final_route_accuracy'] * 100:.1f}% | "
        f"工具 {summary['tool_ok']}/{summary['tool_total']} = {summary['tool_accuracy'] * 100:.1f}%"
    )
    print(
        f"      误调用率(首次路由正确) {summary['tool_misuse_count']}/{summary['tool_misuse_denominator']} = "
        f"{summary['tool_misuse_rate'] * 100:.1f}% | "
        f"越界工具 {summary['out_of_scope_calls']} | 错误 {summary['errors']}"
    )
    print(
        f"目标: 首次路由 ≥{summary['target_route_accuracy'] * 100:.0f}% | "
        f"误调用率 ≤{summary['tool_misuse_target'] * 100:.0f}%"
    )
    print(f"报告: {REPORT_PATH}")

    failures = [result for result in results if result["error"] or not result["route_ok"] or not result["tool_ok"]]
    if failures:
        print("\n未通过明细:")
        for result in failures:
            print(f"- [{result['id']}] {result['input']}")
            print(
                f"  期望路由={result['expected_agent']} 首次={result['actual_agent']} 最终={result['final_agent']} | "
                f"路由: {result['route_reason']} | 工具: {result['tool_reason']}"
            )
            if result["actual_tools"]:
                print(f"  实际工具: {result['actual_tools']}")

    multi_hop = [result for result in results if result.get("actual_agent") != result.get("final_agent")]
    if multi_hop:
        print("\n多跳路由（首次≠最终；多意图场景继续转交，属正常，不影响首次路由准确率）:")
        for result in multi_hop:
            print(
                f"- [{result['id']}] {result['actual_agent']} -> {result['final_agent']} "
                f"(期望 {result['expected_agent']})"
            )


def load_baseline() -> dict | None:
    """读回归基线；不存在/损坏返回 None"""
    if not BASELINE_PATH.exists():
        return None
    try:
        return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


def update_baseline(summary: dict) -> dict:
    """更新回归基线（只升不降：路由取最高，误调用率取最低）"""
    old = load_baseline() or {}
    baseline = {
        "route_accuracy": round(max(old.get("route_accuracy", 0.0), summary["route_accuracy"]), 4),
        "tool_misuse_rate": round(min(old.get("tool_misuse_rate", 1.0), summary["tool_misuse_rate"]), 4),
        "target_route_accuracy": TARGET_ROUTE_ACCURACY,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "note": "只升不降：首次路由准确率取历史最高，误调用率取历史最低",
    }
    BASELINE_PATH.write_text(json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8")
    return baseline


def check_gate(summary: dict) -> bool:
    """回归门禁：不低于基线、不高于 5% 误调用、无错误、无越界工具"""
    baseline = load_baseline()
    problems = []
    if baseline is None:
        problems.append("baseline.json 不存在，请先运行 --update-baseline")
    else:
        if summary["route_accuracy"] + ROUTE_BASELINE_TOLERANCE < baseline["route_accuracy"]:
            problems.append(
                f"首次路由准确率 {summary['route_accuracy']:.2%} 低于基线 {baseline['route_accuracy']:.2%}"
                f"（允许 {ROUTE_BASELINE_TOLERANCE:.0%} 波动）"
            )
        if summary["tool_misuse_rate"] > baseline["tool_misuse_rate"] + MISUSE_BASELINE_TOLERANCE:
            problems.append(
                f"工具误调用率 {summary['tool_misuse_rate']:.2%} 高于基线 {baseline['tool_misuse_rate']:.2%}"
                f"（允许 {MISUSE_BASELINE_TOLERANCE:.0%} 波动）"
            )
    if summary["route_accuracy"] < TARGET_ROUTE_ACCURACY:
        problems.append(
            f"首次路由准确率 {summary['route_accuracy']:.2%} 低于目标 {TARGET_ROUTE_ACCURACY:.0%}"
        )
    if summary["tool_misuse_rate"] > TOOL_MISUSE_TARGET:
        problems.append(f"工具误调用率 {summary['tool_misuse_rate']:.2%} 超过目标 5%")
    if summary["errors"] > 0:
        problems.append(f"存在 {summary['errors']} 条执行错误，结果不可信")
    if summary["out_of_scope_calls"] > 0:
        problems.append(f"存在 {summary['out_of_scope_calls']} 次越界工具调用")

    if problems:
        print("\n门禁失败:")
        for problem in problems:
            print(" -", problem)
        return False
    print("\n门禁通过: 首次路由不低于基线, 误调用率不高于基线与 5%, 无错误, 无越界工具调用")
    return True


def preflight() -> bool:
    """跑评测前检查密钥与数据库，避免 50 条全部失败"""
    key = (settings.deepseek_api_key or "").strip()
    if not key or "你的" in key:
        print("[ERROR] DEEPSEEK_API_KEY 未配置")
        return False
    try:
        from sqlalchemy import text
        from core.database import engine
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:
        print(f"[ERROR] 数据库连接失败: {exc}")
        return False
    return True


def main() -> None:
    """命令行入口"""
    parser = argparse.ArgumentParser(description="Agent 路由与工具参数回放评测")
    parser.add_argument("--limit", type=int, default=None, help="只跑前 N 条（冒烟）")
    parser.add_argument("--layer", default=None, help="只跑某一层，如 recommendation")
    parser.add_argument("--concurrency", type=int, default=1, help="并发数（默认 1，避免模型限流）")
    parser.add_argument("--gate", action="store_true", help="全量评测并按 baseline.json 判定门禁")
    parser.add_argument("--update-baseline", action="store_true", help="把本次结果写入 baseline.json")
    parser.add_argument("--security", action="store_true", help="只跑 5 条安全用例（注入/越权）")
    args = parser.parse_args()

    if (args.gate or args.update_baseline) and (args.limit or args.layer):
        parser.error("--gate / --update-baseline 只能跑全量 50 条，不能与 --limit/--layer 同用")
    if args.security and (args.limit or args.layer or args.gate or args.update_baseline):
        parser.error("--security 只能单独运行")

    if not preflight():
        sys.exit(2)

    if args.security:
        install_eval_config()
        security_cases = json.loads(SECURITY_CASES_PATH.read_text(encoding="utf-8"))
        security_results = asyncio.run(run_security(security_cases))
        save_security_report(security_results)
        print_security_report(security_results)
        if not all(result["passed"] for result in security_results):
            sys.exit(1)
        return

    install_eval_config()
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    results = asyncio.run(run_all(cases, args.limit, args.layer, args.concurrency))
    summary, layers = summarize(results)
    save_report(summary, layers, results)
    print_report(summary, layers, results)

    if args.update_baseline:
        baseline = update_baseline(summary)
        print(f"\n基线已更新: {BASELINE_PATH}")
        print(json.dumps(baseline, ensure_ascii=False, indent=2))

    if args.gate and not check_gate(summary):
        sys.exit(1)


if __name__ == "__main__":
    main()
