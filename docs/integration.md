# Integration and maintenance

camera-simulator-mcp exposes the same calculation through the Python API and the local MCP server. Both entry points validate the v1 request and return the same structured result for the same arguments. [Request schema](../schemas/v1/request.schema.json) · [Response schema](../schemas/v1/response.schema.json)

## Local MCP

Register the absolute path to the installed `camera-simulator-mcp` executable as a stdio server with an empty argument list. The server advertises one tool, `simulate_assembly`. Pass the request object directly as the tool's arguments.

For Codex, add this table to the applicable `config.toml`. Replace the example path with the installed executable.

```toml
[mcp_servers.camera-simulator-mcp]
command = "/absolute/path/to/camera-simulator-mcp/.venv/bin/camera-simulator-mcp"
```

For Claude Code, the equivalent local stdio registration from the repository root is:

```sh
claude mcp add --transport stdio camera-simulator-mcp -- "$PWD/.venv/bin/camera-simulator-mcp"
```

[Codex MCP configuration](https://developers.openai.com/codex/mcp) · [Claude Code MCP configuration](https://code.claude.com/docs/en/mcp)

If the server fails to start, verify that the host saved the executable as its command and that the environment still exists at that path. If you launch via the Python interpreter, pass `-m` and `camera_simulator_mcp.server` as separate arguments. Keep diagnostics on stderr so stdout stays available for the protocol.

??? info "Under the hood"

    MCP returns a JSON text block and structured content. The error flag is set when `status` is `error`. When requested and available, PNG image blocks follow the text block in active-frame, native-crop, and focus-overlay order. Match them to the available entries in `result.render` in that order. The overlay uses the numeric grid at exposure start.

## Python API

`simulate_assembly(payload)` accepts a mapping, JSON string, or UTF-8 JSON bytes and returns a `SimulationResult`. Its `structured` dictionary is the v1 response. Its `images` tuple contains zero or more `SimulationImage` objects with a `content_id` and raw PNG `png` bytes. Expected request, geometry, and image validation errors are reported in `structured["errors"]`.

```python
from pathlib import Path

from camera_simulator_mcp import simulate_assembly

run = simulate_assembly(Path("request.json").read_bytes())
if run.structured["status"] == "error":
    for issue in run.structured["errors"]:
        print(issue["path"], issue["code"], issue["message"])
```

Here `request.json` is a standalone request object. To exercise both branches of the API with a checkout fixture, start with the [quickstart](quickstart.md).

## How a call runs

```text
Python request or local stdio tool arguments
  -> request schema and semantic validation
  -> geometry, mount registration, and model applicability
  -> feature, constraint, coverage, and proof evaluation
  -> optional chart decode, inverse mapping, and PNG rendering
  -> response schema validation and ordered results
```

| Module | Responsibility |
| --- | --- |
| `server.py` | Tool discovery, bounded stdio input, and MCP result packaging |
| `simulation.py` | Direct entry point, pipeline orchestration, and response checks |
| `validation.py` | Schema loading, JSON input limits, and semantic validation |
| `geometry.py` and `geometry_*.py` | Geometry preparation, projection, inverse mapping, mount and spacing calculations, and domain queries |
| `metrics.py` and `metrics_*.py` | Feature and whole-target metrics, shared proof budgets, and decision aggregation |
| `rendering.py` and `image_input.py` | Image decode, exposure integration, native crop, and focus overlay |

One call holds a single declared assembly. The numeric path runs before rendering. Data-only mode skips image decoding and PNG generation. Rendering metadata and image bytes belong to the current call.

## Verify a change

After installing from the checkout, run the suite with warnings treated as errors. The second invocation exercises the installed executable instead of the source entry point in the MCP feature matrix. Reinstall after changing runtime code if the installation is non-editable.

```sh
.venv/bin/python -W error -m unittest discover -q
CAMERA_SIMULATOR_MCP_EXECUTABLE="$PWD/.venv/bin/camera-simulator-mcp" \
  .venv/bin/python -W error -m unittest tests.test_mcp_acceptance -v
```

The [MCP feature matrix](../tests/test_mcp_acceptance.py) exercises both supported wire revisions and checks direct API parity. Use the [validation protocol](validation-protocol.md#intended-mcp-host-verification) for checks in a live host and the [release evidence](release-evidence.md) to record which revisions were verified.

## Build these docs

The MkDocs site uses the repository Markdown, schemas, and fixture directly. To build it, create a separate environment from the repository root.

```sh
python3 -m venv .venv-docs
.venv-docs/bin/python -m pip install -r requirements-docs.txt
.venv-docs/bin/mkdocs build --strict
.venv-docs/bin/mkdocs serve --watch README.md --watch schemas --watch tests
```

The build writes to `site/`. The preview binds to `http://127.0.0.1:8000/` by default. Before changing a documented result, rerun its fixture or example and check the relevant schema and release gate.

## Publish the docs

The camera-simulator-mcp documentation workflow runs `mkdocs build --strict` on every pull request. A successful build from `main` uploads `site/` and deploys it to the `github-pages` environment. You can also run the workflow manually from `main`.

For the initial repository setup, select **GitHub Actions** under **Settings → Pages → Build and deployment → Source**. The deployment job reports the published URL in GitHub Actions. [Configure a GitHub Pages publishing source](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)
