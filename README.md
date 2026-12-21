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

Use `{"mode":"data_only"}` for the `render` field when you need only measurements. Selecting images adds native-aligned PNG content in the order preview, native crop, focus overlay, omitting unavailable images. Pass or fail requires a conservative bound. Numeric samples are identified separately from proofs.

## Validation status

The centered prescription mode is disabled pending a documented, obtainable stack and bench evidence. Quantitative defocus threshold decisions remain disabled pending a verified bench envelope. Unvalidated geometric estimates can still aid bench planning. See the [bench and benchmark protocol](docs/validation-protocol.md) for release evidence requirements.

Run the checkout tests with `python -m unittest discover -v` after installation.
