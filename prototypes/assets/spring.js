const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

const SpeechRecognition =
  window.SpeechRecognition || window.webkitSpeechRecognition;
const canvas = $("[data-poster-canvas]");
const posterDialog = $("[data-poster-dialog]");
const toastNode = $("[data-toast]");

let toastTimer;
let currentMode = "dialect";
let mediaRecorder;
let mediaStream;
let recognition;
let recording = false;
let recordedChunks = [];
let voiceUploadInProgress = false;
let dialectResult;
let posterSignature = "";

const riddleState = {
  current: null,
  excludes: [],
  score: 0,
  correct: 0,
  completed: 0,
  attempt: 1,
  hintsUsed: 0,
  answered: false,
  finished: false
};

function notify(message) {
  if (!toastNode) return;
  toastNode.textContent = message;
  toastNode.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toastNode.classList.remove("show"), 3400);
}

async function apiFetch(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {})
    }
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = payload.detail ?? payload;
    const message =
      typeof detail === "string" ? detail : detail?.message || "请求失败";
    throw new Error(message);
  }
  return payload;
}

async function apiUpload(path, formData) {
  const response = await fetch(path, { method: "POST", body: formData });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = payload.detail ?? payload;
    const message =
      typeof detail === "string" ? detail : detail?.message || "请求失败";
    throw new Error(message);
  }
  return payload;
}

function setBusy(button, busy, label = "正在点亮…") {
  if (!button) return;
  if (busy) {
    button.dataset.originalLabel = button.textContent;
    button.textContent = label;
    button.disabled = true;
  } else {
    button.textContent = button.dataset.originalLabel || button.textContent;
    button.disabled = false;
  }
}

async function loadStatus() {
  const apiStatus = $("[data-api-status]");
  const speechStatus = $("[data-speech-status]");
  try {
    const status = await apiFetch("/api/spring/status");
    if (apiStatus) {
      apiStatus.textContent = status.configured ? "Seeduplex 已配置" : "本地兜底";
    }
    if (speechStatus) {
      speechStatus.textContent = status.configured ? "端到端" : "仅文字";
    }
  } catch {
    if (apiStatus) apiStatus.textContent = "服务不可用";
    if (speechStatus) speechStatus.textContent = "不可用";
  }
}

function switchMode(mode) {
  const modeChanged = currentMode !== mode;
  currentMode = mode;
  if (modeChanged) {
    $("[data-spoken-input]").value = "";
    clearReply();
  }
  $$("[data-mode]").forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.mode === mode));
  });
  const dialect = mode === "dialect";
  $("[data-dialect-result-panel]").hidden = !dialect;
  $("[data-riddle-result-panel]").hidden = dialect;
  $("[data-dialect-extra]").hidden = !dialect;
  $("[data-stage-kicker]").textContent = dialect
    ? "乡音猜猜看 / DIALECT GUESS"
    : "新春猜灯谜 / RIDDLE GAME";
  $("[data-stage-chip]").textContent = dialect ? "AI 趣味猜测" : "三盏灯 · 三题";
  $("[data-lantern-label]").textContent = dialect ? "今日一句" : "提灯入局";
  $("[data-lantern-title]").textContent = dialect ? "乡音闹新春" : "灯谜照福来";
  $("[data-lantern-copy]").textContent = dialect
    ? "按下说完一句家乡话，看看哪里的灯笼先亮。"
    : "听题、想谜、开口作答。三盏灯都亮，福气自然来。";
  $("[data-input-label]").textContent = dialect
    ? "听到或输入的一句话"
    : "你的灯谜答案";
  $("[data-spoken-input]").placeholder = dialect
    ? "比如：阿拉今朝一道去白相，新年要老灵额。"
    : "比如：春联";
  $("[data-transcript-note]").textContent = dialect
    ? "录音会交给豆包 Seeduplex 转写并回应"
    : "语音答案会由豆包转写，判题仍按标准答案";
  $("[data-primary-action]").textContent = dialect
    ? "点亮乡音灯"
    : riddleState.current && !riddleState.answered
      ? "交卷"
      : "领取第一盏灯谜";
  $("[data-record-status]").textContent = dialect
    ? "5–15 秒就够，说得自然些更容易听出年味。"
    : "可以慢慢想；想好了再按下说话。";
  updatePosterButton();
}

function updatePosterButton() {
  const button = $("[data-poster-button]");
  const enabled =
    (currentMode === "dialect" && Boolean(dialectResult)) ||
    (currentMode === "riddle" && riddleState.finished);
  if (button) button.disabled = !enabled;
}

function appendTranscript(text) {
  const input = $("[data-spoken-input]");
  if (!input || !text) return;
  input.value = text.trim();
}

async function startRecording() {
  if (
    currentMode === "riddle" &&
    (!riddleState.current || riddleState.answered || riddleState.finished)
  ) {
    notify("先领取当前灯谜，再录语音作答。");
    return;
  }
  if (!navigator.mediaDevices?.getUserMedia) {
    notify("当前浏览器不能访问麦克风，请导入录音或直接输入文字。");
    $("[data-spoken-input]")?.focus();
    return;
  }
  try {
    if (!window.MediaRecorder) {
      notify("当前浏览器不能录音，请导入音频或直接输入文字。");
      return;
    }
    clearReply();
    recordedChunks = [];
    mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    mediaRecorder = new MediaRecorder(
      mediaStream,
      MediaRecorder.isTypeSupported("audio/webm")
        ? { mimeType: "audio/webm" }
        : undefined
    );
    const recorder = mediaRecorder;
    recorder.addEventListener("dataavailable", (event) => {
      if (event.data?.size) recordedChunks.push(event.data);
    });
    recorder.addEventListener("stop", () => {
      const blob = new Blob(recordedChunks, {
        type: recorder.mimeType || "audio/webm"
      });
      recordedChunks = [];
      if (blob.size > 0) submitVoiceBlob(blob);
    });
    recorder.start(500);
    recording = true;
    $("[data-record]").setAttribute("aria-pressed", "true");
    $("[data-record-label]").textContent = "正在听，点此停下";
    $("[data-lantern]").classList.add("listening");
    $("[data-record-status]").textContent =
      "正在听你说。停下后音频会交给豆包语音处理。";

    if (SpeechRecognition) {
      recognition = new SpeechRecognition();
      recognition.lang = "zh-CN";
      recognition.interimResults = true;
      recognition.continuous = false;
      recognition.onresult = (event) => {
        let text = "";
        for (let index = 0; index < event.results.length; index += 1) {
          text += event.results[index][0].transcript;
        }
        appendTranscript(text);
      };
      recognition.onerror = (event) => {
        if (event.error !== "aborted") {
          notify("语音识别没有听清，可以停下后直接修改文字。");
        }
      };
      recognition.onend = () => {
        if (recording) stopRecording();
      };
      recognition.start();
    } else {
      $("[data-record-status]").textContent =
        "正在录音；停下后由豆包完成转写和语音回应。";
    }
  } catch (error) {
    notify(`没有打开麦克风：${error.message}`);
    $("[data-spoken-input]")?.focus();
  }
}

function stopRecording() {
  recording = false;
  $("[data-record]").setAttribute("aria-pressed", "false");
  $("[data-record-label]").textContent = "按下说话";
  $("[data-lantern]").classList.remove("listening");
  $("[data-record-status]").textContent =
    "已停下，正在把录音交给豆包…";
  try {
    if (recognition && recognition.state !== "inactive") recognition.stop();
  } catch {
    // Recognition may already be inactive.
  }
  if (mediaRecorder?.state === "recording") mediaRecorder.stop();
  mediaStream?.getTracks().forEach((track) => track.stop());
  mediaStream = undefined;
  recognition = undefined;
}

$("[data-record]")?.addEventListener("click", () => {
  if (recording) stopRecording();
  else startRecording();
});

$$("[data-mode]").forEach((button) => {
  button.addEventListener("click", () => switchMode(button.dataset.mode));
});

$$("[data-example]").forEach((button) => {
  button.addEventListener("click", () => {
    if (currentMode === "dialect") {
      $("[data-spoken-input]").value = "阿拉今朝一道去白相，新年的灯笼老灵额。";
      $("[data-region-hint]").value = "家里过年会包春卷";
    } else {
      $("[data-spoken-input]").value = "鞭炮";
    }
    $("[data-spoken-input]").focus();
  });
});

$("[data-import-voice]")?.addEventListener("click", () => {
  $("[data-voice-file]")?.click();
});

$("[data-voice-file]")?.addEventListener("change", (event) => {
  const file = event.currentTarget.files?.[0];
  event.currentTarget.value = "";
  if (file) submitVoiceBlob(file);
});

function clearReply() {
  const player = $("[data-reply-player]");
  const audio = $("[data-reply-audio]");
  if (audio) {
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
  }
  if (player) player.hidden = true;
}

function showVoiceReply(payload) {
  const player = $("[data-reply-player]");
  const audio = $("[data-reply-audio]");
  if (!player || !audio || !payload.reply_url) return;
  $("[data-reply-text]").textContent =
    payload.assistant_text || "豆包的语音回应已返回。";
  player.hidden = false;
  audio.src = payload.reply_url;
  audio.play().catch(() => {
    notify("回复音频已生成，可点击播放器收听。");
  });
}

async function submitVoiceBlob(blob) {
  if (voiceUploadInProgress) return;
  if (
    currentMode === "riddle" &&
    (!riddleState.current || riddleState.answered || riddleState.finished)
  ) {
    notify("先领取当前灯谜，再录语音作答。");
    return;
  }

  const requestedMode = currentMode;
  const form = new FormData();
  form.append("file", blob, blob.name || "voice.webm");
  form.append("mode", requestedMode);
  form.append("client_transcript", $("[data-spoken-input]").value.trim());
  if (requestedMode === "dialect") {
    form.append("hint", $("[data-region-hint]").value.trim());
  } else {
    form.append("round_id", riddleState.current.round_id);
    form.append("attempt", String(riddleState.attempt));
    form.append("hints_used", String(riddleState.hintsUsed));
  }

  voiceUploadInProgress = true;
  let succeeded = false;
  const recordButton = $("[data-record]");
  recordButton.disabled = true;
  $("[data-record-status]").textContent =
    "豆包正在转写并准备语音回应，请稍等…";
  try {
    const payload = await apiUpload("/api/spring/voice", form);
    if (requestedMode !== currentMode) return;
    if (payload.user_text) {
      $("[data-spoken-input]").value = payload.user_text;
    }
    showVoiceReply(payload);
    if (requestedMode === "dialect") {
      renderDialect(payload.result);
      notify("豆包已经听懂并回应，乡音灯亮了。");
    } else {
      applyRiddleResult(payload.judgment, { clearInputOnWrong: false });
      notify("豆包已经转写你的答案，判题结果已更新。");
    }
    succeeded = true;
  } catch (error) {
    notify(`语音请求失败：${error.message}`);
    $("[data-spoken-input]")?.focus();
  } finally {
    voiceUploadInProgress = false;
    recordButton.disabled = false;
    $("[data-record-status]").textContent =
      succeeded && requestedMode === currentMode
        ? "语音回复已返回，可继续修改文字或再录一句。"
        : "语音请求没有完成，可重试或改用文字。";
  }
}

function renderDialect(result) {
  dialectResult = result;
  $("[data-dialect-empty]").hidden = true;
  $("[data-dialect-card]").hidden = false;
  $("[data-dialect-source]").textContent =
    result.source === "seeduplex"
      ? "豆包语音"
      : result.source === "doubao"
        ? "豆包判断"
        : "本地线索";
  $("[data-result-region]").textContent = result.region;
  $("[data-result-places]").innerHTML = result.places
    .map((place) => `<span>${escapeHtml(place)}</span>`)
    .join("");
  const confidence = Math.round(Number(result.confidence || 0) * 100);
  $("[data-result-confidence]").textContent = `${confidence}%`;
  $("[data-confidence-bar]").style.width = `${confidence}%`;
  $("[data-result-evidence]").innerHTML = result.evidence
    .map((item) => `<li>${escapeHtml(item)}</li>`)
    .join("");
  $("[data-result-fun-line]").textContent = result.fun_line;
  $("[data-result-blessing]").textContent = result.blessing;
  $("[data-result-notice]").textContent = result.notice;
  updatePosterButton();
}

async function submitDialect(button) {
  const transcript = $("[data-spoken-input]").value.trim();
  if (transcript.length < 2) {
    notify("先说一句家乡话，或者输入至少两个字。");
    $("[data-spoken-input]").focus();
    return;
  }
  setBusy(button, true, "正在听音辨味…");
  try {
    const result = await apiFetch("/api/spring/dialect", {
      method: "POST",
      body: JSON.stringify({
        transcript,
        self_reported_hint: $("[data-region-hint]").value.trim()
      })
    });
    renderDialect(result);
    notify(
      result.source === "doubao"
        ? "乡音灯亮了，豆包给出了文化区域线索。"
      : "乡音灯亮了，已根据方言词汇生成结果。"
    );
  } catch (error) {
    notify(`乡音判断失败：${error.message}`);
  } finally {
    setBusy(button, false);
  }
}

function resetRiddleView() {
  $("[data-riddle-empty]").hidden = Boolean(riddleState.current) || riddleState.finished;
  $("[data-riddle-live]").hidden = !riddleState.current || riddleState.finished;
  $("[data-riddle-final]").hidden = !riddleState.finished;
  $("[data-next-riddle]").hidden = !riddleState.answered;
  $("[data-riddle-score]").textContent = String(riddleState.score).padStart(3, "0");
  $("[data-riddle-correct]").textContent = `${riddleState.correct} / 3`;
  $("[data-riddle-round]").textContent = riddleState.finished
    ? "本局完成"
    : riddleState.current
      ? `第 ${riddleState.excludes.length} / 3 盏`
      : "未开始";
  $("[data-attempts-left]").textContent = String(
    riddleState.answered ? 0 : Math.max(0, 4 - riddleState.attempt)
  );
  $("[data-primary-action]").textContent =
    riddleState.finished
      ? "再猜一局"
      : riddleState.current && !riddleState.answered
      ? "交卷"
      : riddleState.current
        ? "答下一题"
        : "领取第一盏灯谜";
  $("[data-spoken-input]").disabled = riddleState.answered || riddleState.finished;
  updatePosterButton();
}

async function loadRiddle(button) {
  clearReply();
  setBusy(button, true, "正在挑灯谜…");
  try {
    const riddle = await apiFetch("/api/spring/riddle/start", {
      method: "POST",
      body: JSON.stringify({ exclude: riddleState.excludes })
    });
    riddleState.current = riddle;
    riddleState.excludes.push(riddle.id);
    riddleState.attempt = 1;
    riddleState.hintsUsed = 0;
    riddleState.answered = false;
    $("[data-riddle-empty]").hidden = true;
    $("[data-riddle-live]").hidden = false;
    $("[data-riddle-category]").textContent = riddle.category;
    $("[data-riddle-prompt]").textContent = riddle.prompt;
    $("[data-hint-box]").hidden = true;
    $("[data-riddle-feedback]").textContent = "想好了就写下答案。";
    $("[data-get-hint]").disabled = false;
    $("[data-spoken-input]").value = "";
    $("[data-spoken-input]").placeholder = "写下你的答案，比如：春联";
    resetRiddleView();
    $("[data-spoken-input]").focus();
  } catch (error) {
    notify(`灯谜没有点亮：${error.message}`);
  } finally {
    setBusy(button, false);
    resetRiddleView();
  }
}

function showHint() {
  if (!riddleState.current || riddleState.answered) return;
  const hintBox = $("[data-hint-box]");
  const hintText = $("[data-riddle-hint]");
  if (!hintBox.hidden) return;
  hintBox.hidden = false;
  hintText.textContent = riddleState.current.hint;
  riddleState.hintsUsed = Math.max(1, riddleState.hintsUsed);
  $("[data-get-hint]").disabled = true;
}

function applyRiddleResult(result, { clearInputOnWrong = true } = {}) {
  riddleState.score += result.score_delta;
  $("[data-riddle-feedback]").textContent = result.feedback;
  if (result.hint) {
    $("[data-hint-box]").hidden = false;
    $("[data-riddle-hint]").textContent = result.hint;
    riddleState.hintsUsed = Math.min(2, riddleState.hintsUsed + 1);
  }
  if (result.correct) {
    riddleState.correct += 1;
    riddleState.completed += 1;
    riddleState.answered = true;
    notify(`答对了，福气值 +${result.score_delta}。`);
  } else if (result.answer) {
    riddleState.completed += 1;
    riddleState.answered = true;
    $("[data-riddle-feedback]").textContent =
      `${result.feedback} 答案是「${result.answer}」。`;
    notify(`公布答案：${result.answer}`);
  } else {
    riddleState.attempt += 1;
    if (clearInputOnWrong) {
      $("[data-spoken-input]").value = "";
      $("[data-spoken-input]").focus();
    }
    notify("还没猜中，换一盏思路再试。");
  }
  resetRiddleView();
}

async function answerRiddle(button) {
  if (riddleState.finished) {
    restartRiddles();
    return;
  }
  if (!riddleState.current) {
    await loadRiddle(button);
    return;
  }
  if (riddleState.answered) {
    if (riddleState.completed >= 3) {
      finishRiddles();
    } else {
      await loadRiddle(button);
    }
    return;
  }
  const answer = $("[data-spoken-input]").value.trim();
  if (!answer) {
    notify("先写下或说出你的答案。");
    $("[data-spoken-input]").focus();
    return;
  }
  setBusy(button, true, "正在看灯…");
  try {
    const result = await apiFetch("/api/spring/riddle/answer", {
      method: "POST",
      body: JSON.stringify({
        round_id: riddleState.current.round_id,
        answer,
        attempt: riddleState.attempt,
        hints_used: riddleState.hintsUsed
      })
    });
    applyRiddleResult(result);
  } catch (error) {
    notify(`判题失败：${error.message}`);
  } finally {
    setBusy(button, false);
    resetRiddleView();
  }
}

function finishRiddles() {
  riddleState.finished = true;
  riddleState.current = null;
  const score = riddleState.score;
  let grade = "好事将近";
  let copy = "灯谜不必全中，热热闹闹就是好年。";
  if (score >= 240) {
    grade = "头彩锦鲤";
    copy = "会猜也会听，三盏灯都被你点亮了。";
  } else if (score >= 180) {
    grade = "福气满堂";
    copy = "灯谜有来有回，新的一年一定福气满堂。";
  } else if (score >= 100) {
    grade = "年味新星";
    copy = "已经摸到年味的门道，下一局一定更亮。";
  }
  $("[data-final-score]").textContent = String(score);
  $("[data-final-grade]").textContent = grade;
  $("[data-final-copy]").textContent = copy;
  $("[data-riddle-live]").hidden = true;
  $("[data-riddle-final]").hidden = false;
  $("[data-riddle-round]").textContent = "本局完成";
  $("[data-primary-action]").textContent = "再猜一局";
  resetRiddleView();
}

function restartRiddles() {
  Object.assign(riddleState, {
    current: null,
    excludes: [],
    score: 0,
    correct: 0,
    completed: 0,
    attempt: 1,
    hintsUsed: 0,
    answered: false,
    finished: false
  });
  $("[data-riddle-final]").hidden = true;
  $("[data-riddle-live]").hidden = true;
  $("[data-riddle-empty]").hidden = false;
  $("[data-riddle-feedback]").textContent = "想好了就写下答案。";
  $("[data-spoken-input]").value = "";
  resetRiddleView();
}

$("[data-primary-action]")?.addEventListener("click", (event) => {
  if (currentMode === "dialect") submitDialect(event.currentTarget);
  else answerRiddle(event.currentTarget);
});

$("[data-get-hint]")?.addEventListener("click", showHint);
$("[data-next-riddle]")?.addEventListener("click", (event) => {
  if (riddleState.completed >= 3) finishRiddles();
  else loadRiddle(event.currentTarget);
});
$("[data-restart-riddle]")?.addEventListener("click", restartRiddles);

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function posterData() {
  if (currentMode === "dialect" && dialectResult) {
    return {
      type: "dialect",
      kicker: "乡音猜猜看",
      title: dialectResult.region,
      subtitle: dialectResult.places.join(" · "),
      quote: dialectResult.blessing,
      detail: dialectResult.evidence.join(" / "),
      footer: "结果仅为 AI 趣味猜测，不用于识别真实身份或籍贯。",
      stamp: "乡音"
    };
  }
  if (currentMode === "riddle" && riddleState.finished) {
    const grade =
      riddleState.score >= 240
        ? "头彩锦鲤"
        : riddleState.score >= 180
          ? "福气满堂"
          : riddleState.score >= 100
            ? "年味新星"
            : "好事将近";
    return {
      type: "riddle",
      kicker: "新春猜灯谜",
      title: String(riddleState.score),
      subtitle: `${grade} · 答对 ${riddleState.correct} / 3`,
      quote: "三盏灯照新岁，万事都有好彩头。",
      detail: `福气值 ${riddleState.score} / 300`,
      footer: "小艺新春声场 · 提灯猜谜，开口迎春。",
      stamp: "福气"
    };
  }
  return null;
}

function drawPoster(data) {
  const context = canvas.getContext("2d");
  const width = canvas.width;
  const height = canvas.height;
  context.clearRect(0, 0, width, height);

  context.fillStyle = "#74151c";
  context.fillRect(0, 0, width, height);

  context.strokeStyle = "rgba(217, 168, 76, 0.13)";
  context.lineWidth = 1;
  for (let x = 0; x <= width; x += 36) {
    context.beginPath();
    context.moveTo(x, 0);
    context.lineTo(x, height);
    context.stroke();
  }
  for (let y = 0; y <= height; y += 36) {
    context.beginPath();
    context.moveTo(0, y);
    context.lineTo(width, y);
    context.stroke();
  }

  context.strokeStyle = "#d9a84c";
  context.lineWidth = 3;
  context.strokeRect(34, 34, width - 68, height - 68);
  context.lineWidth = 1;
  context.strokeRect(50, 50, width - 100, height - 100);

  context.fillStyle = "#f3e4c2";
  context.textAlign = "center";
  context.font = '700 27px "Microsoft YaHei", sans-serif';
  context.fillText("小艺新春声场", width / 2, 122);
  context.fillStyle = "rgba(243, 228, 194, 0.62)";
  context.font = '17px "Cascadia Mono", monospace';
  context.fillText("XIAOYI VOICE FESTIVAL / 2026", width / 2, 154);

  const centerX = width / 2;
  const centerY = 445;
  const radius = 235;
  context.beginPath();
  context.arc(centerX, centerY, radius, 0, Math.PI * 2);
  context.fillStyle = "#d83a24";
  context.fill();
  context.lineWidth = 8;
  context.strokeStyle = "#d9a84c";
  context.stroke();
  context.beginPath();
  context.arc(centerX, centerY, radius - 18, 0, Math.PI * 2);
  context.strokeStyle = "rgba(255, 241, 205, 0.34)";
  context.lineWidth = 2;
  context.stroke();

  context.fillStyle = "rgba(255, 241, 205, 0.68)";
  context.font = '20px "Cascadia Mono", monospace';
  context.fillText(data.kicker, centerX, centerY - 118);
  context.fillStyle = "#fff1cd";
  context.font = '700 66px "STSong", "Songti SC", serif';
  drawWrappedText(
    context,
    data.title,
    centerX,
    centerY - 42,
    620,
    76,
    2
  );
  context.fillStyle = "rgba(255, 241, 205, 0.82)";
  context.font = '700 27px "STSong", "Songti SC", serif';
  drawWrappedText(context, data.subtitle, centerX, centerY + 112, 570, 38, 2);

  context.fillStyle = "#f3e4c2";
  context.font = '700 34px "STSong", "Songti SC", serif';
  drawWrappedText(context, data.quote, centerX, 785, 690, 52, 3);
  context.fillStyle = "rgba(243, 228, 194, 0.64)";
  context.font = '20px "Microsoft YaHei", sans-serif';
  drawWrappedText(context, data.detail, centerX, 960, 680, 34, 3);

  context.fillStyle = "#d9a84c";
  context.fillRect(310, 1110, 280, 2);
  context.fillStyle = "#f3e4c2";
  context.font = '700 32px "STSong", "Songti SC", serif';
  context.fillText(data.stamp, centerX, 1184);
  context.fillStyle = "rgba(243, 228, 194, 0.46)";
  context.font = '16px "Microsoft YaHei", sans-serif';
  drawWrappedText(context, data.footer, centerX, 1308, 680, 28, 3);

  context.fillStyle = "rgba(217, 168, 76, 0.72)";
  context.font = '14px "Cascadia Mono", monospace';
  context.fillText("开口，就是年味。", centerX, 1370);
}

function drawWrappedText(context, text, x, y, maxWidth, lineHeight, maxLines) {
  const chars = [...String(text || "")];
  const lines = [];
  let current = "";
  for (const char of chars) {
    const test = current + char;
    if (context.measureText(test).width > maxWidth && current) {
      lines.push(current);
      current = char;
      if (lines.length === maxLines - 1) break;
    } else {
      current = test;
    }
  }
  if (current && lines.length < maxLines) lines.push(current);
  lines.forEach((line, index) => {
    context.fillText(line, x, y + index * lineHeight);
  });
}

async function makePoster() {
  const data = posterData();
  if (!data) {
    notify("完成当前玩法后才能生成新春卡。");
    return;
  }
  drawPoster(data);
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
  if (!blob) {
    notify("新春卡生成失败，请换用最新浏览器重试。");
    return;
  }
  const url = URL.createObjectURL(blob);
  const link = $("[data-download-poster]");
  if (posterSignature) URL.revokeObjectURL(link.href);
  link.href = url;
  link.download = `小艺新春声场-${data.kicker}.png`;
  posterSignature = url;
  if (posterDialog?.showModal) posterDialog.showModal();
  else posterDialog?.setAttribute("open", "");
}

$("[data-poster-button]")?.addEventListener("click", makePoster);
$$("[data-close-poster]").forEach((button) => {
  button.addEventListener("click", () => posterDialog?.close());
});

posterDialog?.addEventListener("click", (event) => {
  if (event.target === posterDialog) posterDialog.close();
});

window.addEventListener("beforeunload", () => {
  if (posterSignature) URL.revokeObjectURL(posterSignature);
  mediaStream?.getTracks().forEach((track) => track.stop());
  recording = false;
});

loadStatus();
switchMode("dialect");

