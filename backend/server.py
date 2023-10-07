"""
DirPulse v1.6 — The heartbeat of your directories.
Backend: FastAPI + watchdog + WebSocket + SSH/SFTP
Final release — All 7 phases complete
"""

import os
import sys
import json
import time
import asyncio
import difflib
import hashlib
import mimetypes
import threading
import subprocess
import collections
from pathlib import Path, PurePosixPath
from datetime import datetime
from typing import Dict, List, Optional, Set
from dataclasses import dataclass, field

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.middleware.cors import CORSMiddleware
import uvicorn

from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

try:
    import paramiko
    HAS_PARAMIKO = True
except ImportError:
    HAS_PARAMIKO = False

# ─── Data Models ───────────────────────────────────────────────────────────────

@dataclass
class FileInfo:
    path: str
    name: str
    is_dir: bool
    size: int = 0
    modified: float = 0.0
    created: float = 0.0
    extension: str = ""
    mime_type: str = ""
    children: List["FileInfo"] = field(default_factory=list)

    def to_dict(self):
        d = {
            "path": self.path, "name": self.name, "is_dir": self.is_dir,
            "size": self.size, "modified": self.modified, "created": self.created,
            "extension": self.extension, "mime_type": self.mime_type,
        }
        if self.is_dir:
            d["children"] = [c.to_dict() for c in self.children]
        return d


@dataclass
class ChangeEvent:
    event_type: str
    path: str
    timestamp: float
    is_dir: bool = False
    old_path: str = ""
    size: int = 0
    details: str = ""

    def to_dict(self):
        return {
            "event_type": self.event_type, "path": self.path,
            "timestamp": self.timestamp, "is_dir": self.is_dir,
            "old_path": self.old_path, "size": self.size, "details": self.details,
            "time_str": datetime.fromtimestamp(self.timestamp).strftime("%H:%M:%S"),
        }


@dataclass
class MonitoredDir:
    path: str
    label: str
    is_remote: bool = False
    host: str = ""
    active: bool = True
    events: List[ChangeEvent] = field(default_factory=list)

    def to_dict(self):
        return {
            "path": self.path, "label": self.label, "is_remote": self.is_remote,
            "host": self.host, "active": self.active, "event_count": len(self.events),
        }


@dataclass
class PinnedFile:
    path: str
    label: str
    is_remote: bool = False
    host: str = ""
    active: bool = True
    last_size: int = 0
    last_modified: float = 0.0
    events: List[ChangeEvent] = field(default_factory=list)

    def to_dict(self):
        return {
            "path": self.path, "label": self.label, "is_remote": self.is_remote,
            "host": self.host, "active": self.active, "last_size": self.last_size,
            "last_modified": self.last_modified, "event_count": len(self.events),
        }


@dataclass
class DirSnapshot:
    """A snapshot of a directory's file listing at a point in time."""
    timestamp: float
    dir_path: str
    files: Dict[str, dict] = field(default_factory=dict)  # path -> {size, modified, is_dir}

    def to_dict(self):
        return {
            "timestamp": self.timestamp,
            "time_str": datetime.fromtimestamp(self.timestamp).strftime("%Y-%m-%d %H:%M:%S"),
            "dir_path": self.dir_path,
            "file_count": len(self.files),
        }


# ─── File Content Cache for Diffs ──────────────────────────────────────────────

class FileContentCache:
    """Stores previous versions of text files for diffing."""
    def __init__(self, max_versions=5, max_file_size=1024*1024):
        self.cache: Dict[str, List[dict]] = {}  # path -> [{timestamp, content, size}]
        self.max_versions = max_versions
        self.max_file_size = max_file_size
        self._lock = threading.Lock()

    def is_text_file(self, path: str) -> bool:
        mt = mimetypes.guess_type(path)[0]
        if mt and mt.startswith("text/"):
            return True
        text_exts = {'.py','.js','.ts','.html','.css','.json','.md','.txt','.log',
                     '.yml','.yaml','.toml','.xml','.csv','.sh','.bash','.conf',
                     '.cfg','.ini','.env','.sql','.rs','.go','.java','.c','.cpp',
                     '.h','.rb','.php','.swift','.kt','.r','.m','.pl','.lua'}
        return Path(path).suffix.lower() in text_exts

    def capture(self, path: str):
        """Capture current content of a text file."""
        if not self.is_text_file(path):
            return
        try:
            size = os.path.getsize(path)
            if size > self.max_file_size or size == 0:
                return
            with open(path, 'r', errors='replace') as f:
                content = f.read()
            with self._lock:
                if path not in self.cache:
                    self.cache[path] = []
                self.cache[path].append({
                    "timestamp": time.time(),
                    "content": content,
                    "size": size,
                })
                if len(self.cache[path]) > self.max_versions:
                    self.cache[path] = self.cache[path][-self.max_versions:]
        except (OSError, UnicodeDecodeError):
            pass

    def get_versions(self, path: str) -> List[dict]:
        with self._lock:
            return list(self.cache.get(path, []))

    def get_diff(self, path: str, version_a: int = -2, version_b: int = -1) -> Optional[dict]:
        """Get a unified diff between two versions of a file."""
        versions = self.get_versions(path)
        if len(versions) < 2:
            # Try to diff against current content
            if len(versions) == 1:
                try:
                    with open(path, 'r', errors='replace') as f:
                        current = f.read()
                    old = versions[0]["content"]
                    return self._make_diff(old, current, path,
                                           versions[0]["timestamp"], time.time())
                except OSError:
                    return None
            return None
        try:
            a = versions[version_a]
            b = versions[version_b]
        except IndexError:
            a = versions[0]
            b = versions[-1]
        return self._make_diff(a["content"], b["content"], path,
                               a["timestamp"], b["timestamp"])

    def _make_diff(self, old: str, new: str, path: str,
                   ts_old: float, ts_new: float) -> dict:
        old_lines = old.splitlines(keepends=True)
        new_lines = new.splitlines(keepends=True)
        diff = list(difflib.unified_diff(
            old_lines, new_lines,
            fromfile=f"{path} (before)",
            tofile=f"{path} (after)",
            lineterm="",
        ))
        # Also build a side-by-side representation
        sm = difflib.SequenceMatcher(None, old_lines, new_lines)
        side_by_side = []
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == 'equal':
                for i in range(i1, i2):
                    side_by_side.append({"type": "equal", "left": old_lines[i].rstrip(), "right": new_lines[j1 + (i - i1)].rstrip(), "left_num": i+1, "right_num": j1+(i-i1)+1})
            elif tag == 'replace':
                max_len = max(i2-i1, j2-j1)
                for k in range(max_len):
                    left = old_lines[i1+k].rstrip() if i1+k < i2 else ""
                    right = new_lines[j1+k].rstrip() if j1+k < j2 else ""
                    left_num = i1+k+1 if i1+k < i2 else None
                    right_num = j1+k+1 if j1+k < j2 else None
                    side_by_side.append({"type": "modified", "left": left, "right": right, "left_num": left_num, "right_num": right_num})
            elif tag == 'delete':
                for i in range(i1, i2):
                    side_by_side.append({"type": "deleted", "left": old_lines[i].rstrip(), "right": "", "left_num": i+1, "right_num": None})
            elif tag == 'insert':
                for j in range(j1, j2):
                    side_by_side.append({"type": "added", "left": "", "right": new_lines[j].rstrip(), "left_num": None, "right_num": j+1})

        return {
            "path": path,
            "timestamp_old": ts_old,
            "timestamp_new": ts_new,
            "time_old": datetime.fromtimestamp(ts_old).strftime("%H:%M:%S"),
            "time_new": datetime.fromtimestamp(ts_new).strftime("%H:%M:%S"),
            "unified": diff,
            "side_by_side": side_by_side,
            "stats": {
                "additions": sum(1 for s in side_by_side if s["type"] == "added"),
                "deletions": sum(1 for s in side_by_side if s["type"] == "deleted"),
                "modifications": sum(1 for s in side_by_side if s["type"] == "modified"),
            }
        }


# ─── Watchdog Handler ──────────────────────────────────────────────────────────

class DirPulseHandler(FileSystemEventHandler):
    def __init__(self, dir_path: str, app_state: "AppState"):
        self.dir_path = dir_path
        self.app_state = app_state

    def _create_event(self, event_type, src_path, is_dir, old_path=""):
        size = 0
        if not is_dir and event_type != "deleted":
            try:
                size = os.path.getsize(src_path)
            except OSError:
                pass
        return ChangeEvent(event_type=event_type, path=src_path, timestamp=time.time(),
                           is_dir=is_dir, old_path=old_path, size=size)

    def _handle(self, event_type, src_path, is_dir, old_path=""):
        # Capture file content before modification for diff
        if event_type == "modified" and not is_dir:
            self.app_state.file_cache.capture(src_path)

        ce = self._create_event(event_type, src_path, is_dir, old_path)
        if self.dir_path in self.app_state.monitored_dirs:
            self.app_state.monitored_dirs[self.dir_path].events.append(ce)
        self.app_state.global_events.append(ce)
        for pf_path, pf in self.app_state.pinned_files.items():
            if src_path == pf_path or old_path == pf_path:
                pf.events.append(ce)
                if event_type != "deleted":
                    try:
                        st = os.stat(src_path)
                        pf.last_size = st.st_size
                        pf.last_modified = st.st_mtime
                    except OSError:
                        pass
        asyncio.run_coroutine_threadsafe(
            self.app_state.broadcast(ce.to_dict()), self.app_state.loop)
        # Phase 5: Check anomalies and triggers
        self.app_state.check_anomalies(ce)
        self.app_state.check_triggers(ce)

    def on_created(self, event):
        if not event.is_directory:
            self.app_state.file_cache.capture(event.src_path)
        self._handle("added", event.src_path, event.is_directory)

    def on_deleted(self, event):
        self._handle("deleted", event.src_path, event.is_directory)

    def on_modified(self, event):
        self._handle("modified", event.src_path, event.is_directory)

    def on_moved(self, event):
        self._handle("moved", event.dest_path, event.is_directory, old_path=event.src_path)


# ─── Application State ─────────────────────────────────────────────────────────

class AppState:
    def __init__(self):
        self.monitored_dirs: Dict[str, MonitoredDir] = {}
        self.pinned_files: Dict[str, PinnedFile] = {}
        self.observers: Dict[str, Observer] = {}
        self.global_events: List[ChangeEvent] = []
        self.ws_clients: Set[WebSocket] = set()
        self.tail_clients: Dict[str, Set[WebSocket]] = {}  # path -> set of ws
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.file_cache = FileContentCache()
        self.snapshots: Dict[str, List[DirSnapshot]] = {}  # dir_path -> list of snapshots
        self.max_snapshots = 50
        # Phase 5: Anomaly & Triggers
        self.alerts: List[dict] = []  # {id, type, severity, message, path, timestamp, time_str}
        self.triggers: List[dict] = []  # {id, pattern, directory, command, active, created}
        self.anomaly_config = {
            "large_file_mb": 50,
            "rapid_delete_threshold": 10,
            "rapid_delete_window": 30,
            "rapid_event_threshold": 50,
            "rapid_event_window": 60,
        }
        self._recent_deletes: List[float] = []
        self._recent_events: List[float] = []
        self._alert_counter = 0

    async def broadcast(self, data: dict):
        msg = json.dumps({"type": "change_event", "data": data})
        disconnected = set()
        for ws in self.ws_clients:
            try:
                await ws.send_text(msg)
            except Exception:
                disconnected.add(ws)
        self.ws_clients -= disconnected

        # Notify tail clients
        path = data.get("path", "")
        if path in self.tail_clients:
            dead = set()
            for ws in self.tail_clients[path]:
                try:
                    await ws.send_text(json.dumps({"type": "tail_update", "path": path}))
                except Exception:
                    dead.add(ws)
            self.tail_clients[path] -= dead

    async def broadcast_alert(self, alert: dict):
        """Broadcast an anomaly alert to all WS clients."""
        msg = json.dumps({"type": "alert", "data": alert})
        disconnected = set()
        for ws in self.ws_clients:
            try:
                await ws.send_text(msg)
            except Exception:
                disconnected.add(ws)
        self.ws_clients -= disconnected

    def create_alert(self, alert_type: str, severity: str, message: str, path: str = ""):
        """Create an alert and queue it for broadcast."""
        self._alert_counter += 1
        alert = {
            "id": self._alert_counter,
            "type": alert_type,
            "severity": severity,  # info, warning, critical
            "message": message,
            "path": path,
            "timestamp": time.time(),
            "time_str": datetime.now().strftime("%H:%M:%S"),
        }
        self.alerts.append(alert)
        if len(self.alerts) > 500:
            self.alerts = self.alerts[-400:]
        if self.loop:
            asyncio.run_coroutine_threadsafe(self.broadcast_alert(alert), self.loop)
        return alert

    def check_anomalies(self, event: ChangeEvent):
        """Check for anomalies based on the incoming event."""
        now = time.time()
        cfg = self.anomaly_config

        # Track recent events
        self._recent_events.append(now)
        self._recent_events = [t for t in self._recent_events if now - t < cfg["rapid_event_window"]]

        # 1. Large file detection
        if event.event_type in ("added", "modified") and not event.is_dir and event.size > 0:
            size_mb = event.size / (1024 * 1024)
            if size_mb >= cfg["large_file_mb"]:
                self.create_alert(
                    "large_file", "warning",
                    f"Large file detected: {os.path.basename(event.path)} ({size_mb:.1f} MB)",
                    event.path
                )

        # 2. Rapid deletion detection
        if event.event_type == "deleted":
            self._recent_deletes.append(now)
            self._recent_deletes = [t for t in self._recent_deletes if now - t < cfg["rapid_delete_window"]]
            if len(self._recent_deletes) >= cfg["rapid_delete_threshold"]:
                self.create_alert(
                    "rapid_delete", "critical",
                    f"Rapid deletion: {len(self._recent_deletes)} files deleted in {cfg['rapid_delete_window']}s",
                    event.path
                )
                self._recent_deletes = []  # Reset to avoid repeated alerts

        # 3. Rapid event burst
        if len(self._recent_events) >= cfg["rapid_event_threshold"]:
            self.create_alert(
                "event_burst", "warning",
                f"Event burst: {len(self._recent_events)} events in {cfg['rapid_event_window']}s",
                event.path
            )
            self._recent_events = []

        # 4. Binary file in common text directory
        if event.event_type == "added" and not event.is_dir:
            ext = Path(event.path).suffix.lower()
            binary_exts = {'.exe', '.bin', '.dll', '.so', '.dylib', '.o', '.obj', '.class', '.pyc'}
            if ext in binary_exts:
                parent = os.path.dirname(event.path)
                # Check if parent mostly contains text files
                try:
                    siblings = list(Path(parent).iterdir())
                    text_count = sum(1 for s in siblings if s.suffix.lower() in
                                     {'.py','.js','.ts','.html','.css','.json','.md','.txt','.yml','.yaml'})
                    if text_count > 3:
                        self.create_alert(
                            "binary_in_text", "warning",
                            f"Binary file in text directory: {os.path.basename(event.path)}",
                            event.path
                        )
                except (PermissionError, OSError):
                    pass

        # 5. Unusual file extension
        if event.event_type == "added" and not event.is_dir:
            ext = Path(event.path).suffix.lower()
            suspicious_exts = {'.tmp', '.bak', '.swp', '.lock', '.pid'}
            if ext in suspicious_exts:
                self.create_alert(
                    "suspicious_ext", "info",
                    f"Unusual file: {os.path.basename(event.path)}",
                    event.path
                )

    def check_triggers(self, event: ChangeEvent):
        """Check and execute matching triggers."""
        import fnmatch
        for trigger in self.triggers:
            if not trigger.get("active", True):
                continue
            pattern = trigger.get("pattern", "")
            trig_dir = trigger.get("directory", "")
            command = trigger.get("command", "")

            if not pattern or not command:
                continue

            # Check if event matches
            fname = os.path.basename(event.path)
            if not fnmatch.fnmatch(fname, pattern):
                continue

            # Check directory filter
            if trig_dir and not event.path.startswith(trig_dir):
                continue

            # Execute command (non-blocking)
            try:
                env = os.environ.copy()
                env["DIRPULSE_FILE"] = event.path
                env["DIRPULSE_EVENT"] = event.event_type
                env["DIRPULSE_FILENAME"] = fname
                subprocess.Popen(
                    command, shell=True, env=env,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )
                self.create_alert(
                    "trigger_fired", "info",
                    f"Trigger fired: '{pattern}' \u2192 {command[:50]}",
                    event.path
                )
            except Exception as e:
                self.create_alert(
                    "trigger_error", "warning",
                    f"Trigger error: {str(e)[:80]}",
                    event.path
                )

    def start_watching(self, dir_path: str):
        if dir_path in self.observers:
            return
        handler = DirPulseHandler(dir_path, self)
        observer = Observer()
        observer.schedule(handler, dir_path, recursive=True)
        observer.start()
        self.observers[dir_path] = observer
        # Take initial snapshot
        self.take_snapshot(dir_path)

    def stop_watching(self, dir_path: str):
        if dir_path in self.observers:
            self.observers[dir_path].stop()
            self.observers[dir_path].join()
            del self.observers[dir_path]

    def take_snapshot(self, dir_path: str):
        """Take a snapshot of the current directory state."""
        try:
            files = {}
            for root, dirs, filenames in os.walk(dir_path):
                for name in filenames:
                    fp = os.path.join(root, name)
                    try:
                        st = os.stat(fp)
                        files[fp] = {"size": st.st_size, "modified": st.st_mtime, "is_dir": False}
                    except OSError:
                        pass
                for name in dirs:
                    dp = os.path.join(root, name)
                    files[dp] = {"size": 0, "modified": 0, "is_dir": True}
            snap = DirSnapshot(timestamp=time.time(), dir_path=dir_path, files=files)
            if dir_path not in self.snapshots:
                self.snapshots[dir_path] = []
            self.snapshots[dir_path].append(snap)
            if len(self.snapshots[dir_path]) > self.max_snapshots:
                self.snapshots[dir_path] = self.snapshots[dir_path][-self.max_snapshots:]
        except Exception:
            pass


# ─── Helper Functions ──────────────────────────────────────────────────────────

def scan_directory(dir_path: str, max_depth: int = 10, current_depth: int = 0) -> FileInfo:
    p = Path(dir_path)
    if not p.exists():
        raise FileNotFoundError(f"Path does not exist: {dir_path}")
    stat = p.stat()
    info = FileInfo(path=str(p), name=p.name, is_dir=p.is_dir(), size=stat.st_size,
                    modified=stat.st_mtime, created=stat.st_ctime,
                    extension=p.suffix, mime_type=mimetypes.guess_type(str(p))[0] or "")
    if p.is_dir() and current_depth < max_depth:
        try:
            for child in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
                try:
                    info.children.append(scan_directory(str(child), max_depth, current_depth + 1))
                except (PermissionError, OSError):
                    pass
        except PermissionError:
            pass
    if p.is_dir():
        info.size = sum(c.size for c in info.children)
    return info


def flatten_tree(tree: FileInfo) -> List[dict]:
    result = []
    def walk(node):
        result.append({"path": node.path, "name": node.name, "is_dir": node.is_dir,
                        "size": node.size, "modified": node.modified, "created": node.created,
                        "extension": node.extension, "mime_type": node.mime_type})
        for child in node.children:
            walk(child)
    walk(tree)
    return result


def get_dir_stats(dir_path: str) -> dict:
    tree = scan_directory(dir_path)
    flat = flatten_tree(tree)
    files = [f for f in flat if not f["is_dir"]]
    dirs = [f for f in flat if f["is_dir"]]
    extensions = {}
    for f in files:
        ext = f["extension"] or "(no ext)"
        extensions[ext] = extensions.get(ext, 0) + 1
    return {"total_files": len(files), "total_dirs": len(dirs),
            "total_size": sum(f["size"] for f in files), "extensions": extensions}


def read_tail(path: str, lines: int = 100) -> dict:
    """Read the last N lines of a file."""
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        return {"error": "File not found", "path": path, "lines": [], "total_lines": 0}
    try:
        size = os.path.getsize(path)
        if size > 10 * 1024 * 1024:  # Skip files > 10MB
            return {"error": "File too large for tail", "path": path, "lines": [], "total_lines": 0}
        with open(path, 'r', errors='replace') as f:
            all_lines = f.readlines()
        tail = all_lines[-lines:] if len(all_lines) > lines else all_lines
        return {
            "path": path, "lines": [l.rstrip('\n\r') for l in tail],
            "total_lines": len(all_lines), "size": size,
            "modified": os.path.getmtime(path),
        }
    except Exception as e:
        return {"error": str(e), "path": path, "lines": [], "total_lines": 0}


# ─── FastAPI App ───────────────────────────────────────────────────────────────

app = FastAPI(title="DirPulse", version="1.6.0", description="The heartbeat of your directories")
state = AppState()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# Background snapshot task
snapshot_task = None

async def periodic_snapshots():
    while True:
        await asyncio.sleep(60)
        for dir_path in list(state.monitored_dirs.keys()):
            state.take_snapshot(dir_path)

@app.on_event("startup")
async def startup():
    state.loop = asyncio.get_event_loop()
    global snapshot_task
    snapshot_task = asyncio.create_task(periodic_snapshots())

@app.on_event("shutdown")
async def shutdown():
    if snapshot_task:
        snapshot_task.cancel()
    for obs in state.observers.values():
        obs.stop()
    for obs in state.observers.values():
        obs.join()


# ─── REST Endpoints ────────────────────────────────────────────────────────────

@app.get("/api/status")
async def get_status():
    return {"app": "DirPulse", "version": "1.6.0",
            "monitored_dirs": len(state.monitored_dirs), "pinned_files": len(state.pinned_files),
            "total_events": len(state.global_events), "ws_clients": len(state.ws_clients)}

# --- Directories ---

@app.get("/api/dirs")
async def list_dirs():
    return {"dirs": [d.to_dict() for d in state.monitored_dirs.values()]}

@app.post("/api/dirs")
async def add_dir(body: dict):
    path = body.get("path", "").strip()
    label = body.get("label", "").strip()
    if not path:
        raise HTTPException(400, "path is required")
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isdir(path):
        raise HTTPException(400, f"Not a valid directory: {path}")
    if path in state.monitored_dirs:
        raise HTTPException(409, f"Already monitoring: {path}")
    if not label:
        label = os.path.basename(path) or path
    md = MonitoredDir(path=path, label=label)
    state.monitored_dirs[path] = md
    state.start_watching(path)
    # Capture initial content of text files for diff
    for root, dirs, files in os.walk(path):
        for fname in files[:100]:  # Limit initial capture
            state.file_cache.capture(os.path.join(root, fname))
    await state.broadcast({"type": "dir_added", "data": md.to_dict()})
    return md.to_dict()

@app.delete("/api/dirs")
async def remove_dir(body: dict):
    path = body.get("path", "").strip()
    path = os.path.abspath(os.path.expanduser(path))
    if path not in state.monitored_dirs:
        raise HTTPException(404, "Directory not monitored")
    state.stop_watching(path)
    del state.monitored_dirs[path]
    await state.broadcast({"type": "dir_removed", "data": {"path": path}})
    return {"removed": path}

@app.get("/api/dirs/scan")
async def scan_dir(path: str):
    path = os.path.abspath(os.path.expanduser(path))
    if path not in state.monitored_dirs:
        raise HTTPException(404, "Directory not monitored")
    try:
        return {"tree": scan_directory(path).to_dict()}
    except FileNotFoundError:
        raise HTTPException(404, f"Path not found: {path}")

@app.get("/api/dirs/flat")
async def flat_dir(path: str):
    path = os.path.abspath(os.path.expanduser(path))
    if path not in state.monitored_dirs:
        raise HTTPException(404, "Directory not monitored")
    return {"files": flatten_tree(scan_directory(path))}

@app.get("/api/dirs/stats")
async def dir_stats_endpoint(path: str):
    path = os.path.abspath(os.path.expanduser(path))
    if path not in state.monitored_dirs:
        raise HTTPException(404, "Directory not monitored")
    return get_dir_stats(path)

@app.get("/api/dirs/events")
async def dir_events(path: str, limit: int = 100):
    path = os.path.abspath(os.path.expanduser(path))
    if path not in state.monitored_dirs:
        raise HTTPException(404, "Directory not monitored")
    events = state.monitored_dirs[path].events[-limit:]
    return {"events": [e.to_dict() for e in reversed(events)]}

# --- Pinned Files ---

@app.get("/api/files")
async def list_pinned():
    return {"files": [f.to_dict() for f in state.pinned_files.values()]}

@app.post("/api/files")
async def pin_file(body: dict):
    path = body.get("path", "").strip()
    label = body.get("label", "").strip()
    if not path:
        raise HTTPException(400, "path is required")
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(path):
        raise HTTPException(400, f"Not a valid file: {path}")
    if path in state.pinned_files:
        raise HTTPException(409, f"Already pinned: {path}")
    if not label:
        label = os.path.basename(path)
    st = os.stat(path)
    pf = PinnedFile(path=path, label=label, last_size=st.st_size, last_modified=st.st_mtime)
    state.pinned_files[path] = pf
    state.file_cache.capture(path)
    parent = os.path.dirname(path)
    if parent not in state.observers:
        handler = DirPulseHandler(parent, state)
        observer = Observer()
        observer.schedule(handler, parent, recursive=False)
        observer.start()
        state.observers[f"__pin__{path}"] = observer
    await state.broadcast({"type": "file_pinned", "data": pf.to_dict()})
    return pf.to_dict()

@app.delete("/api/files")
async def unpin_file(body: dict):
    path = body.get("path", "").strip()
    path = os.path.abspath(os.path.expanduser(path))
    if path not in state.pinned_files:
        raise HTTPException(404, "File not pinned")
    del state.pinned_files[path]
    obs_key = f"__pin__{path}"
    if obs_key in state.observers:
        state.observers[obs_key].stop()
        state.observers[obs_key].join()
        del state.observers[obs_key]
    await state.broadcast({"type": "file_unpinned", "data": {"path": path}})
    return {"unpinned": path}

@app.get("/api/files/info")
async def file_info(path: str):
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.exists(path):
        raise HTTPException(404, "File not found")
    st = os.stat(path)
    return {"path": path, "name": os.path.basename(path), "size": st.st_size,
            "modified": st.st_mtime, "created": st.st_ctime,
            "extension": Path(path).suffix, "mime_type": mimetypes.guess_type(path)[0] or "",
            "is_text": state.file_cache.is_text_file(path)}

# --- Global ---

@app.get("/api/events")
async def global_events(limit: int = 200):
    events = state.global_events[-limit:]
    return {"events": [e.to_dict() for e in reversed(events)]}

@app.get("/api/dashboard")
async def dashboard():
    total_files = 0
    total_size = 0
    for d in state.monitored_dirs.values():
        try:
            stats = get_dir_stats(d.path)
            total_files += stats["total_files"]
            total_size += stats["total_size"]
        except Exception:
            pass
    return {"monitored_dirs": len(state.monitored_dirs), "pinned_files": len(state.pinned_files),
            "total_files": total_files, "total_size": total_size,
            "total_events": len(state.global_events),
            "recent_events": [e.to_dict() for e in state.global_events[-20:]]}

@app.post("/api/refresh")
async def refresh_all():
    results = {}
    for path in state.monitored_dirs:
        try:
            results[path] = get_dir_stats(path)
        except Exception as e:
            results[path] = {"error": str(e)}
        state.take_snapshot(path)
    await state.broadcast({"type": "refresh", "data": results})
    return {"refreshed": len(results), "results": results}

# --- Phase 3: Diff ---

@app.get("/api/diff")
async def get_diff(path: str):
    path = os.path.abspath(os.path.expanduser(path))
    diff = state.file_cache.get_diff(path)
    if diff is None:
        # Try to capture current and return empty
        state.file_cache.capture(path)
        return {"path": path, "error": "No previous version available yet. File content has been captured for future diffs.",
                "side_by_side": [], "unified": [], "stats": {"additions": 0, "deletions": 0, "modifications": 0}}
    return diff

@app.get("/api/diff/versions")
async def get_diff_versions(path: str):
    path = os.path.abspath(os.path.expanduser(path))
    versions = state.file_cache.get_versions(path)
    return {"path": path, "versions": [
        {"index": i, "timestamp": v["timestamp"],
         "time_str": datetime.fromtimestamp(v["timestamp"]).strftime("%H:%M:%S"),
         "size": v["size"]}
        for i, v in enumerate(versions)
    ]}

# --- Phase 3: Tail ---

@app.get("/api/tail")
async def get_tail(path: str, lines: int = 100):
    path = os.path.abspath(os.path.expanduser(path))
    return read_tail(path, lines)

# --- Phase 3: Time-Travel Snapshots ---

@app.get("/api/snapshots")
async def get_snapshots(path: str):
    path = os.path.abspath(os.path.expanduser(path))
    if path not in state.snapshots:
        return {"snapshots": []}
    return {"snapshots": [s.to_dict() for s in state.snapshots[path]]}

@app.get("/api/snapshots/at")
async def get_snapshot_at(path: str, index: int = -1):
    path = os.path.abspath(os.path.expanduser(path))
    if path not in state.snapshots or not state.snapshots[path]:
        raise HTTPException(404, "No snapshots available")
    try:
        snap = state.snapshots[path][index]
    except IndexError:
        snap = state.snapshots[path][-1]
    # Convert to a flat file list
    files = []
    for fp, info in snap.files.items():
        files.append({
            "path": fp, "name": os.path.basename(fp), "is_dir": info["is_dir"],
            "size": info["size"], "modified": info["modified"],
            "extension": Path(fp).suffix, "created": 0, "mime_type": "",
        })
    files.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
    return {"snapshot": snap.to_dict(), "files": files}

@app.post("/api/snapshots/take")
async def take_snapshot_now(body: dict):
    path = body.get("path", "").strip()
    path = os.path.abspath(os.path.expanduser(path))
    if path not in state.monitored_dirs:
        raise HTTPException(404, "Directory not monitored")
    state.take_snapshot(path)
    return {"taken": True, "count": len(state.snapshots.get(path, []))}

# --- Phase 4: Visualization Data ---

@app.get("/api/viz/heatmap")
async def viz_heatmap(path: str):
    """Activity heatmap: event frequency per subdirectory."""
    path = os.path.abspath(os.path.expanduser(path))
    if path not in state.monitored_dirs:
        raise HTTPException(404, "Directory not monitored")
    events = state.monitored_dirs[path].events
    # Count events per directory
    dir_counts = {}
    for ev in events:
        ep = ev.path
        # Get relative parent dir
        if ep.startswith(path):
            rel = os.path.relpath(ep, path)
            parts = rel.split(os.sep)
            # Use first-level directory
            key = parts[0] if len(parts) > 1 else "(root)"
        else:
            key = "(external)"
        dir_counts[key] = dir_counts.get(key, 0) + 1
    # Also get current subdirs with their sizes
    result = []
    try:
        for item in sorted(Path(path).iterdir()):
            name = item.name
            if item.is_dir():
                try:
                    size = sum(f.stat().st_size for f in item.rglob('*') if f.is_file())
                except (PermissionError, OSError):
                    size = 0
                result.append({
                    "name": name, "events": dir_counts.get(name, 0),
                    "size": size, "is_dir": True,
                })
            else:
                result.append({
                    "name": name, "events": dir_counts.get("(root)", 0),
                    "size": item.stat().st_size if item.exists() else 0,
                    "is_dir": False,
                })
    except (PermissionError, OSError):
        pass
    if "(root)" in dir_counts:
        # Root files already counted above
        pass
    max_events = max((r["events"] for r in result), default=1) or 1
    for r in result:
        r["heat"] = r["events"] / max_events  # 0.0 to 1.0
    result.sort(key=lambda x: x["events"], reverse=True)
    return {"heatmap": result, "total_events": len(events)}

@app.get("/api/viz/diskusage")
async def viz_disk_usage(path: str, max_depth: int = 3):
    """Hierarchical disk usage data for sunburst chart."""
    path = os.path.abspath(os.path.expanduser(path))
    if path not in state.monitored_dirs:
        raise HTTPException(404, "Directory not monitored")

    def build_tree(dir_path: str, depth: int = 0) -> dict:
        name = os.path.basename(dir_path) or dir_path
        node = {"name": name, "path": dir_path, "children": [], "size": 0}
        if depth >= max_depth:
            # Just sum sizes
            try:
                total = sum(f.stat().st_size for f in Path(dir_path).rglob('*') if f.is_file())
                node["size"] = total
            except (PermissionError, OSError):
                pass
            return node
        try:
            for item in sorted(Path(dir_path).iterdir(), key=lambda x: x.name.lower()):
                try:
                    if item.is_dir():
                        child = build_tree(str(item), depth + 1)
                        node["children"].append(child)
                        node["size"] += child["size"]
                    else:
                        fsize = item.stat().st_size
                        node["children"].append({
                            "name": item.name, "path": str(item),
                            "size": fsize, "children": [],
                            "extension": item.suffix,
                        })
                        node["size"] += fsize
                except (PermissionError, OSError):
                    pass
        except (PermissionError, OSError):
            pass
        return node

    tree = build_tree(path)
    return {"tree": tree}

@app.get("/api/viz/lifecycle")
async def viz_lifecycle(path: str = None, hours: int = 24):
    """File lifecycle data: events over time for timeline chart."""
    if path:
        path = os.path.abspath(os.path.expanduser(path))
        if path in state.monitored_dirs:
            events = state.monitored_dirs[path].events
        else:
            events = []
    else:
        events = state.global_events

    cutoff = time.time() - (hours * 3600)
    filtered = [e for e in events if e.timestamp >= cutoff]

    # Bucket into time slots (5-minute intervals)
    bucket_size = 300  # 5 minutes
    buckets = {}
    for ev in filtered:
        bucket = int(ev.timestamp // bucket_size) * bucket_size
        if bucket not in buckets:
            buckets[bucket] = {"added": 0, "deleted": 0, "modified": 0, "moved": 0}
        buckets[bucket][ev.event_type] = buckets[bucket].get(ev.event_type, 0) + 1

    timeline = []
    for ts in sorted(buckets.keys()):
        b = buckets[ts]
        timeline.append({
            "timestamp": ts,
            "time_str": datetime.fromtimestamp(ts).strftime("%H:%M"),
            "added": b.get("added", 0),
            "deleted": b.get("deleted", 0),
            "modified": b.get("modified", 0),
            "moved": b.get("moved", 0),
            "total": sum(b.values()),
        })

    # Also compile per-file lifecycle
    file_events = {}
    for ev in filtered:
        if ev.is_dir:
            continue
        fname = os.path.basename(ev.path)
        if fname not in file_events:
            file_events[fname] = []
        file_events[fname].append({
            "type": ev.event_type, "timestamp": ev.timestamp,
            "time_str": datetime.fromtimestamp(ev.timestamp).strftime("%H:%M:%S"),
        })

    # Top 20 most active files
    top_files = sorted(file_events.items(), key=lambda x: len(x[1]), reverse=True)[:20]

    return {
        "timeline": timeline,
        "top_files": [{"name": name, "events": evts, "count": len(evts)} for name, evts in top_files],
        "total_events": len(filtered),
        "hours": hours,
    }

# --- Phase 5: Anomaly Alerts ---

@app.get("/api/alerts")
async def get_alerts(limit: int = 100):
    alerts = state.alerts[-limit:]
    return {"alerts": list(reversed(alerts)), "total": len(state.alerts)}

@app.delete("/api/alerts")
async def clear_alerts():
    state.alerts.clear()
    return {"cleared": True}

@app.get("/api/alerts/config")
async def get_anomaly_config():
    return state.anomaly_config

@app.post("/api/alerts/config")
async def update_anomaly_config(body: dict):
    for key in body:
        if key in state.anomaly_config:
            state.anomaly_config[key] = body[key]
    return state.anomaly_config

# --- Phase 5: Triggers ---

@app.get("/api/triggers")
async def get_triggers():
    return {"triggers": state.triggers}

@app.post("/api/triggers")
async def add_trigger(body: dict):
    pattern = body.get("pattern", "").strip()
    directory = body.get("directory", "").strip()
    command = body.get("command", "").strip()
    if not pattern or not command:
        raise HTTPException(400, "pattern and command are required")
    if directory:
        directory = os.path.abspath(os.path.expanduser(directory))
    trigger = {
        "id": len(state.triggers) + 1,
        "pattern": pattern,
        "directory": directory,
        "command": command,
        "active": True,
        "created": time.time(),
        "created_str": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    state.triggers.append(trigger)
    return trigger

@app.delete("/api/triggers/{trigger_id}")
async def delete_trigger(trigger_id: int):
    state.triggers = [t for t in state.triggers if t.get("id") != trigger_id]
    return {"deleted": trigger_id}

@app.post("/api/triggers/{trigger_id}/toggle")
async def toggle_trigger(trigger_id: int):
    for t in state.triggers:
        if t.get("id") == trigger_id:
            t["active"] = not t["active"]
            return t
    raise HTTPException(404, "Trigger not found")

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    state.ws_clients.add(ws)
    try:
        await ws.send_text(json.dumps({
            "type": "init",
            "data": {
                "dirs": [d.to_dict() for d in state.monitored_dirs.values()],
                "files": [f.to_dict() for f in state.pinned_files.values()],
            }
        }))
        while True:
            data = await ws.receive_text()
            try:
                msg = json.loads(data)
                if msg.get("action") == "refresh":
                    results = {}
                    for path in state.monitored_dirs:
                        try:
                            results[path] = get_dir_stats(path)
                        except Exception as e:
                            results[path] = {"error": str(e)}
                    await ws.send_text(json.dumps({"type": "refresh", "data": results}))
            except json.JSONDecodeError:
                pass
    except WebSocketDisconnect:
        state.ws_clients.discard(ws)
    except Exception:
        state.ws_clients.discard(ws)

# --- Tail WebSocket ---

@app.websocket("/ws/tail")
async def tail_websocket(ws: WebSocket):
    await ws.accept()
    tail_path = None
    try:
        while True:
            data = await ws.receive_text()
            msg = json.loads(data)
            if msg.get("action") == "start_tail":
                tail_path = os.path.abspath(msg.get("path", ""))
                if tail_path not in state.tail_clients:
                    state.tail_clients[tail_path] = set()
                state.tail_clients[tail_path].add(ws)
                # Send initial tail
                result = read_tail(tail_path, int(msg.get("lines", 100)))
                await ws.send_text(json.dumps({"type": "tail_data", "data": result}))
            elif msg.get("action") == "stop_tail":
                if tail_path and tail_path in state.tail_clients:
                    state.tail_clients[tail_path].discard(ws)
                tail_path = None
            elif msg.get("action") == "refresh_tail" and tail_path:
                result = read_tail(tail_path, int(msg.get("lines", 100)))
                await ws.send_text(json.dumps({"type": "tail_data", "data": result}))
    except (WebSocketDisconnect, Exception):
        if tail_path and tail_path in state.tail_clients:
            state.tail_clients[tail_path].discard(ws)

# ─── Phase 6: SSH Remote Monitoring ────────────────────────────────────────────

class SSHConnection:
    """Manages an SSH/SFTP connection to a remote host."""
    def __init__(self, host: str, port: int = 22, username: str = "",
                 password: str = "", key_path: str = ""):
        self.host = host
        self.port = port
        self.username = username
        self.password = password  # stored in memory only
        self.key_path = key_path
        self.client: Optional[paramiko.SSHClient] = None
        self.sftp: Optional[paramiko.SFTPClient] = None
        self.connected = False
        self.error = ""
        self.last_connect = 0.0
        self._lock = threading.Lock()

    def connect(self) -> bool:
        if not HAS_PARAMIKO:
            self.error = "paramiko not installed"
            return False
        with self._lock:
            try:
                self.client = paramiko.SSHClient()
                self.client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                kwargs = {"hostname": self.host, "port": self.port, "username": self.username, "timeout": 10}
                if self.key_path and os.path.isfile(self.key_path):
                    kwargs["key_filename"] = self.key_path
                elif self.password:
                    kwargs["password"] = self.password
                self.client.connect(**kwargs)
                self.sftp = self.client.open_sftp()
                self.connected = True
                self.error = ""
                self.last_connect = time.time()
                return True
            except Exception as e:
                self.error = str(e)
                self.connected = False
                return False

    def disconnect(self):
        with self._lock:
            try:
                if self.sftp: self.sftp.close()
                if self.client: self.client.close()
            except: pass
            self.connected = False
            self.sftp = None
            self.client = None

    def ensure_connected(self) -> bool:
        if self.connected and self.sftp:
            try:
                self.sftp.stat('.')
                return True
            except:
                self.connected = False
        return self.connect()

    def list_dir(self, remote_path: str) -> List[dict]:
        if not self.ensure_connected():
            return []
        try:
            items = []
            for attr in self.sftp.listdir_attr(remote_path):
                import stat as stat_mod
                is_dir = stat_mod.S_ISDIR(attr.st_mode) if attr.st_mode else False
                items.append({
                    "name": attr.filename,
                    "path": remote_path.rstrip('/') + '/' + attr.filename,
                    "is_dir": is_dir,
                    "size": attr.st_size or 0,
                    "modified": attr.st_mtime or 0,
                    "extension": PurePosixPath(attr.filename).suffix,
                })
            items.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
            return items
        except Exception as e:
            self.error = str(e)
            return []

    def list_dir_recursive(self, remote_path: str, max_depth: int = 3, depth: int = 0) -> dict:
        if not self.ensure_connected():
            return {"name": os.path.basename(remote_path), "path": remote_path,
                    "is_dir": True, "size": 0, "children": [], "error": self.error}
        try:
            node = {"name": os.path.basename(remote_path) or remote_path,
                    "path": remote_path, "is_dir": True, "size": 0,
                    "children": [], "modified": 0, "extension": ""}
            for attr in self.sftp.listdir_attr(remote_path):
                import stat as stat_mod
                is_dir = stat_mod.S_ISDIR(attr.st_mode) if attr.st_mode else False
                child_path = remote_path.rstrip('/') + '/' + attr.filename
                if is_dir and depth < max_depth:
                    child = self.list_dir_recursive(child_path, max_depth, depth + 1)
                    node["children"].append(child)
                    node["size"] += child["size"]
                else:
                    child = {
                        "name": attr.filename, "path": child_path, "is_dir": is_dir,
                        "size": attr.st_size or 0, "modified": attr.st_mtime or 0,
                        "extension": PurePosixPath(attr.filename).suffix, "children": [],
                    }
                    node["children"].append(child)
                    if not is_dir:
                        node["size"] += child["size"]
            node["children"].sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
            return node
        except Exception as e:
            self.error = str(e)
            return {"name": os.path.basename(remote_path), "path": remote_path,
                    "is_dir": True, "size": 0, "children": [], "error": str(e)}

    def stat_file(self, remote_path: str) -> dict:
        if not self.ensure_connected():
            return {"error": self.error}
        try:
            attr = self.sftp.stat(remote_path)
            import stat as stat_mod
            return {
                "path": remote_path, "name": os.path.basename(remote_path),
                "size": attr.st_size or 0, "modified": attr.st_mtime or 0,
                "is_dir": stat_mod.S_ISDIR(attr.st_mode) if attr.st_mode else False,
                "extension": PurePosixPath(remote_path).suffix,
            }
        except Exception as e:
            return {"error": str(e)}

    def read_tail(self, remote_path: str, lines: int = 100) -> dict:
        if not self.ensure_connected():
            return {"error": self.error, "lines": [], "total_lines": 0}
        try:
            attr = self.sftp.stat(remote_path)
            if attr.st_size > 10 * 1024 * 1024:
                return {"error": "File too large", "lines": [], "total_lines": 0}
            with self.sftp.open(remote_path, 'r') as f:
                content = f.read().decode('utf-8', errors='replace')
            all_lines = content.splitlines()
            tail = all_lines[-lines:] if len(all_lines) > lines else all_lines
            return {"path": remote_path, "lines": tail, "total_lines": len(all_lines),
                    "size": attr.st_size, "modified": attr.st_mtime}
        except Exception as e:
            return {"error": str(e), "lines": [], "total_lines": 0}

    def exec_command(self, cmd: str) -> str:
        if not self.ensure_connected():
            return ""
        try:
            _, stdout, stderr = self.client.exec_command(cmd, timeout=10)
            return stdout.read().decode('utf-8', errors='replace')
        except:
            return ""

    def to_dict(self) -> dict:
        return {
            "host": self.host, "port": self.port, "username": self.username,
            "connected": self.connected, "error": self.error,
            "has_key": bool(self.key_path), "last_connect": self.last_connect,
        }


# Store SSH connections
ssh_connections: Dict[str, SSHConnection] = {}  # "host:port" -> SSHConnection
remote_dirs: Dict[str, dict] = {}  # "host:port:/path" -> {host_key, path, label}

# --- SSH Endpoints ---

@app.get("/api/ssh")
async def list_ssh():
    if not HAS_PARAMIKO:
        return {"connections": [], "error": "paramiko not installed. Run: pip install paramiko"}
    return {"connections": [c.to_dict() for c in ssh_connections.values()]}

@app.post("/api/ssh")
async def add_ssh(body: dict):
    if not HAS_PARAMIKO:
        raise HTTPException(400, "paramiko not installed. Run: pip install paramiko")
    host = body.get("host", "").strip()
    port = int(body.get("port", 22))
    username = body.get("username", "").strip()
    password = body.get("password", "")
    key_path = body.get("key_path", "").strip()
    if not host or not username:
        raise HTTPException(400, "host and username are required")
    key = f"{host}:{port}"
    if key in ssh_connections:
        ssh_connections[key].disconnect()
    conn = SSHConnection(host, port, username, password, key_path)
    ok = conn.connect()
    ssh_connections[key] = conn
    if not ok:
        raise HTTPException(400, f"SSH connection failed: {conn.error}")
    return conn.to_dict()

@app.delete("/api/ssh")
async def remove_ssh(body: dict):
    host = body.get("host", "").strip()
    port = int(body.get("port", 22))
    key = f"{host}:{port}"
    if key in ssh_connections:
        ssh_connections[key].disconnect()
        del ssh_connections[key]
        # Remove remote dirs for this host
        to_remove = [k for k in remote_dirs if k.startswith(key + ":")]
        for k in to_remove:
            del remote_dirs[k]
    return {"removed": key}

@app.post("/api/ssh/test")
async def test_ssh(body: dict):
    if not HAS_PARAMIKO:
        raise HTTPException(400, "paramiko not installed")
    host = body.get("host", "").strip()
    port = int(body.get("port", 22))
    key = f"{host}:{port}"
    if key not in ssh_connections:
        raise HTTPException(404, "SSH connection not found")
    conn = ssh_connections[key]
    ok = conn.ensure_connected()
    return {"connected": ok, "error": conn.error}

# --- Remote Directory Endpoints ---

@app.post("/api/remote/dirs")
async def add_remote_dir(body: dict):
    host = body.get("host", "").strip()
    port = int(body.get("port", 22))
    path = body.get("path", "").strip()
    label = body.get("label", "").strip()
    if not host or not path:
        raise HTTPException(400, "host and path are required")
    key = f"{host}:{port}"
    if key not in ssh_connections:
        raise HTTPException(404, "SSH connection not found. Add it first via /api/ssh")
    dir_key = f"{key}:{path}"
    if not label:
        label = f"{os.path.basename(path)}@{host}"
    remote_dirs[dir_key] = {"host_key": key, "path": path, "label": label,
                             "host": host, "port": port}
    return {"added": dir_key, "label": label}

@app.delete("/api/remote/dirs")
async def remove_remote_dir(body: dict):
    host = body.get("host", "").strip()
    port = int(body.get("port", 22))
    path = body.get("path", "").strip()
    dir_key = f"{host}:{port}:{path}"
    if dir_key in remote_dirs:
        del remote_dirs[dir_key]
    return {"removed": dir_key}

@app.get("/api/remote/dirs")
async def list_remote_dirs():
    result = []
    for dk, info in remote_dirs.items():
        conn = ssh_connections.get(info["host_key"])
        result.append({
            "key": dk, "path": info["path"], "label": info["label"],
            "host": info["host"], "port": info["port"],
            "connected": conn.connected if conn else False,
        })
    return {"dirs": result}

@app.get("/api/remote/scan")
async def remote_scan(host: str, port: int = 22, path: str = "/"):
    key = f"{host}:{port}"
    if key not in ssh_connections:
        raise HTTPException(404, "SSH connection not found")
    conn = ssh_connections[key]
    tree = conn.list_dir_recursive(path)
    return {"tree": tree}

@app.get("/api/remote/flat")
async def remote_flat(host: str, port: int = 22, path: str = "/"):
    key = f"{host}:{port}"
    if key not in ssh_connections:
        raise HTTPException(404, "SSH connection not found")
    conn = ssh_connections[key]
    items = conn.list_dir(path)
    return {"files": items}

@app.get("/api/remote/stat")
async def remote_stat(host: str, port: int = 22, path: str = ""):
    key = f"{host}:{port}"
    if key not in ssh_connections:
        raise HTTPException(404, "SSH connection not found")
    conn = ssh_connections[key]
    return conn.stat_file(path)

@app.get("/api/remote/tail")
async def remote_tail(host: str, port: int = 22, path: str = "", lines: int = 100):
    key = f"{host}:{port}"
    if key not in ssh_connections:
        raise HTTPException(404, "SSH connection not found")
    conn = ssh_connections[key]
    return conn.read_tail(path, lines)

@app.get("/api/remote/du")
async def remote_disk_usage(host: str, port: int = 22, path: str = "/"):
    key = f"{host}:{port}"
    if key not in ssh_connections:
        raise HTTPException(404, "SSH connection not found")
    conn = ssh_connections[key]
    output = conn.exec_command(f"du -sb {path} 2>/dev/null | head -1")
    try:
        size = int(output.strip().split()[0])
    except:
        size = 0
    return {"path": path, "size": size, "size_human": f"{size / (1024*1024):.1f} MB"}

# ─── Serve Frontend ───────────────────────────────────────────────────────────

FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "..", "frontend")
if os.path.isdir(FRONTEND_DIR):
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    print(f"""
    ╔══════════════════════════════════════╗
    ║  DirPulse v1.6                       ║
    ║  The heartbeat of your directories   ║
    ║                                      ║
    ║  http://localhost:{port:<5}              ║
    ║  API: http://localhost:{port}/api/docs  ║
    ╚══════════════════════════════════════╝
    """)
    uvicorn.run("server:app", host="0.0.0.0", port=port, reload=False)
