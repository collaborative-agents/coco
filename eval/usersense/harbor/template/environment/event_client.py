"""Fetch the current events, optionally committing a reply from a JSON file."""

import sys
from pathlib import Path
from urllib.request import Request, urlopen

if __name__ == "__main__":
    reply = Path(sys.argv[1]).read_bytes() if len(sys.argv) > 1 else None
    endpoint = "events" if reply is None else "reply"
    request = Request(
        f"http://replay:8000/{endpoint}",
        data=reply,
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=3600) as response:
        sys.stdout.buffer.write(response.read())
