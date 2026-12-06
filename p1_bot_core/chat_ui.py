"""WhatsApp-style web simulator UI served at GET /chat for mock demos and testing."""

CHAT_HTML = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>WhatsApp Citizen Bot &mdash; Local Simulator</title>
  <style>
    :root {
      --wa-teal: #075e54;
      --wa-green: #25d366;
      --wa-bg: #efeae2;
      --wa-out: #d9fdd3;
      --wa-in: #ffffff;
      --text: #111b21;
      --muted: #667781;
      --border: #d1d7db;
    }
    * { box-sizing: border-box; }
    body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #d1d7db; color: var(--text); height: 100vh; display: flex; justify-content: center; align-items: center; }
    .shell { width: min(920px, 100vw); height: min(94vh, 860px); background: var(--wa-bg); display: flex; flex-direction: column; border-radius: 12px; overflow: hidden; box-shadow: 0 10px 30px rgba(0,0,0,0.18); }
    header { background: var(--wa-teal); color: #fff; padding: 12px 16px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
    .title { display: flex; align-items: center; gap: 10px; }
    .avatar { width: 38px; height: 38px; border-radius: 50%; background: var(--wa-green); color: #0b2e13; font-weight: 700; display: grid; place-items: center; }
    .title h1 { margin: 0; font-size: 1rem; }
    .title .sub { font-size: 0.76rem; opacity: 0.85; }
    .controls { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
    .controls input { padding: 5px 8px; border-radius: 6px; border: none; font-size: 0.85rem; width: 138px; }
    .controls button, .controls a { padding: 6px 10px; border-radius: 6px; border: 1px solid rgba(255,255,255,0.35); background: rgba(255,255,255,0.12); color: #fff; font-size: 0.8rem; cursor: pointer; text-decoration: none; }
    .controls button:hover, .controls a:hover { background: rgba(255,255,255,0.22); }
    #messages { flex: 1; overflow-y: auto; padding: 16px; display: flex; flex-direction: column; gap: 10px; background-image: radial-gradient(rgba(0,0,0,0.03) 1px, transparent 0); background-size: 18px 18px; }
    .msg { max-width: 78%; padding: 8px 12px; border-radius: 10px; box-shadow: 0 1px 1px rgba(0,0,0,0.08); font-size: 0.92rem; line-height: 1.4; white-space: pre-wrap; word-wrap: break-word; }
    .msg.user { align-self: flex-end; background: var(--wa-out); border-top-right-radius: 2px; }
    .msg.bot { align-self: flex-start; background: var(--wa-in); border-top-left-radius: 2px; }
    .msg img.thumb { max-width: 240px; max-height: 220px; border-radius: 6px; display: block; margin-bottom: 4px; border: 1px solid rgba(0,0,0,0.1); }
    .meta { font-size: 0.7rem; color: var(--muted); text-align: right; margin-top: 3px; }
    .btn-row { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
    .qr-btn { background: #fff; color: var(--wa-teal); border: 1px solid #bcd4d0; border-radius: 999px; padding: 6px 12px; font-size: 0.82rem; font-weight: 600; cursor: pointer; }
    .qr-btn:hover { background: #e9f5f3; }
    .samples-bar { background: #f7f5f0; border-top: 1px solid var(--border); padding: 6px 12px; display: flex; gap: 6px; align-items: center; overflow-x: auto; font-size: 0.76rem; }
    .samples-bar span { color: var(--muted); white-space: nowrap; font-weight: 600; }
    .sample-chip { background: #fff; border: 1px solid var(--border); border-radius: 999px; padding: 3px 9px; font-size: 0.75rem; cursor: pointer; white-space: nowrap; }
    .sample-chip:hover { border-color: var(--wa-teal); color: var(--wa-teal); }
    .composer { background: #f0f2f5; padding: 10px 12px; display: flex; gap: 8px; align-items: center; border-top: 1px solid var(--border); }
    .composer input[type="text"] { flex: 1; padding: 10px 14px; border-radius: 20px; border: 1px solid var(--border); font-size: 0.94rem; outline: none; }
    .composer label.attach { cursor: pointer; padding: 8px 10px; border-radius: 50%; background: #fff; border: 1px solid var(--border); font-size: 1rem; }
    .composer button.send { background: var(--wa-teal); color: #fff; border: none; border-radius: 20px; padding: 10px 18px; font-weight: 600; cursor: pointer; }
    .composer button.send:hover { opacity: 0.92; }
  </style>
</head>
<body>
  <div class="shell">
    <header>
      <div class="title">
        <div class="avatar">KL</div>
        <div>
          <h1>Kerala Citizen Scheme Bot</h1>
          <div class="sub">Mock WhatsApp Simulator &bull; Real P1 + P2 + P3 + P4 Pipeline</div>
        </div>
      </div>
      <div class="controls">
        <input id="phone" type="text" value="+919876543210" title="Citizen phone number">
        <button id="btn-reset" type="button">Reset Session</button>
        <a href="{{ p4_url }}" target="_blank" rel="noopener">Department View &#8599;</a>
      </div>
    </header>

    <div id="messages"></div>

    <div class="samples-bar" id="samples-bar" style="display:none;">
      <span>Mock docs:</span>
    </div>

    <form class="composer" id="chat-form">
      <label class="attach" title="Upload document photo">
        &#128206;
        <input id="file-input" type="file" accept="image/*,.pdf" style="display:none;">
      </label>
      <input id="text-input" type="text" placeholder="Type a message (e.g. hi) or attach a document..." autocomplete="off">
      <button class="send" type="submit">Send</button>
    </form>
  </div>

  <script>
    const messagesEl = document.getElementById("messages");
    const phoneEl = document.getElementById("phone");
    const textEl = document.getElementById("text-input");
    const fileEl = document.getElementById("file-input");
    const samplesBar = document.getElementById("samples-bar");
    const seenOutboxIds = new Set();

    function escapeHtml(s) {
      return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    }

    function formatWa(text) {
      let html = escapeHtml(text || "");
      html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
      html = html.replace(/\*([^*]+)\*/g, "<strong>$1</strong>");
      html = html.replace(/_([^_]+)_/g, "<em>$1</em>");
      return html;
    }

    function appendBubble(side, text, buttons = [], imgSrc = null) {
      const wrap = document.createElement("div");
      wrap.className = "msg " + side;
      if (imgSrc) {
        const img = document.createElement("img");
        img.className = "thumb";
        img.src = imgSrc;
        wrap.appendChild(img);
      }
      if (text) {
        const body = document.createElement("div");
        body.innerHTML = formatWa(text);
        wrap.appendChild(body);
      }
      if (buttons && buttons.length) {
        const row = document.createElement("div");
        row.className = "btn-row";
        buttons.forEach((b) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "qr-btn";
          btn.textContent = b.title;
          btn.onclick = () => sendText(b.title, b.id);
          row.appendChild(btn);
        });
        wrap.appendChild(row);
      }
      const meta = document.createElement("div");
      meta.className = "meta";
      meta.textContent = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
      wrap.appendChild(meta);
      messagesEl.appendChild(wrap);
      messagesEl.scrollTop = messagesEl.scrollHeight;
    }

    function renderOutbox(items) {
      (items || []).forEach((item) => {
        if (!item.message_id || seenOutboxIds.has(item.message_id)) return;
        seenOutboxIds.add(item.message_id);
        appendBubble("bot", item.text || "", item.buttons || []);
      });
    }

    function msgId() {
      return "web-" + Date.now() + "-" + Math.random().toString(16).slice(2, 8);
    }

    async function sendText(text, buttonId = null) {
      if (!text && !buttonId) return;
      appendBubble("user", text);
      const res = await fetch("/webhook/mock", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message_id: msgId(),
          phone: phoneEl.value.trim(),
          type: buttonId ? "interactive" : "text",
          text: text,
          button_id: buttonId,
        }),
      });
      const data = await res.json();
      renderOutbox(data.outbox);
    }

    async function sendFile(file) {
      const preview = file.type.startsWith("image/") ? URL.createObjectURL(file) : null;
      appendBubble("user", "Uploaded: " + file.name, [], preview);
      const form = new FormData();
      form.append("message_id", msgId());
      form.append("phone", phoneEl.value.trim());
      form.append("type", "image");
      form.append("file", file);
      const res = await fetch("/webhook/mock", { method: "POST", body: form });
      const data = await res.json();
      renderOutbox(data.outbox);
    }

    async function sendSample(name) {
      appendBubble("user", "Sample doc: " + name);
      const res = await fetch("/webhook/mock", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message_id: msgId(),
          phone: phoneEl.value.trim(),
          type: "image",
          sample_file: name,
        }),
      });
      const data = await res.json();
      renderOutbox(data.outbox);
    }

    document.getElementById("chat-form").onsubmit = async (e) => {
      e.preventDefault();
      const val = textEl.value.trim();
      if (!val) return;
      textEl.value = "";
      await sendText(val);
    };

    fileEl.onchange = async () => {
      if (fileEl.files.length) {
        const f = fileEl.files[0];
        fileEl.value = "";
        await sendFile(f);
      }
    };

    document.getElementById("btn-reset").onclick = async () => {
      const phone = encodeURIComponent(phoneEl.value.trim());
      await fetch("/admin/reset/" + phone, { method: "POST" });
      seenOutboxIds.clear();
      messagesEl.innerHTML = "";
      appendBubble("bot", "Session reset. Type *hi* to start a new conversation.");
    };

    async function seedOutbox() {
      try {
        const phone = encodeURIComponent(phoneEl.value.trim());
        const res = await fetch("/admin/outbox?phone=" + phone);
        if (res.ok) {
          const data = await res.json();
          (data.outbox || []).forEach((item) => {
            if (item.message_id) seenOutboxIds.add(item.message_id);
          });
        }
      } catch (_) {}
    }

    async function pollOutbox() {
      try {
        const phone = encodeURIComponent(phoneEl.value.trim());
        const res = await fetch("/admin/outbox?phone=" + phone);
        if (res.ok) {
          const data = await res.json();
          renderOutbox(data.outbox);
        }
      } catch (_) {}
    }

    async function loadSamples() {
      try {
        const res = await fetch("/admin/samples");
        if (!res.ok) return;
        const data = await res.json();
        if (data.samples && data.samples.length) {
          samplesBar.style.display = "flex";
          data.samples.forEach((name) => {
            const chip = document.createElement("button");
            chip.type = "button";
            chip.className = "sample-chip";
            chip.textContent = name;
            chip.onclick = () => sendSample(name);
            samplesBar.appendChild(chip);
          });
        }
      } catch (_) {}
    }

    loadSamples();
    seedOutbox().then(() => setInterval(pollOutbox, 1500));
    appendBubble("bot", "Ready! Type *hi* below (or click a mock doc chip) to start.");
  </script>
</body>
</html>
"""
