import time
from threading import Lock
from pydantic import BaseModel, Field
from service.chat_service import ChatRequest, chat
from service.chat_memory import conversation, forget
from service.retrieval_service import KnowledgeAPIError
from service.llm_service import ModelError
from typing import Any, Dict

import config

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from service.current_case_service import (
    load_current_case
)

from service.completion_service import (
    build_confirmed_completion_result,
    completion,
    normalize_current_case
)

from service.graph_service import (
    build_semantic_graph
)

from service.result_publish_service import (
    build_published_payload,
    publish_result
)

from utils.json_utils import (
    save_json
)


# ============================================================
# 创建FastAPI应用
# ============================================================

app = FastAPI(
    title="AI辅助汽车系统功能补全Demo",
    description="基于历史架构知识库和Qwen的汽车系统功能点及关联关系补全",
    version="2.0.0"
)


# ============================================================
# 静态文件
# ============================================================

app.mount(
    "/static",
    StaticFiles(
        directory="static"
    ),
    name="static"
)


# ============================================================
# 全局对象
# 程序启动时只加载一次
# ============================================================

current_case = None

normalized_case = None

# 最近一次完整分析结果。
latest_analysis_result = None


# ============================================================
# 启动时加载当前案例
# ============================================================

@app.on_event("startup")
def startup_event():

    global current_case
    global normalized_case
    global latest_analysis_result

    print()
    print("=" * 60)
    print("Web Demo启动")
    print("=" * 60)

    # --------------------------------------------------------
    # 1. 检查知识库API配置
    # --------------------------------------------------------

    if not config.KNOWLEDGE_API_URL:
        raise RuntimeError(
            "未配置KNOWLEDGE_API_URL"
        )

    print(
        "知识库API："
        f"{config.KNOWLEDGE_API_URL}"
    )

    # --------------------------------------------------------
    # 2. 加载当前案例
    # --------------------------------------------------------

    current_case = load_current_case()

    # --------------------------------------------------------
    # 3. 标准化当前案例
    # --------------------------------------------------------

    normalized_case = normalize_current_case(
        current_case
    )

    latest_analysis_result = None

    print()

    print(
        f"当前案例："
        f"{normalized_case.get('caseId', '')}"
    )

    print(
        f"项目名称："
        f"{normalized_case.get('projectName', '')}"
    )

    print(
        f"当前功能数量："
        f"{len(normalized_case.get('functions', []))}"
    )

    print(
        f"当前关系数量："
        f"{len(normalized_case.get('relations', []))}"
    )

    print("=" * 60)


# ============================================================
# 首页
# ============================================================

@app.get(
    "/",
    response_class=HTMLResponse
)
def index():

    with open(
        "templates/index.html",
        "r",
        encoding="utf-8"
    ) as f:

        return f.read()


# ============================================================
# 获取当前案例
# ============================================================

@app.get("/api/current-case")
def get_current_case():

    global normalized_case

    if normalized_case is None:

        return {
            "success": False,
            "message": "当前案例尚未加载",
            "case": {}
        }

    return {
        "success": True,
        "case": normalized_case
    }


# ============================================================
# 执行AI补全
# ============================================================

@app.post("/api/chat")
def chat_endpoint(request: ChatRequest):
    if normalized_case is None:
        raise HTTPException(503, "当前案例尚未加载")
    try:
        return chat(request, normalized_case, current_case)
    except HTTPException:
        raise
    except KnowledgeAPIError as exc:
        print(f"[对话失败] {exc}", flush=True)
        raise HTTPException(502, str(exc), headers={"X-Error-Source": "knowledge"}) from exc
    except ModelError as exc:
        print(f"[模型失败] {exc}", flush=True)
        raise HTTPException(502, str(exc), headers={"X-Error-Source": "model"}) from exc
    except Exception as exc:
        print(f"[对话失败] {type(exc).__name__}")
        raise HTTPException(502, "对话处理失败，请检查模型、知识库连接或稍后重试") from exc


class SessionRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)


class MemoryRequest(BaseModel):
    session_id: str | None = Field(default=None, min_length=1, max_length=64)
    notes: str = Field(max_length=2000)


@app.post("/api/chat/restore")
def restore_chat(request: SessionRequest):
    with conversation(request.session_id, normalized_case, write=False) as (_, session):
        return session.public()


@app.post("/api/chat/memory")
def update_memory(request: MemoryRequest):
    with conversation(request.session_id, normalized_case) as (key, session):
        session.notes = request.notes.strip()
        return {"session_id": key, "notes": session.notes}


@app.post("/api/chat/forget")
def forget_chat(request: SessionRequest):
    forget(request.session_id, normalized_case)
    return {"success": True}


class SavePreview(SessionRequest):
    preview_id: str = Field(min_length=1, max_length=64)


output_lock = Lock()


@app.post("/api/chat/save")
def save_preview(request: SavePreview):
    with conversation(request.session_id, normalized_case) as (_, session):
        if not session.preview or session.preview_id != request.preview_id:
            raise HTTPException(409, "预览已失效或已保存")
        with output_lock:
            data = output_analysis(session.preview, time.perf_counter())
        session.preview_id = ""
        if session.preview_turn >= 0:
            status = data.get("publish_status") or {}
            message = "已发布" if status.get("success") else "发布失败" if status.get("enabled") else "未启用发布"
            session.history[session.preview_turn]["reply"] += f"\n后续操作：已保存，{message}。"
        return data


@app.post("/api/completion")
def run_completion():

    global current_case
    global normalized_case
    global latest_analysis_result

    # --------------------------------------------------------
    # 检查知识库API配置
    # --------------------------------------------------------

    if not config.KNOWLEDGE_API_URL:

        return {
            "success": False,
            "message": "知识库API尚未配置"
        }

    # --------------------------------------------------------
    # 检查当前案例
    # --------------------------------------------------------

    if current_case is None:

        return {
            "success": False,
            "message": "当前案例尚未加载"
        }

    print(flush=True)
    print("=" * 60, flush=True)
    print("收到前端AI补全请求", flush=True)
    print("=" * 60, flush=True)

    start = time.perf_counter()

    # ========================================================
    # 1. 调用核心补全算法
    # ========================================================

    try:
        result = completion(
            current_case,
            k=config.KNOWLEDGE_API_TOP_K
        )
    except RuntimeError as e:
        print(f"[AI补全失败] {e}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(e)
        ) from e

    with output_lock:
        return output_analysis(result, start)


def output_analysis(result, start):
    global latest_analysis_result

    # ========================================================
    # 2. 保存与输入字段一致的最终result.json
    # ========================================================

    output_result = build_published_payload(
        result,
        normalized_case
    )

    save_json(
        output_result,
        config.OUTPUT_PATH
    )

    print(
        f"[结果保存] 已保存到："
        f"{config.OUTPUT_PATH}"
    )

    # ========================================================
    # 3. 自动接收并发布全部建议
    # ========================================================

    try:

        publish_status = publish_result(
            result,
            normalized_case
        )

    except Exception as e:

        publish_status = {
            "enabled": config.RESULT_API_ENABLED,
            "success": False,
            "message": str(e)
        }

    print(
        "[结果发布] 已自动接收全部建议并完成发布处理"
    )

    latest_analysis_result = result

    total_time = (
        time.perf_counter()
        - start
    )

    # ========================================================
    # 4. 获取结果
    # ========================================================

    retrieval = result.get(
        "retrieval",
        []
    )

    llm_result = result.get(
        "llm_result",
        {}
    )

    raw_llm_result = result.get(
        "raw_llm_result",
        {}
    )

    completion_result = result.get(
        "completion_result",
        {
            "functions": [],
            "relations": []
        }
    )

    # ========================================================
    # 5. 构建最终功能语义图
    #
    # 语义图直接基于AI补全后的完整功能模型构建。
    #
    # 最终模型 = 语义图节点来源
    # 最终关系 = 语义图边来源
    # ========================================================

    graph = build_semantic_graph(

        current_functions=
        completion_result.get(
            "functions",
            []
        ),

        # 真正的补全功能已经合并到
        # completion_result.functions中，
        # 因此这里不再重复传missingFunctions。
        missing_functions=[],

        missing_relations=
        completion_result.get(
            "relations",
            []
        )
    )

    # ========================================================
    # 6. 获取真正的missing结果
    #
    # 此时llm_result已经经过
    # filter_llm_result()过滤。
    # ========================================================

    missing_functions = llm_result.get(
        "missingFunctions",
        []
    )

    missing_relations = llm_result.get(
        "missingRelations",
        []
    )

    # ========================================================
    # 7. 获取Qwen原始结果数量
    #
    # 仅用于调试和分析。
    # 前端真正的补全建议使用过滤后的结果。
    # ========================================================

    raw_missing_functions = (
        raw_llm_result.get(
            "missingFunctions",
            []
        )
    )

    raw_missing_relations = (
        raw_llm_result.get(
            "missingRelations",
            []
        )
    )

    print()
    print("=" * 60)
    print("AI补全完成")

    print(
        f"总耗时："
        f"{total_time:.3f}秒"
    )

    print(
        f"当前功能："
        f"{len(normalized_case.get('functions', []))}"
    )

    print(
        f"当前关系："
        f"{len(normalized_case.get('relations', []))}"
    )

    print(
        f"Qwen原始功能候选："
        f"{len(raw_missing_functions)}"
    )

    print(
        f"Qwen原始关系候选："
        f"{len(raw_missing_relations)}"
    )

    print(
        f"过滤后真实缺失功能："
        f"{len(missing_functions)}"
    )

    print(
        f"过滤后真实缺失关系："
        f"{len(missing_relations)}"
    )

    print(
        f"最终功能数量："
        f"{len(completion_result.get('functions', []))}"
    )

    print(
        f"最终关系数量："
        f"{len(completion_result.get('relations', []))}"
    )

    print(
        f"语义图节点数量："
        f"{len(graph.get('nodes', []))}"
    )

    print(
        f"语义图边数量："
        f"{len(graph.get('edges', []))}"
    )

    print(
        f"结果API推送状态："
        f"{publish_status.get('success', False)}"
    )

    print("=" * 60)

    # ========================================================
    # 8. 返回前端
    # ========================================================

    return {

        "success": True,

        "current_case":
        normalized_case,

        "retrieval":
        retrieval,
        "unmatched_functions": result.get("unmatched_functions", []),

        # ----------------------------------------------------
        # 前端展示的AI补全结果
        #
        # 已经过滤掉：
        # 1. 当前已有功能
        # 2. 当前已有关系
        # 3. Qwen重复生成的功能/关系
        # ----------------------------------------------------

        "llm_result":
        llm_result,

        # ----------------------------------------------------
        # Qwen未经筛选的原始结果
        # ----------------------------------------------------

        "raw_llm_result":
        raw_llm_result,

        # ----------------------------------------------------
        # 合并后的最终模型
        # ----------------------------------------------------

        "completion_result":
        completion_result,

        # ----------------------------------------------------
        # 结果API推送状态
        # ----------------------------------------------------

        "publish_status":
        publish_status,

        # ----------------------------------------------------
        # 功能语义图
        # ----------------------------------------------------

        "graph":
        graph,

        # ----------------------------------------------------
        # 统计信息
        # ----------------------------------------------------

        "statistics": {

            # 当前设计
            "currentFunctions":
            len(
                normalized_case.get(
                    "functions",
                    []
                )
            ),

            "currentRelations":
            len(
                normalized_case.get(
                    "relations",
                    []
                )
            ),

            # Qwen原始候选
            "rawMissingFunctions":
            len(
                raw_missing_functions
            ),

            "rawMissingRelations":
            len(
                raw_missing_relations
            ),

            # 过滤后的真正缺失项
            "missingFunctions":
            len(
                missing_functions
            ),

            "missingRelations":
            len(
                missing_relations
            ),

            # 最终模型
            "finalFunctions":
            len(
                completion_result.get(
                    "functions",
                    []
                )
            ),

            "finalRelations":
            len(
                completion_result.get(
                    "relations",
                    []
                )
            ),

            # 语义图
            "graphNodes":
            len(
                graph.get(
                    "nodes",
                    []
                )
            ),

            "graphEdges":
            len(
                graph.get(
                    "edges",
                    []
                )
            ),

            # 推送状态
            "resultPublished":
            publish_status.get(
                "success",
                False
            ),

            # 完整处理耗时
            "totalTime":
            round(
                total_time,
                3
            )
        }
    }


# ============================================================
# 兼容旧客户端的发布接口
# ============================================================

@app.post("/api/completion/confirm")
def confirm_and_publish(
    payload: Dict[str, Any]
):

    global current_case
    global normalized_case
    global latest_analysis_result

    if latest_analysis_result is None:

        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "当前没有等待确认的AI分析结果，"
                "请先执行AI辅助分析"
            )
        )

    if not isinstance(payload, dict):

        raise HTTPException(
            status_code=(
                status.HTTP_422_UNPROCESSABLE_ENTITY
            ),
            detail="确认结果必须是JSON对象"
        )

    # 自动接收模式下忽略客户端的筛选结果，始终使用全部建议。
    proposed_result = latest_analysis_result.get(
        "completion_result",
        {}
    )

    accepted_functions = proposed_result.get(
        "functions",
        []
    )

    accepted_relations = proposed_result.get(
        "relations",
        []
    )

    if not isinstance(accepted_functions, list):

        raise HTTPException(
            status_code=(
                status.HTTP_422_UNPROCESSABLE_ENTITY
            ),
            detail="functions必须是数组"
        )

    if not isinstance(accepted_relations, list):

        raise HTTPException(
            status_code=(
                status.HTTP_422_UNPROCESSABLE_ENTITY
            ),
            detail="relations必须是数组"
        )

    confirmed_result = (
        build_confirmed_completion_result(
            current_case,
            accepted_functions,
            accepted_relations
        )
    )

    # 完整分析数据仅保留在内存中，result.json只保存业务结果字段。
    confirmed_analysis_result = dict(
        latest_analysis_result
    )

    confirmed_analysis_result.setdefault(
        "proposed_completion_result",
        latest_analysis_result.get(
            "completion_result",
            {
                "functions": [],
                "relations": []
            }
        )
    )

    confirmed_analysis_result[
        "completion_result"
    ] = confirmed_result

    confirmed_analysis_result[
        "confirmation"
    ] = {
        "status": "auto_accepted",
        "published": False
    }

    output_result = build_published_payload(
        {
            "completion_result":
            confirmed_result
        },
        normalized_case
    )

    save_json(
        output_result,
        config.OUTPUT_PATH
    )

    try:

        publish_status = publish_result(
            {
                "completion_result":
                confirmed_result
            },
            normalized_case
        )

    except Exception as e:

        publish_status = {
            "enabled": config.RESULT_API_ENABLED,
            "success": False,
            "message": str(e)
        }

    published = publish_status.get(
        "success",
        False
    )

    confirmed_analysis_result[
        "confirmation"
    ] = {
        "status": "auto_accepted",
        "published": published,
        "publish_status": publish_status
    }

    latest_analysis_result = (
        confirmed_analysis_result
    )

    if not published:

        return {
            "success": False,
            "message": (
                "自动接收结果已保存，"
                "但向下游发布失败："
                f"{publish_status.get('message', '')}"
            ),
            "completion_result": confirmed_result,
            "publish_status": publish_status
        }

    print(
        "[结果发布] 全部建议已自动接收，最终模型已推送"
    )

    return {
        "success": True,
        "message": "自动接收结果已成功发布",
        "completion_result": confirmed_result,
        "publish_status": publish_status
    }


# ============================================================
# 健康检查
# ============================================================

@app.get("/api/health")
def health():

    return {

        "status": "ok",

        "knowledge_api_configured":
        bool(config.KNOWLEDGE_API_URL),

        "knowledge_api_url":
        config.KNOWLEDGE_API_URL,

        "current_case_loaded":
        current_case is not None,

        "normalized_case_loaded":
        normalized_case is not None,

        "result_api_enabled":
        config.RESULT_API_ENABLED,

        "result_api_configured":
        bool(config.RESULT_API_URL)
    }
