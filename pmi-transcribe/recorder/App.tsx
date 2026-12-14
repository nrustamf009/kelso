// PMI Recorder (Android): records one room's talks from the mixer (USB) or the phone mic and uploads them to the hub.
//
// Recording: ONE continuous AAC-ADTS file per talk (expo-audio, foreground service) — no gaps between chunks.
// Upload: the file is cut into ~60 s byte ranges by src/core/uploader.ts; every chunk stays on the phone until the
// hub confirms it. Background ticks come from the live level stream (JS timers stop when the screen is off).
import { useCameraPermissions, CameraView } from "expo-camera";
import {
  requestNotificationPermissionsAsync, requestRecordingPermissionsAsync, setAudioModeAsync,
  useAudioRecorder, useAudioStream, type RecordingOptions,
} from "expo-audio";
import { getBatteryLevelAsync } from "expo-battery";
import { randomUUID } from "expo-crypto";
import { activateKeepAwakeAsync, deactivateKeepAwake } from "expo-keep-awake";
import { StatusBar } from "expo-status-bar";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Alert, AppState, Platform, Pressable, SafeAreaView, ScrollView, StyleSheet, Text, TextInput, View,
} from "react-native";

import { isValidCode, normalizeBaseUrl, normalizeCode, parsePairingPayload } from "./src/core/pairing.ts";
import { formatTalk, pickTalk } from "./src/core/schedule.ts";
import type { DeviceMe } from "./src/core/types.ts";
import { newRecording, recoverAfterCrash, Uploader } from "./src/core/uploader.ts";
import { audioFiles, makeHttp, sha256Hex } from "./src/native/io.ts";
import { getSetting, getToken, setSetting, setToken, SqliteStore } from "./src/native/store.ts";

const RECORDING: RecordingOptions = {
  extension: ".aac",
  sampleRate: 48000,
  numberOfChannels: 1,
  bitRate: 64000,
  isMeteringEnabled: true,
  directory: "document",
  android: {
    extension: ".aac",
    outputFormat: "aac_adts", // streamable: byte ranges of the growing file are valid audio
    audioEncoder: "aac",
    sampleRate: 48000,
    audioSource: "voice_recognition", // no automatic gain control on most phones
  },
  ios: { extension: ".aac", sampleRate: 48000, audioQuality: 96 },
  web: {},
};
const TICK_MS = 5000;
const HEARTBEAT_MS = 10000;
const store = new SqliteStore();

export default function App() {
  const [baseUrl, setBaseUrl] = useState<string | null>(null);
  const [token, setTok] = useState<string | null>(null);
  const [me, setMe] = useState<DeviceMe | null>(null);
  const [talkKey, setTalkKey] = useState<string | null>(null);
  const [activeRid, setActiveRid] = useState<string | null>(null);
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [now, setNow] = useState(Date.now());
  const [levelDb, setLevelDb] = useState(-90);
  const [inputName, setInputName] = useState<string>("");
  const [status, setStatus] = useState({ pending: 0, uploaded: 0, online: null as boolean | null, error: "" });
  const [loading, setLoading] = useState(true);

  const tokenRef = useRef<string | null>(null);
  tokenRef.current = token;
  const levelRef = useRef(-90);
  const lastTick = useRef(0);
  const lastBeat = useRef(0);
  const activeRef = useRef<string | null>(null);
  activeRef.current = activeRid;

  const http = useMemo(() => (baseUrl ? makeHttp(baseUrl, () => tokenRef.current) : null), [baseUrl]);
  const uploader = useMemo(() => http && new Uploader({ store, http, files: audioFiles, sha256: sha256Hex }), [http]);

  const recorder = useAudioRecorder(RECORDING, (s) => {
    // the system or the notification's stop button ended the recording
    if (s.isFinished && activeRef.current) void finishRecording(activeRef.current, s.hasError ? s.error : null);
  });

  // ---- periodic work: upload + heartbeat. Called by a timer in the foreground and by audio buffers otherwise.
  const tick = useCallback(async (force = false) => {
    const t = Date.now();
    if (!force && t - lastTick.current < TICK_MS) return;
    lastTick.current = t;
    if (!uploader || !http) return;
    await uploader.tick().catch((e) => setStatus((s) => ({ ...s, error: String(e) })));
    const u = uploader.status;
    setStatus({ pending: u.pending, uploaded: u.uploadedTotal, online: u.online, error: u.lastError ?? "" });
    if (u.revoked) {
      await setToken(null);
      setTok(null);
      return;
    }
    if (force || t - lastBeat.current >= HEARTBEAT_MS) {
      lastBeat.current = t;
      const rec = activeRef.current ? await store.get(activeRef.current) : null;
      const battery = await getBatteryLevelAsync().catch(() => null);
      await http({ method: "POST", path: "/api/device/heartbeat", json: {
        recording_id: rec?.rid ?? null, last_seq: rec && rec.uploaded > 0 ? rec.uploaded - 1 : null,
        level_db: activeRef.current ? Math.round(levelRef.current) : null,
        battery: battery !== null && battery >= 0 ? battery : null, queue_len: u.pending, is_recording: !!activeRef.current,
      } }).catch(() => {});
    }
  }, [uploader, http]);

  const { stream } = useAudioStream({
    sampleRate: 16000, channels: 1, encoding: "int16",
    onBuffer: (b) => {
      const s = new Int16Array(b.data);
      let sum = 0;
      for (let i = 0; i < s.length; i++) sum += (s[i] / 32768) ** 2;
      levelRef.current = Math.max(-90, 10 * Math.log10(sum / Math.max(1, s.length) || 1e-9));
      void tick();
    },
  });

  // ---- boot: load pairing, recover recordings interrupted by a crash
  useEffect(() => {
    (async () => {
      const [b, t] = await Promise.all([getSetting("baseUrl"), getToken()]);
      setBaseUrl(b);
      setTok(t);
      const n = await recoverAfterCrash(store, audioFiles, null);
      if (n) Alert.alert("Recovered", `${n} recording(s) from before the app restarted will be uploaded now.`);
      await setSetting("activeRid", null);
      setLoading(false);
    })();
  }, []);

  const loadMe = useCallback(async () => {
    if (!http) return;
    try {
      const r = await http({ method: "GET", path: "/api/device/me" });
      if (r.status === 401) {
        await setToken(null);
        setTok(null);
        return;
      }
      if (r.status !== 200) throw new Error(`hub error ${r.status}`);
      const m = r.json as DeviceMe;
      setMe(m);
      setTalkKey((k) => k ?? pickTalk(m.schedule, new Date())?.key ?? null);
    } catch (e) {
      setStatus((s) => ({ ...s, online: false, error: `Hub not reachable: ${(e as Error).message}` }));
    }
  }, [http]);

  useEffect(() => { if (token) void loadMe(); }, [token, loadMe]);

  // foreground timer (JS timers pause when the app is in the background; audio buffers keep ticking then)
  useEffect(() => {
    const id = setInterval(() => {
      setNow(Date.now());
      setLevelDb(levelRef.current);
      void tick();
    }, 1000);
    const sub = AppState.addEventListener("change", (st) => { if (st === "active") void tick(true); });
    return () => { clearInterval(id); sub.remove(); };
  }, [tick]);

  // ---- recording
  async function start() {
    const perm = await requestRecordingPermissionsAsync();
    if (!perm.granted) return Alert.alert("Microphone", "Allow microphone access in Android settings.");
    if (Platform.OS === "android") await requestNotificationPermissionsAsync().catch(() => null);
    await setAudioModeAsync({ allowsRecording: true, allowsBackgroundRecording: true, interruptionMode: "doNotMix" });
    const rid = randomUUID();
    await recorder.prepareToRecordAsync({ ...RECORDING, fileName: `rec-${rid}` });
    const uri = recorder.uri;
    if (!uri) return Alert.alert("Recorder", "Could not create the recording file.");
    await store.put(newRecording(rid, uri, talkKey, new Date()));
    await setSetting("activeRid", rid);
    recorder.record();
    setActiveRid(rid);
    setStartedAt(Date.now());
    await activateKeepAwakeAsync("recording").catch(() => {});
    try { await stream.start(); } catch { /* level meter unavailable: uploads continue in the foreground */ }
    try { setInputName((await recorder.getCurrentInput()).name); } catch { setInputName(""); }
  }

  async function finishRecording(rid: string, error: string | null) {
    if (activeRef.current !== rid) return;
    activeRef.current = null;
    setActiveRid(null);
    setStartedAt(null);
    try { stream.stop(); } catch { /* not running */ }
    void deactivateKeepAwake("recording");
    const rec = await store.get(rid);
    if (rec) {
      rec.finalSize = await audioFiles.size(rec.uri);
      await store.put(rec);
    }
    await setSetting("activeRid", null);
    if (error) Alert.alert("Recording stopped", error);
    void tick(true);
  }

  async function stop() {
    const rid = activeRef.current;
    if (!rid) return;
    try { await recorder.stop(); } catch { /* already stopped */ }
    await finishRecording(rid, null);
  }

  async function unpair() {
    if (activeRid) return;
    await setToken(null);
    setTok(null);
    setMe(null);
  }

  if (loading) return <SafeAreaView style={st.page}><Text>Loading…</Text></SafeAreaView>;
  if (!token || !baseUrl) {
    return <Pairing onPaired={async (b, t) => {
      await setSetting("baseUrl", b);
      await setToken(t);
      setBaseUrl(b);
      setTok(t);
    }} />;
  }

  const talk = me?.schedule.find((e) => e.key === talkKey) ?? null;
  const blocked = !!talk && !talk.recording_allowed;
  const elapsed = startedAt ? Math.floor((now - startedAt) / 1000) : 0;
  const levelPct = Math.max(0, Math.min(100, ((levelDb + 60) / 60) * 100));

  return (
    <SafeAreaView style={st.page}>
      <StatusBar style="dark" />
      <ScrollView contentContainerStyle={st.body}>
        <View style={st.row}>
          <Text style={st.h1}>{me?.room_name ?? "…"}</Text>
          <Text style={[st.pill, status.online === false ? st.bad : st.ok]}>
            {status.online === false ? "offline — saving on phone" : "hub connected"}
          </Text>
        </View>
        <Text style={st.muted}>{me?.event ?? baseUrl}</Text>

        <Text style={st.label}>Talk</Text>
        <ScrollView style={st.list} nestedScrollEnabled>
          {(me?.schedule ?? []).map((e) => (
            <Pressable key={e.key} disabled={!!activeRid} onPress={() => setTalkKey(e.key)}
                       style={[st.item, e.key === talkKey && st.itemOn]}>
              <Text style={st.itemText}>{formatTalk(e, me?.timezone ?? "UTC")}</Text>
              {!e.consent_recording && <Text style={st.warn}>No recording consent</Text>}
            </Pressable>
          ))}
          <Pressable disabled={!!activeRid} onPress={() => setTalkKey(null)} style={[st.item, talkKey === null && st.itemOn]}>
            <Text style={st.itemText}>Other / unscheduled (no consent on file)</Text>
          </Pressable>
        </ScrollView>
        {talk && !talk.consent_recording && (
          <Text style={st.warn}>{blocked ? "Recording is blocked for this talk (no consent)."
            : "No recording consent: audio is archived on the hub only, not transcribed."}</Text>
        )}

        {activeRid ? (
          <Pressable style={[st.big, st.stop]} onPress={() => Alert.alert("Stop recording?", talk?.title ?? "", [
            { text: "Cancel", style: "cancel" }, { text: "Stop", style: "destructive", onPress: () => void stop() }])}>
            <Text style={st.bigText}>■ Stop · {fmt(elapsed)}</Text>
          </Pressable>
        ) : (
          <Pressable style={[st.big, blocked && st.disabled]} disabled={blocked} onPress={() => void start()}>
            <Text style={st.bigText}>● Start recording</Text>
          </Pressable>
        )}

        <View style={st.meter}><View style={[st.meterFill, { width: `${activeRid ? levelPct : 0}%` }]} /></View>
        <Text style={st.muted}>
          Input: {inputName || "automatic"} · a USB audio interface from the mixer is used automatically when plugged in.
          The bar must move when people speak.
        </Text>
        <Text style={st.stat}>Uploaded this session: {status.uploaded} · waiting on phone: {status.pending}</Text>
        {!!status.error && <Text style={st.err}>{status.error}</Text>}
        <Text style={st.muted}>
          Keep the phone on power. Locking the screen is fine — recording continues (see the notification).
          If Wi-Fi drops, chunks wait on the phone and upload later.
        </Text>
        {!activeRid && <Pressable onPress={() => Alert.alert("Unpair this phone?", "", [
          { text: "Cancel", style: "cancel" }, { text: "Unpair", style: "destructive", onPress: () => void unpair() }])}>
          <Text style={st.link}>Unpair</Text>
        </Pressable>}
      </ScrollView>
    </SafeAreaView>
  );
}

function Pairing({ onPaired }: { onPaired: (baseUrl: string, token: string) => Promise<void> }) {
  const [perm, requestPerm] = useCameraPermissions();
  const [scanning, setScanning] = useState(false);
  const [hub, setHub] = useState("");
  const [code, setCode] = useState("");
  const [err, setErr] = useState("");
  const busy = useRef(false);

  async function pair(baseRaw: string, codeRaw: string) {
    if (busy.current) return;
    busy.current = true;
    setErr("");
    try {
      const base = normalizeBaseUrl(baseRaw);
      if (!isValidCode(codeRaw)) throw new Error("The code looks wrong (8 letters/digits).");
      const r = await fetch(`${base}/api/devices/pair`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code: normalizeCode(codeRaw), device_name: `Android ${Platform.Version}` }),
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.detail ?? `pairing failed (${r.status})`);
      await onPaired(base, j.token);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      busy.current = false;
      setScanning(false);
    }
  }

  if (scanning) {
    return (
      <View style={{ flex: 1 }}>
        <CameraView style={{ flex: 1 }} facing="back" barcodeScannerSettings={{ barcodeTypes: ["qr"] }}
          onBarcodeScanned={({ data }) => {
            const t = parsePairingPayload(data);
            if (t) void pair(t.baseUrl, t.code);
          }} />
        <Pressable style={[st.big, st.stop]} onPress={() => setScanning(false)}><Text style={st.bigText}>Cancel</Text></Pressable>
      </View>
    );
  }
  return (
    <SafeAreaView style={st.page}>
      <ScrollView contentContainerStyle={st.body}>
        <Text style={st.h1}>Pair this phone</Text>
        <Text style={st.muted}>On the hub: Admin → Pair a device → choose the room. Then scan the QR code.</Text>
        <Pressable style={st.big} onPress={async () => {
          if (!perm?.granted && !(await requestPerm()).granted) return setErr("Camera permission is needed to scan.");
          setScanning(true);
        }}><Text style={st.bigText}>Scan QR code</Text></Pressable>
        <Text style={st.label}>…or type it</Text>
        <TextInput style={st.input} placeholder="Hub address, e.g. https://hub.tailnet.ts.net" autoCapitalize="none"
                   autoCorrect={false} value={hub} onChangeText={setHub} />
        <TextInput style={st.input} placeholder="Pairing code" autoCapitalize="characters" value={code} onChangeText={setCode} />
        <Pressable style={st.btn} onPress={() => void pair(hub, code)}><Text style={st.btnText}>Pair</Text></Pressable>
        {!!err && <Text style={st.err}>{err}</Text>}
      </ScrollView>
    </SafeAreaView>
  );
}

function fmt(s: number): string {
  return [Math.floor(s / 3600), Math.floor(s / 60) % 60, s % 60].map((v) => String(v).padStart(2, "0")).join(":");
}

const st = StyleSheet.create({
  page: { flex: 1, backgroundColor: "#f5f6f8" },
  body: { padding: 20, gap: 10 },
  row: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  h1: { fontSize: 26, fontWeight: "700", color: "#1d2329" },
  muted: { color: "#5f6b76", fontSize: 13 },
  label: { marginTop: 8, fontWeight: "600" },
  list: { maxHeight: 220, backgroundColor: "#fff", borderRadius: 8, borderWidth: 1, borderColor: "#dde2e7" },
  item: { padding: 10, borderBottomWidth: 1, borderBottomColor: "#eef1f4" },
  itemOn: { backgroundColor: "#e6f0fb" },
  itemText: { color: "#1d2329" },
  warn: { color: "#9a5b00", fontSize: 13 },
  big: { backgroundColor: "#0b5cad", padding: 18, borderRadius: 10, alignItems: "center", marginTop: 8 },
  stop: { backgroundColor: "#b3261e" },
  disabled: { opacity: 0.4 },
  bigText: { color: "#fff", fontSize: 20, fontWeight: "700" },
  meter: { height: 14, backgroundColor: "#e2e6ea", borderRadius: 7, overflow: "hidden" },
  meterFill: { height: "100%", backgroundColor: "#1e8e3e" },
  stat: { fontSize: 15 },
  err: { color: "#b3261e" },
  pill: { paddingHorizontal: 8, paddingVertical: 2, borderRadius: 10, overflow: "hidden", fontSize: 12 },
  ok: { backgroundColor: "#e6f4ea", color: "#1e6b34" },
  bad: { backgroundColor: "#fde7e5", color: "#9b1c14" },
  input: { backgroundColor: "#fff", borderWidth: 1, borderColor: "#cfd6dd", borderRadius: 8, padding: 10 },
  btn: { backgroundColor: "#1d2329", padding: 12, borderRadius: 8, alignItems: "center" },
  btnText: { color: "#fff", fontWeight: "600" },
  link: { color: "#0b5cad", marginTop: 12 },
});
