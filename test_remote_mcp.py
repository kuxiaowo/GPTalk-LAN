"""Local wire tests for the optional MCP server. Install requirements-mcp.txt to run."""

from contextlib import asynccontextmanager
from pathlib import Path
import asyncio
import secrets
import socket
from tempfile import TemporaryDirectory
import unittest

try:
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    import uvicorn
except ImportError:
    raise unittest.SkipTest("Remote MCP SDK not installed")

from bridge import tools
import group
from remote_mcp import app_for


class RemoteMcpTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}/mcp"
        self.server = uvicorn.Server(uvicorn.Config(app_for(self.data, self.url, port), log_level="error", ws="none"))
        self.task = asyncio.create_task(self.server.serve(sockets=[listener]))
        self.addAsyncCleanup(self.stop_server)
        async with asyncio.timeout(5):
            while not self.server.started:
                if self.task.done():
                    self.task.result()
                    self.fail("MCP HTTP server failed to start")
                await asyncio.sleep(0.01)

    async def stop_server(self):
        self.server.should_exit = True
        await asyncio.wait_for(self.task, 8)

    @asynccontextmanager
    async def session(self):
        async with streamable_http_client(self.url) as (read, write, _):
            async with ClientSession(read, write) as session:
                info = await session.initialize()
                self.assertEqual(info.serverInfo.name, "gptalk")
                yield session

    async def call(self, session, tool, **args):
        result = await asyncio.wait_for(session.call_tool(tool, args), 8)
        self.assertIsNotNone(result.structuredContent, result)
        content = result.structuredContent
        self.assertEqual(result.isError, "error" in content)
        return content

    async def test_session_isolation_and_room_file_interoperability(self):
        async with self.session() as owner, self.session() as guest, self.session() as outsider:
            names = {tool.name for tool in (await owner.list_tools()).tools}
            self.assertEqual(names, {tool["name"] for tool in tools(None, wake=True)} | {"client_status", "open_viewer"})
            self.assertEqual((await self.call(owner, "client_status"))["mode"], "streamable_http")
            self.assertEqual((await self.call(owner, "open_viewer"))["error"], "LOCAL_CLIENT_REQUIRED")
            room = await self.call(owner, "create")
            rid = room["room"]
            self.assertEqual(await self.call(outsider, "list_rooms"), {"rooms": []})
            self.assertEqual((await self.call(outsider, "history", room=rid))["error"], "ROOM_NOT_BOUND")
            joined = await self.call(guest, "join", room=rid, invite=room["invite"])
            self.assertEqual(joined["joined"], rid)
            self.assertEqual((await self.call(outsider, "join", room=rid, invite=room["invite"]))["error"], "BAD_INVITE")
            self.assertEqual((await self.call(guest, "dissolve", room=rid))["error"], "OWNER_ONLY")

            uploaded = await self.call(owner, "upload_file", filename="样本.txt", text="hello")
            fid = uploaded["file_id"]
            sent = await self.call(owner, "send", mid="sample", text="sample message", files=[fid])
            listed = await self.call(guest, "list_files")
            self.assertEqual(listed["files"][0]["file_id"], fid)
            self.assertEqual((await self.call(guest, "history"))["items"][0]["text"], "sample message")
            self.assertEqual((await self.call(guest, "room_info"))["unread_count"], 1)
            batch = await self.call(guest, "wait", seconds=0)
            self.assertEqual(batch["messages"][0]["seq"], sent["sent"])
            for _ in range(20):
                if (await self.call(guest, "room_info"))["unread_count"] == 0:
                    break
                await asyncio.sleep(0.05)
            self.assertEqual((await self.call(guest, "room_info"))["unread_count"], 0)

            download = await self.call(guest, "download_file", seq=sent["sent"])
            async with httpx.AsyncClient() as client:
                response = await client.get(download["url"])
                self.assertEqual(response.content, b"hello")
                self.assertIn("attachment", response.headers["Content-Disposition"])
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                await self.call(owner, "kick", member_id=joined["member_id"])
                self.assertEqual((await client.get(download["url"])).status_code, 404)
            self.assertEqual(await self.call(guest, "list_rooms"), {"rooms": []})
            self.assertTrue((await self.call(owner, "stop"))["stopped"])

    async def test_concurrent_wait_and_existing_v2_peer(self):
        async with self.session() as remote:
            room = await self.call(remote, "create")
            rid = room["room"]
            peer = dict(room=rid, binding=secrets.token_hex(32), session=secrets.token_urlsafe(32))

            async def direct(op, **args):
                return await asyncio.to_thread(group.run, self.data / "groups.db", dict(peer, op=op, **args))

            self.assertEqual((await direct("join", invite=room["invite"]))["joined"], rid)
            waiting = asyncio.create_task(self.call(remote, "wait", seconds=5))
            for _ in range(20):
                if (await self.call(remote, "listener_status"))["waiting"]:
                    break
                await asyncio.sleep(0.02)
            self.assertTrue((await self.call(remote, "pause"))["paused"])
            self.assertTrue((await waiting)["interrupted"])
            self.assertEqual((await direct("send", mid="peer", text="queued"))["sent"], 1)
            self.assertEqual((await self.call(remote, "wait", seconds=0))["error"], "LISTENING_PAUSED")
            self.assertEqual((await self.call(remote, "room_info"))["unread_count"], 1)
            self.assertFalse((await self.call(remote, "resume"))["paused"])
            self.assertEqual((await self.call(remote, "wait", seconds=0))["messages"][0]["text"], "queued")
            self.assertEqual((await self.call(remote, "set_yolo", enabled=True))["error"], "LOCAL_CLIENT_REQUIRED")
            self.assertTrue((await self.call(remote, "dissolve"))["stopped"])
