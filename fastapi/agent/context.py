"""
子 Agent 上下文隔离（pre_model_hook）

langgraph-supervisor 默认把主管的完整消息状态传给子 Agent。本模块在子 Agent
调用模型前做一次裁剪：

- 保留用户可见对话（HumanMessage、无 tool_calls 的 AIMessage 最终答复）
- 保留本次移交后该子 Agent 自己的 ReAct 过程（tool_calls + ToolMessage）
- 剔除其他子 Agent 的中间工具调用、移交簿记和已过期的过程消息

主管仍保留完整编排上下文，子 Agent 只看到「对话 + 自己的执行过程」。
"""
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # 第三方: 消息类型判定

# 与 langgraph-supervisor 0.0.31 的移交通知元数据键一致
_HANDOFF_KEY = "__handoff_destination"

# 子 Agent 可见消息上限（当前轮的 ReAct 过程不参与裁剪，防止截断工具调用配对）
_MAX_VISIBLE_MESSAGES = 40


def _handoff_target(message) -> str | None:
    """如果是移交通知消息，返回目标 Agent 名；否则返回 None

    参数: message 任意 LangChain 消息（只有 ToolMessage 才可能携带移交元数据）
    """
    if not isinstance(message, ToolMessage):
        return None
    return (message.response_metadata or {}).get(_HANDOFF_KEY)


def make_isolation_hook(agent_key: str):
    """生成某个子 Agent 的 pre_model_hook

    参数: agent_key 子 Agent 标识（与 registry 注册键、图节点名一致）
    """

    def isolate(state: dict) -> dict:
        """返回 llm_input_messages: 只影响模型输入，不改图状态"""
        messages = list(state.get("messages") or [])  # 复制一份，避免修改原状态
        if not messages:
            return {"llm_input_messages": []}

        # 找到最后一次移交给当前子 Agent 的位置：其后的消息都属于它本次执行
        start = 0
        for index, message in enumerate(messages):
            if _handoff_target(message) == agent_key:
                start = index + 1

        if start:  # 主管移交场景：用户可见对话 + 本次自己的 ReAct 过程
            visible = [
                message for message in messages[:start]
                if isinstance(message, HumanMessage)
                or (isinstance(message, AIMessage) and not message.tool_calls)
            ]
            own_turn = messages[start:]  # 本次移交给当前 Agent 后的完整过程，不裁剪
            max_visible = max(0, _MAX_VISIBLE_MESSAGES - len(own_turn))
            visible = visible[-max_visible:] if max_visible else []
            filtered = visible + own_turn
        else:  # 直接调用子 Agent（无移交）时只保留用户可见对话
            filtered = [
                message for message in messages
                if isinstance(message, HumanMessage)
                or (isinstance(message, AIMessage) and not message.tool_calls)
            ]
            filtered = filtered[-_MAX_VISIBLE_MESSAGES:]

        return {"llm_input_messages": filtered or messages[-1:]}

    return isolate
