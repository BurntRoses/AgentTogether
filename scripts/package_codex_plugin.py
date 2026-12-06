"""Create a private, unbound Codex installer kit from an explicit source list."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "scripts/connect_codex_plugin.py", "scripts/prepare_desktop_plugin.py",
    "clients/agent.py", "clients/mcp_stdio.py", "clients/native_mcp.py",
    "clients/native_panel.html", "clients/browser_panel.py", "clients/browser_panel.html", "clients/codex_turn_return.py",
    "clients/plugin_platform.py", "clients/plugin_windows.py",
    "skills/agenttogether-collaboration/SKILL.md",
    "skills/agenttogether-collaboration/agents/openai.yaml",
    "LICENSE", "integration/openapi.json",
)
OUTPUT = ROOT / "artifacts/plugins/AgentTogether-Codex.zip"
GUIDE = """# AgentTogether 协作插件

在装有 Python 3.11+ 和 Codex CLI 的机器上解压，打开该目录，告诉 Codex「帮我连接这里的同频协作」。

也可运行 `python3 scripts/connect_codex_plugin.py --account 我的用户名`。使用团队服务时加 `--owner-url` 和管理地址，在本人审批页核对并完成配对。

许可见 LICENSE。
"""


def browser_asset():
    template = (ROOT / "web/browser-panel.template.html").read_text(encoding="utf-8")
    style = (ROOT / "web/product.css").read_text(encoding="utf-8")
    logo = (ROOT / "web/assets/brand.svg").read_text(encoding="utf-8").strip()
    return template.replace("/* PRODUCT_CSS */", style).replace("@@BRAND@@", logo)


def package(output=OUTPUT):
    # Offline single-file view, built from the same stylesheet and mark as Desktop.
    view = ROOT / "clients/browser_panel.html"
    rendered = browser_asset()
    if not view.exists() or view.read_text(encoding="utf-8") != rendered:
        view.write_text(rendered, encoding="utf-8")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        pending = Path(tmp) / output.name
        with ZipFile(pending, "w") as archive:
            for name in ("README.md", *FILES):
                data = GUIDE.encode() if name == "README.md" else (ROOT / name).read_bytes()
                entry = ZipInfo(name)
                entry.create_system = 3
                entry.external_attr = 0o100644 << 16
                archive.writestr(entry, data, compress_type=ZIP_DEFLATED)
        with ZipFile(pending) as archive:
            if archive.testzip():
                raise ValueError("插件安装包校验失败")
        pending.replace(output)
    return output


if __name__ == "__main__":
    result = package()
    print(result, result.stat().st_size, "bytes")
