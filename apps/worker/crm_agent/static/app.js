// Browser side of the voice CRM agent.
// Voice uses the browser's built-in Web Speech API (free, no keys):
//   SpeechRecognition  -> user speech to text
//   speechSynthesis    -> agent text to speech
// Barge-in: if the user speaks while the agent is talking, speech output is
// cut off and the server is told what had been spoken so far.

(() => {
  const $ = (sel) => document.querySelector(sel);
  const statusEl = $("#status"), startBtn = $("#start"), endBtn = $("#end");
  const micEl = $("#mic"), frameEl = $("#frame"), placeholder = $("#placeholder");
  const urlEl = $("#url"), transcriptEl = $("#transcript"), composer = $("#composer");
  const textInput = $("#text"), sendBtn = composer.querySelector("button");
  const workflowEl = $("#workflow"), fieldsEl = $("#fields"), ledgerEl = $("#ledger");

  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  const hasTTS = "speechSynthesis" in window;

  let ws = null;
  let recognition = null;
  let listening = false;
  let speaking = null; // { text, spokenUpTo } while the agent is talking

  function setStatus(text, kind = "") {
    statusEl.textContent = text;
    statusEl.className = "pill " + kind;
  }

  function setMic(on, label) {
    micEl.textContent = label || (on ? "listening" : "mic off");
    micEl.classList.toggle("live", on);
  }

  function addLine(role, text, extra) {
    const li = document.createElement("li");
    li.className = role;
    if (role === "user" || role === "agent") {
      const who = document.createElement("span");
      who.className = "who";
      who.textContent = role === "user" ? "You" : "Agent";
      li.appendChild(who);
    }
    li.appendChild(document.createTextNode(text));
    if (extra) {
      const tools = document.createElement("span");
      tools.className = "tools";
      tools.textContent = extra;
      li.appendChild(tools);
    }
    transcriptEl.appendChild(li);
    transcriptEl.scrollTop = transcriptEl.scrollHeight;
  }

  function send(message) {
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(message));
  }

  // ---- agent speech and barge-in ------------------------------------------

  function speak(text) {
    if (!hasTTS || !text) return;
    speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.lang = "en-US";
    speaking = { text, spokenUpTo: 0 };
    utter.onboundary = (e) => { if (speaking) speaking.spokenUpTo = e.charIndex; };
    utter.onend = utter.onerror = () => { if (speaking && speaking.text === text) speaking = null; };
    speechSynthesis.speak(utter);
  }

  function bargeIn() {
    if (!speaking) return;
    const spoken = speaking.text.slice(0, speaking.spokenUpTo);
    speechSynthesis.cancel();
    speaking = null;
    addLine("event", "You interrupted the agent");
    send({ type: "interrupt", spoken });
  }

  // ---- microphone ------------------------------------------------------------

  function startListening() {
    if (!SpeechRec) {
      setMic(false, "voice unsupported here, type instead");
      return;
    }
    recognition = new SpeechRec();
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.lang = "en-US";
    recognition.onresult = (event) => {
      let interim = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const result = event.results[i];
        const text = result[0].transcript.trim();
        if (result.isFinal) {
          if (!text) continue;
          bargeIn();
          send({ type: "user_text", text });
        } else {
          interim += text;
        }
      }
      if (interim && speaking) bargeIn(); // user talking over the agent
    };
    recognition.onend = () => { if (listening) { try { recognition.start(); } catch (_) {} } };
    recognition.onerror = (event) => {
      if (event.error === "not-allowed" || event.error === "service-not-allowed") {
        listening = false;
        setMic(false, "mic blocked: type instead");
      }
    };
    listening = true;
    recognition.start();
    setMic(true);
  }

  function stopListening() {
    listening = false;
    if (recognition) recognition.stop();
    setMic(false);
  }

  // ---- state panel -----------------------------------------------------------

  function renderState(state) {
    workflowEl.textContent = state.workflow
      ? `${state.workflow.replace(/_/g, " ")} · ${state.phase}`
      : "No workflow yet. Ask for a new contact or an opportunity move.";
    fieldsEl.innerHTML = "";
    Object.entries(state.fields || {}).forEach(([key, value]) => {
      const li = document.createElement("li");
      li.textContent = `${key.replace(/_/g, " ")}`;
      const val = document.createElement("span");
      val.textContent = value;
      li.appendChild(val);
      fieldsEl.appendChild(li);
    });
    (state.missing || []).forEach((key) => {
      const li = document.createElement("li");
      li.textContent = key.replace(/_/g, " ");
      const val = document.createElement("span");
      val.className = "missing";
      val.textContent = "needed";
      li.appendChild(val);
      fieldsEl.appendChild(li);
    });
    ledgerEl.innerHTML = "";
    (state.ledger || []).slice(-12).forEach((entry) => {
      const li = document.createElement("li");
      if (!entry.ok) li.className = "fail";
      li.textContent = `${entry.step}. ${entry.action}: ${entry.detail}`;
      ledgerEl.appendChild(li);
    });
  }

  // ---- session ------------------------------------------------------------------

  function setSessionUI(active) {
    startBtn.disabled = active;
    endBtn.disabled = !active;
    textInput.disabled = !active;
    sendBtn.disabled = !active;
  }

  function handle(msg) {
    switch (msg.type) {
      case "queued":
        setStatus(`Waiting for a seat · #${msg.position} in line`, "warn");
        break;
      case "status":
        setStatus(msg.message + "…", "");
        break;
      case "ready":
        setStatus("Connected", "ok");
        break;
      case "state":
        renderState(msg);
        break;
      case "transcript":
        addLine(msg.role, msg.text);
        break;
      case "agent_text":
        addLine("agent", msg.text, msg.tools && msg.tools.length ? "tools: " + msg.tools.join(", ") : "");
        speak(msg.text);
        break;
      case "frame":
        frameEl.src = "data:image/jpeg;base64," + msg.data;
        frameEl.hidden = false;
        placeholder.hidden = true;
        urlEl.textContent = msg.url || "";
        break;
      case "error":
        addLine("error", msg.message);
        break;
      case "ended":
        setStatus("Session ended (" + msg.reason + ")", "");
        teardown();
        break;
    }
  }

  function teardown() {
    stopListening();
    speechSynthesis && speechSynthesis.cancel();
    speaking = null;
    setSessionUI(false);
    if (ws && ws.readyState <= WebSocket.OPEN) ws.close();
    ws = null;
  }

  startBtn.addEventListener("click", () => {
    if (ws) return;
    transcriptEl.innerHTML = "";
    ledgerEl.innerHTML = "";
    fieldsEl.innerHTML = "";
    setSessionUI(true);
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${scheme}://${location.host}/ws`);
    ws.onopen = () => setStatus("Connecting", "");
    ws.onmessage = (event) => handle(JSON.parse(event.data));
    ws.onclose = () => { if (ws) { setStatus("Disconnected", "bad"); teardown(); } };
    ws.onerror = () => setStatus("Connection error", "bad");
    startListening(); // inside the click, so the browser asks for the mic once
  });

  endBtn.addEventListener("click", () => {
    send({ type: "end" });
    teardown();
    setStatus("Ended", "");
  });

  composer.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = textInput.value.trim();
    if (!text) return;
    textInput.value = "";
    bargeIn();
    send({ type: "user_text", text });
  });

  setStatus("Not connected");
  if (!SpeechRec) setMic(false, "voice unsupported here, type instead");
})();
