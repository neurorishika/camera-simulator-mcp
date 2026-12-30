# camera-simulator-mcp lab checklist

Use this sheet to plan and record acceptance captures. **Scout the rig first. Start acceptance capture after the bench owner and independent reviewer have signed the rig-specific protocol.** The [validation protocol](validation-protocol.md) governs tolerances, qualification, and scoring.

**Session date and time zone** ____________________  **Rig ID** ____________________

**Bench owner** ____________________  **Independent reviewer** ____________________

**Independent scorer** ____________________  **Protocol revision and sign-off location** ____________________

## 1. Set up and preregister

- [ ] Fix the camera and illumination. Use a known flat, high-contrast chart with measured dimensions, distributed fiducials, and slanted edges near the landmarks. Mark the chart axes and name center, off-axis, and near-boundary landmarks and features.
- [ ] Record camera and lens models, serials and firmware where applicable, full sensor raster and pixel pitch, active crop origin and size, global-shutter mode, exposure, gain, aperture, and focus setting. Disable or record automatic controls, sharpening, and geometric correction. Check that native-resolution linear captures are unsaturated. Record dark-level correction or the acquisition pipeline used for the proxy.
- [ ] Record the mount, ring or spacer thickness, and any intermediate optics. Measure distance with its datum, target position and angle, lens shift axes and displacement, tilt angle, pivot, and transform order. Identify the reference assembly and the quantities that stay fixed. Record where any front-of-lens distance stands in for a principal-plane distance.
- [ ] Record instrument IDs, calibration references and resolution. Tag each decision-critical input as measured, published, or assumed, with its source, applicable configuration, and supported range or uncertainty. Use mm, s, rad, and native sensor px in analysis. Retain the original units in the acquisition log.
- [ ] Name the real rig decisions to test. For each required metric and landmark, freeze its unit, threshold and direction, spatial or temporal domain, allowable numerical disagreement, unresolved band, and measurement uncertainty. Include proxy and interpolation allowances where needed, accounting for each source once. Freeze any preference and tie rules.
- [ ] Freeze the condition list, repeat counts, quality and exclusion rules, return-to-setting checks, and intended pose, range, aperture, and speed limits. The draft starting point is **five frames per condition plus one return to each nominal setting** to check repositioning. Enter approved counts here ____________________.
- [ ] Assign disjoint capture IDs and settings for scouting, focus-proxy fitting, held-out proxy qualification, and blinded acceptance. Freeze the proxy and reference method in Section 3 before acquisition. Record the independent pre-capture approval ____________________.

## 2. Capture the image sets

Use a neutral capture ID for each setting. Log each frame range, reference configuration, actual settings, repeats, rejected frames, and deviations. Keep the original frames and link any derived images to their sources.

| Done | Capture block | Images to collect | Measurements and checks |
| --- | --- | --- | --- |
| [ ] | Centered reference | Parallel chart at **two focus settings**. At each, capture the best-focus reference and axial offsets on both sides of focus that span the decision limit and intended range. Capture repeats and return checks. | Record the focus setting, axial positions and datum, aperture, full-sensor fiducial positions, directional scale, and edge widths at center and off-axis landmarks. |
| [ ] | Known spacing change | Matched reference and candidate chart frames before and after installing or changing the measured spacer, with the camera pose and focus setting held fixed. Keep any separate best-focus sweep in its own capture block. | Record original and candidate installed thickness, gauge uncertainty, mount designations, and measured changes in framing and scale. Record best-focus shift if measured. Collect a fresh scale or calibration reference if the new configuration requires it. |
| [ ] | Angled chart and lens pose | Fixed-camera angled chart at the reference setting. Capture shift alone, tilt alone, and both together where supported. Include signed pose limits, near-crop landmarks, and near-focus landmarks in the approved range. | Record the chart pose, lens translation and rotation, pivot, transform order, and the smallest frame, sampling, and focus clearances along each required feature. |
| [ ] | Global-shutter motion | Static control at the matching pose. Capture motion on both sides of the smear threshold and retain short-exposure references or synchronized position samples covering the entire exposure. | Record actual trajectory, direction, signed speed, acceleration bounds, timing source, integration time and uncertainty. Measure worst projected displacement and check full-exposure visibility. Use the static control to separate defocus from smear. |
| [ ] | Measured assembled optics | Capture the assembled stack at its documented reference and candidate settings. Reuse the corresponding chart captures above when they cover the exact settings. | Record the actual stack and its measured effective scale or other applicable optical properties. Compare framing, local scale, and best-focus position where measured. |
| [ ] | Centered prescription, if eligible | Capture baseline and inserted-stack axial sweeps for a documented, obtainable centered stack. | Record element data, axial spacing, and stop identity and position where needed. Compare best-focus position and local scale. Record the disabled-mode reason if the stack cannot qualify. |
| [ ] | Blinded acceptance | Capture the reserved benchmark conditions from Section 4, including near-limit and infeasible choices. Use the frozen acquisition rules. | Record independent evidence for every required candidate constraint. Flag any missing coverage or insufficient measurement resolution in the restricted log. |

### Measurement log to copy for each setting

```text
Capture ID / configuration ID / reference ID:
Raw files and frame IDs / return-check IDs / date and time:
Fixed quantities / actual camera, chart, lens, spacer and exposure settings:
Source or instrument / calibration / datum / raw units:
Landmark or feature ID / evaluated segment, area or exposure interval:
Metric / measured value and units / uncertainty interval / method:
Threshold and direction / signed clearance interval / disposition and reason:
Control or reference capture IDs / rejected frames and deviations:
```

- [ ] Measure fiducial centers in full-sensor px and apply the recorded crop origin to derive active-frame coordinates. For visibility, record the minimum signed margin to the applicable sensor or supported coverage boundary. Check feature interiors and the full exposure where relevant. Mark unresolved intervals when the available observations cannot cover them.
- [ ] Measure directional sampling along the feature using nearby fiducials of known separation and record the lowest supported scale or pixel count. Measure visible area in physical chart coordinates. For both visible area and visible area within qualified focus, divide by the **entire physical target area**. Record focus among visible area as a separate diagnostic.
- [ ] Express clearance as limit minus measurement for an upper limit, or measurement minus limit for a lower limit. With approved margin `m`, qualify a threshold only when its full clearance interval is above `+m`. An interval entirely below `−m` establishes a violation. Contact with `[−m, +m]` or inadequate evidence is unresolved. Record agreement with simulator predictions separately.

## 3. Qualify the focus proxy

- [ ] Preregister the **10–90% edge-spread width in native px** or another approved proxy. Record the processing version, fit window, normalization, edge directions, baseline correction, aperture, residual limits, and rejection rules. Capture short static frames with stable illumination and an aperture-matched best-focus reference at each field position.
- [ ] Freeze an independent geometric-defocus reference, its measurement uncertainty and the modeled diameter convention. Options in the protocol include a calibrated axial sweep with independently measured pupil geometry or a characterized point target. For tilted or anisotropic footprints, use a qualified 2D point measurement or enough edge directions to identify the approved footprint model. An elliptical fit needs at least three independent directions and documented conditioning.
- [ ] Fit on the assigned fitting captures. Version and hash the mapping before opening the held-out qualification set. On that set, record residuals, repeatability, reference uncertainty, interpolation allowance, and the supported error bound and pose/aperture range.
- [ ] Apply only the frozen qualified mapping to the blinded acceptance captures. When the mapping or its error budget cannot support geometric diameter, record within-landmark focus ordering, ties, or unresolved results. Leave quantitative focus-tolerance decisions disabled in that envelope.

## 4. Prepare the blinded benchmark handoff

- [ ] Reserve **fixed-camera angled-target**, **near-limit or infeasible**, and **moving-target** cases. Include cases with a unique eligible choice, equivalent choices, no feasible choice, and unresolved evidence. The draft proposes **30 paired cases, 10 per family**. Record the signed case count and family allocation before either arm runs. Repeated frames belong to a case.
- [ ] Build the **public case bundle** with an opaque case ID, task and preference, candidate IDs and configurations, applicable input values and uncertainty, named landmarks and features, required thresholds and units, and any approved input fixtures stripped of outcome hints. Check filenames, metadata and prompt text for answer leaks.
- [ ] Give the **independent scorer** a restricted key keyed by opaque case ID. For each candidate, include capture and reference IDs, measured landmark values and uncertainty, signed clearance intervals, feature or exposure coverage evidence, required-constraint dispositions and reasons, eligible candidate IDs, preference or tie rule, and the expected answer. Include the source measurements and images under restricted custody.
- [ ] Freeze the **run manifest** with the dated lock and signatories, public and private bundle versions and digests, exact model and reasoning settings, camera-simulator-mcp revision and enabled capabilities, prompts, case order, output format, scoring code and test cases, run limits, retry rules and acceptance thresholds. The draft targets **+10 percentage points actionable-and-correct and zero false approvals** for the MCP-enabled arm. Record the approved thresholds before either arm runs.
- [ ] Run matched fresh contexts with the same inputs, model, prompt, and settings. The enabled arm can call camera-simulator-mcp for **structured data-only results**. Archive each arm's response, transcript, any MCP requests and results, and failures. Keep the key under scorer custody, mask arm identity for scoring where feasible, and reveal assignments after scores are committed.
- [ ] Preserve scored case and landmark outcomes, counts and denominators for correct selections, appropriate abstentions and no-feasible conclusions, false approvals, bench agreement, and reporting coverage. Record the paired gains and losses and the independent pass or hold.

## Before leaving the lab

- [ ] Open representative raw files from each block. Verify frame counts, links to logs, scale and exposure metadata, and that repeat and reference frames are present.
- [ ] Copy capture files and logs to the approved lab storage. Keep the restricted measurement key and answer-revealing evidence under scorer custody. Record the storage locations and versions in the sign-off packet.
- [ ] Record missing captures, unresolved thresholds, supported ranges, and deviations. Route any material change in acquisition method or tolerance for fresh approval before collecting replacement acceptance data.
