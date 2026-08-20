"""camera_primitive/client.js — browser client for the reusable camera primitive.

Usage:
  const cam = new AtlasCamera({base:'http://127.0.0.1:7823', owner:'user@x', consumer:'lyv/archviz'});
  await cam.start('photo');
  await cam.openPreview(document.getElementById('preview'));
  cam.captureFrame({meta:{room:'living'}});
  cam.stop();

The client uses navigator.mediaDevices.getUserMedia, draws frames to a canvas,
and POSTs base64 JPEGs to /api/camera/{id}/frame.

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""

class AtlasCamera {
  constructor(opts={}) {
    this.base = opts.base || (location.origin.includes('localhost') ? 'http://127.0.0.1:7823' : '/api/camera');
    this.owner = opts.owner || 'anonymous';
    this.consumer = opts.consumer || 'atlas/primitive/camera';
    this.kind = opts.kind || 'photo';
    this.sessionId = null;
    this.stream = null;
    this.video = null;
    this.canvas = null;
    this.ctx = null;
    this.previewEl = null;
    this.interval = null;
    this.fps = opts.fps || 1; // for streaming, frames per second to backend
    this.quality = opts.quality || 0.85;
  }

  async start(kind=this.kind, meta={}) {
    this.kind = kind;
    const r = await fetch(`${this.base}/api/camera/start`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({kind, owner: this.owner, consumer: this.consumer, meta})
    });
    const data = await r.json();
    if (!data.ok) throw new Error(data.error || 'start failed');
    this.sessionId = data.session_id;
    return this.sessionId;
  }

  async openPreview(el, constraints={video:{width:1280,height:720,facingMode:'environment'},audio:false}) {
    this.previewEl = el;
    this.stream = await navigator.mediaDevices.getUserMedia(constraints);
    this.video = document.createElement('video');
    this.video.srcObject = this.stream;
    this.video.autoplay = true;
    this.video.playsInline = true;
    this.video.muted = true;
    if (el) {
      el.innerHTML = '';
      this.video.style.width = '100%';
      this.video.style.height = '100%';
      this.video.style.objectFit = 'cover';
      el.appendChild(this.video);
    }
    await this.video.play();
    this.canvas = document.createElement('canvas');
    this.ctx = this.canvas.getContext('2d');
    return this.video;
  }

  captureFrame(extraMeta={}) {
    if (!this.video || !this.canvas) throw new Error('preview not open');
    if (!this.sessionId) throw new Error('session not started');
    this.canvas.width = this.video.videoWidth || 1280;
    this.canvas.height = this.video.videoHeight || 720;
    this.ctx.drawImage(this.video, 0, 0, this.canvas.width, this.canvas.height);
    const data = this.canvas.toDataURL('image/jpeg', this.quality);
    const meta = {ts: Date.now(), ...extraMeta};
    return fetch(`${this.base}/api/camera/${this.sessionId}/frame`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({data, meta})
    }).then(r => r.json());
  }

  beginStream(fps=this.fps) {
    if (this.interval) return;
    this.interval = setInterval(() => this.captureFrame({streaming:true}), 1000 / fps);
  }

  endStream() {
    if (this.interval) { clearInterval(this.interval); this.interval = null; }
  }

  async stop() {
    this.endStream();
    if (this.stream) {
      this.stream.getTracks().forEach(t => t.stop());
      this.stream = null;
    }
    if (this.video) { this.video.pause(); this.video.srcObject = null; }
    if (!this.sessionId) return;
    const r = await fetch(`${this.base}/api/camera/${this.sessionId}/stop`, {method:'POST'});
    this.sessionId = null;
    return r.json();
  }

  async manifest() {
    if (!this.sessionId) throw new Error('no session');
    const r = await fetch(`${this.base}/api/camera/${this.sessionId}/manifest`);
    return r.json();
  }
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = {AtlasCamera};
}
if (typeof window !== 'undefined') {
  window.AtlasCamera = AtlasCamera;
}
