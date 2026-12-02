import { useEffect, useRef, useState } from "react";
import { Mic, MicOff, Radio, Send, AudioLines, Play } from "lucide-react";
import { motion } from "framer-motion";
import { api } from "./api";
import type { Session } from "./types";

type Props = {
  samplesEnabled: boolean;
  session: Session;
  demo: boolean;
  busy: boolean;
  run: (task: () => Promise<void>) => void;
  refresh: () => Promise<void>;
};
export function VoiceConsole({
  session,
  samplesEnabled,
  demo,
  busy,
  run,
  refresh,
}: Props) {
  const [listening, setListening] = useState(false),
    [text, setText] = useState(""),
    [status, setStatus] = useState("Ready when you are"),
    [liveText, setLiveText] = useState("");
  const socket = useRef<WebSocket | null>(null),
    stream = useRef<MediaStream | null>(null),
    context = useRef<AudioContext | null>(null),
    processor = useRef<AudioWorkletNode | null>(null),
    next = useRef(0),
    playing = useRef<AudioBufferSourceNode[]>([]),
    recorder = useRef<MediaRecorder | null>(null),
    recording = useRef<Blob[]>([]);
  const stopPlayback = () => {
    playing.current.forEach((source) => {
      try {
        source.stop();
      } catch {
        /* Already finished. */
      }
    });
    playing.current = [];
    next.current = 0;
  };
  const stop = () => {
    socket.current?.close();
    socket.current = null;
    stream.current?.getTracks().forEach((track) => track.stop());
    processor.current?.disconnect();
    stopPlayback();
    void context.current?.close();
    context.current = null;
    setListening(false);
    setStatus("Microphone off");
  };
  useEffect(
    () => () => {
      socket.current?.close();
      stream.current?.getTracks().forEach((t) => t.stop());
      void context.current?.close();
    },
    [session.id],
  );
  async function turn(transcript: string, file?: Blob) {
    const form = new FormData();
    form.append("transcript", transcript);
    if (file) form.append("file", file, "dock-recording.webm");
    const result = await api<{ text: string }>(
      `/sessions/${session.id}/voice-turn`,
      { method: "POST", body: form },
    );
    setText("");
    setStatus("Clarification ready");
    await refresh();
    if ("speechSynthesis" in window) {
      speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(result.text);
      utterance.lang = "hi-IN";
      speechSynthesis.speak(utterance);
    }
  }
  async function start() {
    if (listening) {
      stop();
      return;
    }
    if (demo) {
      setStatus("Local replay: use the Hinglish demo or type a transcript");
      return;
    }
    try {
      const media = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true },
        video: false,
      });
      stream.current = media;
      const audio = new AudioContext();
      context.current = audio;
      await audio.resume();
      await audio.audioWorklet.addModule("/pcm-worklet.js");
      const ws = new WebSocket(
        `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/live/${session.id}`,
      );
      socket.current = ws;
      ws.onopen = () => {
        ws.send(JSON.stringify({ type: "start" }));
        setListening(true);
        setStatus("Live PCM · 16 kHz in / 24 kHz out");
        const node = new AudioWorkletNode(audio, "pcm-processor");
        processor.current = node;
        const source = audio.createMediaStreamSource(media);
        source.connect(node);
        const mute = audio.createGain();
        mute.gain.value = 0;
        node.connect(mute).connect(audio.destination);
        node.port.onmessage = (event: MessageEvent<ArrayBuffer>) => {
          if (ws.readyState === WebSocket.OPEN) {
            const bytes = new Uint8Array(event.data);
            let raw = "";
            for (const byte of bytes) raw += String.fromCharCode(byte);
            ws.send(JSON.stringify({ type: "audio", data: btoa(raw) }));
          }
        };
      };
      ws.onmessage = (event: MessageEvent<string>) => {
        const message = JSON.parse(event.data) as {
          type: string;
          data?: string;
          text?: string;
          message?: string;
        };
        if (message.type === "audio" && message.data) {
          const binary = atob(message.data);
          const pcm = new DataView(
            Uint8Array.from(binary, (c) => c.charCodeAt(0)).buffer,
          );
          const buffer = audio.createBuffer(1, pcm.byteLength / 2, 24000);
          const channel = buffer.getChannelData(0);
          for (let i = 0; i < channel.length; i++)
            channel[i] = pcm.getInt16(i * 2, true) / 32768;
          const source = audio.createBufferSource();
          source.buffer = buffer;
          source.connect(audio.destination);
          next.current = Math.max(audio.currentTime, next.current);
          source.start(next.current);
          next.current += buffer.duration;
          playing.current.push(source);
          source.onended = () => {
            playing.current = playing.current.filter((s) => s !== source);
          };
        } else if (message.type === "interrupted") stopPlayback();
        else if (message.type === "assistant" && message.text)
          setStatus(message.text);
        else if (message.type === "transcript") {
          setLiveText(message.text || "");
          void refresh();
        } else if (message.type === "state_changed") void refresh();
        else if (message.type === "error") {
          stop();
          setStatus(
            `Live unavailable: ${message.message}. Use text or recorded audio.`,
          );
        }
      };
      ws.onerror = () => {
        stop();
        setStatus(
          "Live connection unavailable. Use text or record a voice turn.",
        );
      };
      ws.onclose = () => {
        stream.current?.getTracks().forEach((t) => t.stop());
        setListening(false);
      };
    } catch (error) {
      stop();
      setStatus(
        error instanceof Error ? error.message : "Microphone unavailable",
      );
    }
  }
  async function record() {
    if (recorder.current?.state === "recording") {
      recorder.current.stop();
      setListening(false);
      return;
    }
    if (demo) {
      setStatus(
        "Audio transcription needs Gemini. Use deterministic text replay below.",
      );
      return;
    }
    const media = await navigator.mediaDevices.getUserMedia({ audio: true });
    stream.current = media;
    recording.current = [];
    const r = new MediaRecorder(media);
    recorder.current = r;
    r.ondataavailable = (e) => recording.current.push(e.data);
    r.onstop = () => {
      media.getTracks().forEach((t) => t.stop());
      run(() => turn("", new Blob(recording.current, { type: r.mimeType })));
    };
    r.start();
    setListening(true);
    setStatus("Recording fallback turn · click again to submit");
  }
  return (
    <section className="card voice-card">
      <div className="card-head">
        <span>
          <AudioLines size={18} /> HINGLISH VOICE CONSOLE
        </span>
        <span className={`status ${listening ? "green" : ""}`}>
          <i />
          {listening ? "LIVE" : "STANDBY"}
        </span>
      </div>
      <div className="orb-stage">
        <div className="orb-ring ring-one" />
        <div className="orb-ring ring-two" />
        <motion.button
          aria-label={listening ? "Stop microphone" : "Start live microphone"}
          className={`orb ${listening ? "listening" : ""}`}
          onClick={() => run(start)}
          animate={listening ? { scale: [1, 1.06, 1] } : { scale: 1 }}
          transition={{ repeat: Infinity, duration: 1.6 }}
        >
          {listening ? <MicOff size={32} /> : <Mic size={32} />}
        </motion.button>
        <div className="wave">
          {Array.from({ length: 27 }, (_, i) => (
            <motion.i
              key={i}
              animate={
                listening
                  ? { height: [8, 12 + ((i * 7) % 32), 8] }
                  : { height: 4 + (Math.sin(i * 0.7) + 1) * 9 }
              }
              transition={{ repeat: Infinity, duration: 0.45 + (i % 5) * 0.13 }}
            />
          ))}
        </div>
      </div>
      <h3>
        {listening
          ? "Listening at the dock…"
          : "Speak naturally. Receive precisely."}
      </h3>
      <p className="muted center">
        Hindi, Hinglish or English. Your dock, your language.
      </p>
      <div className="connection">
        <Radio size={13} />
        {status}
      </div>
      {samplesEnabled && (
        <button
          className="button primary full"
          disabled={busy || !session.data.invoice}
          onClick={() =>
            run(() =>
              turn(
                session.data.invoice_is_balance_demo
                  ? "Baaki dono cartons aa gaye"
                  : "Sharma Traders ka delivery aaya. Mustard oil ke 48 cartons received, usme 4 damaged hain.",
              ),
            )
          }
        >
          <Play size={15} /> Simulate Hinglish Voice Turn
        </button>
      )}
      {samplesEnabled &&
        session.data.proposal &&
        session.data.mission?.pending_skus[0] && (
          <button
            className="button sample full"
            disabled={busy}
            onClick={() =>
              run(() =>
                turn(`${session.data.mission!.pending_skus[0]} pura aaya`),
              )
            }
          >
            Demo: confirm{" "}
            {session.data.mission.pending_skus[0].replace("SKU-", "")} complete
          </button>
        )}
      <button
        className="button ghost full"
        disabled={busy}
        onClick={() => run(record)}
      >
        <Mic size={14} />
        Record fallback audio turn
      </button>
      <div className="conversation">
        {(session.data.conversation || []).length === 0 ? (
          <div className="empty-feed">
            <span>VOICE → VERIFIED ACTION</span>
            <p>
              {samplesEnabled
                ? "“48 cartons received, usme 4 damaged hain.”"
                : "Say the SKU, received count and damaged count."}
            </p>
            <small>
              Agent checks the PO, separates damage, and asks for confirmation.
            </small>
          </div>
        ) : (
          session.data.conversation?.map((entry, index) => (
            <div className={`bubble ${entry.role}`} key={index}>
              <label>
                {entry.role === "user" ? "DOCK SUPERVISOR" : "VAANISETU"}
                <span>{entry.role === "user" ? "Hinglish" : "Copilot"}</span>
              </label>
              <p>{entry.text}</p>
            </div>
          ))
        )}
        {liveText && <p className="live-transcript">{liveText}</p>}
      </div>
      <form
        className="transcript-input"
        onSubmit={(e) => {
          e.preventDefault();
          if (text.trim()) run(() => turn(text));
        }}
      >
        <input
          aria-label="Type a Hinglish transcript"
          placeholder="Or type a dock update…"
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <button aria-label="Send transcript" disabled={busy || !text.trim()}>
          <Send size={17} />
        </button>
      </form>
    </section>
  );
}
