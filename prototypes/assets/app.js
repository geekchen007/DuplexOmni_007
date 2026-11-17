const toast = document.querySelector(".toast");
let toastTimer;

function showToast(message) {
  if (!toast) return;
  toast.textContent = message;
  toast.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("show"), 2600);
}

document.querySelectorAll("[data-toast]").forEach((button) => {
  button.addEventListener("click", () => showToast(button.dataset.toast));
});

document.querySelectorAll(".waveform").forEach((waveform) => {
  const seed = Number(waveform.dataset.seed || 7);
  const bars = Number(waveform.dataset.bars || 86);
  for (let index = 0; index < bars; index += 1) {
    const bar = document.createElement("span");
    const carrier = Math.sin((index + seed) * 0.33);
    const envelope = Math.sin((index / bars) * Math.PI);
    const noise = ((index * 17 + seed * 13) % 23) / 23;
    const height = 10 + Math.abs(carrier) * 48 * envelope + noise * 24;
    bar.style.setProperty("--h", `${Math.round(height)}%`);
    waveform.append(bar);
  }
});

document.querySelectorAll(".meter").forEach((meter) => {
  const values = [26, 42, 61, 47, 72, 34, 58, 79, 52, 68, 43, 55, 31, 49, 63, 37];
  values.forEach((value, index) => {
    const bar = document.createElement("span");
    bar.style.setProperty("--level", `${value}%`);
    bar.style.setProperty("--i", index);
    meter.append(bar);
  });
});

document.querySelectorAll("[data-mode-group]").forEach((group) => {
  const output = document.querySelector(group.dataset.modeOutput);
  group.querySelectorAll("[data-mode]").forEach((button) => {
    button.addEventListener("click", () => {
      group.querySelectorAll("[data-mode]").forEach((item) => {
        item.setAttribute("aria-pressed", String(item === button));
      });
      if (output) output.textContent = button.dataset.mode;
      showToast(`生产路线已切换为「${button.dataset.mode}」`);
    });
  });
});

document.querySelectorAll("[data-filter-group]").forEach((group) => {
  const target = document.querySelector(group.dataset.filterTarget);
  group.querySelectorAll("[data-filter]").forEach((button) => {
    button.addEventListener("click", () => {
      group.querySelectorAll("[data-filter]").forEach((item) => {
        item.setAttribute("aria-pressed", String(item === button));
      });
      const filter = button.dataset.filter;
      target?.querySelectorAll("[data-kind]").forEach((row) => {
        row.hidden = filter !== "all" && row.dataset.kind !== filter;
      });
    });
  });
});

const recordButton = document.querySelector("[data-record-toggle]");
const room = document.querySelector("[data-room]");
const timer = document.querySelector("[data-room-timer]");
const recordStatus = document.querySelector("[data-record-status]");
let recordSeconds = 18;
let recordTimer;

function paintTimer() {
  if (!timer) return;
  const minutes = String(Math.floor(recordSeconds / 60)).padStart(2, "0");
  const seconds = String(recordSeconds % 60).padStart(2, "0");
  timer.textContent = `${minutes}:${seconds}`;
}

recordButton?.addEventListener("click", () => {
  const isRecording = recordButton.dataset.recording === "true";
  recordButton.dataset.recording = String(!isRecording);
  room?.classList.toggle("recording", !isRecording);
  recordButton.textContent = isRecording ? "开始试录" : "暂停试录";
  if (recordStatus) recordStatus.textContent = isRecording ? "等待试录" : "试录进行中";
  clearInterval(recordTimer);
  if (!isRecording) {
    recordTimer = setInterval(() => {
      recordSeconds += 1;
      paintTimer();
    }, 1000);
    showToast("试录已开始，双端音轨正在本地独立采样");
  } else {
    showToast("试录已暂停，已上传分片保持不变");
  }
});

paintTimer();

document.querySelectorAll("[data-event]").forEach((button) => {
  button.addEventListener("click", () => {
    const list = button.closest(".event-list");
    list?.querySelectorAll("[data-event]").forEach((item) => {
      item.setAttribute("aria-pressed", String(item === button));
    });
    const eventName = button.querySelector("b")?.textContent || "当前事件";
    const eventTime = button.querySelector(".mono")?.textContent || "00:03.000";
    const title = document.querySelector("[data-event-title]");
    const time = document.querySelector("[data-event-time]");
    if (title) title.textContent = eventName;
    if (time) time.textContent = eventTime;
    showToast(`已跳到 ${eventTime} · ${eventName}`);
  });
});

document.querySelectorAll("[data-action-label]").forEach((button) => {
  button.addEventListener("click", () => {
    const group = button.parentElement;
    group?.querySelectorAll("[data-action-label]").forEach((item) => {
      item.setAttribute("aria-pressed", String(item === button));
    });
    showToast(`事件动作暂存为「${button.textContent.trim()}」`);
  });
});

document.querySelectorAll("[data-listen-mode]").forEach((button) => {
  button.addEventListener("click", () => {
    const group = button.parentElement;
    group?.querySelectorAll("[data-listen-mode]").forEach((item) => {
      item.setAttribute("aria-pressed", String(item === button));
    });
    showToast(`监听模式：${button.textContent.trim()}`);
  });
});

const scrubber = document.querySelector("[data-scrubber]");
scrubber?.addEventListener("input", () => {
  const playheads = document.querySelectorAll("[data-playhead]");
  playheads.forEach((playhead) => {
    playhead.style.setProperty("--play", `${scrubber.value}%`);
  });
});

const releaseChecks = [...document.querySelectorAll("[data-release-check]")];
const releaseButton = document.querySelector("[data-release-button]");

function updateReleaseButton() {
  if (!releaseButton) return;
  releaseButton.disabled = !releaseChecks.every((check) => check.checked);
}

releaseChecks.forEach((check) => check.addEventListener("change", updateReleaseButton));
updateReleaseButton();
