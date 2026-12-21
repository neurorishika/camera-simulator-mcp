# Camera simulator MCP

`camera-simulator-mcp` evaluates framing, sampling, and geometric blur for one machine-vision assembly. It exposes a stateless `simulate_assembly` MCP tool over local stdio and returns structured measurements with optional monochrome PNG previews.

## Install and run

Use Python 3.12 or newer. From the checkout, install in a virtual environment.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/camera-simulator-mcp
```

Point your MCP host's local stdio command at the absolute path to the installed `camera-simulator-mcp` executable. The process waits for MCP messages on stdin. The [request](schemas/v1/request.schema.json), [response](schemas/v1/response.schema.json), and [contract](docs/contract.md) describe the tool arguments, coordinate frames, supported modes, and decision rules. For a complete analytical request, see the `request` field in the [telecentric fixture](tests/fixtures/telecentric_affine.json).

For numerical comparisons without MCP, use the Python entry point.

```python
import json
from pathlib import Path

from camera_simulator_mcp import simulate_assembly

case = json.loads(Path("tests/fixtures/telecentric_affine.json").read_text())
run = simulate_assembly(case["request"])
print(json.dumps(run.structured, indent=2))
```

Use `{"mode":"data_only"}` for the `render` field when you need only measurements.

## Render the active frame and a native crop

This example uses the moving telecentric fixture above. Its active frame is 5 × 6 px with origin (2, 1) in full-sensor pixels. The native crop starts at active pixel (1, 2), so its full-sensor origin is (3, 3). It yields a 3 × 2 px crop of the same exposure.

```python
import json
from pathlib import Path

from camera_simulator_mcp import simulate_assembly

request = json.loads(Path("tests/fixtures/telecentric_affine.json").read_text())["request"]
request["render"] = {
    "mode": "images",
    "max_motion_samples": 4,
    "native_crop": {"origin_px": [1, 2], "size_px": [3, 2]},
    "focus_overlay": False,
}
run = simulate_assembly(request)
assert run.structured["status"] == "ok", run.structured
for image in run.images:
    Path(f"{image.content_id}.png").write_bytes(image.png)
```

The MCP tool takes the same request object as its arguments. Its PNG blocks follow preview, native crop, then focus overlay order, omitting unavailable images. Preview and crop integrate the exposure. An overlay uses the numeric grid at exposure start.

## Coordinates

```mermaid
flowchart LR
    S["Physical sensor center<br/>Camera origin, Z = 0"] -->|"+Z toward scene"| L["Effective lens pivot"]
    L --> T["Target center<br/>Local +u right, +v down"]
```

Looking toward the scene, camera +X points right and +Y points down. Distances use mm, times use seconds, and angles use radians. For a physical ray intercept (X, Y) on the sensor, the upright full-sensor image coordinates are `U = (W − 1)/2 − X/p` and `V = (H − 1)/2 − Y/p`, where W and H are full-sensor dimensions and p is the pixel pitch. The first upright pixel center is (0, 0). Subtract the active crop origin to obtain active-frame coordinates. Lens tilt rotates about the effective pivot before applying lateral shift in camera X and Y.

## Limits and validation

| Operation | Limit per call |
| --- | --- |
| JSON input and numeric sensor | 12 MiB JSON, 20,000 px per sensor axis |
| Target image | PNG or JPEG, 8 MiB after base64 decoding, 8,192 px per axis, 16,777,216 decoded pixels |
| Preview | 4,194,304 active pixels, 32 motion samples, 33,554,432 pixel-time evaluations |
| Numeric work | 64 features, 64 constraints, 128 × 128 focus grid, 16 uncertain parameters, 512 diagnostic samples and 4,096 bound operations |

Reference-plane framing applies at the declared plane and setting. Calibrated projection requires applicable calibration evidence and a unique inverse for rendering. Proofs are available only for supported continuous domains. Samples alone leave a threshold indeterminate. See the [contract's capability table and decision rules](docs/contract.md#mode-capabilities).

The centered prescription mode is disabled pending a documented, obtainable stack and bench evidence. Quantitative defocus threshold decisions remain disabled pending verified ranges and errors for the relevant assembly, pose, aperture, and magnification. The [validation protocol](docs/validation-protocol.md) defines the bench, matched benchmark, and release evidence still required.

Run the checkout tests with `python -m unittest discover -v` after installation.
