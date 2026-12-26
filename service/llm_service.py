import time

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    OpenAI
)

import config


# ==================================================
# Qwen客户端
# ==================================================

client = OpenAI(
    api_key=config.QWEN_API_KEY,
    base_url=config.QWEN_BASE_URL,
    timeout=config.QWEN_API_TIMEOUT,
    max_retries=config.QWEN_MAX_RETRIES
)


def call_qwen(prompt):
    """调用Qwen，并保证网络异常不会无限等待。"""

    print(flush=True)
    print("=" * 60, flush=True)
    print("开始调用Qwen", flush=True)
    print(
        f"模型：{config.QWEN_MODEL}；"
        f"超时：{config.QWEN_API_TIMEOUT}秒；"
        f"自动重试：{config.QWEN_MAX_RETRIES}",
        flush=True
    )
    print("=" * 60, flush=True)

    start_time = time.perf_counter()

    try:
        response = client.chat.completions.create(
            model=config.QWEN_MODEL,
            messages=[
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            temperature=0.1,
            max_tokens=config.QWEN_MAX_TOKENS,
            extra_body={
                "enable_thinking": False
            }
        )

        if not response.choices:
            raise RuntimeError("Qwen响应中没有choices")

        content = response.choices[0].message.content
        if content is None or not str(content).strip():
            raise RuntimeError("Qwen返回内容为空")

        elapsed = time.perf_counter() - start_time
        print(
            f"[耗时] Qwen API总耗时：{elapsed:.3f}秒",
            flush=True
        )

        if getattr(response, "usage", None):
            usage = response.usage
            print(
                "[Token] 输入Token："
                f"{getattr(usage, 'prompt_tokens', 0)}",
                flush=True
            )
            print(
                "[Token] 输出Token："
                f"{getattr(usage, 'completion_tokens', 0)}",
                flush=True
            )
            print(
                "[Token] 总Token："
                f"{getattr(usage, 'total_tokens', 0)}",
                flush=True
            )

        print("=" * 60, flush=True)
        return str(content)

    except (APIConnectionError, APIStatusError) as exc:
        raise model_error(exc) from exc


class ModelError(RuntimeError):
    """可安全返回给客户端的模型错误。"""


def model_error(exc):
    if getattr(exc, "code", None) == "insufficient_quota":
        return ModelError("Qwen 可用额度不足（insufficient_quota），请检查工作空间额度和计费状态")
    if isinstance(exc, APITimeoutError):
        return ModelError("Qwen 请求超时，请稍后重试")
    if isinstance(exc, APIStatusError):
        return ModelError(f"Qwen 返回 HTTP {exc.status_code}，请检查模型配置和访问权限")
    return ModelError("无法连接 Qwen，请检查网络和模型服务地址")
