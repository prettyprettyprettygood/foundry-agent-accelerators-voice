const $ = id => document.getElementById(id);
const operator = new URLSearchParams(location.search).has('desk');
const socket = new WebSocket(`${location.origin.replace(/^http/, 'ws')}/${operator ? 'desk' : 'call'}`);
const send = message => {
  if (socket.readyState === WebSocket.OPEN && socket.bufferedAmount < 96_000) socket.send(JSON.stringify(message));
};
let mode, active, context, stream, capture, startingMic = false, nextAudio = 0, ready = false, hasLive = false;
const playback = new Set();

function log(who, text) {
  const li = document.createElement('li');
  const label = document.createElement('strong');
  label.textContent = who;
  li.append(label, document.createTextNode(text));
  $('messages').append(li);
  if ($('messages').children.length > 80) $('messages').firstElementChild.remove();
  li.scrollIntoView({ block: 'nearest' });
}
async function enableMic() {
  if (stream || startingMic) return;
  startingMic = true;
  $('mic').disabled = true;
  let audio, microphone;
  try {
    audio = new AudioContext();
    await audio.resume();
    await audio.audioWorklet.addModule('/capture.js');
    microphone = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true } });
    if (socket.readyState !== WebSocket.OPEN || ((operator || mode) && !ready && !active)) throw new Error('Call ended');
    capture = new AudioWorkletNode(audio, 'pcm-frame', { numberOfOutputs: 0 });
    audio.createMediaStreamSource(microphone).connect(capture);
    capture.port.onmessage = ({ data }) => {
      if (ready || active) send({ type: 'audio', audio: btoa(String.fromCharCode(...new Uint8Array(data))) });
    };
    context = audio;
    stream = microphone;
    $('mic').textContent = 'Mute microphone';
    return true;
  } catch {
    microphone?.getTracks().forEach(track => track.stop());
    void audio?.close();
    $('status').textContent = 'Microphone unavailable';
    return false;
  } finally {
    startingMic = false;
    $('mic').disabled = false;
  }
}
function interrupt() {
  for (const source of playback) source.stop();
  playback.clear();
  nextAudio = 0;
}
function stopMic() {
  interrupt();
  stream?.getTracks().forEach(track => track.stop());
  capture?.disconnect();
  void context?.close();
  stream = capture = context = undefined;
  $('mic').textContent = 'Enable microphone';
}
function play(audio) {
  if (!context) return;
  if (nextAudio - context.currentTime > 1.5) interrupt();
  const bytes = Uint8Array.from(atob(audio), char => char.charCodeAt(0));
  if (!bytes.length || bytes.length % 2) return;
  const data = new DataView(bytes.buffer);
  const buffer = context.createBuffer(1, bytes.length / 2, 24000);
  const channel = buffer.getChannelData(0);
  for (let i = 0; i < channel.length; i++) channel[i] = data.getInt16(i * 2, true) / 32768;
  const source = context.createBufferSource();
  source.buffer = buffer;
  source.connect(context.destination);
  nextAudio = Math.max(nextAudio, context.currentTime + 0.025);
  source.start(nextAudio);
  nextAudio += buffer.duration;
  playback.add(source);
  source.onended = () => playback.delete(source);
}
function setStarted() {
  $('simulate').hidden = $('live').hidden = true;
  $('end').hidden = false;
}
function submit(text) {
  if (!mode && !operator) $('simulate').click();
  send({ type: 'text', text });
  if (mode === 'simulate' || active) log(operator ? 'You · associate' : 'You', text);
}
function renderQueue(tickets) {
  $('queue').replaceChildren();
  if (!tickets.length) $('queue').textContent = 'No handoffs yet. Start a call in the caller tab.';
  for (const ticket of tickets) {
    const row = document.createElement('article');
    const title = document.createElement('p');
    title.textContent = `${ticket.reason.replaceAll('_', ' ')} · ${ticket.status} · ${ticket.connected ? 'caller online' : 'caller offline'}`;
    const details = document.createElement('small');
    details.textContent = `${ticket.order_id ?? 'No order context'} · ${ticket.id.slice(0, 8)}`;
    row.append(title, details);
    if ((ticket.status === 'waiting' && !active) || (ticket.status === 'active' && active === ticket.id)) {
      const button = document.createElement('button');
      button.textContent = ticket.status === 'waiting' ? 'Claim handoff' : 'Resolve ticket';
      button.onclick = () => send({ type: ticket.status === 'waiting' ? 'claim' : 'resolve', id: ticket.id });
      row.append(document.createElement('br'), button);
    }
    $('queue').append(row);
  }
}
if (operator) {
  $('title').textContent = 'Pick up where AI left off.';
  $('description').textContent = 'Claim a handoff, review its reason and sample order, and speak or message the caller.';
  $('workspace-title').textContent = 'Associate queue';
  $('aside-title').textContent = 'Handoff controls';
  $('examples').hidden = $('simulate').hidden = $('live').hidden = true;
  $('queue').hidden = false;
  $('evidence').textContent = 'Only confirmed handoffs reach the queue. An associate owns the outcome.';
}
socket.onmessage = ({ data }) => {
  const event = JSON.parse(data);
  switch (event.type) {
    case 'hello':
      hasLive = event.live;
      log('AI disclosure', event.disclosure);
      $('simulate').disabled = false;
      $('live').disabled = !event.live;
      if (!event.live) $('live').textContent = 'Live voice not configured';
      $('status').textContent = 'Ready';
      break;
    case 'ready':
      ready = true;
      $('status').textContent = mode === 'live' ? 'Live · microphone on' : 'Simulation active';
      $('handoff').hidden = false;
      $('mic').hidden = mode !== 'live';
      $('message-form').hidden = mode !== 'simulate';
      if (mode === 'live') log('Call ready', 'Speak to check a sample order, or choose Talk to an associate.');
      break;
    case 'assistant': log('AI assistant', event.text); break;
    case 'human': log(operator ? 'Caller' : 'Associate', event.text); break;
    case 'notice': log('Desk', event.text); break;
    case 'policy':
      $('evidence').textContent = `${event.policy} · ${event.guidance ?? 'Caller confirmation required.'}`;
      break;
    case 'interrupt': interrupt(); break;
    case 'audio': play(event.audio); break;
    case 'unavailable':
      ready = false;
      if (stream) stream.getAudioTracks().forEach(track => { track.enabled = false; });
      $('mic').textContent = 'Unmute microphone';
      $('handoff').hidden = false;
      $('status').textContent = 'Voice service unavailable';
      log('Call notice', 'You can still request an associate or restart in simulation.');
      $('end').textContent = 'Restart call';
      break;
    case 'handoff':
      if (event.status !== 'waiting') break;
      // fall through
    case 'waiting':
      ready = false;
      if (event.type === 'waiting') active = undefined;
      if (stream) stream.getAudioTracks().forEach(track => { track.enabled = false; });
      interrupt();
      $('handoff').hidden = true;
      $('status').textContent = event.status === 'active' ? 'Associate connected' : 'Waiting for an associate';
      $('message-form').hidden = $('mic').hidden = true;
      break;
    case 'queue':
      renderQueue(event.tickets);
      if (!active) $('status').textContent = 'Available';
      break;
    case 'joined':
      active = event.id;
      $('status').textContent = 'Associate connected';
      $('message-form').hidden = false;
      $('mic').hidden = operator ? event.mode !== 'live' : mode !== 'live';
      if (!operator && stream && !stream.getAudioTracks()[0].enabled) $('mic').textContent = 'Unmute microphone';
      log('Handoff', operator ? 'You own this ticket.' : 'An associate has joined.');
      break;
    case 'resolved':
      active = undefined;
      $('status').textContent = 'Handoff resolved';
      $('message-form').hidden = $('mic').hidden = true;
      stopMic();
      log('Handoff', 'The associate closed the ticket.');
      break;
  }
};
socket.onclose = () => {
  stopMic();
  ready = false;
  $('message-form').hidden = $('handoff').hidden = $('mic').hidden = true;
  $('simulate').disabled = $('live').disabled = true;
  $('status').textContent = 'Disconnected';
  $('end').hidden = false;
  $('end').textContent = 'Reconnect';
};
$('simulate').onclick = () => {
  mode = 'simulate';
  setStarted();
  send({ type: 'start', mode });
};
$('live').onclick = async () => {
  $('simulate').disabled = $('live').disabled = true;
  if (!(await enableMic())) {
    if (socket.readyState === WebSocket.OPEN) {
      $('simulate').disabled = false;
      $('live').disabled = !hasLive;
    }
    return;
  }
  mode = 'live';
  setStarted();
  // Explicit browser-owned disclosure is shown before the microphone is enabled.
  $('status').textContent = 'Connecting to Voice Live';
  send({ type: 'start', mode });
};
$('handoff').onclick = () => send({ type: 'handoff' });
$('mic').onclick = () => {
  if (!stream) return void enableMic();
  const [track] = stream.getAudioTracks();
  track.enabled = !track.enabled;
  $('mic').textContent = track.enabled ? 'Mute microphone' : 'Unmute microphone';
};
$('end').onclick = () => location.reload();
$('message-form').onsubmit = event => {
  event.preventDefault();
  if ($('input').value.trim()) submit($('input').value.trim());
  $('input').value = '';
};
for (const button of document.querySelectorAll('[data-example]')) {
  button.onclick = () => {
    if (socket.readyState !== WebSocket.OPEN || startingMic || mode === 'live' || (mode && !ready)) return;
    submit(button.dataset.example);
  };
}
