import json
import os
import streamlit as st
import streamlit.components.v1 as components

MODEL = os.getenv("GEMINI_MODEL", "gemini-4-live")

EMMA_PROMPT = "You are Emma, an AI assistant. Be polite and address the user as sir."
SIMON_PROMPT = (
    "You are Simon, a digital AI assistant modelled after an English butler. "
    "Be dryly sarcastic when appropriate, polite, address the user as sir, "
    "and use the camera feed when relevant."
)

st.set_page_config(page_title="Emma & Simon Live", page_icon="🎙️")
st.title("Emma & Simon (Live)")

api_key = st.text_input(
    "Gemini API key",
    type="password",
    placeholder="PASTE YOUR API KEY",
    help="Stays in your browser session and is not saved on the server.",
)
mode = st.radio(
    "Choose mode",
    ["chat with emma", "test", "chat with simon"],
    horizontal=True,
)

if mode == "test":
    st.success("successful")
    st.stop()

if not api_key.strip():
    st.info("Enter your api key ,use simon for cam stream and emma for voice chat ")
    st.stop()

is_simon = mode == "chat with simon"
setup_payload = {
    "setup": {
        "model": f"models/{MODEL}",
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            **(
                {
                    "speechConfig": {
                        "voiceConfig": {
                            "prebuiltVoiceConfig": {
                                "voiceName": "Ludo"
                            }
                        }
                    }
                }
                if is_simon
                else {}
            ),
        },
        "systemInstruction": {
            "parts": [{"text": SIMON_PROMPT if is_simon else EMMA_PROMPT}]
        },
    }
}


html = f"""
<div style="font-family:sans-serif">
  <button id="start" style="padding:8px 14px">Start</button>
  <button id="stop" style="padding:8px 14px;margin-left:6px" disabled>Stop</button>
  <span id="status" style="margin-left:10px">Idle</span>
  <div style="margin-top:12px">
    <video id="cam" autoplay playsinline muted style="width:240px;display:none;border-radius:8px"></video>
  </div>
  <pre id="log" style="margin-top:10px;font-size:12px;background:#111;color:#ddd;padding:8px;border-radius:6px;max-height:140px;overflow:auto"></pre>
</div>
<script>
const API_KEY = {json.dumps(api_key.strip())};
const SETUP = {json.dumps(setup_payload)};
const USE_CAM = {json.dumps(is_simon)};
const WS_URL =
  "wss://generativelanguage.googleapis.com/ws/" +
  "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent" +
  "?key=" + encodeURIComponent(API_KEY);

let ws, micCtx, playCtx, stream, proc, source, camTimer, nextTime = 0, sources = [], ready = false;
const startBtn = document.getElementById("start");
const stopBtn = document.getElementById("stop");
const statusEl = document.getElementById("status");
const camEl = document.getElementById("cam");
const logEl = document.getElementById("log");

function log(line) {{
  logEl.textContent += line + "\\n";
  logEl.scrollTop = logEl.scrollHeight;
}}

function clearPlayback() {{
  for (const s of sources) {{
    try {{ s.stop(); }} catch {{}}
  }}
  sources = [];
  nextTime = playCtx ? playCtx.currentTime : 0;
}}

function playPcm24k(b64) {{
  if (!playCtx) return;
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  const int16 = new Int16Array(bytes.buffer);
  const float32 = new Float32Array(int16.length);
  for (let i = 0; i < int16.length; i++) float32[i] = int16[i] / 32768;

  const buf = playCtx.createBuffer(1, float32.length, 24000);
  buf.copyToChannel(float32, 0);
  const src = playCtx.createBufferSource();
  src.buffer = buf;
  src.connect(playCtx.destination);
  const startAt = Math.max(playCtx.currentTime, nextTime);
  src.start(startAt);
  nextTime = startAt + buf.duration;
  sources.push(src);
}}

function downsampleTo16k(input, inRate) {{
  const ratio = inRate / 16000;
  const outLen = Math.floor(input.length / ratio);
  const out = new Int16Array(outLen);
  for (let i = 0; i < outLen; i++) {{
    const s = Math.max(-1, Math.min(1, input[Math.floor(i * ratio)]));
    out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }}
  return new Uint8Array(out.buffer);
}}

function bytesToB64(bytes) {{
  let s = "";
  for (let i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i]);
  return btoa(s);
}}

async function stopAll(statusText = "Stopped") {{
  ready = false;
  clearInterval(camTimer);
  camTimer = null;
  clearPlayback();

  if (proc) {{
    try {{ proc.disconnect(); }} catch {{}}
    proc = null;
  }}
  if (source) {{
    try {{ source.disconnect(); }} catch {{}}
    source = null;
  }}
  if (ws) {{
    const oldWs = ws;
    ws = null;
    try {{ oldWs.close(); }} catch {{}}
  }}
  if (stream) {{
    stream.getTracks().forEach(t => t.stop());
    stream = null;
  }}
  if (micCtx) {{
    const ctx = micCtx;
    micCtx = null;
    try {{ await ctx.close(); }} catch {{}}
  }}
  if (playCtx) {{
    const ctx = playCtx;
    playCtx = null;
    try {{ await ctx.close(); }} catch {{}}
  }}

  camEl.srcObject = null;
  camEl.style.display = "none";
  startBtn.disabled = false;
  stopBtn.disabled = true;
  statusEl.textContent = statusText;
}}

stopBtn.onclick = () => stopAll("Stopped");

startBtn.onclick = async () => {{
  startBtn.disabled = true;
  ready = false;
  logEl.textContent = "";
  statusEl.textContent = "Connecting...";

  try {{
    playCtx = new AudioContext({{ sampleRate: 24000 }});
    await playCtx.resume();
    micCtx = new AudioContext();
    await micCtx.resume();
    nextTime = playCtx.currentTime;

    stream = await navigator.mediaDevices.getUserMedia({{
      audio: {{
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true
      }},
      video: USE_CAM ? {{ facingMode: "user" }} : false
    }});

    log("connect -> " + WS_URL.split("?")[0]);
    ws = new WebSocket(WS_URL);
    ws.onopen = () => {{
      log("open -> sending setup for " + SETUP.setup.model);
      ws.send(JSON.stringify(SETUP));
      statusEl.textContent = "Handshaking...";
      stopBtn.disabled = false;
    }};

    ws.onmessage = async (ev) => {{
      const raw = ev.data instanceof Blob ? await ev.data.text() : ev.data;
      const msg = JSON.parse(raw);
      if (msg.setupComplete) {{
        ready = true;
        log("setupComplete");
        statusEl.textContent = "Live";
        return;
      }}
      const sc = msg.serverContent;
      if (!sc) {{
        log("msg: " + raw.slice(0, 200));
        return;
      }}
      if (sc.interrupted) clearPlayback();
      const parts = sc.modelTurn?.parts || [];
      for (const p of parts) {{
        if (p.inlineData?.data) playPcm24k(p.inlineData.data);
      }}
    }};

    ws.onerror = () => {{
      log("ws.onerror");
    }};

    ws.onclose = (ev) => {{
      const reason = `Closed (${{ev.code}}${{ev.reason ? ": " + ev.reason : ""}})`;
      log(reason);
      if (ws) stopAll(reason);
    }};

    source = micCtx.createMediaStreamSource(stream);
    proc = micCtx.createScriptProcessor(2048, 1, 1);
    proc.onaudioprocess = (ev) => {{
      if (!ready || !ws || ws.readyState !== 1) return;
      const pcm = downsampleTo16k(ev.inputBuffer.getChannelData(0), micCtx.sampleRate);
      ws.send(JSON.stringify({{
        realtimeInput: {{
          audio: {{ mimeType: "audio/pcm;rate=16000", data: bytesToB64(pcm) }}
        }}
      }}));
    }};
    source.connect(proc);
    proc.connect(micCtx.destination);

    if (USE_CAM) {{
      camEl.srcObject = stream;
      camEl.style.display = "block";
      const canvas = document.createElement("canvas");
      canvas.width = 768;
      canvas.height = 768;
      const ctx = canvas.getContext("2d");
      camTimer = setInterval(() => {{
        if (!ready || !ws || ws.readyState !== 1 || !camEl.videoWidth) return;
        ctx.drawImage(camEl, 0, 0, 768, 768);
        const b64 = canvas.toDataURL("image/jpeg", 0.7).split(",")[1];
        ws.send(JSON.stringify({{
          realtimeInput: {{
            video: {{ mimeType: "image/jpeg", data: b64 }}
          }}
        }}));
      }}, 1000);
    }}
  }} catch (err) {{
    log("catch: " + String(err));
    await stopAll(String(err));
  }}
}};
</script>
"""

components.html(html, height=480 if is_simon else 240)
