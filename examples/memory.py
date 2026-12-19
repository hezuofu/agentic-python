import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from agentic import SQLiteLongTermMemory


async def main():
    with TemporaryDirectory() as folder:
        path = Path(folder) / "memory.sqlite"
        memory = SQLiteLongTermMemory(path, namespace="demo")
        await memory.store("delivery", "Standard delivery takes three days.")
        reopened = SQLiteLongTermMemory(path, namespace="demo")
        for record in await reopened.search("delivery"):
            print(record.value)


if __name__ == "__main__":
    asyncio.run(main())
