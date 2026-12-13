"""滑动窗口限流器单元测试（不调用模型/数据库）"""
from core.rate_limit import SlidingWindowRateLimiter  # 项目内: 待测限流器


class FakeClock:
    """可手动推进的测试时钟"""

    def __init__(self):
        self.now = 0.0  # 从 0 秒开始

    def __call__(self) -> float:
        return self.now  # 供限流器读取当前时间

    def advance(self, seconds: float) -> None:
        self.now += seconds  # 手动推进时间


def test_limiter_blocks_after_max_calls():
    """同一 key 超过上限被拒绝, 不同 key 互不影响"""
    clock = FakeClock()
    limiter = SlidingWindowRateLimiter(max_calls=2, window_seconds=10, clock=clock)

    assert limiter.allow(1) == (True, 0)  # 第 1 次放行
    assert limiter.allow(1) == (True, 0)  # 第 2 次放行
    allowed, retry_after = limiter.allow(1)  # 第 3 次超限
    assert allowed is False
    assert retry_after >= 1  # 给出正数等待秒数
    assert limiter.allow(2) == (True, 0)  # 另一个 key 不受影响


def test_limiter_recovers_after_window():
    """窗口滑过后恢复放行"""
    clock = FakeClock()
    limiter = SlidingWindowRateLimiter(max_calls=2, window_seconds=10, clock=clock)

    assert limiter.allow(1)[0] is True
    assert limiter.allow(1)[0] is True
    assert limiter.allow(1)[0] is False  # 窗口内已满

    clock.advance(10)  # 推进整窗
    assert limiter.allow(1) == (True, 0)  # 旧记录过期后重新放行


def test_limiter_reset_clears_all_keys():
    """reset 清空所有 key 的计数"""
    clock = FakeClock()
    limiter = SlidingWindowRateLimiter(max_calls=1, window_seconds=10, clock=clock)

    assert limiter.allow(1)[0] is True
    assert limiter.allow(2)[0] is True
    limiter.reset()
    assert limiter.allow(1)[0] is True
    assert limiter.allow(2)[0] is True
