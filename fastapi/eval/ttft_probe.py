"""
首字延迟(TTFT)采样脚本

作用: 真实登录后端, 连续发起多次对话, 记录「请求发出 -> 收到第一个 token」
的耗时, 输出中位数/P95 到 JSON, 作为简历里首字延迟数字的可复现证据。

用法(在 fastapi 目录下, 需先启动后端):
    python eval/ttft_probe.py --user 你的用户名 --password 你的密码
    python eval/ttft_probe.py --user ... --password ... --runs 20 --question "帮我推荐几个王者荣耀的陪玩师"

也可用环境变量避免密码出现在命令历史:
    set GRILL_USER=你的用户名
    set GRILL_PASSWORD=你的密码
    python eval/ttft_probe.py

说明:
- 只统计第一个非空 token 事件; 收到后立即断开, 不等待完整回答(省 token)。
- 脚本不会保存用户名/密码/token, 输出 JSON 只含延迟与问题文本。
- 单次采样包含建连、排队、模型首 token 的全链路耗时, 更接近用户真实体感。
- 不传 --conversation-id 时每次采样会新建一个会话; 可在前端删除, 或复用已有会话ID。
"""
import argparse  # 标准库: 命令行参数
import json  # 标准库: 报告序列化
import math  # 标准库: 百分位向上取整
import os  # 标准库: 读取环境变量
import statistics  # 标准库: 中位数
import sys  # 标准库: 标准错误输出/退出码
import time  # 标准库: 高精度计时
from datetime import datetime  # 标准库: 报告时间戳
from pathlib import Path  # 标准库: 输出路径

import httpx  # 第三方: HTTP 客户端(依赖已在 requirements.txt)


def _percentile(sorted_values: list[float], ratio: float) -> float:
    """有序样本的百分位(最近秩法)"""
    index = max(0, math.ceil(ratio * len(sorted_values)) - 1)  # 95% -> 第 ceil(0.95n) 个样本
    return sorted_values[index]


def _login(client: httpx.Client, base_url: str, user: str, password: str) -> str:
    """登录并返回 token(失败抛 RuntimeError, 不打印密码)"""
    resp = client.post(f"{base_url}/login", json={"userName": user, "password": password})
    try:
        data = resp.json()  # 业务失败也是 HTTP 200 + code=500
    except ValueError as exc:
        raise RuntimeError(f"登录接口返回非 JSON (HTTP {resp.status_code})") from exc
    if resp.status_code != 200 or data.get("code") != 200 or not data.get("token"):
        raise RuntimeError(f"登录失败: {data.get('msg') or '未知错误'}")
    return data["token"]


def _first_token_seconds(lines, started: float, clock=time.perf_counter) -> float:
    """从 SSE 行流中找第一个非空 token, 返回相对 started 的耗时(秒)

    参数: lines 逐行文本(httpx iter_lines 或测试用列表) /
          started 计时起点(perf_counter) / clock 可注入时钟(测试用)
    """
    event = ""  # 当前 SSE 事件名
    data_lines: list[str] = []  # 当前事件的 data 行(可能多行)
    for line in lines:
        if line == "":  # 空行: 一条事件结束
            if event:
                payload = {}
                if data_lines:
                    try:
                        payload = json.loads("\n".join(data_lines))
                    except json.JSONDecodeError:
                        payload = {}
                if event == "token":  # 只认文本增量事件
                    if payload.get("content"):  # 跳过 reset 空事件
                        return clock() - started  # 首字到达
                elif event == "error":  # 服务端异常事件
                    raise RuntimeError(f"服务端返回错误: {payload.get('msg') or '未知错误'}")
            event = ""  # 重置事件状态
            data_lines = []
            continue
        if line.startswith(":"):  # 心跳注释行 ": ping"
            continue
        if line.startswith("event:"):
            event = line[len("event:"):].strip()
        elif line.startswith("data:"):
            data_lines.append(line[len("data:"):].strip())
    raise RuntimeError("流结束但未收到任何 token")  # 未拿到首字视为失败


def _measure_once(
    client: httpx.Client,
    base_url: str,
    token: str,
    question: str,
    conversation_id: int | None = None,
) -> float:
    """发起一次对话, 返回第一个非空 token 的耗时(秒)"""
    started = time.perf_counter()  # 计时起点: 请求发出前
    headers = {"Authorization": f"Bearer {token}"}  # 复用登录 token
    payload = {"content": question}  # 对话请求体
    if conversation_id is not None:  # 复用已有会话, 避免每次新建
        payload["conversationId"] = conversation_id
    with client.stream(
        "POST", f"{base_url}/agent/chat", headers=headers, json=payload
    ) as resp:
        if resp.status_code != 200:  # SSE 接口鉴权失败/服务异常
            body = resp.read().decode("utf-8", errors="replace")[:200]
            raise RuntimeError(f"对话接口 HTTP {resp.status_code}: {body}")
        return _first_token_seconds(resp.iter_lines(), started)  # 解析首个非空 token


def main() -> int:
    parser = argparse.ArgumentParser(description="首字延迟(TTFT)采样: 登录后端并连续测量首 token 耗时")
    parser.add_argument("--base-url", default=os.getenv("GRILL_BASE_URL", "http://127.0.0.1:8080"), help="后端地址")
    parser.add_argument("--user", default=os.getenv("GRILL_USER"), help="登录用户名(或环境变量 GRILL_USER)")
    parser.add_argument("--password", default=os.getenv("GRILL_PASSWORD"), help="登录密码(或环境变量 GRILL_PASSWORD)")
    parser.add_argument("--runs", type=int, default=20, help="采样次数(默认 20)")
    parser.add_argument("--conversation-id", type=int, default=None, help="复用已有会话ID(不传则每次新建)")
    parser.add_argument("--question", default="帮我推荐几个王者荣耀的陪玩师", help="固定提问(默认推荐类问题)")
    parser.add_argument("--timeout", type=float, default=60, help="单次请求超时秒数(默认 60)")
    parser.add_argument("--model-label", default=os.getenv("DEEPSEEK_MODEL", "unknown"), help="报告里标注的模型名")
    parser.add_argument("--out", default=str(Path(__file__).resolve().parent / "ttft_report.json"), help="输出 JSON 路径")
    args = parser.parse_args()

    if not args.user or not args.password:  # 不把密码写死在脚本里
        parser.error("缺少 --user/--password, 或设置环境变量 GRILL_USER/GRILL_PASSWORD")
    if args.runs < 1:
        parser.error("--runs 至少为 1")
    base_url = args.base_url.rstrip("/")  # 避免双斜杠

    samples: list[float] = []  # 成功的 TTFT 样本(秒)
    failures: list[dict] = []  # 失败记录
    with httpx.Client(timeout=args.timeout) as client:
        try:
            token = _login(client, base_url, args.user, args.password)  # 登录拿 token
        except Exception as exc:
            print(f"登录失败: {exc}", file=sys.stderr)
            return 1
        for index in range(args.runs):
            try:
                seconds = _measure_once(
                    client, base_url, token, args.question, args.conversation_id
                )  # 单次采样
                samples.append(seconds)
                print(f"[{index + 1}/{args.runs}] TTFT {seconds:.3f}s")
            except Exception as exc:
                failures.append({"run": index + 1, "error": str(exc)})
                print(f"[{index + 1}/{args.runs}] 失败: {exc}", file=sys.stderr)

    if not samples:  # 一次都没成功, 不产出报告
        print("全部采样失败, 未生成报告。请确认后端已启动、账号密码正确、模型 API 可用。", file=sys.stderr)
        return 1

    ordered = sorted(samples)  # 升序样本
    report = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "base_url": base_url,
        "model": args.model_label,
        "question": args.question,
        "runs_requested": args.runs,
        "successful_runs": len(samples),
        "failed_runs": len(failures),
        "ttft_seconds": {
            "min": round(ordered[0], 4),
            "median": round(statistics.median(ordered), 4),
            "p95": round(_percentile(ordered, 0.95), 4),
            "max": round(ordered[-1], 4),
        },
        "samples_seconds": [round(value, 4) for value in samples],
        "failures": failures,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)  # 确保输出目录存在
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n采样完成:")
    print(f"  成功 {len(samples)} 次, 失败 {len(failures)} 次")
    print(f"  中位数 {report['ttft_seconds']['median']:.3f}s, P95 {report['ttft_seconds']['p95']:.3f}s")
    print(f"  报告已写入: {out_path.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
