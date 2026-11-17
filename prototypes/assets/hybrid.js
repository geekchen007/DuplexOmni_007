{
  const field = (name) => document.querySelector(`[data-hybrid-${name}]`);
  const status = (text) => { field("status").textContent = text; };
  let task, socket, stream, captureContext, playbackContext, worklet, sessionId;
  let active = false, ending = false, muted = false, muting = false, origin = 0, epoch, nextTime = 0;
  let lastChunk = 0, frames = 0, stopAck, reportTimer, limitTimer;
  const playing = new Map(), transcripts = new Map();
  let reports = [];
  const elapsed = () => Math.max(0, performance.now() - origin);
  const send = (event) => {
    if (socket?.readyState !== WebSocket.OPEN) throw new Error("语音连接已断开");
    socket.send(JSON.stringify(event));
  };
  const update = () => {
    field("start").disabled = !task || active || ending || Boolean(sessionId);
    field("mute").disabled = !active || ending || muting;
    field("finish").disabled = !active || ending || muting;
    field("mute").textContent = muted ? "恢复麦克风" : "静音麦克风";
    field("playing").textContent = !active ? (sessionId ? "通话已结束" : "尚未接通") : playing.size ? "豆包正在流式播放" : "正在倾听";
    field("coverage").textContent = active
      ? `通话 ${Math.floor(elapsed() / 1000)} 秒 · ${muted ? "麦克风已静音" : "正在持续录音，可直接说话"}`
      : sessionId ? "录音已停止，可通过下方链接检查保存结果。" : "点击开始并授权后，才会采集麦克风。";
  };
  const flushReports = () => {
    while (reports.length) {
      const batch = reports.slice(0, 64);
      send({ type: "playback", records: batch });
      reports.splice(0, batch.length);
    }
  };
  const report = (item, reason) => {
    if (!playing.delete(item.id)) return;
    item.source.onended = null;
    const samples = reason === "ended" ? item.samples
      : Math.min(item.samples, Math.max(0, Math.floor((playbackContext.currentTime - item.when) * 24000)));
    reports.push({ id: item.id, start_ms: item.start_ms, played_samples: samples, reason });
    if (reason !== "ended") item.source.stop();
    update();
  };
  const clearPlayback = (reason) => {
    for (const item of [...playing.values()]) report(item, reason);
    nextTime = 0;
    flushReports();
  };
  const play = (event) => {
    lastChunk = event.id;
    if (ending) return;
    if (playbackContext.state !== "running") throw new Error("音频播放暂停，请保持页面前台后重新接通");
    const raw = atob(event.audio);
    if (raw.length % 2) throw new Error("音频数据长度无效");
    const buffer = playbackContext.createBuffer(1, raw.length / 2, 24000);
    const channel = buffer.getChannelData(0);
    for (let i = 0; i < channel.length; i++) {
      let sample = raw.charCodeAt(i * 2) | (raw.charCodeAt(i * 2 + 1) << 8);
      if (sample >= 32768) sample -= 65536;
      channel[i] = sample / 32768;
    }
    const source = playbackContext.createBufferSource();
    source.buffer = buffer;
    source.connect(playbackContext.destination);
    const when = Math.max(playbackContext.currentTime + 0.035, nextTime);
    const item = { id: event.id, source, when, samples: channel.length,
      start_ms: elapsed() + (when - playbackContext.currentTime) * 1000 };
    playing.set(item.id, item);
    source.onended = () => report(item, "ended");
    source.start(when);
    nextTime = when + buffer.duration;
    update();
  };
  const transcript = (event) => {
    field("empty")?.remove();
    const key = `${event.actor}:${event.key}`;
    let paragraph = transcripts.get(key);
    if (!paragraph) {
      const article = document.createElement("article");
      article.className = "hybrid-turn";
      const label = document.createElement("strong");
      label.textContent = event.actor === "user" ? "你 · 实时识别" : "豆包 · 生成文本";
      paragraph = document.createElement("p");
      article.append(label, paragraph);
      field("transcript").append(article);
      transcripts.set(key, paragraph);
    }
    paragraph.textContent = event.text;
  };
  const cleanup = () => {
    active = false;
    clearInterval(reportTimer);
    clearTimeout(limitTimer);
    stream?.getTracks().forEach((track) => track.stop());
    captureContext?.close().catch(() => {});
    playbackContext?.close().catch(() => {});
    update();
  };
  const stopCapture = () => new Promise((resolve) => {
    if (!worklet || muted) return resolve();
    const timer = setTimeout(() => { stopAck = null; resolve(); }, 1000);
    stopAck = () => { clearTimeout(timer); resolve(); };
    worklet.port.postMessage("stop");
  });
  const finish = async () => {
    if (!active || ending) return;
    ending = true;
    update();
    status("正在停止音频并保存双轨…");
    try {
      await stopCapture();
      clearPlayback("user_end");
      send({ type: "finish", last_received_chunk: lastChunk });
    } catch (error) {
      status(`连接中断：${error.message}。服务端将已收到的片段标为待返工，请通过下方链接检查。`);
      socket?.close();
      cleanup();
    }
  };
  field("start").addEventListener("click", async () => {
    ending = true;
    update();
    status("正在开启麦克风并接通豆包…");
    try {
      captureContext = new AudioContext({ sampleRate: 16000 });
      playbackContext = new AudioContext({ sampleRate: 24000 });
      await Promise.all([captureContext.resume(), playbackContext.resume()]);
      if (captureContext.sampleRate !== 16000) throw new Error("浏览器不支持 16 kHz 采集，请使用新版 Chrome 或 Edge");
      await captureContext.audioWorklet.addModule("assets/capture-worklet.js");
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true }, video: false });
      worklet = new AudioWorkletNode(captureContext, "pcm-capture", { channelCount: 1 });
      captureContext.createMediaStreamSource(stream).connect(worklet);
      const silent = captureContext.createGain();
      silent.gain.value = 0;
      worklet.connect(silent).connect(captureContext.destination);
      worklet.port.onmessage = ({ data }) => {
        if (data.type === "stopped") { stopAck?.(); stopAck = null; return; }
        if (data.type !== "pcm" || socket?.readyState !== WebSocket.OPEN) return;
        try {
          if (socket.bufferedAmount > 65536) throw new Error("上传积压，请检查网络");
          if (epoch === undefined) epoch = Math.max(0, elapsed() - 20) - data.startFrame / 16;
          const packet = new ArrayBuffer(648);
          new DataView(packet).setFloat64(0, epoch + data.startFrame / 16, true);
          new Uint8Array(packet, 8).set(new Uint8Array(data.buffer));
          socket.send(packet);
          frames++;
          if (frames % 25 === 0) update();
        } catch (error) { status(error.message); socket.close(); cleanup(); }
      };
      socket = new WebSocket(`${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}/api/hybrid/stream/${encodeURIComponent(task.id)}`);
      socket.onmessage = ({ data }) => {
        try {
          const event = JSON.parse(data);
          if (event.type === "ready") {
            sessionId = event.session_id;
            field("session").textContent = sessionId;
            field("review").href = `/qa-workbench.html?session=${encodeURIComponent(sessionId)}`;
            field("review").hidden = false;
            origin = performance.now();
            active = true; ending = false;
            worklet.port.postMessage("start");
            status("已接通。直接说话即可；豆包说话时也能插话，无需点击发送。");
            reportTimer = setInterval(() => { try { flushReports(); } catch { socket.close(); } }, 200);
            limitTimer = setTimeout(() => finish(), 599000);
            update();
          } else if (event.type === "audio") play(event);
          else if (event.type === "interrupt" && !ending) {
            clearPlayback("provider_interrupt");
            status("豆包识别到您开始说话，已清空旧播放队列，正在倾听…");
          } else if (event.type === "transcript") transcript(event);
          else if (event.type === "warning") status(event.message);
          else if (event.type === "error") throw new Error(event.message);
          else if (event.type === "saved") {
            cleanup();
            ending = false;
            socket.close();
            if (event.error) status(`片段已保留为待返工：${event.error}。请打开双轨质检检查。`);
            else location.href = `/qa-workbench.html?session=${encodeURIComponent(event.session_id)}`;
          }
        } catch (error) { status(`语音连接失败：${error.message}`); socket.close(); cleanup(); }
      };
      socket.onerror = () => status("豆包语音连接失败，请检查服务端配置和网络后刷新重试。");
      socket.onclose = () => {
        if (active) status("连接已断开。服务端会保留收到的片段并标为待返工，请打开双轨质检检查。");
        cleanup(); ending = false; update();
      };
    } catch (error) { status(`无法开始：${error.message}`); ending = false; cleanup(); }
  });
  field("mute").addEventListener("click", async () => {
    muting = true;
    update();
    try {
      if (!muted) {
        await stopCapture(); send({ type: "mute" });
        stream.getAudioTracks().forEach((track) => { track.enabled = false; });
        muted = true;
      } else {
        send({ type: "unmute" });
        stream.getAudioTracks().forEach((track) => { track.enabled = true; });
        muted = false; worklet.port.postMessage("start");
      }
      status(muted ? "麦克风已静音，豆包仍可播放。" : "麦克风已恢复，直接说话即可。");
    } catch (error) { status(error.message); socket.close(); cleanup(); }
    muting = false;
    update();
  });
  field("finish").addEventListener("click", () => finish());
  window.addEventListener("beforeunload", (event) => {
    if (!active) return;
    event.preventDefault(); event.returnValue = "";
  });
  window.addEventListener("pagehide", () => { socket?.close(); cleanup(); });
  (async () => {
    try {
      const taskId = new URLSearchParams(location.search).get("task");
      if (!taskId) throw new Error("请从任务台选择混合生产和场景后进入");
      const [loadedTask, provider] = await Promise.all([
        apiFetch(`/api/tasks/${encodeURIComponent(taskId)}`, { signal: AbortSignal.timeout(10000) }),
        apiFetch("/api/hybrid/status", { signal: AbortSignal.timeout(10000) })
      ]);
      field("provider").textContent = provider.configured ? `豆包 Seeduplex ${provider.model} · 连续流式` : "豆包尚未配置";
      if (!provider.configured) throw new Error("请在服务端配置豆包语音密钥");
      if (loadedTask.mode !== "混合生产") throw new Error("此任务不是混合生产任务");
      task = loadedTask;
      field("title").textContent = task.title;
      field("scenario").textContent = task.scenario;
      status("点击开始后持续采集麦克风。请戴耳机，自然说话即可。");
    } catch (error) {
      field("provider").textContent = "页面初始化失败";
      const detail = error.name === "TimeoutError" ? "连接检查超时，请确认本地后端正在运行后刷新。" : error.message;
      status(detail);
    }
    update();
  })();
}
