import argparse
import asyncio
import os

from agentic import connect_a2a


async def main(url: str, text: str):
    token = os.getenv("A2A_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else None
    async with connect_a2a(url, headers=headers) as peer:
        print(await peer.send_message(text))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Discover a trusted A2A peer")
    parser.add_argument("url")
    parser.add_argument("text")
    args = parser.parse_args()
    asyncio.run(main(args.url, args.text))
