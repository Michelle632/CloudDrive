import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "companion"))
import nishdrop_adapter as nd  # noqa: E402


class _FakePipe:
    def __init__(self, on_write=None):
        self._buf = []
        self._cond = threading.Condition()
        self._closed = False
        self._on_write = on_write

    def push_line(self, line: str) -> None:
        with self._cond:
            self._buf.append(line + "\n")
            self._cond.notify_all()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    def write(self, data: str) -> int:
        if self._on_write:
            self._on_write(data)
        return len(data)

    def flush(self) -> None:
        pass

    def __iter__(self):
        return self

    def __next__(self) -> str:
        with self._cond:
            while not self._buf and not self._closed:
                self._cond.wait(timeout=1.0)
            if self._buf:
                return self._buf.pop(0)
            raise StopIteration


class _FakeProc:
    def __init__(self, script_events):
        self.received_cmds = []
        self._exited = False
        self.stdout = _FakePipe()
        self.stderr = io.StringIO()
        self.stdin = _FakePipe(on_write=self._handle_write)
        self._script_events = script_events
        # Emit ready immediately on start
        self.stdout.push_line(json.dumps({
            "event": "ready",
            "version": "0.1.0",
            "protocolVersion": 1,
            "commands": ["ping", "send", "receive", "request", "pause", "resume", "cancel", "quit"],
        }))

    def _handle_write(self, data: str) -> None:
        for line in data.splitlines():
            if not line.strip():
                continue
            cmd = json.loads(line)
            self.received_cmds.append(cmd)
            if cmd.get("cmd") == "ping":
                self.stdout.push_line(json.dumps({"event": "pong", "id": cmd.get("id", "1"), "version": "0.1.0"}))
            elif cmd.get("cmd") == "send":
                for ev in self._script_events:
                    self.stdout.push_line(json.dumps(ev))
            elif cmd.get("cmd") == "quit":
                self.stdout.push_line(json.dumps({"event": "bye"}))
                self._exited = True
                self.stdout.close()

    def poll(self):
        return 0 if self._exited else None

    def wait(self, timeout=None):
        self._exited = True
        self.stdout.close()
        return 0

    def kill(self):
        self._exited = True
        self.stdout.close()


class NishDropAdapterTests(unittest.TestCase):
    def test_route_badge_mapping(self):
        self.assertEqual(nd.map_route_badge("LAN Direct"), "LAN")
        self.assertEqual(nd.map_route_badge("Direct P2P"), "P2P Direct")
        self.assertEqual(nd.map_route_badge("TURN Relay"), "Relay")

    def test_sanitize_public_config_blocks_secrets(self):
        safe = nd.sanitize_public_config({
            "appId": "ns-clouddrive",
            "displayName": "Test-PC",
            "stunServers": ["stun:stun.cloudflare.com:3478", "http://bad.invalid"],
            "iceServers": [{"urls": ["turn:turn.example.com:3478"], "username": "u", "credential": "c"}],
            "ignoredField": "dropped",
        })
        self.assertEqual(safe["appId"], "ns-clouddrive")
        self.assertEqual(safe["stunServers"], ["stun:stun.cloudflare.com:3478"])
        self.assertEqual(len(safe["iceServers"]), 1)
        self.assertNotIn("ignoredField", safe)

        with self.assertRaises(ValueError):
            nd.sanitize_public_config({"supabaseServiceRoleKey": "should-fail"})
        with self.assertRaises(ValueError):
            nd.sanitize_public_config({"admin_key": "should-fail"})

    def test_mocked_serve_event_stream_and_lifecycle(self):
        scripted = [
            {"event": "room_ready", "roomId": "rm-1", "pairingCode": "1234 5678", "inviteToken": "tok", "inviteUrl": "https://nishdrop.naborajs.me/join?t=tok", "totalFiles": 1, "totalBytes": 42},
            {"event": "peer_hello", "name": "Phone", "verified": True},
            {"event": "route", "route": "Direct P2P"},
            {"event": "progress", "data": {"fileName": "a.bin", "fileIndex": 0, "totalFiles": 1, "bytesDone": 42, "totalBytes": 42, "speedBps": 1000, "verified": True, "status": "sending"}},
            {"event": "file_complete", "file": "a.bin", "verified": True, "size": 42},
            {"event": "complete"},
            {"event": "session_end", "ok": True},
        ]
        created = []

        def _fake_popen(*args, **kwargs):
            p = _FakeProc(scripted)
            created.append(p)
            return p

        seen = []
        with tempfile.NamedTemporaryFile(delete=False) as tf:
            tf.write(b"hello")
            tf_path = tf.name
        try:
            sess = nd.NishDropSidecarSession("nishdrop", config={"appId": "ns-clouddrive"}, on_event=seen.append, popen_factory=_fake_popen)
            info = sess.start()
            self.assertTrue(info["ok"])
            self.assertEqual(info["protocolVersion"], 1)
            room = sess.send_files([tf_path], wait_room_sec=3.0)
            self.assertEqual(room["pairingCode"], "1234 5678")
            deadline = time.time() + 2.0
            while sess.state not in ("completed", "closed") and time.time() < deadline:
                time.sleep(0.05)
            snap = sess.snapshot()
            self.assertEqual(snap["routeBadge"], "P2P Direct")
            self.assertEqual(snap["filesCompleted"][0]["verified"], True)
            sess.stop()
            self.assertEqual(created[0].received_cmds[0]["cmd"], "send")
            self.assertEqual(created[0].received_cmds[0]["appId"], "ns-clouddrive")
        finally:
            os.unlink(tf_path)

    def test_manager_reports_zero_idle_after_session_end_and_prunes_history(self):
        mgr = nd.NishDropManager(binary_override="/nonexistent/nishdrop")
        # Inject finished sessions directly to verify pruning + idleRamMb == 0
        for i in range(nd.NishDropManager.MAX_FINISHED_HISTORY + 5):
            sess = nd.NishDropSidecarSession("nishdrop")
            sess.state = "completed" if i % 2 == 0 else "failed"
            sess._closed = True
            mgr._sessions[sess.session_id] = sess

        st = mgr.status()
        self.assertEqual(st["activeSessionCount"], 0)
        self.assertEqual(st["idleRamMb"], 0)
        self.assertLessEqual(len(st["sessions"]), nd.NishDropManager.MAX_FINISHED_HISTORY)

    def test_companion_p2p_endpoints_guards_and_null_json(self):
        import urllib.request
        import urllib.error
        import companion_server as cs

        if not cs.HAS_CRYPTOGRAPHY:
            self.skipTest("cryptography package not installed")
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
        from cryptography.hazmat.primitives import serialization

        with tempfile.TemporaryDirectory() as tmp:
            shared = os.path.join(tmp, "shared")
            os.makedirs(shared, exist_ok=True)
            state = cs.CompanionState(tmp, allowed_folders=[shared], pc_name="P2P-Test")
            # Force unavailable external binary so send/receive return 501 cleanly
            state.p2p_manager = nd.NishDropManager(binary_override=os.path.join(tmp, "missing-nishdrop"))
            # Pair a device
            srv = cs.create_companion_server(state, "127.0.0.1", 0)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            base = f"http://127.0.0.1:{state.bound_port}"

            def req(method, path, body=None, headers=None):
                h = dict(headers or {})
                data = json.dumps(body).encode() if body is not None else None
                if data is not None:
                    h.setdefault("Content-Type", "application/json")
                r = urllib.request.Request(f"{base}{path}", data=data, headers=h, method=method)
                try:
                    with urllib.request.urlopen(r, timeout=5) as resp:
                        return resp.status, json.loads(resp.read().decode())
                except urllib.error.HTTPError as e:
                    return e.code, json.loads(e.read().decode())

            try:
                adm = {"X-NSCD-Admin-Token": state.admin_token}
                _, start = req("POST", "/api/v1/pair/start", {}, adm)
                cpriv = X25519PrivateKey.generate()
                cpub = cs._b64u_encode(cpriv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))
                req("POST", "/api/v1/pair/handshake", {"pairingId": start["pairingId"], "clientPubKey": cpub, "pin": start["pin"], "deviceName": "Phone", "mode": "pc-bridge"})
                req("POST", "/api/v1/pair/approve", {"pairingId": start["pairingId"]}, adm)
                _, st_res = req("GET", f"/api/v1/pair/status/{start['pairingId']}")
                skey = cs.derive_session_key(cpriv, start["qrPayload"]["serverPubKey"], start["pairingId"])
                grant = cs.decrypt_envelope(skey, st_res["envelope"], expected_purpose="grant")
                auth = {"Authorization": f"Bearer {grant['token']}"}

                # /p2p/status works and reports unavailable + 0 idle RAM
                c, pstat = req("GET", "/api/v1/p2p/status", headers=auth)
                self.assertEqual(c, 200)
                self.assertFalse(pstat["available"])
                self.assertEqual(pstat["idleRamMb"], 0)

                # Missing binary returns 501 on send/receive
                c_send, _ = req("POST", "/api/v1/p2p/send", {"drive": "pc_1", "path": "a.txt"}, auth)
                self.assertEqual(c_send, 501)

                # Now simulate binary exists (fake file) to verify validation + null JSON rejection
                fake_bin = os.path.join(tmp, "nishdrop")
                with open(fake_bin, "w") as bf:
                    bf.write("")
                state.p2p_manager = nd.NishDropManager(binary_override=fake_bin)

                c_null_send, _ = req("POST", "/api/v1/p2p/send", {"drive": "pc_1", "path": None}, auth)
                self.assertEqual(c_null_send, 400)
                c_null_recv, _ = req("POST", "/api/v1/p2p/receive", {"drive": "pc_1", "code": None, "subdir": None}, auth)
                self.assertEqual(c_null_recv, 400)
                c_trav, _ = req("POST", "/api/v1/p2p/send", {"drive": "pc_1", "path": "../secret.txt"}, auth)
                self.assertEqual(c_trav, 400)
                c_bad_ctrl, _ = req("POST", "/api/v1/p2p/control", {"sessionId": "nope", "action": "bad"}, auth)
                self.assertEqual(c_bad_ctrl, 400)
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
