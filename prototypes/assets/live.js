const page = document.body.dataset.page;
const eventNames = {
  user_speech: "真人发言", stream_interruption: "服务端触发停播", stream_end: "通话结束",
  backchannel: "附和", interruption: "打断", interjection: "插问", pause: "等待",
  correction: "纠正", destination_change: "目的地变更", tool_result: "工具结果",
  human_utterance: "真人发言", clarification: "澄清", confirmation: "确认",
  task_update: "任务更新", cancel: "取消", topic_change: "话题切换"
};
const toastNode = document.querySelector(".toast");
let globalToastTimer;

function notify(message) {
  if (!toastNode) return;
  toastNode.textContent = message;
  toastNode.classList.add("show");
  clearTimeout(globalToastTimer);
  globalToastTimer = setTimeout(() => toastNode.classList.remove("show"), 3200);
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

async function apiFetch(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {
      ...(options.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...(options.headers || {})
    }
  });
  const contentType = response.headers.get("content-type") || "";
  const payload = contentType.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) {
    const detail = payload?.detail ?? payload;
    const message = typeof detail === "string" ? detail : detail?.message || JSON.stringify(detail);
    throw new Error(message);
  }
  return payload;
}

function formatDuration(ms) {
  const totalSeconds = Math.max(0, Number(ms || 0) / 1000);
  const minutes = String(Math.floor(totalSeconds / 60)).padStart(2, "0");
  const seconds = String(Math.floor(totalSeconds % 60)).padStart(2, "0");
  return `${minutes}:${seconds}`;
}

function formatTimecode(ms) {
  const totalMs = Math.max(0, Number(ms || 0));
  const minutes = String(Math.floor(totalMs / 60000)).padStart(2, "0");
  const seconds = String(Math.floor((totalMs % 60000) / 1000)).padStart(2, "0");
  const millis = String(Math.floor(totalMs % 1000)).padStart(3, "0");
  return `${minutes}:${seconds}.${millis}`;
}

function shortId(value) {
  return String(value || "").replace(/^session_|^release_/, "").slice(0, 12);
}

function statusBadge(status) {
  const labels = {
    draft: ["草稿", "ochre"],
    generating: ["生成中", "blue"],
    in_review: ["待人审", "teal"],
    approved: ["已通过", "success"],
    rework: ["待返工", "signal"],
    failed: ["失败", "signal"],
    published: ["已发布", "success"]
  };
  const [label, className] = labels[status] || [status || "未知", "plain"];
  return `<span class="badge ${className}">${escapeHtml(label)}</span>`;
}

async function loadModelStatus() {
  try {
    const health = await apiFetch("/api/health");
    document.querySelectorAll("[data-live-model]").forEach((node) => {
      node.textContent = health.models.chat_model;
    });
    document.querySelectorAll("[data-live-tts]").forEach((node) => {
      node.textContent = health.models.tts_model;
    });
    document.querySelectorAll("[data-live-asr]").forEach((node) => {
      node.textContent = health.models.asr_model;
    });
  } catch {
    document.querySelectorAll("[data-live-model]").forEach((node) => {
      node.textContent = "模型不可用";
    });
  }
}

async function initIndex() {
  const data = await apiFetch("/api/dashboard");
  const metrics = {
    events: data.events.toLocaleString("zh-CN"),
    hours: `${data.audio_hours.toFixed(2)}h`,
    pass: `${data.machine_pass.toFixed(1)}%`,
    pending: String(data.pending_events)
  };
  Object.entries(metrics).forEach(([key, value]) => {
    const node = document.querySelector(`[data-metric="${key}"]`);
    if (node) node.textContent = value;
  });

  const tbody = document.querySelector("[data-live-sessions]");
  if (tbody) {
    if (!data.recent_sessions.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="muted">还没有会话，先到任务台生成一条真实样本。</td></tr>`;
    } else {
      tbody.innerHTML = data.recent_sessions.map((session) => `
        <tr data-kind="${session.origin === "human" ? "human" : session.origin === "hybrid" ? "hybrid" : "synthetic"}">
          <td><strong>${escapeHtml(session.title)}</strong><br><span class="mono muted">${escapeHtml(shortId(session.id))}</span></td>
          <td>${escapeHtml(session.origin)}</td>
          <td>${session.event_count || 0} events</td>
          <td>${session.approved_events || 0} / ${session.event_count || 0}</td>
          <td>${session.status === "failed" ? 1 : 0}</td>
          <td>${statusBadge(session.status)}</td>
        </tr>
      `).join("");
    }
  }

  const exceptions = document.querySelector("[data-live-exceptions]");
  if (exceptions) {
    const problemSessions = data.recent_sessions.filter((item) => item.status !== "approved").slice(0, 3);
    if (problemSessions.length) {
      exceptions.innerHTML = problemSessions.map((session, index) => `
        <a class="exception" href="/qa-workbench.html?session=${encodeURIComponent(session.id)}">
          <span class="exception-code">${index === 0 ? "REV" : index === 1 ? "QA" : "SYS"}</span>
          <div>
            <b>${escapeHtml(session.title)} 仍待处理</b>
            <p>${escapeHtml(shortId(session.id))} · ${session.event_count || 0} events · ${escapeHtml(session.origin)}</p>
          </div>
          ${statusBadge(session.status)}
        </a>
      `).join("");
    } else {
      exceptions.innerHTML = `<article class="exception"><span class="exception-code">OK</span><div><b>当前没有阻断异常</b><p>所有已生成会话均已通过事件复核。</p></div><span class="badge success">健康</span></article>`;
    }
  }

  const release = data.latest_release;
  if (release) {
    const set = (selector, value) => {
      const node = document.querySelector(selector);
      if (node) node.textContent = value;
    };
    set("[data-release-id]", `RELEASE / ${shortId(release.id)}`);
    set("[data-release-hash]", `${release.manifest_hash.slice(0, 4)}…${release.manifest_hash.slice(-2)}`);
    set("[data-release-samples]", release.sample_count.toLocaleString("zh-CN"));
    set("[data-release-events]", release.event_count.toLocaleString("zh-CN"));
    const description = document.querySelector("[data-release-description]");
    if (description) {
      description.textContent = `包含 ${release.sample_count} 个会话、${release.event_count} 个已验收事件；训练与回归引用同一批可追溯音轨。`;
    }
  }
}

async function initScenarioExamples() {
  const template = document.querySelector("#template");
  const scenario = document.querySelector("#scenario");
  if (!template || !scenario) return;
  const catalog = await apiFetch("/assets/scenarios.json");
  const list = document.querySelector("[data-scenario-example-list]");
  const status = document.querySelector("[data-scenario-example-status]");
  template.replaceChildren();
  for (const category of new Set(catalog.map((item) => item.category))) {
    const group = document.createElement("optgroup");
    group.label = category;
    catalog.filter((item) => item.category === category).forEach((item) => {
      group.append(new Option(`${item.name} · ${item.id}`, item.id));
    });
    template.append(group);
  }

  const render = () => {
    const item = catalog.find((entry) => entry.id === template.value);
    list.dataset.scenarioExamples = item.id;
    list.innerHTML = item.examples.map((example, index) => `
      <article class="scenario-example">
        <h4>${String(index + 1).padStart(2, "0")} / ${escapeHtml(example.title)}</h4>
        <p>${escapeHtml(example.text)}</p>
        <button class="btn ghost" type="button" data-use-scenario>填入场景提示</button>
      </article>
    `).join("");
    document.querySelector("[data-template-version]").textContent = item.id;
    document.querySelector("[data-template-revision]").textContent = item.id.split("@")[1];
    document.querySelector("[data-user-role]").textContent = item.user_role;
    document.querySelector("[data-assistant-role]").textContent = item.assistant_role;
    document.querySelector("[data-scenario-goal]").textContent = item.goal;
    const profile = document.querySelector("#behavior-profile");
    if (profile && !profile.dataset.edited) {
      profile.value = { "backchannel@1": "backchannel", "pause-hold@1": "pause" }[item.id] || "rich";
    }
    if (!scenario.dataset.edited) {
      scenario.value = item.examples[0].text;
    }
    status.textContent = `当前展示：${item.name} · 3 条示例。${scenario.dataset.edited ? "已编辑的场景提示保持原文，请核对后选择新示例或继续修改。" : "已填入第一条示例，可选其他示例或修改。"}`;
  };
  template.addEventListener("change", render);
  list.addEventListener("click", (event) => {
    const button = event.target.closest("[data-use-scenario]");
    if (!button) return;
    const example = button.closest(".scenario-example");
    scenario.value = example.querySelector("p").textContent;
    scenario.dispatchEvent(new Event("input", { bubbles: true }));
    scenario.focus();
    status.textContent = `已填入：${example.querySelector("h4").textContent}。可修改提示后再创建任务。`;
  });
  render();
  template.disabled = false;
}

async function initTaskConsole() {
  document.querySelector("#behavior-profile")?.addEventListener("change", (event) => {
    event.currentTarget.dataset.edited = "true";
  });
  document.querySelector("#scenario")?.addEventListener("input", (event) => {
    event.currentTarget.dataset.edited = "true";
  });
  await initScenarioExamples();

  document.querySelectorAll("[data-create-batch]").forEach((button) => {
    button.disabled = false;
    button.addEventListener("click", async () => {
      const mode = document.querySelector("[data-mode][aria-pressed='true']")?.dataset.mode || "脚本合成";
      const payload = {
        title: document.querySelector("#template")?.selectedOptions[0]?.textContent.split(" · ")[0] || "自定义场景",
        template_version: document.querySelector("#template")?.value || "custom@1",
        behavior_profile: document.querySelector("#behavior-profile")?.value || "rich",
        mode,
        language: document.querySelector("#language")?.value?.startsWith("zh-CN +") ? "mixed" : "zh-CN",
        scenario: document.querySelector("#scenario")?.value || "",
        target_events: 3
      };
      setButtonsBusy("[data-create-batch]", true, "发布中…");
      try {
        const task = await apiFetch("/api/tasks", { method: "POST", body: JSON.stringify(payload) });
        if (mode === "真人双轨") {
          location.href = `/recording-room.html?task=${encodeURIComponent(task.id)}`;
          return;
        }
        if (mode === "混合生产") {
          location.href = `/hybrid-room.html?task=${encodeURIComponent(task.id)}`;
          return;
        }
        notify("任务已创建，正在调用 qwen-flash 与 qwen3-tts-flash，请等待约 20 秒…");
        const session = await apiFetch("/api/sessions/generate", {
          method: "POST",
          body: JSON.stringify({ task_id: task.id })
        });
        location.href = `/qa-workbench.html?session=${encodeURIComponent(session.id)}`;
      } catch (error) {
        notify(`生成失败：${error.message}`);
        setButtonsBusy("[data-create-batch]", false);
      }
    });
  });

}

function setButtonsBusy(selector, busy, label = "处理中…") {
  document.querySelectorAll(selector).forEach((button) => {
    if (busy) {
      button.dataset.originalText = button.textContent;
      button.textContent = label;
      button.disabled = true;
    } else {
      button.textContent = button.dataset.originalText || button.textContent;
      button.disabled = false;
    }
  });
}

let recordingSessionPromise;
let mediaRecorder;
let recordedChunks = [];
let pendingUserRecording;

async function ensureRecordingSession() {
  if (recordingSessionPromise) return recordingSessionPromise;
  const taskId = new URLSearchParams(location.search).get("task");
  const existingSession = new URLSearchParams(location.search).get("session");
  recordingSessionPromise = (async () => {
    if (existingSession) return apiFetch(`/api/sessions/${encodeURIComponent(existingSession)}`);
    const task = taskId ? await apiFetch(`/api/tasks/${encodeURIComponent(taskId)}`) : null;
    const payload = {
      task_id: taskId,
      title: task?.title || "独立用户录音",
      origin: "human",
      language: task?.language || "zh-CN"
    };
    return apiFetch("/api/sessions", { method: "POST", body: JSON.stringify(payload) });
  })().then((session) => {
    document.querySelectorAll("[data-room-session]").forEach((node) => {
      node.textContent = shortId(session.id);
    });
    return session;
  }).catch((error) => {
    recordingSessionPromise = undefined;
    throw error;
  });
  return recordingSessionPromise;
}

async function initRecordingRoom() {
  const room = document.querySelector("[data-room]");
  const button = document.querySelector("[data-live-record]");
  const timer = document.querySelector("[data-room-timer]");
  const status = document.querySelector("[data-record-status]");
  const next = document.querySelector("[data-record-next]");
  const submit = document.querySelector("[data-submit-live]");
  const preview = document.querySelector("[data-record-preview]");
  const audio = document.querySelector("[data-record-audio]");
  let seconds = 0;
  let timerInterval;
  let previewUrl;
  let captureState = "idle";
  let importing = false;

  const paint = () => {
    if (timer) timer.textContent = formatDuration(seconds * 1000);
  };

  const setCapture = (state, message) => {
    captureState = state;
    const busy = ["permission", "recording", "stopping", "uploading"].includes(state);
    const labels = {
      idle: ["准备好后，点击“开始录用户轨”。", "先确认已获录音授权，戴上耳机，避免环境声或助手外放串入麦克风。"],
      permission: ["正在请求麦克风权限…", "请在浏览器弹窗中允许使用麦克风。此时尚未开始录制。"],
      recording: ["正在录用户轨 · 助手不自动播报", "按上方场景自然说话；说完点击“停止录音”。此时还没有上传音频。"],
      stopping: ["正在整理录音…", "请稍候，完成后即可试听。"],
      review: ["用户轨已录好，先试听确认。", "确认后点击“提交用户轨并转写”。需要助手声音时，请先导入助手轨；仅提交用户轨会用静音补齐另一轨。"],
      uploading: ["正在上传用户轨并转写…", "请保持页面打开，完成后自动进入此会话的质检页。"]
    };
    if (status) status.textContent = message || labels[state][0];
    if (next) next.textContent = labels[state][1];
    button.textContent = state === "recording" ? "停止录音" : pendingUserRecording ? "重录用户轨" : "开始录用户轨";
    button.disabled = importing || ["permission", "stopping", "uploading"].includes(state);
    button.setAttribute("aria-pressed", String(state === "recording"));
    submit.disabled = importing || busy || !pendingUserRecording;
    submit.textContent = state === "uploading" ? "上传与转写中…" : "提交用户轨并转写 →";
    preview.hidden = !pendingUserRecording || busy;
    document.querySelectorAll("[data-upload-track], [data-track-file]").forEach((node) => {
      node.disabled = importing || busy;
    });
    room?.classList.toggle("recording", state === "recording");
    document.querySelector("[data-record-light]")?.classList.toggle("on", state === "recording");
  };

  const showReviewLink = (session) => {
    const link = document.querySelector("[data-recording-review]");
    link.href = `qa-workbench.html?session=${encodeURIComponent(session.id)}`;
    link.hidden = false;
  };

  paint();
  setCapture("idle");

  button?.addEventListener("click", async () => {
    if (mediaRecorder?.state === "recording") {
      setCapture("stopping");
      mediaRecorder.stop();
      return;
    }
    audio.pause();
    setCapture("permission");
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      recordedChunks = [];
      let recordingFailed = false;
      mediaRecorder = new MediaRecorder(stream, { mimeType: MediaRecorder.isTypeSupported("audio/webm") ? "audio/webm" : "" });
      mediaRecorder.addEventListener("dataavailable", (event) => {
        if (event.data.size) recordedChunks.push(event.data);
      });
      mediaRecorder.addEventListener("stop", () => {
        clearInterval(timerInterval);
        stream.getTracks().forEach((track) => track.stop());
        if (recordingFailed) return;
        if (!recordedChunks.length) {
          setCapture(pendingUserRecording ? "review" : "idle", "没有收到录音，请检查输入设备后重试。原有录音保留。");
          return;
        }
        pendingUserRecording = new Blob(recordedChunks, { type: mediaRecorder.mimeType || "audio/webm" });
        if (previewUrl) URL.revokeObjectURL(previewUrl);
        previewUrl = URL.createObjectURL(pendingUserRecording);
        audio.src = previewUrl;
        setCapture("review");
      });
      mediaRecorder.addEventListener("error", () => {
        recordingFailed = true;
        clearInterval(timerInterval);
        stream.getTracks().forEach((track) => track.stop());
        setCapture(pendingUserRecording ? "review" : "idle", "录制中断，请检查麦克风后重试。原有录音保留。");
      });
      mediaRecorder.start(500);
      seconds = 0;
      paint();
      timerInterval = setInterval(() => {
        seconds += 1;
        paint();
      }, 1000);
      setCapture("recording");
    } catch (error) {
      clearInterval(timerInterval);
      stream?.getTracks().forEach((track) => track.stop());
      setCapture(pendingUserRecording ? "review" : "idle", `无法录音：${error.message}。请允许麦克风权限，或在右侧导入音频。`);
    }
  });

  document.querySelector("[data-submit-live]")?.addEventListener("click", async () => {
    if (!pendingUserRecording) {
      notify("还没有可提交的本地录音。");
      return;
    }
    audio.pause();
    setCapture("uploading");
    try {
      const session = await ensureRecordingSession();
      const form = new FormData();
      form.append("file", pendingUserRecording, "user.webm");
      const result = await apiFetch(`/api/sessions/${session.id}/tracks/user`, {
        method: "POST",
        body: form
      });
      notify(`上传完成，ASR 已生成 ${result.transcript?.length || 0} 条转写。`);
      location.href = `/qa-workbench.html?session=${encodeURIComponent(result.id)}`;
    } catch (error) {
      setCapture("review", `上传失败：${error.message}。录音仍保留在本页，可试听或重试提交。`);
    }
  });

  document.querySelectorAll("[data-track-file]").forEach((input) => {
    input.addEventListener("change", () => {
      const file = input.files?.[0];
      const label = document.querySelector(`[data-file-label="${input.dataset.trackFile}"]`);
      if (label) label.textContent = file ? file.name : "未选择文件";
    });
  });

  document.querySelectorAll("[data-upload-track]").forEach((button) => {
    button.addEventListener("click", async () => {
      const actor = button.dataset.uploadTrack;
      const input = document.querySelector(`[data-track-file="${actor}"]`);
      const file = input?.files?.[0];
      if (!file) {
        notify("请先选择一个音频文件。");
        return;
      }
      importing = true;
      setCapture(captureState);
      const uploadStatus = document.querySelector(`[data-track-upload-status="${actor}"]`);
      uploadStatus.textContent = "正在上传与转写，请保持页面打开…";
      setButtonsBusy(`[data-upload-track="${actor}"]`, true, "上传与转写中…");
      try {
        const session = await ensureRecordingSession();
        const form = new FormData();
        form.append("file", file, file.name);
        const result = await apiFetch(`/api/sessions/${session.id}/tracks/${actor}`, {
          method: "POST",
          body: form
        });
        showReviewLink(result);
        uploadStatus.textContent = `${actor === "user" ? "用户" : "助手"}轨上传成功。${result.model_meta?.asr_warning ? "转写未完成，请在质检中检查 ASR 警告。" : "请在质检中核对音频与转写。"}`;
        notify(`${actor === "user" ? "用户" : "助手"}轨已上传并完成规范化。`);
      } catch (error) {
        uploadStatus.textContent = `上传失败：${error.message}。请重试。`;
        notify(`上传失败：${error.message}`);
      } finally {
        setButtonsBusy(`[data-upload-track="${actor}"]`, false);
        importing = false;
        setCapture(captureState);
      }
    });
  });

  const params = new URLSearchParams(location.search);
  const sessionId = params.get("session");
  const taskId = params.get("task");
  if (sessionId || taskId) {
    const source = document.querySelector("[data-scene-source]");
    const scenario = document.querySelector("[data-recording-scenario]");
    source.textContent = "场景加载中…";
    try {
      const context = sessionId
        ? await apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}`)
        : await apiFetch(`/api/tasks/${encodeURIComponent(taskId)}`);
      document.querySelector("[data-recording-title]").textContent = context.title;
      scenario.textContent = context.scenario || "此会话未记录场景，请与另一位录制者先确认台词和角色分工。";
      source.textContent = sessionId ? "来自当前会话" : "来自所选任务";
      if (sessionId) {
        document.querySelectorAll("[data-room-session]").forEach((node) => {
          node.textContent = shortId(context.id);
        });
        if (context.tracks?.tracks) showReviewLink(context);
      }
    } catch (error) {
      source.textContent = "场景加载失败";
      scenario.textContent = `无法获取关联场景：${error.message}。请刷新重试或返回任务台确认，避免按错误场景录制。`;
    }
  }
}

let activeSession;
let activeEvent;

async function loadQaSession() {
  const sessionId =
    new URLSearchParams(location.search).get("session") ||
    (await apiFetch("/api/sessions")).find((item) => item.origin === "synthetic" && item.status !== "failed")?.id ||
    (await apiFetch("/api/sessions/latest")).id;
  return apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}`);
}

async function initQaWorkbench() {
  activeSession = await loadQaSession();
  activeEvent = activeSession.events[0];
  updateQaHeader();
  renderQaEvents();
  renderTranscript();
  renderActiveEvent();
  setupAudio();
  loadRealWaveforms();

  document.querySelector("[data-approve-current]")?.addEventListener("click", () => {
    patchActiveEvent({ status: "approved" });
  });
  document.querySelector("[data-save-event]")?.addEventListener("click", () => {
    patchActiveEvent({ status: "pending" });
  });
  document.querySelector("[data-rework-event]")?.addEventListener("click", () => {
    patchActiveEvent({ status: "rework" });
  });
}

function updateQaHeader() {
  document.querySelectorAll("[data-session-title]").forEach((node) => {
    node.textContent = activeSession.title;
  });
  document.querySelectorAll("[data-session-id]").forEach((node) => {
    node.textContent = shortId(activeSession.id);
  });
  document.querySelectorAll("[data-session-status]").forEach((node) => {
    node.innerHTML = statusBadge(activeSession.status);
  });
  document.querySelectorAll("[data-session-origin]").forEach((node) => {
    node.textContent = activeSession.origin;
  });
  const modelSummary = document.querySelector("[data-model-summary]");
  if (modelSummary) {
    modelSummary.textContent = `${activeSession.model_meta?.speech_model || activeSession.model_meta?.chat_model || "chat"} / ${["human_ai_manual_capture", "human_ai_streaming"].includes(activeSession.model_meta?.capture_mode) ? "真人 × AI 实际交互" : "剧本生成"}`;
  }
  const ttsSummary = document.querySelector("[data-tts-summary]");
  if (ttsSummary) {
    ttsSummary.textContent = `${activeSession.model_meta?.speech_model || activeSession.model_meta?.tts_model || "tts"} / ${activeSession.model_meta?.provider === "doubao-seeduplex" ? "豆包原生语音 · 用户真人" : activeSession.model_meta?.capture_mode === "human_ai_manual_capture" ? "助手音色 · 用户真人" : "双音色"}`;
  }
}

function renderQaEvents() {
  const list = document.querySelector(".event-list");
  if (!list) return;
  list.innerHTML = `
    <div class="event-list-head">Decision points / ${activeSession.events.length}</div>
    ${activeSession.events.map((event) => `
      <button class="event-item" type="button" data-live-event="${escapeHtml(event.id)}" aria-pressed="${event.id === activeEvent?.id}">
        <span class="mono">${formatTimecode(event.start_ms)}–${formatTimecode(event.end_ms)}</span>
        <b>${escapeHtml(eventNames[event.type] || event.type)}</b>
        <span>${escapeHtml(event.actor)} · ${escapeHtml(event.expected_action)} · ${escapeHtml(event.status)}</span>
      </button>
    `).join("")}
  `;
  list.querySelectorAll("[data-live-event]").forEach((button) => {
    button.addEventListener("click", () => {
      activeEvent = activeSession.events.find((item) => item.id === button.dataset.liveEvent);
      list.querySelectorAll("[data-live-event]").forEach((item) => {
        item.setAttribute("aria-pressed", String(item === button));
      });
      renderActiveEvent();
      seekToEvent(activeEvent);
    });
  });
  renderEventBand();
}

function renderEventBand() {
  const band = document.querySelector(".event-band");
  if (!band) return;
  const duration = Math.max(activeSession.tracks?.duration_ms || 1, 1);
  band.innerHTML = activeSession.events.map((event) => {
    const left = Math.min(96, Math.max(0, (event.start_ms / duration) * 100));
    const width = Math.max(4, Math.min(30, ((Math.max(event.end_ms - event.start_ms, 200)) / duration) * 100));
    const kind = ["correction", "destination_change", "interruption", "interjection"].includes(event.type) ? "correction" : event.type === "tool_result" ? "tool" : "";
    return `<i class="${kind}" style="--left:${left}%;--width:${width}%">${escapeHtml(eventNames[event.type] || event.type)}</i>`;
  }).join("");
}

function renderTranscript() {
  const tbody = document.querySelector("[data-live-transcript]");
  if (!tbody) return;
  tbody.innerHTML = (activeSession.transcript || []).map((turn) => `
    <tr>
      <td class="mono">${formatTimecode(turn.start_ms || 0)}</td>
      <td>${escapeHtml(turn.actor)}</td>
      <td>${escapeHtml(turn.text)}${turn.playback_truncated ? '<br><span class="badge ochre">生成全文 · 播放已截断，非逐词转写</span>' : ""}${turn.asr_warning ? `<br><span class="badge ochre">${escapeHtml(turn.asr_warning)}</span>` : ""}</td>
    </tr>
  `).join("") || `<tr><td colspan="3" class="muted">当前会话没有转写。</td></tr>`;
}

function renderActiveEvent() {
  if (!activeEvent) return;
  const title = document.querySelector("[data-event-title]");
  const time = document.querySelector("[data-event-time]");
  const badge = document.querySelector("[data-active-event-badge]");
  if (title) title.textContent = `${eventNames[activeEvent.type] || activeEvent.type} · ${activeEvent.actor}`;
  if (time) time.textContent = `${formatTimecode(activeEvent.start_ms)}–${formatTimecode(activeEvent.end_ms)}`;
  if (badge) badge.textContent = `事件 ${shortId(activeEvent.id)} · ${activeEvent.type}`;
  document.querySelectorAll("[data-action-label]").forEach((button) => {
    button.setAttribute("aria-pressed", String(button.textContent.trim().toLowerCase() === activeEvent.expected_action));
  });
  const observations = document.querySelector(".obs-list");
  if (observations) {
    const details = activeEvent.details || {};
    const expectedWindow = details.expected_stop_window_ms || [];
    const targetStop = document.querySelector("[data-target-stop]");
    const observedStop = document.querySelector("[data-observed-stop]");
    if (targetStop) {
      targetStop.textContent = expectedWindow.length === 2
        ? `${(expectedWindow[0] / 1000).toFixed(2)}–${(expectedWindow[1] / 1000).toFixed(2)} s`
        : "未记录";
    }
    if (observedStop) {
      observedStop.textContent = details.observed_stop_ms == null
        ? "未记录"
        : `${(details.observed_stop_ms / 1000).toFixed(2)} s`;
    }
    observations.innerHTML = `
      <div><dt>Expected action</dt><dd>${escapeHtml(activeEvent.expected_action)}</dd></div>
      <div><dt>Observed action</dt><dd>${escapeHtml(activeEvent.actual_action || "pending")}</dd></div>
      <div><dt>观测来源</dt><dd>${escapeHtml({ seeduplex_stream: "豆包连续流 · 浏览器播放记录", human_ai_manual_capture: "真人 × AI 采集", synthetic_schedule: "合成调度 · 非真实停播测量" }[details.observation_source] || details.observation_source || "未记录")}</dd></div>
      <div><dt>触发来源</dt><dd>${escapeHtml({ operator_button: "人工按钮 · 非模型自主判断", provider_asr_started: "豆包识别到发言 · 非语义事件分类", provider_asr: "豆包实时转写" }[details.trigger_source] || "剧本 / 场景事件")}</dd></div>
      <div><dt>Expected stop window</dt><dd>${escapeHtml((details.expected_stop_window_ms || []).join("–") || "n/a")} ms</dd></div>
      <div><dt>Observed stop</dt><dd>${escapeHtml(details.observed_stop_ms ?? "n/a")} ms</dd></div>
      <div><dt>Revision</dt><dd>${escapeHtml(activeEvent.revision)}</dd></div>
    `;
  }
}

async function patchActiveEvent({ status }) {
  if (!activeEvent) return;
  const selectedAction =
    document.querySelector("[data-action-label][aria-pressed='true']")?.textContent?.trim().toLowerCase() ||
    activeEvent.expected_action;
  try {
    activeSession = await apiFetch(
      `/api/sessions/${activeSession.id}/events/${activeEvent.id}`,
      {
        method: "PATCH",
        body: JSON.stringify({
          revision: activeEvent.revision,
          expected_action: selectedAction,
          status,
          reviewer: "operator",
          review_note: status === "rework" ? "operator requested rework" : "reviewed in workbench"
        })
      }
    );
    activeEvent = activeSession.events.find((item) => item.id === activeEvent.id) || activeSession.events[0];
    updateQaHeader();
    renderQaEvents();
    renderActiveEvent();
    notify(status === "approved" ? "当前事件已通过。" : status === "rework" ? "当前事件已退回返工。" : "修订已保存。");
  } catch (error) {
    notify(`保存失败：${error.message}`);
  }
}

function setupAudio() {
  const audio = document.querySelector("[data-live-audio]");
  const mixUrl = activeSession.tracks?.tracks?.mix?.url;
  if (!audio || !mixUrl) return;
  audio.src = mixUrl;
  let context;
  audio.addEventListener("play", () => {
    try {
      if (!context) {
        context = new AudioContext();
        const centered = context.createGain();
        centered.channelCount = 1;
        centered.channelCountMode = "explicit";
        centered.channelInterpretation = "speakers";
        // Downmix the role-separated file for listening; keep source files intact.
        context.createMediaElementSource(audio).connect(centered).connect(context.destination);
      }
      context.resume().catch(() => {
        audio.pause();
        notify("双耳试听未能启动，请再次点击播放。");
      });
    } catch (error) {
      audio.pause();
      notify(`双耳试听无法启动：${error.message}`);
    }
  });
  const scrubber = document.querySelector("[data-scrubber]");
  const duration = activeSession.tracks.duration_ms || 1;
  audio.addEventListener("timeupdate", () => {
    const percent = Math.min(100, (audio.currentTime * 1000 / duration) * 100);
    document.querySelectorAll("[data-playhead]").forEach((node) => {
      node.style.setProperty("--play", `${percent}%`);
    });
    if (scrubber) scrubber.value = String(percent);
  });
  scrubber?.addEventListener("input", () => {
    audio.currentTime = (Number(scrubber.value) / 100) * duration / 1000;
  });
}

function seekToEvent(event) {
  const audio = document.querySelector("[data-live-audio]");
  if (audio && event) audio.currentTime = event.start_ms / 1000;
}

async function loadRealWaveforms() {
  const tracks = activeSession.tracks?.tracks || {};
  await Promise.all([
    drawWaveform(tracks.assistant?.url, document.querySelector(".waveform[data-seed='11']")),
    drawWaveform(tracks.user?.url, document.querySelector(".waveform[data-seed='24']"))
  ]);
}

async function drawWaveform(url, container) {
  if (!url || !container) return;
  try {
    const response = await fetch(url);
    if (!response.ok) return;
    const bytes = await response.arrayBuffer();
    const context = new AudioContext();
    const buffer = await context.decodeAudioData(bytes);
    const channel = buffer.getChannelData(0);
    const bars = 96;
    const block = Math.max(1, Math.floor(channel.length / bars));
    container.innerHTML = "";
    for (let index = 0; index < bars; index += 1) {
      let peak = 0;
      for (let offset = 0; offset < block; offset += Math.max(1, Math.floor(block / 24))) {
        peak = Math.max(peak, Math.abs(channel[index * block + offset] || 0));
      }
      const bar = document.createElement("span");
      bar.style.setProperty("--h", `${Math.max(4, Math.min(100, peak * 190))}%`);
      container.append(bar);
    }
    await context.close();
  } catch {
    // Keep the deterministic fallback waveform when decoding is unavailable.
  }
}

async function initReleaseCompiler() {
  const [dashboard, releases] = await Promise.all([
    apiFetch("/api/dashboard"),
    apiFetch("/api/releases")
  ]);
  const latest = releases[0] || dashboard.latest_release;
  if (latest) {
    const set = (selector, value) => {
      const node = document.querySelector(selector);
      if (node) node.textContent = value;
    };
    set("[data-release-title]", latest.name || "route-interrupt");
    set("[data-release-kicker]", `Release / ${latest.id.slice(-15)}`);
    set("[data-release-side-id]", shortId(latest.id));
    set("[data-release-samples]", latest.sample_count.toLocaleString("zh-CN"));
    set("[data-release-events]", latest.event_count.toLocaleString("zh-CN"));
    set("[data-release-hash]", `${latest.manifest_hash.slice(0, 4)}…${latest.manifest_hash.slice(-2)}`);
    const releaseData = latest.release || {};
    const audioHours = Number(releaseData.audio_ms || 0) / 3_600_000;
    set("[data-release-audio]", `${audioHours.toFixed(2)}h`);
    set("[data-release-audio-artifact]", `${audioHours.toFixed(2)}h`);
    set("[data-release-events-artifact]", latest.event_count.toLocaleString("zh-CN"));
    set("[data-release-train]", Number(releaseData.split?.train || 0).toLocaleString("zh-CN"));
    set("[data-release-test]", Number(releaseData.split?.test || 0).toLocaleString("zh-CN"));
    set("[data-release-regression]", Number(releaseData.split?.test || 0).toLocaleString("zh-CN"));

    const eventCounts = releaseData.event_counts || {};
    const knownTypes = new Set(["correction", "destination_change", "tool_result"]);
    const otherCount = Object.entries(eventCounts)
      .filter(([type]) => !knownTypes.has(type))
      .reduce((total, [, count]) => total + count, 0);
    const maxCount = Math.max(1, ...Object.values(eventCounts), otherCount);
    document.querySelectorAll("[data-coverage-row]").forEach((row) => {
      const type = row.dataset.coverageRow;
      const count = type === "other" ? otherCount : Number(eventCounts[type] || 0);
      const countNode = row.querySelector("[data-coverage-count]");
      if (countNode) countNode.textContent = count.toLocaleString("zh-CN");
      const track = row.querySelector(".coverage-track");
      if (track) {
        const width = Math.round((count / maxCount) * 100);
        track.innerHTML = `<span style="--a:${width}%"></span><span style="--b:${100 - width}%"></span>`;
      }
    });

    const detail = document.querySelector("[data-live-release-detail]");
    if (detail) {
      const rows = [
        ["Session", latest.sample_count, "已纳入"],
        ["Events", latest.event_count, "全部通过"],
        ["Audio", `${audioHours.toFixed(2)}h`, "文件完整"],
        ["Train", releaseData.split?.train || 0, "固定切分"],
        ["Test", releaseData.split?.test || 0, "独立回归"],
        ["Manifest hash", latest.manifest_hash.slice(0, 12), "可复现"]
      ];
      detail.innerHTML = rows.map(([label, value, verdict]) => `
        <tr>
          <td><strong>${escapeHtml(label)}</strong></td>
          <td class="mono">${escapeHtml(value)}</td>
          <td><span class="badge success">${escapeHtml(verdict)}</span></td>
        </tr>
      `).join("");
    }

    const actions = document.querySelector(".page-head .actions");
    if (actions && !document.querySelector("[data-download-release]")) {
      const link = document.createElement("a");
      link.className = "btn ghost";
      link.dataset.downloadRelease = "true";
      link.href = latest.release.download_url;
      link.textContent = "下载 ZIP";
      actions.append(link);
    }
  }

  document.querySelector("[data-release-button]")?.addEventListener("click", async () => {
    const button = document.querySelector("[data-release-button]");
    setButtonsBusy("[data-release-button]", true, "编译中…");
    try {
      const release = await apiFetch("/api/releases", {
        method: "POST",
        body: JSON.stringify({ name: "route-interrupt", language: "zh-CN" })
      });
      notify(`发布完成：${release.id}`);
      location.href = `/release-compiler.html?release=${encodeURIComponent(release.id)}`;
    } catch (error) {
      notify(`发布失败：${error.message}`);
      setButtonsBusy("[data-release-button]", false);
      button.disabled = true;
    }
  });
}

document.addEventListener("DOMContentLoaded", async () => {
  if (page !== "hybrid") loadModelStatus();
  try {
    if (page === "index") await initIndex();
    if (page === "task") await initTaskConsole();
    if (page === "recording") await initRecordingRoom();
    if (page === "qa") await initQaWorkbench();
    if (page === "release") await initReleaseCompiler();
  } catch (error) {
    notify(`页面数据加载失败：${error.message}`);
  }
});
