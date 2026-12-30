# Evaluate an assembly

Use one call per camera, lens, spacing, focus, and alignment setting. Hold the relevant inputs fixed when comparing candidates and record each change in the request.

!!! tip "In plain words"

    Start with what you measured. A field of view measured on a parallel chart describes that exact setting and plane. To move the chart, change focus, or add a spacer, choose a model with evidence that covers the new geometry.

## Choose the optical model

| What you have | Request mode | What you can evaluate |
| --- | --- | --- |
| Focal length, focus or principal-plane spacing, and an applicable optical anchor | `conventional_physical` | Single-effective-lens framing and sampling, pose, and geometric blur estimates when aperture and geometry permit |
| Intrinsics in full-sensor pixels and an applicable camera-to-calibration transform | `calibrated` | Projection with optional Brown–Conrady distortion, directional sampling, and rendering where the inverse is unique |
| Full-sensor field of view or magnification measured at the declared plane | `reference_plane` | Framing and in-plane sampling at that parallel plane |
| Magnification and declared working range | `telecentric` | Ideal orthographic framing, sampling, and working-range coverage |
| A centered element prescription | `centered_prescription` | Disabled pending qualification of a documented, obtainable stack |

The [capability table](contract.md#mode-capabilities) gives the prerequisites for field of view, inversion, blur, and continuous-domain proof.

## Prepare the request

1. Record the full sensor size and pixel pitch. For a camera ROI, give its origin and size in full-sensor pixels. Keep calibration intrinsics in the full-sensor frame.
2. Measure chart dimensions, placement, and rotation. Positions use the physical sensor center as the camera origin. Feature endpoints are in millimetres in the chart's own centered coordinate frame. Convert lengths, times, and angles to mm, s, and rad.
3. Record focus and target distance with their actual datums. The focus setting belongs to the lens and reference assembly. If you explicitly approve using a front-of-lens measurement as a principal-plane proxy, use `front_lens_proxy` and record it as assumed. Apply it to each distance it actually describes.
4. Label the optical train, focus, spacing, alignment, and full-sensor configuration. Reuse all five identifiers for an unchanged candidate and reference. Give a changed setting its own identifier and supply applicable optical or calibration evidence. State a spacer change once using the matching spacing strategy.
5. Record provenance by JSON Pointer for each decision-critical group. Supply its source, applicable configuration, and kind (`measured`, `published`, or `assumed`). Include `/exposure` for a static request and `/coverage` for a default grid. Use closed bounds on supported numeric leaves to include them in the uncertainty box. Assumptions outside those bounds remain outside the guaranteed scope.
6. Set exposure duration and chart-local velocity. State each required feature, threshold, physical constraint, and coverage condition. For troubleshooting, start with `render.mode` set to `data_only` and request images once the geometry is usable.

??? info "Under the hood"

    The camera's +X points right, +Y down, and +Z toward the scene. The upright full-sensor image counts pixel centers from the top left. A physical sensor intercept is inverted about the sensor center to obtain upright pixels. Subtract the active crop origin for the active-frame position. Crop sizes and origins use whole pixels. [Coordinate math and distance references](contract.md#coordinates-references-and-units)

See the [request schema](../schemas/v1/request.schema.json) for exact field names and the [spacing rules](contract.md#input-identity-validation-and-spacing) for reference mount data, fixed quantities, and configuration checks.

## Read the result

Start with the top-level `status`. An `error` response lists field paths, codes, and messages. An `ok` response contains a result and can include unavailable metrics. Use each metric's reason, provenance, and evidence together with `decision_scope` when comparing candidates.

| Decision | How to use it |
| --- | --- |
| `pass` | Required conditions are proved across the declared scope. Review which assumptions and intervals that scope covers. |
| `fail` | The declared scope is proved infeasible for the required conditions. For a single fixed configuration, one certified violation is enough. |
| `indeterminate` | The inquiry is supported but proof is incomplete. Check evidence, uncertainty, and work-limit reasons before acting. |
| `unavailable` | The metric or decision has no result for this request. Check whether it was requested, supported, or gated. |

Frame margins and the whole-target grid describe the start of exposure. Named feature decisions consider the full segment over the exposure. Grid samples are diagnostics unless a continuous area enclosure supports the threshold. A failing witness inside an uncertainty box rules out guaranteed pass. Infeasibility across the box needs additional evidence. [Decision rules](contract.md#decisions-and-reporting)

!!! warning "Geometric blur estimates"

    Quantitative defocus threshold decisions are disabled pending bench qualification. Treat geometric blur output as a diagnostic. Use the [validation protocol](validation-protocol.md#focus-measurement-and-proxy-qualification) to qualify the proxy for your rig.

## Resolve common issues

| Symptom | Check |
| --- | --- |
| Geometry is unavailable after changing a spacer or lens pose | Check `configuration_mismatch` and other reason codes. Supply an optical anchor or calibration that applies at the actual setting and check the declared spacing reference. |
| Thread compatibility is known but image-circle coverage is unknown | Supply applicable disk center, plane, and mapping evidence. Mount registration and optical coverage are independent measurements. |
| A feature fails while the grid looks clear | Inspect its signed margins and time or location evidence. A grid at exposure start can miss clipping along a segment or later in the exposure. |
| A preview is missing with `status: "ok"` | Check the relevant artifact under `result.render` for its reason. Confirm image mode, inverse mapping support, and render limits. |
| An uploaded chart fails in image mode | Supply raw base64 for a supported PNG or JPEG within the decoded limits. Encoded raster order determines orientation. |

[Rendering and work limits](contract.md#rendering-and-work-limits)
