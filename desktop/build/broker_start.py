"""Launch the installed loopback Broker; close it when the Desktop process disconnects."""
import os
from pathlib import Path
import sys
import threading


def watch_parent():
    sys.stdin.buffer.read()
    os._exit(0)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from server import main
    threading.Thread(target=watch_parent, daemon=True).start()
    main()
