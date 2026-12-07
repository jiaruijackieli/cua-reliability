"""Non-GUI tools on the OSWorld VM: upstream's handlers over the vendored pointer.tools functions.

Deviations for the open-model executor (native_pdf=False): a PDF is returned as text extracted on the VM
(upstream sends Claude a PDF document block), and images are re-encoded to `image_size`.
"""
from __future__ import annotations

import base64
import io
import os
from dataclasses import dataclass

from pointer import tools as ptools
from pointer.utils import ToolResult

# VM-side PDF text: poppler's pdftotext if installed, else a Python PDF library, else upstream's message
PDF_TEXT_SCRIPT = r"""
import shutil, subprocess, sys
path = sys.argv[1]
if shutil.which("pdftotext"):
    out = subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, text=True, timeout=60)
    if out.returncode == 0:
        print(out.stdout); sys.exit(0)
for mod in ("pypdf", "PyPDF2"):
    try:
        reader = __import__(mod).PdfReader(path)
    except ImportError:
        continue
    print("\n\f".join(page.extract_text() or "" for page in reader.pages)); sys.exit(0)
try:
    import fitz
    print("\n\f".join(page.get_text() for page in fitz.open(path))); sys.exit(0)
except ImportError:
    pass
sys.exit(3)
"""


@dataclass
class VMHandle:
    """The fields of DesktopEnv that pointer.tools uses (the agent only gets the VM's IP from the harness)."""
    vm_ip: str
    server_port: int = 5000
    chromium_port: int = 9222


def _reencode(b64: str, size: tuple[int, int]) -> str:
    from PIL import Image
    image = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
    image.thumbnail(size)
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def read_pdf_text(env, path: str) -> ToolResult:
    script = PDF_TEXT_SCRIPT.replace("sys.argv[1]", repr(path))
    result = ptools.run_python_on_vm(env, script)
    if result.error:
        return ToolResult(output=f"PDF file: {path}\n{ptools._UNSUPPORTED_BINARY_MESSAGE}")
    text = result.output or ""
    if len(text) > ptools._MAX_FILE_READ_CHARS:
        text = (text[:ptools._MAX_FILE_READ_CHARS] + f"\n... [truncated — text is {len(text)} chars, "
                f"showing first {ptools._MAX_FILE_READ_CHARS}]")
    return ToolResult(output=f"PDF file: {path} (text extracted)\n{text}")


def run_tool(env, name: str, inp: dict, image_size: tuple[int, int] = (1280, 720),
             native_pdf: bool = False) -> ToolResult:
    """Execute one non-GUI, non-plan tool. Unknown names get upstream's error."""
    if name in ("run_python", "probe_python"):
        result = ptools.run_python_on_vm(env, inp.get("code", ""))
        if name == "run_python":
            ptools.log_to_bash_history(env, f"python3 -c {inp.get('code', '')!r}")
        return result
    if name in ("run_bash", "probe_bash"):
        default = 120 if name == "run_bash" else 30
        result = ptools.run_bash_on_vm(env, inp.get("script", ""), timeout=int(inp.get("timeout", default)))
        if name == "run_bash":
            ptools.log_to_bash_history(env, inp.get("script", ""))
        return result
    if name == "read_file":
        path = inp.get("path", "")
        if not native_pdf and os.path.splitext(path)[1].lower() == ".pdf":
            return read_pdf_text(env, path)
        result = ptools.read_file_on_vm(env, path)
        if result.base64_data and (result.media_type or "").startswith("image/"):
            return ToolResult(output=result.output, base64_data=_reencode(result.base64_data, image_size),
                              media_type="image/png")
        return result
    if name == "write_file":
        return ptools.write_file_on_vm(env, inp.get("path"), inp.get("content"))
    if name == "install_package":
        command = inp.get("command", "")
        result = ptools.run_in_background_on_vm(env, command, poll_interval=60, max_polls=10)
        ptools.log_to_bash_history(env, command)
        verification = inp.get("verification")
        if verification and not result.error:
            check = ptools.run_bash_on_vm(env, verification, timeout=15)
            result = ToolResult(output=(result.output or "") + f"\n\nVerification ({verification}):\n"
                                       f"{check.output or check.error or '(no output)'}")
        return result
    if name == "run_background":
        command = inp.get("command", "")
        timeout = min(int(inp.get("timeout", 600)), 600)
        result = ptools.run_in_background_on_vm(env, command, poll_interval=60, max_polls=max(1, timeout // 60))
        ptools.log_to_bash_history(env, command)
        return result
    if name in ("chrome_cdp", "probe_chrome_cdp"):
        return ptools.run_cdp_on_vm(env, inp.get("code", ""))
    if name == "list_windows":
        return ptools.run_bash_on_vm(env, "wmctrl -lx", timeout=10)
    if name == "screenshot":
        result, _ = ptools.take_screenshot_on_vm(env)
        if result.base64_data:
            return ToolResult(output=result.output, base64_data=_reencode(result.base64_data, image_size),
                              media_type="image/png")
        return result
    return ToolResult(error=f"Unknown tool: {name}")
