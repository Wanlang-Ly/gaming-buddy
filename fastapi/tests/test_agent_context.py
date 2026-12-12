"""子 Agent 上下文隔离单元测试（不调用模型/数据库）

验证 agent/context.py 的过滤规则：
- 保留用户可见对话（HumanMessage、无 tool_calls 的最终答复）
- 保留本次移交后当前子 Agent 自己的 ReAct 过程
- 剔除移交簿记和其他子 Agent 的中间工具调用
"""
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # 第三方: 消息类型

from agent.context import make_isolation_hook  # 项目内: 待测隔离钩子

HANDOFF_KEY = "__handoff_destination"  # 与 langgraph-supervisor 的移交元数据键一致


def test_isolation_filters_other_worker_trace():
    """有移交时：保留对话和自己的工具过程，过滤其他 Agent 的中间过程"""
    messages = [
        HumanMessage(content="我想找王者荣耀的女陪玩", id="h1"),
        AIMessage(content="推荐结果：软软兔、晚晚风", name="recommendation_agent", id="a1"),
        HumanMessage(content="那第二个呢？", id="h2"),
        AIMessage(
            content="移交给订单助手",
            tool_calls=[{"name": "transfer_to_order_agent", "args": {}, "id": "t1"}],
            name="supervisor",
            id="a2",
        ),
        ToolMessage(
            content="Successfully transferred to order_agent",
            name="transfer_to_order_agent",
            tool_call_id="t1",
            response_metadata={HANDOFF_KEY: "order_agent"},
            id="tm1",
        ),
        AIMessage(
            content="",
            tool_calls=[{"name": "query_my_orders", "args": {}, "id": "t2"}],
            name="order_agent",
            id="a3",
        ),
        ToolMessage(content='{"orders": []}', name="query_my_orders", tool_call_id="t2", id="tm2"),
    ]

    filtered = make_isolation_hook("order_agent")({"messages": messages})["llm_input_messages"]

    # 用户可见对话保留
    assert any(isinstance(m, HumanMessage) and m.content == "我想找王者荣耀的女陪玩" for m in filtered)
    assert any(isinstance(m, AIMessage) and m.content == "推荐结果：软软兔、晚晚风" for m in filtered)
    assert any(isinstance(m, HumanMessage) and m.content == "那第二个呢？" for m in filtered)
    # 本次移交后自己的 ReAct 过程保留
    assert any(isinstance(m, AIMessage) and m.name == "order_agent" for m in filtered)
    assert any(isinstance(m, ToolMessage) and m.name == "query_my_orders" for m in filtered)
    # 移交簿记和主管的移交 tool_call 不进入模型输入
    assert not any(isinstance(m, AIMessage) and m.tool_calls and m.name == "supervisor" for m in filtered)
    assert not any(isinstance(m, ToolMessage) and m.name == "transfer_to_order_agent" for m in filtered)


def test_isolation_without_handoff_keeps_visible_only():
    """无移交时：只保留用户可见对话，不保留工具结果"""
    messages = [
        HumanMessage(content="你好", id="h1"),
        AIMessage(content="你好，有什么可以帮你？", name="supervisor", id="a1"),
        ToolMessage(content="内部工具结果", name="search_companions", tool_call_id="t1", id="tm1"),
    ]

    filtered = make_isolation_hook("recommendation_agent")({"messages": messages})["llm_input_messages"]

    assert len(filtered) == 2
    assert not any(isinstance(m, ToolMessage) for m in filtered)
