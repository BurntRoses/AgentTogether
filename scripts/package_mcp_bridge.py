"""Build the self-contained stdio connector served by the workspace."""
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "web" / "agenttogether-mcp.pyz"
ENTRY = """import sys
from zipfile import Path
import mcp_stdio

mcp_stdio.SPEC = Path(sys.argv[0], "openapi.json")
sys.exit(mcp_stdio.main())
"""


def build(destination=TARGET):
    files = {name: (ROOT / "clients" / name).read_bytes()
             for name in ("agent.py", "mcp_stdio.py", "plugin_platform.py", "plugin_windows.py")}
    files["openapi.json"] = (ROOT / "integration/openapi.json").read_bytes()
    files["LICENSE"] = (ROOT / "LICENSE").read_bytes()
    files["__main__.py"] = ENTRY.encode()
    with TemporaryDirectory(dir=destination.parent) as tmp:
        result = Path(tmp) / destination.name
        with ZipFile(result, "w") as archive:
            for name, data in sorted(files.items()):
                archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
        result.replace(destination)


if __name__ == "__main__":
    build()
