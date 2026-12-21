import { useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  Bot,
  CheckCircle2,
  Circle,
  Download,
  Hand,
  HelpCircle,
  Loader2,
  Mic,
  MicOff,
  MousePointerClick,
  PhoneCall,
  PhoneOff,
  Send,
  ShieldCheck,
  Sparkles,
  UserPlus,
  TrendingUp,
  XCircle,
} from "lucide-react";
import { AgentOrb } from "@/components/AgentOrb";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Separator } from "@/components/ui/separator";
import { Switch } from "@/components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import type { ChatItem, OrbState, ServerMessage, WorkflowState } from "@/types";

const EMPTY_WORKFLOW: WorkflowState = {
  workflow: null,
  phase: "idle",
  fields: {},
  missing: [],
  confirmed: false,
  ledger: [],
};

const WORKFLOW_STEPS = [
  { key: "collecting", label: "Collect" },
  { key: "review", label: "Review" },
  { key: "confirmed", label: "Confirm" },
  { key: "saved", label: "Saved" },
] as const;

function stepIndex(phase: WorkflowState["phase"]): number {
  const idx = WORKFLOW_STEPS.findIndex((s) => s.key === phase);
  return idx;
}

export default function App() {
  const [connStatus, setConnStatus] = useState<
    "idle" | "connecting" | "queued" | "opening" | "connected" | "ended" | "error"
  >("idle");
  const [statusLabel, setStatusLabel] = useState("Ready");
  const [queuePos, setQueuePos] = useState<number | null>(null);
  const [orbState, setOrbState] = useState<OrbState>("idle");
  const [pulseKey, setPulseKey] = useState(0);
  const [micActive, setMicActive] = useState(false);
  const [micSupported] = useState(
    () => typeof window !== "undefined" && Boolean(navigator.mediaDevices?.getUserMedia) && "MediaRecorder" in window
  );
  const [micError, setMicError] = useState<string | null>(null);
  const [frameSrc, setFrameSrc] = useState<string | null>(null);
  const [crmUrl, setCrmUrl] = useState("https://demo.us.espocrm.com/");
  const [takeControl, setTakeControl] = useState(false);
  const [workflow, setWorkflow] = useState<WorkflowState>(EMPTY_WORKFLOW);
  const [messages, setMessages] = useState<ChatItem[]>([]);
  const [draftInput, setDraftInput] = useState("");
  const [summaryOpen, setSummaryOpen] = useState(false);
  const [sessionId, setSessionId] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const listeningRef = useRef(false);
  const speakingRef = useRef<{ text: string; spokenUpTo: number } | null>(null);
  const ttsEndedAtRef = useRef(0);
  const micLevelRef = useRef(0);
  const stopMicRef = useRef<(() => void) | null>(null);
  const chatEndRef = useRef<HTMLDivElement | null>(null);
  const frameImgRef = useRef<HTMLImageElement | null>(null);

  const active =
    connStatus === "connecting" ||
    connStatus === "queued" ||
    connStatus === "opening" ||
    connStatus === "connected";

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const addMessage = useCallback((item: Omit<ChatItem, "id" | "ts">) => {
    setMessages((prev) => [
      ...prev,
      { ...item, id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`, ts: Date.now() },
    ]);
  }, []);

  const sendWs = useCallback((payload: Record<string, unknown>) => {
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify(payload));
    }
  }, []);

  const restingOrb = useCallback((): OrbState => (listeningRef.current ? "listening" : "idle"), []);

  const triggerBargeIn = useCallback(() => {
    const current = speakingRef.current;
    if (!current) return;
    const spoken = current.text.slice(0, current.spokenUpTo);
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    speakingRef.current = null;
    setPulseKey((k) => k + 1);
    setOrbState("interrupted");
    addMessage({ role: "event", text: "Interrupted agent speech" });
    sendWs({ type: "interrupt", spoken });
    window.setTimeout(() => {
      setOrbState((prev) => (prev === "interrupted" ? restingOrb() : prev));
    }, 850);
  }, [addMessage, restingOrb, sendWs]);

  const speakText = useCallback(
    (text: string) => {
      if (!("speechSynthesis" in window) || !text) {
        setOrbState(restingOrb());
        return;
      }
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(text);
      utter.lang = "en-US";
      speakingRef.current = { text, spokenUpTo: 0 };
      utter.onstart = () => setOrbState("speaking");
      utter.onboundary = (e) => {
        if (speakingRef.current) speakingRef.current.spokenUpTo = e.charIndex;
      };
      utter.onend = utter.onerror = () => {
        if (speakingRef.current?.text === text) {
          speakingRef.current = null;
          ttsEndedAtRef.current = performance.now();
          setOrbState(restingOrb());
        }
      };
      window.speechSynthesis.speak(utter);
    },
    [restingOrb]
  );

  const stopListening = useCallback(() => {
    listeningRef.current = false;
    setMicActive(false);
    stopMicRef.current?.();
    stopMicRef.current = null;
  }, []);

  const startListening = useCallback(async () => {
    if (!navigator.mediaDevices?.getUserMedia || !("MediaRecorder" in window)) {
      setMicError("Microphone recording unavailable in this browser — use text input.");
      return;
    }
    setMicError(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      const ctx = new AudioContext();
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 512;
      ctx.createMediaStreamSource(stream).connect(analyser);
      const buf = new Float32Array(analyser.fftSize);

      const mimeType = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
        ? "audio/webm;codecs=opus"
        : MediaRecorder.isTypeSupported("audio/webm")
          ? "audio/webm"
          : "audio/ogg";

      let recorder: MediaRecorder | null = null;
      let chunks: Blob[] = [];
      let speechStart = 0;
      let lastLoud = 0;
      let loudFrames = 0;
      let raf = 0;
      let closed = false;

      const sendClip = (blob: Blob) => {
        if (blob.size < 2500) return;
        const reader = new FileReader();
        reader.onloadend = () => {
          const res = typeof reader.result === "string" ? reader.result : "";
          const b64 = res.includes(",") ? res.split(",")[1] : res;
          if (!b64) return;
          sendWs({ type: "user_audio", data: b64, mimeType });
          setOrbState("thinking");
        };
        reader.readAsDataURL(blob);
      };

      const loop = () => {
        if (closed) return;
        analyser.getFloatTimeDomainData(buf);
        let sum = 0;
        for (const v of buf) sum += v * v;
        const rms = Math.sqrt(sum / buf.length);
        micLevelRef.current = Math.min(1, rms * 6);

        const now = performance.now();
        const agentTalking = Boolean(speakingRef.current);
        const inEchoCooldown = !agentTalking && now - ttsEndedAtRef.current < 450;

        // Higher threshold while agent TTS is playing to avoid speaker-echo self-interruption.
        const threshold = agentTalking ? 0.095 : 0.045;
        const neededFrames = agentTalking ? 8 : 4;

        if (!inEchoCooldown && rms > threshold) {
          loudFrames += 1;
          lastLoud = now;
          if (loudFrames >= neededFrames) {
            if (agentTalking) triggerBargeIn();
            if (!recorder && wsRef.current?.readyState === WebSocket.OPEN) {
              chunks = [];
              speechStart = now;
              const mr = new MediaRecorder(stream, { mimeType });
              mr.ondataavailable = (ev) => {
                if (ev.data.size > 0) chunks.push(ev.data);
              };
              mr.onstop = () => {
                const duration = performance.now() - speechStart;
                const blob = new Blob(chunks, { type: mimeType });
                chunks = [];
                if (!closed && duration >= 550) sendClip(blob);
              };
              mr.start();
              recorder = mr;
            }
          }
        } else {
          loudFrames = 0;
          if (recorder && now - lastLoud > 1100) {
            const mr = recorder;
            recorder = null;
            if (mr.state !== "inactive") mr.stop();
          }
        }
        raf = requestAnimationFrame(loop);
      };

      listeningRef.current = true;
      setMicActive(true);
      if (!speakingRef.current) setOrbState("listening");
      loop();

      stopMicRef.current = () => {
        closed = true;
        cancelAnimationFrame(raf);
        if (recorder && recorder.state !== "inactive") {
          try {
            recorder.stop();
          } catch {
            // ignore
          }
        }
        stream.getTracks().forEach((t) => t.stop());
        void ctx.close();
        micLevelRef.current = 0;
      };
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Microphone permission denied";
      setMicError(msg);
      listeningRef.current = false;
      setMicActive(false);
    }
  }, [sendWs, triggerBargeIn]);

  const teardown = useCallback(
    (openSummary = false) => {
      stopListening();
      if ("speechSynthesis" in window) window.speechSynthesis.cancel();
      speakingRef.current = null;
      setOrbState("idle");
      setTakeControl(false);
      setQueuePos(null);
      if (wsRef.current && wsRef.current.readyState <= WebSocket.OPEN) {
        wsRef.current.close();
      }
      wsRef.current = null;
      if (openSummary) setSummaryOpen(true);
    },
    [stopListening]
  );

  const handleServerMessage = useCallback(
    (msg: ServerMessage) => {
      switch (msg.type) {
        case "queued":
          setConnStatus("queued");
          setQueuePos(msg.position);
          setStatusLabel(`In queue #${msg.position}`);
          break;
        case "status":
          setConnStatus("opening");
          setQueuePos(null);
          setStatusLabel(msg.message);
          setOrbState("thinking");
          break;
        case "ready":
          setConnStatus("connected");
          setQueuePos(null);
          setSessionId(msg.session_id);
          setStatusLabel("Live");
          setOrbState(restingOrb());
          break;
        case "state":
          setWorkflow({
            workflow: msg.workflow,
            phase: msg.phase,
            fields: msg.fields,
            missing: msg.missing,
            confirmed: msg.confirmed,
            ledger: msg.ledger,
          });
          break;
        case "transcript":
          addMessage({ role: msg.role, text: msg.text });
          break;
        case "agent_text":
          if (msg.state) setWorkflow(msg.state);
          addMessage({ role: "agent", text: msg.text, tools: msg.tools });
          speakText(msg.text);
          break;
        case "frame":
          setFrameSrc(`data:image/jpeg;base64,${msg.data}`);
          if (msg.url) setCrmUrl(msg.url);
          break;
        case "error":
          addMessage({ role: "error", text: msg.message });
          setOrbState(restingOrb());
          break;
        case "ended":
          setConnStatus("ended");
          setStatusLabel(`Ended (${msg.reason})`);
          teardown(true);
          break;
      }
    },
    [addMessage, restingOrb, speakText, teardown]
  );

  const startSession = () => {
    if (wsRef.current) return;
    setMessages([]);
    setWorkflow(EMPTY_WORKFLOW);
    setFrameSrc(null);
    setSessionId(null);
    setConnStatus("connecting");
    setStatusLabel("Connecting");

    const scheme = window.location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${scheme}://${window.location.host}/ws`);
    wsRef.current = ws;
    ws.onmessage = (e) => handleServerMessage(JSON.parse(e.data) as ServerMessage);
    ws.onclose = () => {
      if (wsRef.current === ws) {
        setConnStatus((prev) => (prev === "ended" ? prev : "error"));
        setStatusLabel("Disconnected");
        teardown(false);
      }
    };
    ws.onerror = () => {
      setConnStatus("error");
      setStatusLabel("Connection error");
    };
    if (micSupported) void startListening();
  };

  const endSession = () => {
    sendWs({ type: "end" });
    setConnStatus("ended");
    setStatusLabel("Ended");
    teardown(true);
  };

  const sendTextPrompt = (text: string) => {
    const clean = text.trim();
    if (!clean || connStatus !== "connected") return;
    triggerBargeIn();
    sendWs({ type: "user_text", text: clean });
    setOrbState("thinking");
  };

  const handleViewportClick = (e: React.MouseEvent<HTMLImageElement>) => {
    if (!takeControl || !frameImgRef.current || connStatus !== "connected") return;
    const rect = frameImgRef.current.getBoundingClientRect();
    const x = (e.clientX - rect.left) / rect.width;
    const y = (e.clientY - rect.top) / rect.height;
    if (x >= 0 && x <= 1 && y >= 0 && y <= 1) {
      sendWs({ type: "browser_click", x, y });
    }
  };

  const downloadAuditJson = () => {
    const blob = new Blob(
      [JSON.stringify({ sessionId, workflow, messages, exportedAt: new Date().toISOString() }, null, 2)],
      { type: "application/json" }
    );
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `espocrm-session-${sessionId ?? "demo"}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const statusVariant =
    connStatus === "connected"
      ? "success"
      : connStatus === "queued" || connStatus === "opening" || connStatus === "connecting"
        ? "warning"
        : connStatus === "error"
          ? "destructive"
          : "secondary";

  const currentStep = stepIndex(workflow.phase);

  return (
    <div className="flex h-screen flex-col overflow-hidden">
      {/* Top Studio Header */}
      <header className="flex h-14 shrink-0 items-center justify-between border-b border-border/80 bg-card/75 px-4 backdrop-blur-md">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-primary/15 text-primary ring-1 ring-primary/30">
            <Bot className="h-4 w-4" />
          </div>
          <div>
            <div className="flex items-center gap-2 text-sm font-semibold tracking-tight">
              EspoCRM Voice Agent
              <Badge variant="outline" className="hidden text-[10px] sm:inline-flex">
                Live Browser AI
              </Badge>
            </div>
            <p className="hidden text-[11px] text-muted-foreground sm:block">
              Real-time voice guide · Contacts &amp; Opportunity Pipeline
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2.5">
          <Badge variant={statusVariant}>
            <span
              className={cn(
                "h-1.5 w-1.5 rounded-full",
                connStatus === "connected"
                  ? "animate-pulse bg-emerald-400"
                  : connStatus === "error"
                    ? "bg-rose-400"
                    : connStatus === "idle" || connStatus === "ended"
                      ? "bg-muted-foreground"
                      : "animate-pulse bg-amber-400"
              )}
            />
            {statusLabel}
          </Badge>

          {messages.length > 0 && (
            <Button variant="outline" size="sm" onClick={() => setSummaryOpen(true)}>
              <Activity className="h-3.5 w-3.5" />
              Summary
            </Button>
          )}

          <Dialog>
            <DialogTrigger asChild>
              <Button variant="ghost" size="icon" aria-label="How to test">
                <HelpCircle className="h-4 w-4" />
              </Button>
            </DialogTrigger>
            <DialogContent>
              <DialogHeader>
                <DialogTitle>How to test this live demo</DialogTitle>
                <DialogDescription>
                  The agent operates the public EspoCRM demo in a real browser and verifies every saved record.
                </DialogDescription>
              </DialogHeader>
              <div className="space-y-3 text-sm">
                <div className="rounded-lg border border-border bg-muted/40 p-3">
                  <p className="font-medium text-foreground">1. Talk to it</p>
                  <p className="mt-0.5 text-xs text-muted-foreground">
                    Click <strong>Start Session</strong> and say &ldquo;Create a contact&rdquo; or &ldquo;Move an
                    opportunity to Proposal&rdquo;. Watch it navigate EspoCRM live.
                  </p>
                </div>
                <div className="rounded-lg border border-border bg-muted/40 p-3">
                  <p className="font-medium text-foreground">2. Complete &amp; verify</p>
                  <p className="mt-0.5 text-xs text-muted-foreground">
                    Provide details, confirm the read-back, and toggle <strong>Take Control</strong> to click directly
                    inside EspoCRM and inspect the saved record.
                  </p>
                </div>
                <div className="rounded-lg border border-border bg-muted/40 p-3">
                  <p className="font-medium text-foreground">3. Interrupt it</p>
                  <p className="mt-0.5 text-xs text-muted-foreground">
                    Talk over the agent (or click <strong>Interrupt</strong>) to correct a name before Save or ask
                    &ldquo;What did you just do?&rdquo; — it clears confirmation and answers from the live audit ledger.
                  </p>
                </div>
              </div>
            </DialogContent>
          </Dialog>
        </div>
      </header>

      {/* Main Split Workspace */}
      <main className="grid min-h-0 flex-1 grid-cols-1 gap-3 p-3 lg:grid-cols-[1fr_400px]">
        {/* Left: Live Browser Stage */}
        <Card className="flex min-h-0 flex-col overflow-hidden">
          <div className="flex items-center justify-between gap-3 border-b border-border/80 bg-muted/30 px-3.5 py-2">
            <div className="flex min-w-0 items-center gap-2">
              <div className="flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-full bg-rose-500/70" />
                <span className="h-2.5 w-2.5 rounded-full bg-amber-500/70" />
                <span className="h-2.5 w-2.5 rounded-full bg-emerald-500/70" />
              </div>
              <div className="ml-2 truncate rounded-md border border-border/60 bg-background/70 px-2.5 py-0.5 font-mono text-[11px] text-muted-foreground">
                {crmUrl}
              </div>
            </div>

            <Tooltip>
              <TooltipTrigger asChild>
                <label className="flex shrink-0 cursor-pointer items-center gap-2 text-xs text-muted-foreground">
                  <MousePointerClick className="h-3.5 w-3.5" />
                  <span className="hidden sm:inline">Take Control</span>
                  <Switch
                    checked={takeControl}
                    onCheckedChange={setTakeControl}
                    disabled={connStatus !== "connected"}
                  />
                </label>
              </TooltipTrigger>
              <TooltipContent>
                When enabled, clicks on the CRM screen pass directly to the live EspoCRM browser.
              </TooltipContent>
            </Tooltip>
          </div>

          <div className="relative flex min-h-[280px] flex-1 items-center justify-center overflow-hidden bg-[#090d16]">
            {frameSrc ? (
              <img
                ref={frameImgRef}
                src={frameSrc}
                alt="Live EspoCRM browser viewport"
                onClick={handleViewportClick}
                className={cn(
                  "h-full w-full object-contain select-none",
                  takeControl && "cursor-crosshair ring-2 ring-inset ring-primary/60"
                )}
              />
            ) : connStatus === "queued" ? (
              <div className="flex max-w-sm flex-col items-center gap-3 p-6 text-center">
                <div className="flex h-12 w-12 items-center justify-center rounded-full bg-amber-500/15 text-amber-300">
                  <Loader2 className="h-6 w-6 animate-spin" />
                </div>
                <h2 className="text-base font-semibold">All browser seats are busy</h2>
                <p className="text-sm text-muted-foreground">
                  You are <span className="font-semibold text-foreground">#{queuePos} in line</span>. Your live
                  EspoCRM session starts automatically as soon as a seat opens.
                </p>
              </div>
            ) : connStatus === "opening" || connStatus === "connecting" ? (
              <div className="flex flex-col items-center gap-3 p-6 text-center">
                <Loader2 className="h-8 w-8 animate-spin text-primary" />
                <p className="text-sm font-medium">{statusLabel}…</p>
                <p className="text-xs text-muted-foreground">
                  Launching an isolated Chromium seat &amp; signing into EspoCRM demo
                </p>
              </div>
            ) : (
              <div className="flex max-w-md flex-col items-center gap-4 p-8 text-center">
                <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-primary/15 text-primary ring-1 ring-primary/30">
                  <Sparkles className="h-7 w-7" />
                </div>
                <div className="space-y-1.5">
                  <h2 className="text-lg font-semibold tracking-tight">Live Interactive EspoCRM Demo</h2>
                  <p className="text-sm text-muted-foreground">
                    Start a voice session to watch the AI navigate EspoCRM, create verified contacts, move
                    opportunities, and handle mid-sentence interruptions.
                  </p>
                </div>
                <Button size="lg" onClick={startSession} className="mt-1">
                  <PhoneCall className="h-4 w-4" />
                  Start Live Voice Session
                </Button>
                <p className="text-[11px] text-muted-foreground">
                  Works best in Chrome with headphones · Text input is always available
                </p>
              </div>
            )}
          </div>
        </Card>

        {/* Right: AI Presence Orb + Voice Controls + Tabbed Inspector */}
        <div className="flex min-h-0 flex-col gap-3">
          {/* 3D Presence Orb & Call Controls */}
          <Card className="shrink-0 overflow-hidden">
            <CardContent className="space-y-3 p-3">
              <AgentOrb state={orbState} micLevelRef={micLevelRef} pulseKey={pulseKey} />

              <div className="flex items-center gap-2">
                {!active ? (
                  <Button className="flex-1" onClick={startSession}>
                    <PhoneCall className="h-4 w-4" />
                    Start Session
                  </Button>
                ) : (
                  <Button variant="destructive" className="flex-1" onClick={endSession}>
                    <PhoneOff className="h-4 w-4" />
                    End Session
                  </Button>
                )}

                <Tooltip>
                  <TooltipTrigger asChild>
                    <Button
                      variant={micActive ? "secondary" : "outline"}
                      size="icon"
                      disabled={!active || !micSupported}
                      onClick={() => (micActive ? stopListening() : void startListening())}
                      aria-label={micActive ? "Mute microphone" : "Unmute microphone"}
                    >
                      {micActive ? <Mic className="h-4 w-4 text-emerald-400" /> : <MicOff className="h-4 w-4" />}
                    </Button>
                  </TooltipTrigger>
                  <TooltipContent>
                    {!micSupported
                      ? "Web Speech unavailable in this browser — use text input"
                      : micActive
                        ? "Mute microphone"
                        : "Unmute microphone"}
                  </TooltipContent>
                </Tooltip>

                <Tooltip>
                  <TooltipTrigger asChild>
                    <Button
                      variant="outline"
                      size="icon"
                      disabled={orbState !== "speaking"}
                      onClick={triggerBargeIn}
                      aria-label="Interrupt agent"
                    >
                      <Hand className="h-4 w-4 text-amber-400" />
                    </Button>
                  </TooltipTrigger>
                  <TooltipContent>Interrupt agent (barge-in)</TooltipContent>
                </Tooltip>
              </div>

              {micError && (
                <p className="rounded-md border border-rose-500/30 bg-rose-500/10 px-2.5 py-1.5 text-[11px] text-rose-300">
                  Mic error: {micError}
                </p>
              )}

              {connStatus === "connected" && !workflow.workflow && (
                <div className="flex flex-wrap gap-1.5">
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-7 flex-1 text-xs"
                    onClick={() => sendTextPrompt("Guide me through creating a new contact")}
                  >
                    <UserPlus className="h-3.5 w-3.5 text-primary" />
                    Create Contact
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-7 flex-1 text-xs"
                    onClick={() => sendTextPrompt("Help me move an opportunity to another pipeline stage")}
                  >
                    <TrendingUp className="h-3.5 w-3.5 text-emerald-400" />
                    Move Opportunity
                  </Button>
                </div>
              )}
            </CardContent>
          </Card>

          {/* Tabbed Chat / Workflow / Audit Panel */}
          <Card className="flex min-h-0 flex-1 flex-col overflow-hidden">
            <Tabs defaultValue="chat" className="flex min-h-0 flex-1 flex-col p-3">
              <TabsList>
                <TabsTrigger value="chat">Conversation</TabsTrigger>
                <TabsTrigger value="workflow">
                  Workflow
                  {workflow.workflow && (
                    <span className="ml-1 h-1.5 w-1.5 rounded-full bg-primary" />
                  )}
                </TabsTrigger>
                <TabsTrigger value="audit">
                  Audit
                  {workflow.ledger.length > 0 && (
                    <span className="ml-1 text-[10px] text-muted-foreground">({workflow.ledger.length})</span>
                  )}
                </TabsTrigger>
              </TabsList>

              {/* Chat Tab */}
              <TabsContent value="chat" className="flex min-h-0 flex-1 flex-col">
                <ScrollArea className="min-h-0 flex-1 pr-2">
                  <div className="space-y-2.5 py-1">
                    {messages.length === 0 ? (
                      <p className="py-8 text-center text-xs text-muted-foreground">
                        Start a session to talk with the agent. Transcripts and tool calls appear here live.
                      </p>
                    ) : (
                      messages.map((m) => (
                        <div
                          key={m.id}
                          className={cn(
                            "animate-msg-in rounded-lg px-3 py-2 text-xs leading-relaxed",
                            m.role === "user" && "ml-8 bg-primary/20 text-foreground",
                            m.role === "agent" && "mr-6 border border-border/70 bg-muted/50 text-foreground",
                            m.role === "event" && "text-center text-[11px] text-muted-foreground",
                            m.role === "error" && "border border-rose-500/30 bg-rose-500/15 text-rose-200"
                          )}
                        >
                          {(m.role === "user" || m.role === "agent") && (
                            <div className="mb-0.5 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                              {m.role === "user" ? "You" : "Agent"}
                            </div>
                          )}
                          <div>{m.text}</div>
                          {m.tools && m.tools.length > 0 && (
                            <div className="mt-1.5 flex flex-wrap gap-1">
                              {m.tools.map((t, idx) => (
                                <Badge key={`${t}-${idx}`} variant="outline" className="px-1.5 py-0 text-[10px]">
                                  {t}
                                </Badge>
                              ))}
                            </div>
                          )}
                        </div>
                      ))
                    )}
                    <div ref={chatEndRef} />
                  </div>
                </ScrollArea>

                <Separator className="my-2" />
                <form
                  className="flex gap-2"
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (!draftInput.trim()) return;
                    sendTextPrompt(draftInput);
                    setDraftInput("");
                  }}
                >
                  <Input
                    value={draftInput}
                    onChange={(e) => setDraftInput(e.target.value)}
                    placeholder={connStatus === "connected" ? "Speak or type a message…" : "Start session first"}
                    disabled={connStatus !== "connected"}
                  />
                  <Button type="submit" size="icon" disabled={connStatus !== "connected" || !draftInput.trim()}>
                    <Send className="h-4 w-4" />
                  </Button>
                </form>
              </TabsContent>

              {/* Workflow Tab */}
              <TabsContent value="workflow" className="flex min-h-0 flex-1 flex-col">
                <ScrollArea className="min-h-0 flex-1 pr-2">
                  {!workflow.workflow ? (
                    <p className="py-8 text-center text-xs text-muted-foreground">
                      No active workflow yet. Ask to create a contact or move an opportunity stage.
                    </p>
                  ) : (
                    <div className="space-y-4 py-1">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-semibold capitalize">
                          {workflow.workflow.replace(/_/g, " ")}
                        </span>
                        <Badge variant={workflow.phase === "saved" ? "success" : "default"}>
                          {workflow.phase}
                        </Badge>
                      </div>

                      {/* 4-Step Progress Bar */}
                      <div className="grid grid-cols-4 gap-1.5">
                        {WORKFLOW_STEPS.map((step, i) => {
                          const done = currentStep > i || workflow.phase === "saved";
                          const activeStep = currentStep === i && workflow.phase !== "saved";
                          return (
                            <div
                              key={step.key}
                              className={cn(
                                "flex flex-col items-center gap-1 rounded-md border p-2 text-[11px]",
                                done
                                  ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                                  : activeStep
                                    ? "border-primary/50 bg-primary/15 text-primary"
                                    : "border-border/60 bg-muted/20 text-muted-foreground"
                              )}
                            >
                              {done ? <CheckCircle2 className="h-3.5 w-3.5" /> : <Circle className="h-3.5 w-3.5" />}
                              <span>{step.label}</span>
                            </div>
                          );
                        })}
                      </div>

                      <Separator />

                      <div className="space-y-1.5">
                        <p className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
                          Draft Fields
                        </p>
                        {Object.entries(workflow.fields).map(([k, v]) => (
                          <div
                            key={k}
                            className="flex items-center justify-between rounded-md border border-border/60 bg-muted/30 px-2.5 py-1.5 text-xs"
                          >
                            <span className="capitalize text-muted-foreground">{k.replace(/_/g, " ")}</span>
                            <span className="font-medium text-foreground">{v}</span>
                          </div>
                        ))}
                        {workflow.missing.map((k) => (
                          <div
                            key={k}
                            className="flex items-center justify-between rounded-md border border-dashed border-amber-500/40 bg-amber-500/5 px-2.5 py-1.5 text-xs"
                          >
                            <span className="capitalize text-muted-foreground">{k.replace(/_/g, " ")}</span>
                            <Badge variant="warning" className="text-[10px]">
                              needed
                            </Badge>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </ScrollArea>
              </TabsContent>

              {/* Audit Ledger Tab */}
              <TabsContent value="audit" className="flex min-h-0 flex-1 flex-col">
                <ScrollArea className="min-h-0 flex-1 pr-2">
                  {workflow.ledger.length === 0 ? (
                    <p className="py-8 text-center text-xs text-muted-foreground">
                      Verified CRM actions and confirmation checks are logged here.
                    </p>
                  ) : (
                    <div className="space-y-1.5 py-1">
                      {workflow.ledger.map((entry) => (
                        <div
                          key={entry.step}
                          className="flex items-start gap-2 rounded-md border border-border/60 bg-muted/30 p-2 text-xs"
                        >
                          {entry.ok ? (
                            <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400" />
                          ) : (
                            <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-400" />
                          )}
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center justify-between gap-2">
                              <span className="font-medium text-foreground">
                                #{entry.step} {entry.action}
                              </span>
                              {entry.field && (
                                <Badge variant="outline" className="px-1.5 py-0 text-[10px]">
                                  {entry.field}
                                </Badge>
                              )}
                            </div>
                            <p className="mt-0.5 text-[11px] text-muted-foreground">{entry.detail}</p>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </ScrollArea>
              </TabsContent>
            </Tabs>
          </Card>
        </div>
      </main>

      {/* Post-Session Summary Dialog */}
      <Dialog open={summaryOpen} onOpenChange={setSummaryOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Session Summary</DialogTitle>
            <DialogDescription>
              Grounded record of what happened during this EspoCRM session.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 text-xs">
            <div className="grid grid-cols-2 gap-2">
              <Card>
                <CardHeader className="p-3">
                  <CardTitle className="text-xs text-muted-foreground">Workflow</CardTitle>
                </CardHeader>
                <CardContent className="p-3 pt-0 text-sm font-semibold capitalize">
                  {workflow.workflow ? workflow.workflow.replace(/_/g, " ") : "None"} ({workflow.phase})
                </CardContent>
              </Card>
              <Card>
                <CardHeader className="p-3">
                  <CardTitle className="text-xs text-muted-foreground">Verified Steps</CardTitle>
                </CardHeader>
                <CardContent className="p-3 pt-0 text-sm font-semibold">
                  {workflow.ledger.filter((l) => l.ok).length} / {workflow.ledger.length} actions
                </CardContent>
              </Card>
            </div>

            <div className="flex justify-end gap-2">
              <Button variant="outline" size="sm" onClick={downloadAuditJson}>
                <Download className="h-3.5 w-3.5" />
                Download Audit JSON
              </Button>
              <Button size="sm" onClick={() => setSummaryOpen(false)}>
                Close
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
