# camera-simulator-mcp release evidence

The software verification and intended-host gates passed for the revisions and host versions recorded here. Release is on hold pending physical bench evidence and the bench-labeled blinded benchmark. [Acceptance matrix](#acceptance-matrix) · [Open bench and benchmark gates](#set-4-bench-evidence-and-agent-value)

## Gate A · Contract freeze

The Sol lead and Agent A approved the shared interfaces, capability table, stub, and fixtures. An independent GPT-6.3 Astra high review approved the revised contract before the Phase 1 worktrees were created. The reviewed baseline is Git commit `15cd5c0`.

| Challenge | Expected | Initial finding | Fix and independent retest |
| --- | --- | --- | --- |
| C lens on CS camera, measured reference with 5 mm ring, candidate with 6 mm ring | Keep the measured mount facts. Check an explicit +1 mm axial change against the equivalent registration delta and reject +2 mm. | Blocking. The schema could not carry the measured reference mount with the explicit axial change. | `reference.mount` now works with either spacing strategy. Astra independently verified that both values remain representable for semantic validation and that a 5→5 mm replay is expressible. Runtime conflict and replay tests belong to Set 1. |
| Feature witness over a bounded range | A counterexample identifies its metric, has an outward enclosure, and includes two times for smear. It rules out a guarantee without claiming universal failure. | Blocking. The response admitted unenclosed samples, one-time smear witnesses and ambiguous coverage units. | Metric-specific evidence and paired smear times are enforced. Astra retested sample-only pass and fail rejection and validated an enclosed counterexample on an indeterminate result. |
| Runtime work ceilings | Domain calls must account for work across queries. Exhaustion leaves unresolved decisions indeterminate. | Blocking. The typed contract did not share bound allocations and consumption. | The domain query and result now carry work allocations and usage. Astra verified the stub respected the caps across 18 budget combinations. Production resource behavior remains a Set 2 and Set 3 check. |
| Missing pivot, stale calibration, and unknown circle | Reject undefined lens tilt pivot. Preserve independent nominal diagnostics when calibration or circle evidence is unavailable. | The cases were expressible and the decisions documented. | Astra confirmed missing-pivot rejection and valid partial request shapes. The stale and unknown paths require production retests. |
| Parity and image metadata | Detect bad certified bounds, invalid witness timing and incorrect native-pixel alignment. Return execution metadata for the image kind. | Parity and metadata checks needed additional negative cases. | The revised checks caught all three deliberately faulty adapters. Astra validated returned PNG metadata and active-frame mapping roundtrips at exposure start and end. |

Reproduce the approved baseline using `python -m unittest discover -v` with `jsonschema` installed. All 11 tests passed. The analytical parity fixture uses a telecentric adapter. Production parity and the runtime versions of the cases above have separate gates.

## Acceptance matrix

| Spec acceptance | Required evidence | Status |
| --- | --- | --- |
| 1. Geometry and registration | Set 1 independent review plus production parity | Independent Set 1 passed geometry `1030d8e`. All 30 tests passed with warnings as errors. Geometry is merged. |
| 2. Distortion, visibility and motion | Sets 2 and 3, including interior and temporal clipping, extrema, and preview alignment | Set 2 passed at metrics `d81a7e4`. Production fixture commit `5461bf5` retained the clipping and parity regressions. Set 3 passed at renderer `cae357f` with integration `734fbff`. |
| 3. Validity and repeatability | Sets 2 and 3 plus intended-host verification | Passed. The integrated suite passed 83 tests with warnings treated as errors at the initial gate. Systematic MCP verification below expanded the suite to 85 tests. Live Codex Desktop and Claude Code delivered identical structured results and a pixel-exact native crop. |
| 4. Bench validity | Signed tolerance and proxy preregistration, measured envelope, independent bench sign-off | [Draft protocol](validation-protocol.md). Bench owner, physical rig and applicable tolerance values are pending. |
| 5. Agent value | Locked blinded cases, matched benchmark runs, independent scoring and Set 4 | Pending. Neither arm has run. |

## Systematic MCP feature verification · Pass

The [feature matrix](../tests/test_mcp_acceptance.py) exercised 41 analytical scenarios through the installed `camera-simulator-mcp` launcher on each MCP protocol revision (2025-11-25 initialize and 2026-07-28 discover). Both runs discovered exactly one tool and verified the advertised request and response schemas. Each call checked independently expected fields, the v1.0 response schema, the success or error flag, and exact agreement with the direct API for structured content and PNG bytes. The rendered crop was compared with its parent image pixel for pixel.

The same 41 scenarios passed through the native MCP tool in a live Codex Desktop chat, with 34 successful result envelopes, seven expected error envelopes, and all nine returned PNGs matching the reference bytes. Claude Code previously passed the installed contract and image fixture and the plain-language two-lens comparison. The full automated suite passed **85 tests** with warnings treated as errors.

| Feature family | Verified behavior |
| --- | --- |
| Optical models and pose | Conventional measured effective stack, compatible calibrated and physical blur, reference-plane framing and rejection away from its stated plane, telecentric range boundaries, combined target tilt and lens tilt/shift, front-of-lens distance proxy, and best-focus geometry. |
| Mount, spacing, coverage, constraints | All C/CS pairings and registration signs, unchanged and removed measured-reference rings, conflicting explicit change rejection, separate known and unknown image-circle results, and exceeded or unknown required constraints. |
| Visibility, timing, and uncertainty | Inclusive exposure and sampling thresholds, zero time and zero velocity, global-shutter smear, whole-target grid scoring, Brown–Conrady clipping inside the segment and during the exposure, and proved or unresolved uncertainty cases. Existing regression tests also check that cropping soft regions cannot improve the whole-target focus score through the denominator. |
| Images and data-only | Built-in chart, uploaded PNG/JPEG, deterministic image bytes, native crop, focus overlay, image-free data-only responses, invalid-image rejection, and work and crop limits. |
| Failure and release boundaries | Stale calibration, invalid version or dimensions, unsupported modes, field-specific structured errors, unvalidated defocus decisions, and disabled centered prescription. Existing tests also cover duplicate JSON keys, nonfinite values, cumulative proof budgets, and concurrent distinct requests. |

Reproduce from the checkout with its installed executable. Omit `CAMERA_SIMULATOR_MCP_EXECUTABLE` to test the source entry point.

```sh
CAMERA_SIMULATOR_MCP_EXECUTABLE="$PWD/.venv/bin/camera-simulator-mcp" \
  .venv/bin/python -W error -m unittest discover -q
```

This closes verification of the shipped software behavior and its intended hosts. Bench validity, the defocus operating envelope, and Set 4 require independent physical evidence. The matched benchmark additionally requires the locked bench labels.

The centered prescription mode remains disabled while no practically obtainable and documented stack has qualified. Quantitative geometric defocus decisions remain disabled until bench evidence establishes the applicable envelope. The mandatory measured assembled-stack path is part of the geometry workstream.

## Set 1 · Optical invariants and wrong-reference failures

Independent Astra review held geometry `cf80773` despite 24 passing tests. The owner preserved the exact endpoints, certified only exactly admissible interior samples, and made unrepresentable derivatives unavailable. Astra retested geometry `1030d8e` and verified the edge margin was [0, 0], all challenged witnesses were on-segment and in-exposure, and genuine clips still produced −3.375 px witnesses. Projection at the near-singular fixture stayed finite. Measured spacing and stale/replaced calibration, shifted-circle uncertainty, tilt/shift, focus, telecentric limits, camera-axis field of view, and strict JSON serialization passed independent checks.

| Fixture | Expected | Observed on held revision | Decision impact |
| --- | --- | --- | --- |
| Calibrated Brown–Conrady with `k1=1`, `fx=128`, `cx=115.5`, `cy=140`. Feature (−0.29, 0) to (0.25, 0), static exposure. | The declared endpoint projects onto the inclusive crop edge at 149.5 px. There is no certified clipping witness. | High. Endpoint reconstruction produced x=0.25000000000000006 and admitted a −8.44×10⁻¹⁵ px witness beyond the segment. A diagonal fixture also produced an off-segment interior witness. | Can reject a feasible assembly. Owner to preserve exact endpoints and certify only admissible interior points. |
| Undistorted calibrated projection, target Z=1e−305 mm and Y rotation 0.4 rad, chart center | Keep finite projection where available and mark overflowed derivatives unavailable, or return a field-specific error. | Medium. Jacobian overflow raised a warning as an exception with `-W error`. | Can lose unrelated outputs. Owner to handle overflow explicitly. |

## Set 2 · False passes and uncertainty

An independent Astra review held the initial metrics branch `96aa9d1`. Each case starts with `tests/fixtures/telecentric_affine.json` and zero exposure duration. The owner added regressions and Astra independently confirmed all four fixes at `d81a7e4`. The metrics branch passed 31 tests. The scratch composition with geometry `cf80773` passed 47 tests. Brown–Conrady static and temporal features had margins +3.25, −3.375 and +3.75 px at start, middle and end positions. The midpoint established clipping at fixed settings. Rotation uncertainty yielded an indeterminate result and preserved a counterexample. All 16 numeric grid points agreed with the stub.

| Fixture change | Expected | Observed on held revision | Owner fix |
| --- | --- | --- | --- |
| Require a travel constraint and omit its ID from geometry's returned evaluations | Indeterminate assembly unless another condition independently proves failure | High. Assembly passed with missing constraint. | Missing or inconsistent required constraint records now yield unknown. |
| Bound camera-relative chart X offset to [0, 1] or [−1, 0] | Nominal grid visibility can be reported as a diagnostic. The allowed range crosses the frame boundary. | High. Nominal grid cells reported conservative pass or fail. A nominal image-circle result had the same risk under diameter uncertainty. | Withhold proof on nominal grid and circle evaluations under uncertainty. |
| Set whole-target minimum visible fraction to 0.4 with assumed fixture inputs | The supported lower area bound can establish pass and must disclose its dependencies. | Medium. The lower bound 0.46875 passed without provenance or assumptions. | Area certificate includes visibility input dependencies. |
| Require circle geometry and request a focus tolerance with no circle and a telecentric lens | List which coverage limits were actually evaluated. | Medium. The grid listed both unavailable limits. | Omit unavailable limits from the evaluated set. |

## Set 3 · Output integrity and resource limits

Astra independently tested a scratch composition with metrics `d81a7e4`, renderer `fd6e21b`, integration `734fbff`, and geometry initially at `cf80773`. It held the candidate for the output issues below. On final retest, all 82 tests passed with warnings treated as errors on the composition with geometry `1030d8e`, metrics `5461bf5`, renderer `cae357f` and integration `734fbff`. Twelve interleaved calls on each SDK 2.4.0 protocol revision (2025-11-25 initialize and 2026-07-28 discover) matched the direct structured results and image bytes. All 1,000 Brown–Conrady crop pixels and nine directional scale values matched independent equations. Native crops, half-pixel boundaries, motion integration, resource limits, and data-only parity passed. The schema root was made explicitly an object for legacy MCP compatibility. Both response branches already required objects.

| Fixture | Expected | Observed on held revision | Fix or retest |
| --- | --- | --- | --- |
| Physical lens at zero axial change, centered and shifted | Finite JSON number for applied axial change | Blocking. `Decimal('0')` escaped into the structured result. | Geometry `1030d8e` converts the diagnostic to float. Independently verified in direct calls and stdio on both protocols. |
| Shift [0.032, −0.024] mm, active origin [86, 85], Z=156.25 and 170 mm, 1 px tolerance | A neutral focus overlay glyph at each unvalidated sample | High. Preview showed a pass or fail although quantitative focus was outside the verified envelope. | Verified neutral glyph at both observed positions on `cae357f`. |
| Image-circle diameter 0.030 versus 0.100 mm, `/image_circle` the sole assumption | The affected PNG metadata discloses circle provenance and assumptions. | Medium. All PNGs changed and omitted the dependency. | Verified all affected PNG artifacts cite the assumed image circle and the circle masks 26 versus zero active pixels. |
| An 8×8 gray PNG with truncated terminal CRC or a corrupt terminal CRC byte | Field-specific invalid image error. | Medium. Both inputs decoded. | Verified rejection of both cases and PNG trailing bytes in image mode, with unchanged data-only decisions. |
| Finite pixel pitch of 1e308 mm | Unrepresentable peripheral inverse and field of view return unavailable. Representable central projection remains usable. | Low. Inverse divide emitted an overflow warning. | Geometry `c7efeb3` handles the inverse explicitly. Independent retest passed with warnings as errors, verified strict JSON and data-only parity, and isolated the expected central pixel in a shifted raster. |

## Intended MCP hosts · Gate passed

Tested simulator revision `24841da` on macOS 27.0.1 (26A434), with Python 3.13.13 and MCP SDK 2.4.0. Both hosts used a temporary local stdio registration of `python -m camera_simulator_mcp.server` with the simulator checkout on `PYTHONPATH`.

| Intended host | Verified | Result |
| --- | --- | --- |
| Codex Desktop 26.1215.61830 and 26.1218.42203, bundled app servers 0.179.0 and 0.180.0-alpha.5 | Bundled app-server tests verified discovery, schema-valid v1.0 structured content, render-mode parity, repeatability, changed target distance, and a field-specific invalid-pitch error. The live Desktop chat then invoked the registered native MCP tool for both fixture calls. Its tool activity contained the structured responses and displayed both PNGs from the image call. | **Pass.** The live structured values and PNG bytes matched the independent app-server fixture results exactly. The data-only call contained zero image blocks. |
| Claude Code 2.1.355, terminal host | **Pass.** The signed-in session discovered `mcp__camera_simulator__simulate_assembly` and made both fixture calls with the exact arguments. Its native tool transcript contained schema-valid v1.0 JSON and no images on the data-only call. The image call contained two native PNG blocks and JSON. Both JSON values matched the respective Codex app-server values exactly, and both PNGs matched the reference bytes and native crop pixels. | Complete for the tested terminal session. |

The Codex app-server check used `initialize`, an ephemeral `thread/start`, `mcpServerStatus/list`, and `mcpServer/tool/call`. It used the request in [telecentric_affine.json](../tests/fixtures/telecentric_affine.json), once with `render.mode=data_only` and once with the [README image options](../README.md#render-the-active-frame-and-a-native-crop). The 5 × 6 px frame had full-sensor origin (2, 1). The 3 × 2 px crop had full-sensor origin (3, 3) and equaled preview rectangle `(1, 2, 4, 4)` pixel for pixel. The returned PNGs had SHA-256 digests `0f03d3502b71df423a324f08bebf288ffc4b7b314ffae6930b0e03431b937373` for the frame and `fa7b86b824fafd60b0bbbae3334a5d20676fc294a4eb98205d60239dc5fbedec` for the crop.

Claude Code was exercised after sign-in using `claude --print --strict-mcp-config --mcp-config <session-config> --no-session-persistence --output-format stream-json --verbose`, with only the simulator MCP tool allowed. The transcript exposed the data-only result as JSON text. For the image call it exposed two inline image blocks and a JSON text block. Checks used the host's raw tool results, including the decoded image blocks.

The first live Desktop attempt never reached the tool. Desktop's startup logs showed that the Arguments field saved `-m camera_simulator_mcp.server` as one argument. Python tried to import a module whose name began with a space and exited before MCP initialization. The shared Codex registration now points to the installed `.venv/bin/camera-simulator-mcp` executable with zero arguments and no environment override. Both fixture calls subsequently succeeded in a live Codex Desktop chat. The image call's native MCP blocks were displayed in its tool activity and independently decoded. Their sizes, origins, crop pixel equality, and SHA-256 digests matched the recorded app-server results above. The earlier Settings screenshot showed the failed startup and preceded a successful live call. The current Settings badge was outside this check.

### Plain-language follow-up

A later Desktop arena comparison reached the tool but produced invalid requests. The assistant omitted configuration IDs and guessed tags for the optics, target appearance, and render mode. The server now advertises request-construction instructions, including how to label configurations, supply nominal optical applicability, record assumptions, and express the front-of-lens approximation. Validation errors list the allowed choices for incorrect mode, kind, and enum values. The wire schema and numerical engine retain their existing behavior.

In a plain-language Claude Code retest with only the simulator tool enabled, a 16 mm versus 25 mm comparison produced two successful calls without an intermediate validation error. Both used the user-approved 250 mm front-of-lens approximation with the correct explicit proxy. The simulator returned fields of view of 103.33 × 77.50 mm and 63.59 × 47.69 mm respectively. Nominal frame margins were positive for the 16 mm lens and negative for the 25 mm lens on the 80 × 60 mm arena. The overall decisions remained indeterminate. The updated wheel passed the existing Codex app-server fixture test, and all 84 tests passed with warnings as errors. This follow-up used an analytical case outside the blinded release benchmark.

## Set 4 · Bench evidence and agent value

An independent Astra readiness review held preregistration until the physical rig and error references are known. The owner revised the [protocol](validation-protocol.md) to separate numerical agreement from conservative decision clearance, qualify the focus measurement independently on held-out settings, and freeze a reproducible scoring and labels procedure before either arm. Bench ownership, real inputs and limits, signed tolerances and qualification, sealed labels, matched arms and Set 4 sign-off remain open. No acceptance capture or benchmark arm has run.

The [approved release spec](https://chatgpt.com/space/page_1e5cc0738334819184b00cd1a8bbbb32) requires physical measurement evidence for the operating envelope and bench-derived labels for the matched benchmark. Use qualified, independently recorded captures that meet the frozen protocol where available. Otherwise, acquire new captures after preregistration. If evidence supports only focus ordering, quantitative threshold decisions remain disabled for those configurations.
