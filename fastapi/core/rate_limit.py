"""
进程内滑动窗口限流器

适用场景: 单进程演示/小流量接口的粗粒度限流。
限制: 多 worker 部署时每个进程各算各的, 计数不共享; 需要全局精确限流应换 Redis。
"""
import threading  # 标准库: 线程锁(生成器/多请求并发调用同一限流器)
import time  # 标准库: 单调时钟(不受系统时间调整影响)
from collections import defaultdict, deque  # 标准库: 每个 key 的调用时间队列
from collections.abc import Callable  # 标准库: 可注入时钟的类型标注


class SlidingWindowRateLimiter:
    """按 key 计数的滑动窗口限流器(线程安全)

    参数: max_calls 窗口内最大调用次数 / window_seconds 窗口长度(秒) /
          clock 可注入时钟(单元测试用, 默认 time.monotonic)
    """

    def __init__(
        self,
        max_calls: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.max_calls = max_calls  # 窗口内允许的最大调用次数
        self.window_seconds = window_seconds  # 窗口长度(秒)
        self._clock = clock  # 时钟函数(测试可替换)
        self._calls: dict[int, deque[float]] = defaultdict(deque)  # key -> 调用时间队列
        self._lock = threading.Lock()  # 并发请求下保护队列

    def allow(self, key: int) -> tuple[bool, int]:
        """尝试放行一次调用

        参数: key 限流维度(本项目用管理员 user_id)
        返回: (是否放行, 建议等待秒数); 放行时等待秒数为 0
        """
        now = self._clock()  # 当前时间
        cutoff = now - self.window_seconds  # 窗口左边界: 早于该时间的调用已过期
        with self._lock:  # 同一 key/不同 key 的计数都必须串行修改
            calls = self._calls[key]  # 取该 key 的调用时间队列
            while calls and calls[0] <= cutoff:  # 剔除滑出窗口的旧调用
                calls.popleft()
            if len(calls) >= self.max_calls:  # 窗口内调用次数已达上限
                retry_after = max(1, int(self.window_seconds - (now - calls[0])) + 1)  # 最早一次调用过期所需秒数
                return False, retry_after  # 拒绝并告知等待时间
            calls.append(now)  # 记录本次调用时间
            return True, 0  # 放行

    def reset(self) -> None:
        """清空全部计数(测试/运维排查用)"""
        with self._lock:
            self._calls.clear()
