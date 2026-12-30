"""WebSocket entry point. No model calls or configuration required to bind."""
import asyncio
import os

from bridge import handle_connection
from harness import solve


async def main():
    from websockets.asyncio.server import serve

    async def handler(ws):
        await handle_connection(ws, solve)

    async with serve(handler, "0.0.0.0", int(os.getenv("PORT", "8080")),
                     ping_interval=None, max_size=16 * 1024 * 1024):
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
