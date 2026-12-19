import asyncio

from chat import main

if __name__ == "__main__":
    asyncio.run(main("/v1/chat/stream"))
