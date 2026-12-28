#!/usr/bin/env python3
"""
NS Cloud Drive - External NishDrop Sidecar Adapter (Black-Box RPC Client).

Strict boundary:
- Consumes NishDrop exclusively via its public `nishdrop serve` stdio JSON-RPC CLI.
- Zero NishDrop source code is copied, vendored, or modified inside NS Cloud Drive.
- Zero server secrets or Supabase service_role keys are ever accepted or forwarded.
- Zero idle RAM: subprocesses are spawned on demand for active transfers and stopped
  cleanly (`quit` -> bounded wait -> kill) as soon as the session ends.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple


DEFAULT_APP_ID = "ns-clouddrive"
ROUTE_BADGE_MAP = {
    "LAN Direct": "LAN",
    "Direct P2P": "P2P Direct",
    "TURN Relay": "Relay",
}

ALLOWED_CONFIG_KEYS = frozenset(
    (
        "server",
        "supabaseUrl",
        "supabaseAnonKey",
        "displayName",
        "appId",
        "stunServers",
        "iceServers",
        "maxSpeedBytesPerSec",
        "autoAccept",
    )
)

FORBIDDEN_KEY_PATTERN = re.compile(r"(service[_-]?role|admin[_-]?key|secret|private[_-]?key)", re.IGNORECASE)


def map_route_badge(raw_route: str) -> str:
    clean = str(raw_route or "").strip()
    if clean in ROUTE_BADGE_MAP:
        return ROUTE_BADGE_MAP[clean]
    low = clean.lower()
    if "lan" in low:
        return "LAN"
    if "relay" in low or "turn" in low:
        return "Relay"
    if "p2p" in low or "direct" in low:
        return "P2P Direct"
    return "P2P Direct"


def _safe_int(val: Any, default: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        if isinstance(val, float) and not math.isfinite(val):
            return default
        return int(val)
    except (TypeError, ValueError, OverflowError):
        return default


def sanitize_public_config(raw: Optional[Dict[str, Any]], default_display_name: str = "") -> Dict[str, Any]:
    """Keep strictly public/safe NishDrop config fields; reject server secrets."""
    out: Dict[str, Any] = {"appId": DEFAULT_APP_ID}
    if default_display_name:
        out["displayName"] = re.sub(r"[\x00-\x1f\x7f]", "", default_display_name).strip()[:64]
    if not isinstance(raw, dict):
        return out
    for key, val in raw.items():
        if not isinstance(key, str):
            continue
        if FORBIDDEN_KEY_PATTERN.search(key):
            raise ValueError(f"Refusing forbidden secret field in NishDrop config: {key}")
        if key not in ALLOWED_CONFIG_KEYS:
            continue
        if key == "iceServers":
            if not isinstance(val, list):
                continue
            cleaned_ice: List[Dict[str, Any]] = []
            for item in val[:8]:
                if not isinstance(item, dict):
                    continue
                urls = item.get("urls")
                if not isinstance(urls, list) or not all(isinstance(u, str) and re.match(r"^(stuns?|turns?):", u.strip(), re.I) for u in urls):
                    continue
                entry: Dict[str, Any] = {"urls": [u.strip() for u in urls[:4]]}
                if isinstance(item.get("username"), str):
                    entry["username"] = item["username"][:256]
                if isinstance(item.get("credential"), str):
                    entry["credential"] = item["credential"][:256]
                cleaned_ice.append(entry)
            if cleaned_ice:
                out["iceServers"] = cleaned_ice
        elif key == "stunServers":
            if isinstance(val, list):
                out["stunServers"] = [
                    u.strip() for u in val[:8] if isinstance(u, str) and re.match(r"^stuns?:", u.strip(), re.I)
                ]
        elif key == "maxSpeedBytesPerSec":
            if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val) and val >= 0:
                out["maxSpeedBytesPerSec"] = int(val)
            else:
                raise ValueError("maxSpeedBytesPerSec must be a finite non-negative number")
        elif key == "autoAccept":
            if isinstance(val, bool):
                out["autoAccept"] = val
        elif isinstance(val, str):
            cleaned_str = re.sub(r"[\x00-\x1f\x7f]", "", val).strip()[:512]
            if cleaned_str:
                out[key] = cleaned_str
    out.setdefault("appId", DEFAULT_APP_ID)
    return out


def resolve_nishdrop_binary(override: str = "") -> Optional[str]:
    """Locate the external `nishdrop` CLI binary without coupling to NishDrop source."""
    if override and override.strip():
        cand = override.strip()
        return os.path.realpath(cand) if os.path.isfile(cand) else None
    candidates: List[str] = []
    env_bin = os.environ.get("NSCD_NISHDROP_BIN", "").strip()
    if env_bin:
        candidates.append(env_bin)
    found_path = shutil.which("nishdrop")
    if found_path:
        candidates.append(found_path)
    home = os.path.expanduser("~")
    exe_name = "nishdrop.exe" if os.name == "nt" else "nishdrop"
    candidates.append(os.path.join(home, ".nishdrop", "bin", exe_name))
    for cand in candidates:
        if cand and os.path.isfile(cand):
            return os.path.realpath(cand)
    return None


class NishDropSidecarSession:
    """Single on-demand `nishdrop serve` subprocess session (0 MB idle RAM)."""

    def __init__(
        self,
        binary_path: str,
        config: Optional[Dict[str, Any]] = None,
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
        popen_factory: Callable[..., Any] = subprocess.Popen,
    ):
        self.session_id = str(uuid.uuid4())
        self.binary_path = binary_path
        self.config = sanitize_public_config(config)
        self._on_event = on_event
        self._popen_factory = popen_factory
        self._proc: Optional[Any] = None
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._reader_thread: Optional[threading.Thread] = None
        self._ready_event = threading.Event()
        self._room_event = threading.Event()
        self._probe_event = threading.Event()
        self._list_event = threading.Event()
        self._closed = False

        self.state: str = "init"  # init | ready | waiting | active | paused | completed | failed | closed
        self.version: str = ""
        self.protocol_version: int = 0
        self.max_concurrent: int = 4
        self.supported_commands: List[str] = []
        self.route_raw: str = ""
        self.route_badge: str = ""
        self.diagnostics: Dict[str, Any] = {}
        self.manifest: Dict[str, Any] = {}
        self.room_info: Dict[str, Any] = {}
        self.progress: Dict[str, Any] = {}
        self.probe_result: Dict[str, Any] = {}
        self.sessions_snapshot: Dict[str, Any] = {}
        self.chat_messages: List[Dict[str, Any]] = []
        self.max_speed_bps: int = _safe_int(self.config.get("maxSpeedBytesPerSec"), 0)
        self._pending_probe_id: str = ""
        self._pending_list_id: str = ""
        self.last_error: str = ""
        self.files_completed: List[Dict[str, Any]] = []
        self.events: List[Dict[str, Any]] = []

    def start(self, timeout_sec: float = 5.0) -> Dict[str, Any]:
        with self._lock:
            if self._proc is not None:
                return {"ok": True, "version": self.version, "protocolVersion": self.protocol_version}
            kwargs: Dict[str, Any] = {
                "stdin": subprocess.PIPE,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.DEVNULL,
                "text": True,
                "encoding": "utf-8",
                "bufsize": 1,
            }
            if os.name == "nt":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self._proc = self._popen_factory([self.binary_path, "serve"], **kwargs)
            self._reader_thread = threading.Thread(target=self._read_loop, daemon=True, name=f"nishdrop-rpc-{self.session_id[:8]}")
            self._reader_thread.start()

        if not self._ready_event.wait(timeout=timeout_sec):
            self.stop()
            raise TimeoutError("NishDrop sidecar did not emit ready event in time.")
        return {"ok": True, "version": self.version, "protocolVersion": self.protocol_version}

    def _read_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    ev = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(ev, dict):
                    self._handle_event(ev)
        except Exception:
            pass
        finally:
            with self._lock:
                if self.state not in ("completed", "failed", "closed"):
                    self.state = "closed"
                self._ready_event.set()
                self._room_event.set()
                self._probe_event.set()
                self._list_event.set()

    def _handle_event(self, ev: Dict[str, Any]) -> None:
        name = str(ev.get("event") or "")
        should_stop = False
        with self._lock:
            if len(self.events) >= 100:
                self.events.pop(0)
            self.events.append(ev)
            if name == "ready":
                self.version = str(ev.get("version") or "")
                self.protocol_version = _safe_int(ev.get("protocolVersion"), 0)
                if ev.get("maxConcurrent") is not None:
                    self.max_concurrent = max(1, _safe_int(ev.get("maxConcurrent"), 4))
                cmds = ev.get("commands")
                if isinstance(cmds, list):
                    self.supported_commands = [str(c) for c in cmds]
                self.state = "ready"
                self._ready_event.set()
            elif name == "probe_result":
                ev_id = str(ev.get("id") or "")
                if not self._pending_probe_id or not ev_id or ev_id == self._pending_probe_id:
                    self.probe_result = dict(ev)
                    self._probe_event.set()
            elif name == "sessions":
                ev_id = str(ev.get("id") or "")
                if not self._pending_list_id or not ev_id or ev_id == self._pending_list_id:
                    self.sessions_snapshot = dict(ev)
                    self._list_event.set()
            elif name == "manifest":
                raw_files = ev.get("files")
                self.manifest = {
                    "totalFiles": _safe_int(ev.get("totalFiles"), 0),
                    "totalBytes": _safe_int(ev.get("totalBytes"), 0),
                    "files": [dict(x) if isinstance(x, dict) else x for x in raw_files[:500]] if isinstance(raw_files, list) else [],
                }
            elif name == "diagnostics":
                self.diagnostics = {
                    "route": str(ev.get("route") or ""),
                    "ipVersion": str(ev.get("ipVersion") or ""),
                    "localType": str(ev.get("localType") or ""),
                    "remoteType": str(ev.get("remoteType") or ""),
                    "localAddress": str(ev.get("localAddress") or ""),
                    "remoteAddress": str(ev.get("remoteAddress") or ""),
                    "rttMs": ev.get("rttMs"),
                    "natHint": str(ev.get("natHint") or ""),
                }
                if self.diagnostics["route"] and not self.route_badge:
                    self.route_raw = self.diagnostics["route"]
                    self.route_badge = map_route_badge(self.route_raw)
            elif name == "chat":
                if len(self.chat_messages) >= 50:
                    self.chat_messages.pop(0)
                self.chat_messages.append({
                    "sender": str(ev.get("sender") or ""),
                    "text": str(ev.get("text") or "")[:1024],
                    "ts": ev.get("ts"),
                })
            elif name == "room_ready":
                self.room_info = {
                    "roomId": str(ev.get("roomId") or ""),
                    "pairingCode": str(ev.get("pairingCode") or ""),
                    "inviteToken": str(ev.get("inviteToken") or ""),
                    "inviteUrl": str(ev.get("inviteUrl") or ""),
                    "totalFiles": _safe_int(ev.get("totalFiles"), 0),
                    "totalBytes": _safe_int(ev.get("totalBytes"), 0),
                }
                self.state = "waiting"
                self._room_event.set()
            elif name == "joined":
                self.room_info = {
                    "roomId": str(ev.get("roomId") or ""),
                    "pairingCode": str(ev.get("pairingCode") or ""),
                    "outputDir": str(ev.get("outputDir") or ""),
                }
                self.state = "active"
                self._room_event.set()
            elif name == "route":
                self.route_raw = str(ev.get("route") or "")
                self.route_badge = map_route_badge(self.route_raw)
            elif name == "progress":
                data = ev.get("data")
                if isinstance(data, dict):
                    self.progress = dict(data)
                self.state = "active"
            elif name == "paused":
                self.state = "paused" if ev.get("paused") else "active"
            elif name == "file_complete":
                self.files_completed.append({
                    "file": str(ev.get("file") or ""),
                    "verified": bool(ev.get("verified")),
                    "path": str(ev.get("path") or ""),
                    "size": _safe_int(ev.get("size"), 0),
                })
            elif name == "complete":
                self.state = "completed"
            elif name == "session_end":
                if ev.get("ok"):
                    self.state = "completed"
                else:
                    self.state = "failed"
                    self.last_error = str(ev.get("error") or "Session ended with error")
                    self._room_event.set()
                should_stop = True
            elif name == "error":
                self.last_error = str(ev.get("error") or "Unknown NishDrop error")
                self._room_event.set()
            elif name == "bye":
                self.state = "closed"

        if self._on_event is not None:
            try:
                self._on_event(ev)
            except Exception:
                pass

        if should_stop:
            threading.Thread(target=self.stop, daemon=True).start()

    def write_command(self, payload: Dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or self._closed:
            raise RuntimeError("NishDrop session is not running.")
        line = json.dumps(payload, separators=(",", ":")) + "\n"
        with self._write_lock:
            proc.stdin.write(line)
            proc.stdin.flush()

    def ping(self, cmd_id: str = "1") -> None:
        self.write_command({"cmd": "ping", "id": cmd_id})

    def probe(self, timeout_sec: float = 12.0, config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        req_id = f"probe-{uuid.uuid4().hex[:6]}"
        with self._lock:
            self._pending_probe_id = req_id
            self.probe_result = {}
            self._probe_event.clear()
        payload: Dict[str, Any] = {"cmd": "probe", "id": req_id}
        if config is not None:
            payload["config"] = sanitize_public_config(config)
        elif self.config:
            payload["config"] = self.config
        self.write_command(payload)
        if not self._probe_event.wait(timeout=timeout_sec):
            raise TimeoutError("NishDrop probe timed out.")
        with self._lock:
            if not self.probe_result:
                raise RuntimeError(self.last_error or "NishDrop sidecar exited before probe completed.")
            return dict(self.probe_result)

    def accept_files(
        self,
        file_ids: Optional[List[str]] = None,
        resume_offsets: Optional[Dict[str, Any]] = None,
        session_id: str = "",
    ) -> None:
        payload: Dict[str, Any] = {"cmd": "accept"}
        if session_id:
            payload["sessionId"] = session_id
        if file_ids is not None:
            if not isinstance(file_ids, list):
                raise ValueError("fileIds must be a list of strings")
            cleaned_ids = [str(fid).strip()[:256] for fid in file_ids[:500] if isinstance(fid, str) and fid.strip()]
            payload["fileIds"] = cleaned_ids
        if resume_offsets is not None:
            if not isinstance(resume_offsets, dict):
                raise ValueError("resumeOffsets must be an object mapping fileId to byte offset")
            cleaned_offsets: Dict[str, int] = {}
            for k, v in list(resume_offsets.items())[:500]:
                if not isinstance(k, str) or not k.strip():
                    raise ValueError("resumeOffsets keys must be non-empty strings")
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
                    raise ValueError(f"resumeOffsets[{k}] must be a finite non-negative number")
                cleaned_offsets[k.strip()[:256]] = int(v)
            payload["resumeOffsets"] = cleaned_offsets
        self.write_command(payload)

    def reject_transfer(self, reason: str = "declined", session_id: str = "") -> None:
        if not isinstance(reason, str):
            raise ValueError("reason must be a string")
        payload: Dict[str, Any] = {"cmd": "reject", "reason": (reason.strip() or "declined")[:256]}
        if session_id:
            payload["sessionId"] = session_id
        self.write_command(payload)

    def send_chat(self, text: str, session_id: str = "") -> None:
        if not isinstance(text, str):
            raise ValueError("Chat message text must be a string.")
        clean = text[:1024]
        if not clean:
            raise ValueError("Chat message text is required.")
        payload: Dict[str, Any] = {"cmd": "chat", "text": clean}
        if session_id:
            payload["sessionId"] = session_id
        self.write_command(payload)

    def set_max_speed(self, max_speed_bps: int, session_id: str = "") -> None:
        if isinstance(max_speed_bps, bool) or not isinstance(max_speed_bps, (int, float)) or not math.isfinite(max_speed_bps) or max_speed_bps < 0:
            raise ValueError("maxSpeedBytesPerSec must be a finite non-negative number")
        bps = int(max_speed_bps)
        payload: Dict[str, Any] = {"cmd": "set_limit", "maxSpeedBytesPerSec": bps}
        if session_id:
            payload["sessionId"] = session_id
        self.write_command(payload)
        with self._lock:
            self.max_speed_bps = bps

    def set_max_concurrent(self, max_concurrent: int) -> None:
        if isinstance(max_concurrent, bool) or not isinstance(max_concurrent, (int, float)) or not math.isfinite(max_concurrent) or max_concurrent < 1:
            raise ValueError("maxConcurrent must be a finite integer >= 1")
        limit = int(max_concurrent)
        self.write_command({"cmd": "set_max_concurrent", "maxConcurrent": limit})
        with self._lock:
            self.max_concurrent = limit

    def list_sessions(self, timeout_sec: float = 3.0) -> Dict[str, Any]:
        req_id = f"list-{uuid.uuid4().hex[:6]}"
        with self._lock:
            self._pending_list_id = req_id
            self.sessions_snapshot = {}
            self._list_event.clear()
        self.write_command({"cmd": "list", "id": req_id})
        self._list_event.wait(timeout=timeout_sec)
        with self._lock:
            return dict(self.sessions_snapshot)

    def cancel_all(self) -> None:
        self.write_command({"cmd": "cancel_all"})

    def send_files(self, files: List[str], wait_room_sec: float = 12.0) -> Dict[str, Any]:
        if not files:
            raise ValueError("At least one file path is required.")
        self._room_event.clear()
        self.write_command({
            "cmd": "send",
            "appId": self.config.get("appId", DEFAULT_APP_ID),
            "config": self.config,
            "files": list(files),
        })
        if wait_room_sec > 0:
            self._room_event.wait(timeout=wait_room_sec)
        with self._lock:
            if self.state == "failed" and self.last_error:
                raise RuntimeError(self.last_error)
            return dict(self.room_info)

    def receive_files(self, code_or_url: str, out_dir: str, wait_joined_sec: float = 12.0) -> Dict[str, Any]:
        if not code_or_url or not str(code_or_url).strip():
            raise ValueError("Pairing code or invite URL is required.")
        if not out_dir or not os.path.isdir(out_dir):
            raise ValueError("Output directory does not exist.")
        self._room_event.clear()
        self.write_command({
            "cmd": "receive",
            "appId": self.config.get("appId", DEFAULT_APP_ID),
            "config": self.config,
            "code": str(code_or_url).strip(),
            "outDir": out_dir,
        })
        if wait_joined_sec > 0:
            self._room_event.wait(timeout=wait_joined_sec)
        with self._lock:
            if self.state == "failed" and self.last_error:
                raise RuntimeError(self.last_error)
            return dict(self.room_info)

    def request_files(self, out_dir: str, wait_room_sec: float = 12.0) -> Dict[str, Any]:
        if not out_dir or not os.path.isdir(out_dir):
            raise ValueError("Output directory does not exist.")
        self._room_event.clear()
        self.write_command({
            "cmd": "request",
            "appId": self.config.get("appId", DEFAULT_APP_ID),
            "config": self.config,
            "outDir": out_dir,
        })
        if wait_room_sec > 0:
            self._room_event.wait(timeout=wait_room_sec)
        with self._lock:
            if self.state == "failed" and self.last_error:
                raise RuntimeError(self.last_error)
            return dict(self.room_info)

    def pause(self) -> None:
        self.write_command({"cmd": "pause"})

    def resume(self) -> None:
        self.write_command({"cmd": "resume"})

    def cancel(self) -> None:
        self.write_command({"cmd": "cancel"})

    def is_running(self) -> bool:
        with self._lock:
            return (not self._closed) and (self._proc is not None)

    def stop(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            proc = self._proc
            self._proc = None
            self._ready_event.set()
            self._room_event.set()
            self._probe_event.set()
            self._list_event.set()
        if proc is None:
            return
        try:
            if proc.stdin is not None and proc.poll() is None:
                proc.stdin.write('{"cmd":"quit"}\n')
                proc.stdin.flush()
        except Exception:
            pass
        try:
            proc.wait(timeout=2.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.wait(timeout=1.0)
            except Exception:
                pass
        for stream in (getattr(proc, "stdin", None), getattr(proc, "stdout", None), getattr(proc, "stderr", None)):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
        with self._lock:
            if self.state not in ("completed", "failed"):
                self.state = "closed"

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "sessionId": self.session_id,
                "state": self.state,
                "running": (not self._closed) and (self._proc is not None),
                "version": self.version,
                "protocolVersion": self.protocol_version,
                "supportedCommands": list(self.supported_commands),
                "route": self.route_raw,
                "routeBadge": self.route_badge,
                "diagnostics": dict(self.diagnostics),
                "manifest": {
                    **self.manifest,
                    "files": [dict(x) if isinstance(x, dict) else x for x in self.manifest.get("files", [])],
                } if self.manifest else {},
                "room": dict(self.room_info),
                "progress": dict(self.progress),
                "maxSpeedBytesPerSec": self.max_speed_bps,
                "autoAccept": bool(self.config.get("autoAccept", True)),
                "chatCount": len(self.chat_messages),
                "filesCompleted": list(self.files_completed),
                "error": self.last_error,
            }


class NishDropManager:
    """Tracks on-demand NishDrop sidecar sessions so idle RAM stays near 0 MB."""

    MAX_FINISHED_HISTORY = 10
    PROBE_CACHE_TTL_SEC = 10.0

    def __init__(self, binary_override: str = "", default_display_name: str = ""):
        self._binary_override = binary_override
        self._default_display_name = default_display_name
        self._lock = threading.Lock()
        self._probe_lock = threading.Lock()
        self._last_probe_at: float = 0.0
        self._last_probe_result: Optional[Dict[str, Any]] = None
        self._sessions: Dict[str, NishDropSidecarSession] = {}

    def is_available(self) -> bool:
        return resolve_nishdrop_binary(self._binary_override) is not None

    def status(self) -> Dict[str, Any]:
        available = self.is_available()
        with self._lock:
            self._prune_closed_locked()
            snaps = [s.snapshot() for s in self._sessions.values()]
            running_count = sum(1 for s in snaps if s.get("running"))
        return {
            "available": available,
            "appId": DEFAULT_APP_ID,
            "idleRamMb": 0 if running_count == 0 else None,
            "activeSessionCount": running_count,
            "sessions": snaps,
        }

    def start_send(self, files: List[str], config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        binary = resolve_nishdrop_binary(self._binary_override)
        if not binary:
            raise FileNotFoundError("External 'nishdrop' binary not found on PATH or ~/.nishdrop/bin.")
        cfg = sanitize_public_config(config, default_display_name=self._default_display_name)
        sess = NishDropSidecarSession(binary, config=cfg)
        sess.start()
        try:
            room = sess.send_files(files)
        except Exception:
            sess.stop()
            raise
        with self._lock:
            self._prune_closed_locked()
            self._sessions[sess.session_id] = sess
        snap = sess.snapshot()
        snap["room"] = room or snap["room"]
        return snap

    def start_receive(self, code_or_url: str, out_dir: str, config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        binary = resolve_nishdrop_binary(self._binary_override)
        if not binary:
            raise FileNotFoundError("External 'nishdrop' binary not found on PATH or ~/.nishdrop/bin.")
        cfg = sanitize_public_config(config, default_display_name=self._default_display_name)
        sess = NishDropSidecarSession(binary, config=cfg)
        sess.start()
        try:
            room = sess.receive_files(code_or_url, out_dir)
        except Exception:
            sess.stop()
            raise
        with self._lock:
            self._prune_closed_locked()
            self._sessions[sess.session_id] = sess
        snap = sess.snapshot()
        snap["room"] = room or snap["room"]
        return snap

    def probe(self, config: Optional[Dict[str, Any]] = None, timeout_sec: float = 12.0) -> Dict[str, Any]:
        binary = resolve_nishdrop_binary(self._binary_override)
        if not binary:
            raise FileNotFoundError("External 'nishdrop' binary not found on PATH or ~/.nishdrop/bin.")
        cfg = sanitize_public_config(config, default_display_name=self._default_display_name)
        now = time.monotonic()
        if config is None and self._last_probe_result is not None and (now - self._last_probe_at) < self.PROBE_CACHE_TTL_SEC:
            return dict(self._last_probe_result)
        with self._probe_lock:
            now = time.monotonic()
            if config is None and self._last_probe_result is not None and (now - self._last_probe_at) < self.PROBE_CACHE_TTL_SEC:
                return dict(self._last_probe_result)
            sess = NishDropSidecarSession(binary, config=cfg)
            sess.start()
            try:
                res = sess.probe(timeout_sec=timeout_sec, config=cfg)
                if config is None:
                    self._last_probe_result = dict(res)
                    self._last_probe_at = time.monotonic()
                return res
            finally:
                sess.stop()

    def control(
        self,
        session_id: str,
        action: str,
        params: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        if not isinstance(session_id, str) or not session_id.strip():
            return 400, {"error": "sessionId must be a non-empty string"}
        if not isinstance(action, str):
            return 400, {"error": "action must be a string"}
        act = action.strip().lower()
        allowed = ("pause", "resume", "cancel", "accept", "reject", "chat", "set_limit")
        if act not in allowed:
            return 400, {"error": f"Invalid action (expected {'|'.join(allowed)})"}
        p = params if isinstance(params, dict) else {}
        with self._lock:
            sess = self._sessions.get(session_id.strip())
        if not sess:
            return 404, {"error": "P2P session not found"}
        try:
            if act == "pause":
                sess.pause()
            elif act == "resume":
                sess.resume()
            elif act == "cancel":
                sess.cancel()
                sess.stop()
            elif act == "accept":
                raw_ids = p.get("fileIds")
                raw_offsets = p.get("resumeOffsets")
                if raw_ids is not None and not isinstance(raw_ids, list):
                    return 400, {"error": "fileIds must be a list of strings"}
                if raw_offsets is not None and not isinstance(raw_offsets, dict):
                    return 400, {"error": "resumeOffsets must be an object"}
                sess.accept_files(file_ids=raw_ids, resume_offsets=raw_offsets)
            elif act == "reject":
                raw_reason = p.get("reason", "declined")
                if not isinstance(raw_reason, str):
                    return 400, {"error": "reason must be a string"}
                sess.reject_transfer(raw_reason)
            elif act == "chat":
                raw_text = p.get("text")
                if not isinstance(raw_text, str):
                    return 400, {"error": "text must be a string"}
                sess.send_chat(raw_text)
            elif act == "set_limit":
                raw_bps = p.get("maxSpeedBytesPerSec", 0)
                if isinstance(raw_bps, bool) or not isinstance(raw_bps, (int, float)) or not math.isfinite(raw_bps) or raw_bps < 0:
                    return 400, {"error": "maxSpeedBytesPerSec must be a finite non-negative number"}
                sess.set_max_speed(int(raw_bps))
        except ValueError as exc:
            return 400, {"error": str(exc)}
        except Exception as exc:
            return 500, {"error": str(exc) or f"Failed to execute {act}"}
        return 200, {"ok": True, "sessionId": session_id.strip(), "action": act, "state": sess.state}

    def cancel_all(self) -> Dict[str, Any]:
        with self._lock:
            sessions = list(self._sessions.values())
        count = 0
        for s in sessions:
            try:
                if s.is_running():
                    s.cancel_all()
                    count += 1
            except Exception:
                pass
            s.stop()
        return {"ok": True, "cancelledCount": count}

    def shutdown_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for s in sessions:
            s.stop()

    def _prune_closed_locked(self) -> None:
        # Remove finished/closed sessions beyond a small bounded history so memory stays flat.
        finished = [sid for sid, s in self._sessions.items() if not s.is_running()]
        excess = len(finished) - self.MAX_FINISHED_HISTORY
        if excess > 0:
            for sid in finished[:excess]:
                self._sessions.pop(sid, None)
