"""首字延迟采样脚本的 SSE 解析单元测试（不发起网络请求）"""
import pytest  # 第三方: 断言异常

from eval.ttft_probe import _first_token_seconds  # 项目内: 待测解析函数


def test_first_token_skips_empty_reset():
    """跳过 reset 空事件, 记录第一个非空 token 的耗时"""
    lines = [
        "event: status",
        'data: {"msg": "已移交「陪玩推荐专家」处理"}',
        "",
        "event: token",
        'data: {"content": "", "reset": true}',
        "",
        "event: token",
        'data: {"content": "你好"}',
        "",
    ]
    assert _first_token_seconds(lines, started=0.0, clock=lambda: 0.56) == 0.56


def test_heartbeat_lines_are_ignored():
    """心跳注释行不影响首字计时"""
    lines = [
        ": ping",
        "",
        "event: token",
        'data: {"content": "在"}',
        "",
    ]
    assert _first_token_seconds(lines, started=1.0, clock=lambda: 1.25) == pytest.approx(0.25)


def test_error_event_raises():
    """服务端 error 事件转成带原因的异常"""
    lines = ["event: error", 'data: {"msg": "AI 服务异常: 模型超时"}', ""]
    with pytest.raises(RuntimeError, match="模型超时"):
        _first_token_seconds(lines, started=0.0)


def test_stream_without_token_raises():
    """流结束但没有 token 视为失败"""
    lines = ["event: done", 'data: {"conversationId": 1}', ""]
    with pytest.raises(RuntimeError, match="未收到任何 token"):
        _first_token_seconds(lines, started=0.0)
