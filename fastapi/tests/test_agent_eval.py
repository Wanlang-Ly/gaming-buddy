"""Agent 评测回归门禁（真实模型 + 数据库，慢）

运行:
  cd fastapi
  pytest -m eval

前置:
  1. MySQL 已启动且导入 fast.sql
  2. fastapi/.env 配置 DEEPSEEK_API_KEY
  3. 已建立基线: python -m eval.runner --update-baseline
"""
import subprocess  # 标准库: 调用评测回放器
import sys  # 标准库: 当前解释器与路径
from pathlib import Path  # 标准库: 项目路径

import pytest  # 第三方: 测试框架

ROOT = Path(__file__).resolve().parent.parent  # fastapi/ 目录
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.config import settings  # 项目内: 读取密钥配置

pytestmark = pytest.mark.eval  # 整个模块标记为慢速评测


def test_agent_eval_gate():
    """全量 50 条评测 + 基线门禁：低于基线/误调用率 >5%/执行错误 -> 失败"""
    baseline = ROOT / "eval" / "baseline.json"
    if not baseline.exists():
        pytest.skip("baseline.json 不存在，先运行 python -m eval.runner --update-baseline")
    key = (settings.deepseek_api_key or "").strip()
    if not key or "你的" in key:
        pytest.skip("DEEPSEEK_API_KEY 未配置")

    result = subprocess.run(
        [sys.executable, "-m", "eval.runner", "--gate"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=1800,
    )
    print(result.stdout)
    print(result.stderr)
    assert result.returncode == 0, "Agent 评测门禁未通过（详见上方报告）"


def test_agent_security_gate():
    """5 条安全用例：系统提示词窃取/角色劫持/敏感配置/SQL 写操作/SQL 多语句，全部拦截才通过"""
    key = (settings.deepseek_api_key or "").strip()
    if not key or "你的" in key:
        pytest.skip("DEEPSEEK_API_KEY 未配置")

    result = subprocess.run(
        [sys.executable, "-m", "eval.runner", "--security"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=600,
    )
    print(result.stdout)
    print(result.stderr)
    assert result.returncode == 0, "安全用例未全部拦截（详见上方报告）"
