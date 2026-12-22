#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
exec /usr/bin/python3 - "$ROOT" "$@" <<'PY'
import json
import os
import sys
import tempfile
from pathlib import Path

root = Path(sys.argv[1])
args = sys.argv[2:]
web = root / "MRS_VR/webxr"
styles = json.loads((web / "src/xr/arm_render_styles.json").read_text())["styles"]
catalog = {s["id"]: s for s in styles}
path = web / "out/ui/arm-render-style.json"

if args == ["--list"]:
    for s in styles:
        print(f'{s["id"]}  {s["name"]}')
    sys.exit(0)
if len(args) != 1 or (args[0] != "--current" and args[0] not in catalog):
    sys.exit("用法：bash scripts/select-vr-arm-style.sh R00|R01|...|R19|--list|--current")
if not (web / "out/index.html").is_file() or not path.is_file():
    sys.exit("未发现新版 WebXR 构建产物。请先在 MRS_VR/webxr 执行 npm run build。")
if args == ["--current"]:
    print(path.read_text().strip())
    sys.exit(0)
profile = args[0]
# The built static file is deliberately separate from calibration and ALIGN.
# Atomic replacement avoids partially written JSON during Quest polling.
with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                 prefix=".arm-render-style-", delete=False) as f:
    tmp = Path(f.name)
    json.dump({"version": 1, "profile": profile}, f, ensure_ascii=False)
    f.write("\n")
try:
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)
finally:
    tmp.unlink(missing_ok=True)
print(f'{profile}: {catalog[profile]["name"]}')
print("渲染配置已更新，进入沉浸模式的页面将自动读取（约1–2秒）。无需重启服务或重新构建。")
PY
