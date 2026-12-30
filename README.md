# camera-simulator-mcp

camera-simulator-mcp simulates how a camera, lens, and target fit together before you set up the rig. Evaluate field of view, frame clearance, directional sampling, geometric defocus estimates, and motion smear from one declared assembly. Run the same calculation from Python or through the local Model Context Protocol (MCP) tool `simulate_assembly`.

Choose one candidate per call. Use the numerical output to compare settings or request monochrome PNGs to inspect framing and native-pixel alignment.

## Start here

- **Run a first simulation.** Install from the checkout and verify a hardware-free example with an expected field of view and a pixel-exact crop. [Quickstart](docs/quickstart.md)
- **Evaluate a real assembly.** Select an optical model, record distances and provenance, and interpret the decision states. [Evaluate an assembly](docs/evaluate-assembly.md)
- **Integrate or maintain camera-simulator-mcp.** Find the Python and MCP interfaces, v1 schemas, coordinate conventions, and test commands. [Integration and maintenance](docs/integration.md) · [Technical contract](docs/contract.md)
- **Validate a rig.** Prepare a bench session, qualify the focus proxy, and check what evidence is still due for release. [Lab checklist](docs/lab-checklist.md) · [Validation protocol](docs/validation-protocol.md) · [Release evidence](docs/release-evidence.md)

## Scope and release status

camera-simulator-mcp supports conventional effective-lens geometry, applicable calibrated projection, reference-plane framing, and ideal telecentric geometry. The available measurements depend on the model and evidence supplied. Centered prescription and quantitative defocus threshold decisions are disabled. Analytical software verification and the recorded intended-host checks passed. Physical bench qualification and the blinded benchmark remain release gates. [Model capabilities](docs/contract.md#mode-capabilities) · [Acceptance matrix](docs/release-evidence.md#acceptance-matrix)

## Quick commands

Run from the repository root with Python 3.12 or newer.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/python -W error -m unittest discover -q
```

For MCP, register the absolute path to `.venv/bin/camera-simulator-mcp` as the local stdio command. For Python, follow the [first simulation](docs/quickstart.md#run-a-simulation-in-python).

To browse the searchable documentation locally, follow [Build these docs](docs/integration.md#build-these-docs).

## Render the active frame and a native crop

The [quickstart rendering example](docs/quickstart.md#render-the-active-frame-and-a-native-crop) generates a 5 × 6 px active frame and a 3 × 2 px crop from the same exposure.
