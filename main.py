from __future__ import annotations

import asyncio
import json
import mimetypes
import shutil
import socket
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.responses import JSONResponse
import uvicorn


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
CONFIG_PATH = BASE_DIR / "config.json"


def utc_now_iso() -> str:
    return datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


def load_config() -> dict[str, Any]:
    defaults = {
        "host": "0.0.0.0",
        "port": 8000,
        "max_upload_mb": 50,
        "max_message_length": 500,
        "max_nickname_length": 20,
        "history_limit": 200,
        "temp_upload_dir": "runtime_uploads",
    }
    if not CONFIG_PATH.exists():
        return defaults
    with CONFIG_PATH.open("r", encoding="utf-8") as fh:
        user_config = json.load(fh)
    return {**defaults, **user_config}


CONFIG = load_config()


def make_temp_dir() -> Path:
    path = BASE_DIR / str(CONFIG["temp_upload_dir"])
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass
class ClientSession:
    client_id: str
    nickname: str
    ip: str
    websocket: WebSocket


@dataclass
class RuntimeState:
    messages: list[dict[str, Any]] = field(default_factory=list)
    files: dict[str, dict[str, Any]] = field(default_factory=dict)
    clients: dict[str, ClientSession] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    upload_dir: Path = field(default_factory=make_temp_dir)


STATE = RuntimeState()


ADJECTIVES = [
    "Swift",
    "Bright",
    "Calm",
    "Clear",
    "Lucky",
    "Quick",
    "Amber",
    "Silent",
    "Clever",
    "Blue",
]

ANIMALS = [
    "Panda",
    "Falcon",
    "Otter",
    "Tiger",
    "Fox",
    "Koala",
    "Whale",
    "Lynx",
    "Hawk",
    "Rabbit",
]


def suggest_nickname() -> str:
    token = uuid.uuid4().hex[:4].upper()
    first = ADJECTIVES[int(token[0], 16) % len(ADJECTIVES)]
    second = ANIMALS[int(token[1], 16) % len(ANIMALS)]
    return f"{first}{second}{token[2:]}"


def normalize_nickname(value: str | None) -> str:
    text = (value or "").strip()
    if not text:
        text = suggest_nickname()
    return text[: int(CONFIG["max_nickname_length"])]


def serialize_online_users() -> list[dict[str, str]]:
    return [
        {"client_id": client.client_id, "nickname": client.nickname, "ip": client.ip}
        for client in STATE.clients.values()
    ]


def get_local_ipv4_addresses() -> list[str]:
    ips = set()
    hostname = socket.gethostname()
    try:
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                ips.add(ip)
    except socket.gaierror:
        pass
    return sorted(ips) or ["127.0.0.1"]


async def broadcast(payload: dict[str, Any], exclude_client_id: str | None = None) -> None:
    dead_ids = []
    for client_id, client in list(STATE.clients.items()):
        if exclude_client_id and client_id == exclude_client_id:
            continue
        try:
            await client.websocket.send_json(payload)
        except Exception:
            dead_ids.append(client_id)
    for client_id in dead_ids:
        STATE.clients.pop(client_id, None)


async def broadcast_online_users() -> None:
    await broadcast({"type": "presence", "online_users": serialize_online_users()})


async def append_message(message: dict[str, Any]) -> None:
    STATE.messages.append(message)
    limit = int(CONFIG["history_limit"])
    if len(STATE.messages) > limit:
        STATE.messages[:] = STATE.messages[-limit:]


def create_system_message(content: str, ip: str) -> dict[str, Any]:
    return {
        "id": uuid.uuid4().hex,
        "type": "system",
        "sender_name": "System",
        "sender_ip": ip,
        "content": content,
        "timestamp": utc_now_iso(),
    }


async def register_client(websocket: WebSocket, nickname: str) -> ClientSession:
    await websocket.accept()
    ip = websocket.client.host if websocket.client else "unknown"
    client = ClientSession(
        client_id=uuid.uuid4().hex,
        nickname=normalize_nickname(nickname),
        ip=ip,
        websocket=websocket,
    )
    async with STATE.lock:
        STATE.clients[client.client_id] = client
        join_message = create_system_message(f"{client.nickname} joined", client.ip)
        await append_message(join_message)
    await websocket.send_json(
        {
            "type": "session",
            "client_id": client.client_id,
            "nickname": client.nickname,
            "ip": client.ip,
            "messages": STATE.messages,
            "online_users": serialize_online_users(),
            "limits": {
                "max_message_length": CONFIG["max_message_length"],
                "max_upload_mb": CONFIG["max_upload_mb"],
                "max_nickname_length": CONFIG["max_nickname_length"],
            },
        }
    )
    await broadcast({"type": "message", "message": join_message}, exclude_client_id=client.client_id)
    await broadcast_online_users()
    return client


async def unregister_client(client_id: str) -> None:
    async with STATE.lock:
        client = STATE.clients.pop(client_id, None)
        if not client:
            return
        leave_message = create_system_message(f"{client.nickname} left", client.ip)
        await append_message(leave_message)
    await broadcast({"type": "message", "message": leave_message})
    await broadcast_online_users()


@asynccontextmanager
async def lifespan(_: FastAPI):
    STATE.upload_dir = make_temp_dir()
    print("LAN Share started. Open one of these URLs on devices in the same LAN:")
    for ip in get_local_ipv4_addresses():
        print(f"  http://{ip}:{CONFIG['port']}")
    yield
    shutil.rmtree(STATE.upload_dir, ignore_errors=True)


app = FastAPI(title="LAN Share", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.middleware("http")
async def limit_upload_size(request: Request, call_next):
    if request.method == "POST" and request.url.path == "/api/upload":
        content_length = request.headers.get("content-length")
        if content_length:
            max_bytes = int(CONFIG["max_upload_mb"]) * 1024 * 1024
            # Multipart bodies include some boundary overhead, so allow a small buffer.
            if int(content_length) > max_bytes + 65536:
                return JSONResponse(
                    status_code=413,
                    content={"detail": "File exceeds configured limit"},
                )
    return await call_next(request)


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/bootstrap")
async def bootstrap() -> dict[str, Any]:
    return {
        "suggested_nickname": suggest_nickname(),
        "limits": {
            "max_message_length": CONFIG["max_message_length"],
            "max_upload_mb": CONFIG["max_upload_mb"],
            "max_nickname_length": CONFIG["max_nickname_length"],
        },
        "access_urls": [
            f"http://{ip}:{CONFIG['port']}"
            for ip in get_local_ipv4_addresses()
        ],
    }


@app.post("/api/upload")
async def upload_file(
    request: Request,
    nickname: str = Form(""),
    file: UploadFile = File(...),
) -> dict[str, Any]:
    sender_name = normalize_nickname(nickname)
    sender_ip = request.client.host if request.client else "unknown"
    max_size = int(CONFIG["max_upload_mb"]) * 1024 * 1024
    file_id = uuid.uuid4().hex
    suffix = Path(file.filename or "").suffix
    stored_name = f"{file_id}{suffix}"
    target_path = STATE.upload_dir / stored_name
    size = 0

    with target_path.open("wb") as fh:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > max_size:
                fh.close()
                target_path.unlink(missing_ok=True)
                raise HTTPException(status_code=413, detail="File exceeds configured limit")
            fh.write(chunk)

    file_record = {
        "id": file_id,
        "stored_name": stored_name,
        "original_name": file.filename or "unnamed",
        "size": size,
        "mime_type": file.content_type or mimetypes.guess_type(file.filename or "")[0] or "application/octet-stream",
        "sender_name": sender_name,
        "sender_ip": sender_ip,
        "timestamp": utc_now_iso(),
        "download_url": f"/files/{file_id}",
    }
    message = {
        "id": uuid.uuid4().hex,
        "type": "file",
        "sender_name": sender_name,
        "sender_ip": sender_ip,
        "content": f"uploaded {file_record['original_name']}",
        "timestamp": file_record["timestamp"],
        "file": file_record,
    }

    async with STATE.lock:
        STATE.files[file_id] = {**file_record, "path": str(target_path)}
        await append_message(message)

    await broadcast({"type": "message", "message": message})
    return {"ok": True, "file": file_record}


@app.get("/files/{file_id}")
async def download_file(file_id: str) -> FileResponse:
    file_record = STATE.files.get(file_id)
    if not file_record:
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(
        path=file_record["path"],
        filename=file_record["original_name"],
        media_type=file_record["mime_type"],
    )


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, nickname: str = "") -> None:
    client = await register_client(websocket, nickname)
    try:
        while True:
            payload = await websocket.receive_json()
            if payload.get("type") != "text":
                continue
            content = str(payload.get("content", "")).strip()
            if not content:
                continue
            if len(content) > int(CONFIG["max_message_length"]):
                await websocket.send_json(
                    {
                        "type": "error",
                        "message": f"Message exceeds {CONFIG['max_message_length']} characters",
                    }
                )
                continue
            message = {
                "id": uuid.uuid4().hex,
                "type": "text",
                "sender_name": client.nickname,
                "sender_ip": client.ip,
                "content": content,
                "timestamp": utc_now_iso(),
            }
            async with STATE.lock:
                await append_message(message)
            await broadcast({"type": "message", "message": message})
    except WebSocketDisconnect:
        pass
    finally:
        await unregister_client(client.client_id)


if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host=str(CONFIG["host"]),
        port=int(CONFIG["port"]),
        reload=False,
    )
