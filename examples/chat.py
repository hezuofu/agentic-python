import asyncio
import socket
from urllib.request import Request, urlopen

import uvicorn

from agentic import Agent, AgentRuntime, ModelResponse, ModelTextDelta
from api.main import create_app


class DemoModel:
    async def generate(self, messages, tools=(), *, system=None):
        return ModelResponse(text="Hello from Agentic")

    async def stream(self, messages, tools=(), *, system=None):
        yield ModelTextDelta("Hello ")
        yield ModelTextDelta("from Agentic")
        yield await self.generate(messages, tools, system=system)


def request(url):
    command = Request(
        url, data=b'{"input":"Say hello"}', headers={"Content-Type": "application/json"}
    )
    with urlopen(command, timeout=5) as response:
        for line in response:
            print(line.decode().rstrip(), flush=True)


async def main(path="/v1/chat"):
    app = create_app(lambda: AgentRuntime(Agent("demo", model=DemoModel())))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            for _ in range(500):
                if server.started:
                    break
                if task.done():
                    await task
                    raise RuntimeError("Demo server stopped before startup")
                await asyncio.sleep(0.01)
            else:
                raise TimeoutError("Demo server did not start")
            await asyncio.to_thread(request, f"http://127.0.0.1:{port}{path}")
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=5)


if __name__ == "__main__":
    asyncio.run(main())
