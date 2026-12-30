# Quickstart

Run camera-simulator-mcp on a synthetic telecentric camera assembly. You can check the field of view and crop alignment without camera hardware, calibration files, or an MCP host.

## Install

From the repository root, use Python 3.12 or newer. These commands use POSIX shell paths.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
```

## Run a simulation in Python

The fixture contains a `request` object and analytical test data. Pass only the `request` object to camera-simulator-mcp. Run this snippet from the repository root with `.venv/bin/python`.

```python
import json
from pathlib import Path

from camera_simulator_mcp import simulate_assembly

case = json.loads(Path("tests/fixtures/telecentric_affine.json").read_text(encoding="utf-8"))
request = case["request"]
request["render"] = {"mode": "data_only"}

run = simulate_assembly(request)
assert run.structured["status"] == "ok", run.structured
result = run.structured["result"]
print("Field of view (mm)", result["field_of_view_at_target_plane_mm"]["value"])
print("Assembly decision", result["assembly_decision"]["state"])
assert not run.images
```

```text
Field of view (mm) [2.5, 3.0]
Assembly decision fail
```

The call succeeded. The fixture's `moving-clipped` feature violates its visibility requirement during the exposure, so the overall assembly decision is `fail`. [Decision guide](evaluate-assembly.md#read-the-result) · [Telecentric fixture](../tests/fixtures/telecentric_affine.json)

## Render the active frame and a native crop

Continue in the same Python session. The fixture's active frame starts at full-sensor pixel `[2, 1]`. The crop starts at active-frame pixel `[1, 2]`, so its full-sensor origin is `[3, 3]`.

```python
request["render"] = {
    "mode": "images",
    "max_motion_samples": 4,
    "native_crop": {"origin_px": [1, 2], "size_px": [3, 2]},
    "focus_overlay": False,
}
rendered = simulate_assembly(request)
assert rendered.structured["status"] == "ok", rendered.structured
for image in rendered.images:
    Path(f"{image.content_id}.png").write_bytes(image.png)
```

Expect `active_frame.png` at 5 × 6 px and `native_crop.png` at 3 × 2 px. The crop corresponds to the half-open rectangle `(1, 2, 4, 4)` in the preview. Both PNGs preserve native pixel alignment and integrate motion over the same exposure.

## Run the same request over MCP

1. Register the absolute path to the installed executable as a local stdio server. Leave its argument list empty. To print the path from the checkout, run `printf '%s\n' "$PWD/.venv/bin/camera-simulator-mcp"`.
2. Reload the MCP configuration in your host and confirm that it discovers `simulate_assembly`.
3. Pass the fixture's `request` object as the tool arguments. Set `render` to `{"mode":"data_only"}` for the numerical example or use the image options above.
4. Check the structured response for `schema_version: "1.0"` and the expected field of view. In image mode, inspect the response for two PNG blocks in active-frame then crop order.

The executable is a stdio server. When launched by itself, it waits for an MCP client on standard input. For configuration examples and startup diagnosis, see [Integration and maintenance](integration.md#local-mcp).
