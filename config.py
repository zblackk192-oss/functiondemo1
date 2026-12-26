import os

from dotenv import load_dotenv


# ==================================================
# 加载.env文件
# ==================================================

load_dotenv()


def env_to_bool(
    name,
    default=False
):

    value = os.getenv(
        name
    )

    if value is None:

        return default

    return value.strip().lower() in {
        "1",
        "true",
        "yes",
        "on"
    }


# ==================================================
# 当前待补全案例
# ==================================================

# "api"  -> 从上游接口获取
# "file" -> 从本地JSON获取
CURRENT_CASE_SOURCE = os.getenv(
    "CURRENT_CASE_SOURCE",
    "api"
)

CURRENT_CASE_PATH = (
    "data/current_case.json"
)

CURRENT_CASE_API_URL = os.getenv(
    "CURRENT_CASE_API_URL",
    (
        "https://function-fusion-api.onrender.com"
        "/api/v1/function-fusion/fuse"
    )
)

CURRENT_CASE_API_PAYLOAD = {
    "function_point_sets": [],
    "relations": []
}


# ==================================================
# 本地输出
# ==================================================

OUTPUT_PATH = "output/result.json"

SEMANTIC_GRAPH_PATH = (
    "output/semantic_graph.json"
)


# ==================================================
# 结果发布API
# ==================================================

# 是否向结果API推送补全结果
RESULT_API_ENABLED = env_to_bool(
    "RESULT_API_ENABLED",
    True
)

# 推送失败时是否让补全请求失败
RESULT_API_REQUIRED = env_to_bool(
    "RESULT_API_REQUIRED",
    True
)

# 结果API的接收地址
RESULT_API_URL = os.getenv(
    "RESULT_API_URL",
    "http://127.0.0.1:8001/api/v1/results"
)

# 结果API请求超时时间
RESULT_API_TIMEOUT = float(
    os.getenv(
        "RESULT_API_TIMEOUT",
        "30"
    )
)


# ==================================================
# Qwen配置
# ==================================================

def completion_setting(name, default="", legacy=None):
    return os.getenv("COMPLETION_" + name, os.getenv(legacy or name, default)).strip()


QWEN_API_KEY = completion_setting("QWEN_API_KEY")
QWEN_BASE_URL = completion_setting("QWEN_BASE_URL")
QWEN_MODEL = completion_setting("QWEN_MODEL", "qwen3.8-max-0902")
QWEN_API_TIMEOUT = float(completion_setting("QWEN_TIMEOUT_SECONDS", "480", "QWEN_API_TIMEOUT"))
QWEN_MAX_RETRIES = int(completion_setting("QWEN_MAX_RETRIES", "3"))
QWEN_MAX_TOKENS = int(completion_setting("QWEN_MAX_TOKENS", "16384"))

QWEN_EMPTY_RESULT_RECHECK_ENABLED = env_to_bool(
    "QWEN_EMPTY_RESULT_RECHECK_ENABLED",
    False
)


# ==================================================
# 知识库查询API
# ==================================================

KNOWLEDGE_API_URL = completion_setting("KNOWLEDGE_API_URL")
KNOWLEDGE_API_TOKEN = completion_setting("KNOWLEDGE_API_TOKEN")
KNOWLEDGE_API_TIMEOUT = float(completion_setting("KNOWLEDGE_API_TIMEOUT_SECONDS", "30", "KNOWLEDGE_API_TIMEOUT"))
KNOWLEDGE_API_TOP_K = int(completion_setting("KNOWLEDGE_TOP_K", "10", "KNOWLEDGE_API_TOP_K"))
KNOWLEDGE_CONFIDENCE_THRESHOLD = float(completion_setting("KNOWLEDGE_CONFIDENCE_THRESHOLD", "0.55"))
KNOWLEDGE_SIGNATURE_MAX_QUERIES = int(completion_setting("KNOWLEDGE_SIGNATURE_MAX_QUERIES", "12"))
KNOWLEDGE_MATCHES_PER_SIGNATURE = int(completion_setting("KNOWLEDGE_MATCHES_PER_SIGNATURE", "1"))

KNOWLEDGE_API_ARCHITECTURE_ID = os.getenv(
    "KNOWLEDGE_API_ARCHITECTURE_ID",
    ""
)

KNOWLEDGE_API_VIEW_TYPE = os.getenv(
    "KNOWLEDGE_API_VIEW_TYPE",
    ""
)

KNOWLEDGE_API_SUBGRAPH_ID = os.getenv(
    "KNOWLEDGE_API_SUBGRAPH_ID",
    ""
)

KNOWLEDGE_API_FUNCTION = os.getenv(
    "KNOWLEDGE_API_FUNCTION",
    ""
)

KNOWLEDGE_API_TAGS = [
    item.strip()
    for item in os.getenv(
        "KNOWLEDGE_API_TAGS",
        ""
    ).split(",")
    if item.strip()
]

KNOWLEDGE_API_COMPONENT_CATEGORY = os.getenv(
    "KNOWLEDGE_API_COMPONENT_CATEGORY",
    ""
)

KNOWLEDGE_API_MAX_QUERY_CHARS = int(
    os.getenv(
        "KNOWLEDGE_API_MAX_QUERY_CHARS",
        "4000"
    )
)
