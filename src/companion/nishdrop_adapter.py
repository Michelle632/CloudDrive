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
        self._closed = False

        self.state: str = "init"  # init | ready | waiting | active | paused | completed | failed | closed
        self.version: str = ""
        self.protocol_version: int = 0
        self.route_raw: str = ""
        self.route_badge: str = ""
        self.room_info: Dict[str, Any] = {}
        self.progress: Dict[str, Any] = {}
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

    def _handle_event(self, ev: Dict[str, Any]) -> None:
        name = str(ev.get("event") or "")
        should_stop = False
        with self._lock:
            if len(self.events) >= 100:
                self.events.pop(0)
            self.events.append(ev)
            if name == "ready":
                self.version = str(ev.get("version") or "")
                self.protocol_version = int(ev.get("protocolVersion") or 0)
                self.state = "ready"
                self._ready_event.set()
            elif name == "room_ready":
                self.room_info = {
                    "roomId": str(ev.get("roomId") or ""),
                    "pairingCode": str(ev.get("pairingCode") or ""),
                    "inviteToken": str(ev.get("inviteToken") or ""),
                    "inviteUrl": str(ev.get("inviteUrl") or ""),
                    "totalFiles": int(ev.get("totalFiles") or 0),
                    "totalBytes": int(ev.get("totalBytes") or 0),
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
                    "size": int(ev.get("size") or 0),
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
                "route": self.route_raw,
                "routeBadge": self.route_badge,
                "room": dict(self.room_info),
                "progress": dict(self.progress),
                "filesCompleted": list(self.files_completed),
                "error": self.last_error,
            }


class NishDropManager:
    """Tracks on-demand NishDrop sidecar sessions so idle RAM stays near 0 MB."""

    MAX_FINISHED_HISTORY = 10

    def __init__(self, binary_override: str = "", default_display_name: str = ""):
        self._binary_override = binary_override
        self._default_display_name = default_display_name
        self._lock = threading.Lock()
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

    def control(self, session_id: str, action: str) -> Tuple[int, Dict[str, Any]]:
        act = str(action or "").strip().lower()
        if act not in ("pause", "resume", "cancel"):
            return 400, {"error": "Invalid action (expected pause|resume|cancel)"}
        with self._lock:
            sess = self._sessions.get(session_id)
        if not sess:
            return 404, {"error": "P2P session not found"}
        if act == "pause":
            sess.pause()
        elif act == "resume":
            sess.resume()
        else:
            sess.cancel()
            sess.stop()
        return 200, {"ok": True, "sessionId": session_id, "action": act, "state": sess.state}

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
