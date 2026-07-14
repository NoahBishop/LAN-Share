const state = {
  ws: null,
  nickname: "",
  connected: false,
  reconnecting: false,
  limits: {
    max_message_length: 500,
    max_upload_mb: 50,
    max_nickname_length: 20,
  },
};

const NICKNAME_STORAGE_KEY = "lan_share_nickname";

const el = {
  nicknameInput: document.getElementById("nicknameInput"),
  connectBtn: document.getElementById("connectBtn"),
  limitHint: document.getElementById("limitHint"),
  statusBadge: document.getElementById("statusBadge"),
  messageList: document.getElementById("messageList"),
  messageInput: document.getElementById("messageInput"),
  messageForm: document.getElementById("messageForm"),
  sendBtn: document.getElementById("sendBtn"),
  uploadForm: document.getElementById("uploadForm"),
  fileInput: document.getElementById("fileInput"),
  uploadBtn: document.getElementById("uploadBtn"),
  uploadHint: document.getElementById("uploadHint"),
  userList: document.getElementById("userList"),
};

function escapeHtml(value) {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function setConnected(connected) {
  state.connected = connected;
  el.messageInput.disabled = !connected;
  el.sendBtn.disabled = !connected;
  el.fileInput.disabled = !connected;
  el.uploadBtn.disabled = !connected;
  el.connectBtn.disabled = connected;
  el.statusBadge.textContent = connected ? "已连接" : "未连接";
  el.statusBadge.className = connected ? "status online" : "status offline";
  el.connectBtn.textContent = connected ? "已进入" : state.reconnecting ? "重连中..." : "进入房间";
}

function renderUsers(users) {
  el.userList.innerHTML = users
    .map(
      (user) =>
        `<li><strong>${escapeHtml(user.nickname)}</strong><span>${escapeHtml(user.ip)}</span></li>`
    )
    .join("");
}

function formatTime(timestamp) {
  return new Date(timestamp).toLocaleString("zh-CN", { hour12: false });
}

function messageHtml(message) {
  const meta = `${escapeHtml(message.sender_name)} · ${escapeHtml(message.sender_ip)} · ${formatTime(message.timestamp)}`;
  if (message.type === "file" && message.file) {
    return `
      <article class="message file">
        <div class="meta">${meta}</div>
        <div class="content">
          <a href="${escapeHtml(message.file.download_url)}">${escapeHtml(message.file.original_name)}</a>
          <span>${(message.file.size / 1024 / 1024).toFixed(2)} MB</span>
        </div>
      </article>
    `;
  }
  return `
    <article class="message ${escapeHtml(message.type)}">
      <div class="meta">${meta}</div>
      <div class="content">${escapeHtml(message.content || "")}</div>
    </article>
  `;
}

function appendMessage(message, reset = false) {
  if (reset) {
    el.messageList.innerHTML = "";
  }
  el.messageList.insertAdjacentHTML("beforeend", messageHtml(message));
  el.messageList.scrollTop = el.messageList.scrollHeight;
}

async function loadBootstrap() {
  const response = await fetch("/api/bootstrap");
  const data = await response.json();
  state.limits = data.limits;

  const savedNickname = window.localStorage.getItem(NICKNAME_STORAGE_KEY);
  el.nicknameInput.value = savedNickname || data.suggested_nickname;
  el.nicknameInput.maxLength = data.limits.max_nickname_length;
  el.messageInput.maxLength = data.limits.max_message_length;
  el.limitHint.textContent = `消息上限 ${data.limits.max_message_length} 字，文件上限 ${data.limits.max_upload_mb} MB。`;
  el.uploadHint.textContent = `单文件最大 ${data.limits.max_upload_mb} MB。`;

  if (savedNickname) {
    state.reconnecting = true;
    setConnected(false);
    connectSocket();
  } else {
    setConnected(false);
  }
}

function connectSocket() {
  if (state.ws && state.ws.readyState === WebSocket.OPEN) {
    return;
  }

  const nickname = el.nicknameInput.value.trim();
  const wsProtocol = location.protocol === "https:" ? "wss" : "ws";
  const wsUrl = `${wsProtocol}://${location.host}/ws?nickname=${encodeURIComponent(nickname)}`;
  state.ws = new WebSocket(wsUrl);

  state.ws.onopen = () => {
    state.nickname = nickname;
  };

  state.ws.onmessage = (event) => {
    const payload = JSON.parse(event.data);
    if (payload.type === "session") {
      state.nickname = payload.nickname;
      el.nicknameInput.value = payload.nickname;
      window.localStorage.setItem(NICKNAME_STORAGE_KEY, payload.nickname);
      state.reconnecting = false;
      el.messageList.innerHTML = "";
      payload.messages.forEach((message) => appendMessage(message));
      renderUsers(payload.online_users);
      setConnected(true);
      return;
    }
    if (payload.type === "message") {
      appendMessage(payload.message);
      return;
    }
    if (payload.type === "presence") {
      renderUsers(payload.online_users);
      return;
    }
    if (payload.type === "error") {
      window.alert(payload.message);
    }
  };

  state.ws.onclose = () => {
    state.ws = null;
    state.reconnecting = false;
    setConnected(false);
  };
}

el.connectBtn.addEventListener("click", () => {
  if (state.connected) {
    return;
  }
  connectSocket();
});

el.messageForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const content = el.messageInput.value.trim();
  if (!content || !state.ws || state.ws.readyState !== WebSocket.OPEN) {
    return;
  }
  state.ws.send(JSON.stringify({ type: "text", content }));
  el.messageInput.value = "";
});

el.uploadForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const file = el.fileInput.files[0];
  if (!file || !state.connected) {
    return;
  }

  const maxBytes = state.limits.max_upload_mb * 1024 * 1024;
  if (file.size > maxBytes) {
    window.alert(`文件超过 ${state.limits.max_upload_mb} MB 限制`);
    return;
  }

  const formData = new FormData();
  formData.append("nickname", state.nickname || el.nicknameInput.value.trim());
  formData.append("file", file);

  const response = await fetch("/api/upload", {
    method: "POST",
    body: formData,
  });

  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "Upload failed" }));
    window.alert(error.detail || "Upload failed");
    return;
  }

  el.fileInput.value = "";
});

loadBootstrap();
