import json
import time
from typing import Any, Dict, List

import requests

import config


def _normalize_text(value):
    if value is None:
        return ""
    return str(value).strip()


def _normalize_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _unique_texts(values):
    result = []
    seen = set()

    for value in values:
        text = _normalize_text(value)
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)

    return result


def _parse_json_field(value, default):
    if isinstance(value, type(default)):
        return value
    if not isinstance(value, str) or not value.strip():
        return default

    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return default

    return parsed if isinstance(parsed, type(default)) else default


def _append_function_semantics(parts, item):
    if not isinstance(item, dict):
        return

    event = item.get("event", {})
    sources = [item]
    if isinstance(event, dict):
        sources.append(event)

    for source in sources:
        for field in (
            "name", "actor", "action", "object", "effect",
            "trigger", "condition", "scenario", "constraint"
        ):
            parts.append(source.get(field, ""))

        for field in (
            "inputs", "outputs", "preconditions", "postconditions"
        ):
            parts.extend(_normalize_list(source.get(field, [])))


def build_knowledge_query_text(current_case: Dict[str, Any]):
    """优先使用问题原文；没有原文时才从当前模型生成关键词文本。"""

    if not isinstance(current_case, dict):
        current_case = {}

    max_chars = max(200, int(config.KNOWLEDGE_API_MAX_QUERY_CHARS))
    raw_text = _normalize_text(current_case.get("raw_text", ""))

    if raw_text:
        return raw_text[:max_chars]

    parts = [current_case.get("summary", "")]
    for collection_name in ("functions", "function_points", "events"):
        collection = current_case.get(collection_name, [])
        if not isinstance(collection, list):
            continue

        for item in collection:
            _append_function_semantics(parts, item)

    relations = current_case.get("relations", [])

    if not isinstance(relations, list):
        relations = []

    for relation in relations:
        if not isinstance(relation, dict):
            continue

        for field in (
            "source_name", "target_name", "relation_type", "evidence"
        ):
            parts.append(relation.get(field, ""))

    query_text = "\n".join(_unique_texts(parts))
    return query_text[:max_chars]


def _clamp_limit(value):
    try:
        limit = int(value)
    except (TypeError, ValueError):
        limit = 20
    return max(1, min(100, limit))


def _get_query_option(current_case, field_name, default=""):
    if not isinstance(current_case, dict):
        current_case = {}

    query_options = current_case.get("knowledge_query", {})
    if not isinstance(query_options, dict):
        query_options = {}

    value = query_options.get(field_name)
    if value in (None, "", []):
        value = current_case.get(field_name)
    if value in (None, "", []):
        value = default
    return value


def build_knowledge_query_payload(
    current_case: Dict[str, Any],
    query_text: str,
    limit: int
):
    """
    构造POST /api/query请求体。

    text负责FTS5关键词召回；其余字段只作为结果过滤条件。
    不从功能语义中擅自推断过滤条件，避免过度过滤导致漏召回。
    """

    payload = {
        "text": query_text,
        "limit": _clamp_limit(limit)
    }

    optional_fields = {
        "architecture_id": _get_query_option(
            current_case,
            "architecture_id",
            config.KNOWLEDGE_API_ARCHITECTURE_ID
        ),
        "view_type": _get_query_option(
            current_case,
            "view_type",
            config.KNOWLEDGE_API_VIEW_TYPE
        ),
        "subgraph_id": _get_query_option(
            current_case,
            "subgraph_id",
            config.KNOWLEDGE_API_SUBGRAPH_ID
        ),
        "function": _get_query_option(
            current_case,
            "function",
            config.KNOWLEDGE_API_FUNCTION
        )
    }

    for field_name, value in optional_fields.items():
        text = _normalize_text(value)
        if text:
            payload[field_name] = text

    tags = _unique_texts(
        _normalize_list(
            _get_query_option(
                current_case,
                "tags",
                config.KNOWLEDGE_API_TAGS
            )
        )
    )
    if tags:
        payload["tags"] = tags

    return payload


def build_component_query_payload(component_name, category="", limit=10):
    """构造组件库查询请求；该请求不进入架构补全Prompt。"""

    component_name = _normalize_text(component_name)
    if not component_name:
        raise ValueError("component_name不能为空")

    payload = {
        "component_name": component_name,
        "limit": _clamp_limit(limit)
    }

    category = _normalize_text(category)
    if category:
        payload["category"] = category

    return payload


def _build_headers():
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json"
    }

    token = _normalize_text(config.KNOWLEDGE_API_TOKEN)
    if token:
        headers["Authorization"] = f"Bearer {token}"

    return headers


class KnowledgeAPIError(RuntimeError):
    """供页面展示的知识库错误，不包含凭据或响应正文。"""


def _request_knowledge_api(payload):
    api_url = _normalize_text(config.KNOWLEDGE_API_URL)
    if not api_url:
        raise KnowledgeAPIError("未配置KNOWLEDGE_API_URL")

    try:
        response = requests.post(
            api_url,
            json=payload,
            headers=_build_headers(),
            timeout=config.KNOWLEDGE_API_TIMEOUT
        )
        response.raise_for_status()
    except requests.Timeout as e:
        raise KnowledgeAPIError(f"知识库请求超时（{config.KNOWLEDGE_API_TIMEOUT:g} 秒），请稍后重试") from e
    except requests.exceptions.ProxyError as e:
        raise KnowledgeAPIError("无法连接知识库代理，请检查本机代理设置") from e
    except requests.ConnectionError as e:
        raise KnowledgeAPIError("无法连接知识库，请检查服务是否启动、地址和端口是否可达") from e
    except requests.HTTPError as e:
        code = e.response.status_code
        hint = "请检查知识库访问凭据" if code in (401, 403) else "请检查知识库服务或代理"
        raise KnowledgeAPIError(f"知识库返回 HTTP {code}，{hint}") from e
    except requests.RequestException as e:
        raise KnowledgeAPIError("知识库请求失败，请检查接口配置") from e

    try:
        response_data = response.json()
    except ValueError as e:
        raise KnowledgeAPIError("知识库API响应不是合法JSON") from e

    if not isinstance(response_data, dict):
        raise KnowledgeAPIError("知识库API响应根节点必须是JSON对象")

    return response_data


def query_knowledge_components(component_name, category="", limit=10):
    """
    查询组件库并返回API原始JSON。

    组件响应结构尚未纳入当前架构补全数据模型，因此不把组件matches
    直接送入Prompt，避免把组件候选误当成已验证的功能架构方案。
    """

    payload = build_component_query_payload(
        component_name=component_name,
        category=(
            category
            or config.KNOWLEDGE_API_COMPONENT_CATEGORY
        ),
        limit=limit
    )
    return _request_knowledge_api(payload)


def _normalize_match(match, response_data, order):
    labels = _parse_json_field(match.get("labels_json", {}), {})
    scenarios = _parse_json_field(match.get("scenario_json", []), [])

    try:
        rank = float(match.get("rank", 0.0))
    except (TypeError, ValueError):
        rank = 0.0

    return {
        "match_order": order,
        "match_status": _normalize_text(response_data.get("status", "")),
        "knowledge_scope": _normalize_text(
            response_data.get("knowledge_scope", "architecture")
        ),
        "query_terms": _unique_texts(
            _normalize_list(response_data.get("terms", []))
        ),
        "subgraph_id": _normalize_text(match.get("subgraph_id", "")),
        "architecture_id": _normalize_text(match.get("architecture_id", "")),
        "view_id": _normalize_text(match.get("view_id", "")),
        "view_type": _normalize_text(match.get("view_type", "")),
        "view_title": _normalize_text(match.get("view_title", "")),
        "case_title": _normalize_text(match.get("case_title", "")),
        "title": _normalize_text(match.get("title", "")),
        "description": _normalize_text(match.get("description", "")),
        "labels": labels,
        "scenarios": _unique_texts(scenarios),
        "source_path": _normalize_text(match.get("source_path", "")),
        "rank": rank
    }


class HistoricalMatches(list):
    """沿用原来的列表接口，同时传递未命中原因。"""

    def __init__(self, unmatched):
        super().__init__()
        self.unmatched = unmatched


def _semantic_text(value):
    if isinstance(value, list):
        return "；".join(filter(None, map(_semantic_text, value)))
    if isinstance(value, dict):
        return _semantic_text([value.get(k) for k in ("value", "name", "note", "description")])
    return _normalize_text(value)


def build_history_payload(case):
    points = {p.get("id") or p.get("function_id"): p for p in case.get("function_points", []) if isinstance(p, dict)}
    functions = []
    domains = []
    for i, item in enumerate(case.get("functions") or list(points.values()), 1):
        fid = item.get("id") or item.get("function_id") or item.get("functionId") or f"F{i}"
        point = {**(item.get("event") or {}), **item, **points.get(fid, {})}
        domains.extend(_normalize_list(point.get("domain")))
        name = _semantic_text(point.get("name"))
        description = _semantic_text(point.get("description"))
        if name and name not in description:
            description = "：".join(filter(None, (name, description)))
        functions.append({
            "function_id": str(fid),
            "description": (description or _semantic_text(point.get("action")))[:2000],
            "target": _semantic_text(point.get("target") or point.get("object"))[:2000],
            "effect": _semantic_text(point.get("effect"))[:2000],
        })
        if len(functions) >= config.KNOWLEDGE_SIGNATURE_MAX_QUERIES:
            break
    if not functions and case.get("raw_text"):
        functions.append({"function_id": "query", "description": case["raw_text"][:2000], "target": "", "effect": ""})
    options = case.get("knowledge_query") or {}
    return {
        "domain": _unique_texts(_normalize_list(options.get("domain", case.get("domain") or domains))),
        "functions": functions,
        "component_types": [],
        "confidence_threshold": config.KNOWLEDGE_CONFIDENCE_THRESHOLD,
    }


def _architecture_evidence(exp):
    matched = (exp.get("arch_source") or {}).get("matched_functions", [])
    owners = {m.get("owner_id") for m in matched if isinstance(m, dict)}
    systems = [s for s in exp.get("subsystems", []) if s.get("subsystem_id") in owners]
    components = {c for s in systems for c in s.get("comp_instance_ids", [])}
    links = []
    for link in exp.get("connections", []):
        endpoints = [link.get(k) or {} for k in ("src", "tgt")]
        ids = [e.get("comp_instance_id") or e.get("junction_id") for e in endpoints]
        if components and not components.intersection(ids):
            continue
        links.append({
            "from": ids[0], "to": ids[1], "medium": link.get("medium"),
            "relations": json.dumps(link.get("relations", []), ensure_ascii=False)[:200],
        })
        if len(links) >= 10:
            break
    return {"matched_functions": matched[:10], "subsystems": [s.get("name") for s in systems],
            "connections": links}


def retrieve_history(case, limit):
    payload = build_history_payload(case)
    if not payload["functions"]:
        return HistoricalMatches([])
    data = _request_knowledge_api(payload)
    for key in ("experiences", "unmatched_functions"):
        if not isinstance(data.get(key), list) or not all(isinstance(x, dict) for x in data[key]):
            raise KnowledgeAPIError(f"历史架构接口缺少有效的 {key} 数组")
    results = HistoricalMatches([
        {k: x.get(k, "") for k in ("function_id", "reason_code", "reason")}
        for x in data["unmatched_functions"]
    ])
    seen = set()
    counts = {}
    for exp in data["experiences"]:
        fid, eid, version = (exp.get(k) for k in ("function_id", "experience_id", "version"))
        if not fid or not eid or version is None:
            raise KnowledgeAPIError("历史架构缺少功能 ID、案例 ID 或版本")
        key = (fid, eid, version)
        if key in seen or counts.get(fid, 0) >= config.KNOWLEDGE_MATCHES_PER_SIGNATURE:
            continue
        seen.add(key)
        counts[fid] = counts.get(fid, 0) + 1
        results.append({
            "match_order": len(results) + 1, "function_id": fid,
            "subgraph_id": eid, "architecture_id": eid, "view_id": version,
            "title": exp.get("experience_name") or eid, "version": version,
            "confidence": exp.get("confidence", 0), "rank": len(results) + 1,
            "description": _semantic_text([exp.get(k) for k in (
                "solution_principle", "solution_introduction", "solution_description"
            )])[:3000],
            "labels": {"functions": exp.get("capabilities", [])},
            "scenarios": exp.get("applicable_conditions", [])[:5],
            "architecture": _architecture_evidence(exp),
        })
        if len(results) >= limit:
            break
    print(f"[历史架构] 查询 {len(payload['functions'])} 个功能，保留 {len(results)} 条，未命中 {len(results.unmatched)} 个")
    return results


def retrieve_top_k_cases(current_case, db=None, k=None):
    """调用知识库POST /api/query并返回标准化matches。"""

    del db  # 兼容旧调用签名；新流程不再使用FAISS实例。

    start = time.perf_counter()
    top_k = _clamp_limit(
        k if k is not None else config.KNOWLEDGE_API_TOP_K
    )
    if config.KNOWLEDGE_API_URL.rstrip("/").endswith("/historical-architectures"):
        return retrieve_history(current_case, top_k)
    query_text = build_knowledge_query_text(current_case)

    if not query_text:
        print("[知识库API] 当前案例没有可检索文本")
        return []

    print("\n" + "=" * 60)
    print("开始调用知识库API")
    print(f"API：{config.KNOWLEDGE_API_URL}")
    print(f"limit：{top_k}")
    print(f"查询文本长度：{len(query_text)}")
    print("=" * 60)

    payload = build_knowledge_query_payload(
        current_case,
        query_text,
        top_k
    )

    print(
        "查询过滤："
        f"{json.dumps({key: value for key, value in payload.items() if key != 'text'}, ensure_ascii=False)}"
    )

    response_data = _request_knowledge_api(payload)
    matches = response_data.get("matches", [])

    if not isinstance(matches, list):
        raise KnowledgeAPIError("知识库API响应中的matches必须是数组")

    results = []
    seen = set()

    for order, match in enumerate(matches, start=1):
        if not isinstance(match, dict):
            continue

        normalized = _normalize_match(match, response_data, order)
        dedupe_key = normalized.get("subgraph_id") or (
            normalized.get("architecture_id"),
            normalized.get("view_id"),
            normalized.get("title")
        )

        if dedupe_key in seen:
            continue

        seen.add(dedupe_key)
        results.append(normalized)

        if len(results) >= top_k:
            break

    for item in results:
        print(
            "[知识库命中] "
            f"Top-{item.get('match_order', '')} | "
            f"{item.get('subgraph_id', '')} | "
            f"{item.get('title', '')} | "
            f"rank={item.get('rank', 0.0)}"
        )

    print(
        "[知识库API] "
        f"status={response_data.get('status', '')}，"
        f"scope={response_data.get('knowledge_scope', '')}，"
        f"terms={response_data.get('terms', [])}，"
        f"matches={len(results)}"
    )
    print(f"[耗时] 知识库API检索：{time.perf_counter() - start:.3f}秒")

    return results


def build_case_vector_database(history_cases: List[Dict[str, Any]]):
    """兼容旧导入路径；本地JSON/BGE/FAISS建库已经停用。"""

    del history_cases
    raise RuntimeError(
        "本地历史JSON/BGE/FAISS建库流程已停用，"
        "请使用KNOWLEDGE_API_URL配置的知识库API"
    )
