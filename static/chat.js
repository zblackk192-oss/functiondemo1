const chatForm = document.querySelector("#chatForm");
const question = document.querySelector("#question");
const messages = document.querySelector("#messages");
const storageKey = "functiondemo.chat.session";
const notes = document.querySelector("#memoryNotes");
const memoryStatus = document.querySelector("#memoryStatus");
let sessionId = null;

function rememberSession(id) {
    sessionId = id;
    try {
        if (id) localStorage.setItem(storageKey, id);
        else localStorage.removeItem(storageKey);
    } catch {
        memoryStatus.textContent = "浏览器存储不可用，刷新后无法恢复";
    }
}

async function memoryRequest(action, values = {}) {
    setChatBusy(true);
    try {
        const response = await fetch("/api/chat/" + action, {
            method: "POST", headers: {"Content-Type": "application/json"},
            body: JSON.stringify({session_id: sessionId, ...values})
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || "记忆操作失败");
        return data;
    } finally {
        setChatBusy(false);
    }
}
let saveButton = null;
let chatBusy = false;

function setChatBusy(busy) {
    chatBusy = busy;
    document.querySelectorAll(".chat button, #runButton").forEach(button => button.disabled = busy);
    question.readOnly = busy;
    notes.readOnly = busy;
}

function bubble(text, role = "assistant") {
    const item = document.createElement("div");
    item.className = "bubble " + role;
    item.textContent = text;
    messages.append(item);
    messages.scrollTop = messages.scrollHeight;
    return item;
}

function newConversation() {
    rememberSession(null);
    notes.value = "";
    memoryStatus.textContent = "";
    saveButton = null;
    messages.replaceChildren();
    question.value = "";
    bubble("我可以帮你梳理当前设计、查找相似案例，或生成补全方案。\n试试问我「哪些功能之间还缺少关联？」");
}

function showSavedPreview(status) {
    saveButton?.remove();
    saveButton = null;
    bubble("已保存这份方案，完整模型见下方。" +
        (status.success ? "已发布。" : status.enabled ? "下游发布失败。" : "未启用发布。"));
}

function renderPreview(item, data) {
    saveButton?.remove();
    item.append(document.createTextNode("\n分析重点：" + data.focus));
    for (const [key, label] of [["missingFunctions", "新增功能"], ["functionUpdates", "更新功能"], ["missingRelations", "新增关系"]]) {
        for (const change of data.preview[key] || []) {
            const details = document.createElement("details");
            const summary = document.createElement("summary");
            const name = key === "missingRelations"
                ? [change.source, change.relation_type, change.target].join(" → ")
                : change.name || change.id || "查看详情";
            summary.textContent = label + " · " + name;
            details.append(summary, document.createTextNode(JSON.stringify(change, null, 2)));
            item.append(details);
        }
    }
    if (!data.preview_id) return;
    saveButton = document.createElement("button");
    saveButton.textContent = "保存此方案并按配置发布";
    saveButton.onclick = () => runCompletion({session_id: sessionId, preview_id: data.preview_id});
    item.append(saveButton);
}

async function sendMessage(mode = "auto", text = question.value.trim()) {
    if (chatBusy || !text) return question.focus();
    setChatBusy(true);
    question.value = "";
    bubble(({preview: "预览补全 · ", search: "查知识库 · "}[mode] || "") + text, "user");
    const pending = bubble("正在处理…");
    try {
        const response = await fetch("/api/chat", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({message: text, session_id: sessionId, mode})
        });
        const data = await response.json();
        if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "请求失败，请重试");
        rememberSession(data.session_id);
        renderReply(pending, data);
    } catch (error) {
        pending.textContent = error.message;
        question.value = text;
    } finally {
        setChatBusy(false);
        messages.scrollTop = messages.scrollHeight;
        question.focus({preventScroll: true});
    }
}

chatForm.onsubmit = event => {
    event.preventDefault();
    sendMessage();
};
question.onkeydown = event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        chatForm.requestSubmit();
    }
};
document.querySelector("#summary").onclick = () => sendMessage("auto", "请概括当前设计的功能和关联关系。");
document.querySelector("#search").onclick = () => sendMessage("search", question.value.trim() || "查找当前设计的相似案例");
document.querySelector("#preview").onclick = () => sendMessage("preview", question.value.trim() || "全面检查当前设计中缺失的功能和关系");
document.querySelector("#chatReset").onclick = newConversation;

function renderReply(item, data) {
        item.textContent = data.reply;
        if (data.sources?.length) item.append(document.createTextNode("\n参考 · " + data.sources.join("、")));
        for (const missing of data.unmatched_functions || []) {
            item.append(document.createTextNode("\n未匹配 " + missing.function_id + " · " + missing.reason));
        }
        if (data.preview) renderPreview(item, data);
}

document.querySelector("#saveNotes").onclick = async () => {
    try {
        const result = await memoryRequest("memory", {notes: notes.value});
        rememberSession(result.session_id);
        notes.value = result.notes;
        memoryStatus.textContent = result.notes ? "已保存" : "已移除约束";
    } catch (error) {
        memoryStatus.textContent = error.message;
    }
};
notes.oninput = () => memoryStatus.textContent = "尚未保存";
document.querySelector("#forgetChat").onclick = async () => {
    if (!confirm("永久删除本次对话、约束和预览？已发布的结果不受影响。")) return;
    try {
        if (sessionId) await memoryRequest("forget");
        newConversation();
    } catch (error) {
        bubble(error.message);
    }
};

async function restoreConversation() {
    try {
        sessionId = localStorage.getItem(storageKey);
        if (!sessionId) return newConversation();
        const data = await memoryRequest("restore");
        notes.value = data.notes;
        memoryStatus.textContent = data.notes ? "已恢复约束" : "";
        for (const turn of data.turns) {
            bubble(turn.user, "user");
            renderReply(bubble(""), turn);
        }
        if (!data.turns.length) bubble("已恢复本次对话的长期约束。");
        messages.scrollTop = messages.scrollHeight;
    } catch (error) {
        bubble("未能恢复对话。" + error.message);
    }
}
restoreConversation();
