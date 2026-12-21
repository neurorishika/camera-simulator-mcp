"""Assembly-level reference and C/CS registration checks."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from math import isfinite

from .geometry_contract import MountDiagnostics, Unavailable


class GeometryInputError(ValueError):
    """Semantic input error with the request JSON Pointer and stable code."""

    def __init__(self, path, message, code="inconsistent_input"):
        super().__init__(message)
        self.path = path
        self.code = code
        self.message = message


FLANGE_MM = {"C": Decimal("17.526"), "CS": Decimal("12.526")}
NO_MOUNT = Unavailable("missing_input", "Nominal C/CS flange or installed spacing is missing.")
NO_REFERENCE = Unavailable("missing_reference_baseline", "The required optical reference is incomplete.")


def applicability(data, *allowed):
    """Require explicit evidence at one of the allowed modeled settings."""
    declaration = data.get("applicability", {})
    configuration = declaration.get("configuration")
    if configuration is None or not declaration.get("evidence"):
        return Unavailable("configuration_unverified", "Applicable configuration or evidence is absent.")
    if configuration not in allowed:
        return Unavailable("configuration_mismatch", "Evidence describes a different assembly or setting.")
    return None


@dataclass(frozen=True)
class Registration:
    thread_match: bool | None = None
    camera: Decimal | None = None
    lens: Decimal | None = None
    installed: Decimal | None = None

    @classmethod
    def from_input(cls, mount):
        camera = FLANGE_MM.get(mount.get("camera_mount"))
        lens = FLANGE_MM.get(mount.get("lens_mount"))
        installed = mount.get("installed_spacing_mm")
        return cls(
            True if camera is not None and lens is not None else None,
            camera, lens, Decimal(str(installed)) if installed is not None else None,
        )

    @property
    def actual(self):
        if self.camera is not None and self.installed is not None:
            return self.camera + self.installed
        return None

    @property
    def error(self):
        if self.actual is not None and self.lens is not None:
            return self.actual - self.lens
        return None


def axial_change(request, model, path, candidate, reference):
    if model is None:
        return Unavailable("not_applicable", "The selected model does not apply an axial spacing change.")
    settings = model["spacing"]
    anchor = model["anchor"]
    kind = settings["kind"]
    baseline = settings.get("baseline", {}).get("kind")
    candidate_config = request["candidate_configuration"]
    ref_config = request["reference"]["configuration"]
    anchor_config = anchor.get("applicability", {}).get("configuration")
    fixed_spacing = "axial_spacing" in request["reference"]["fixed_quantities"]
    comparable = (
        anchor_config == ref_config
        and ref_config["optical_train_id"] == candidate_config["optical_train_id"]
        and ref_config["focus_setting_id"] == candidate_config["focus_setting_id"]
    )
    comparison = (
        candidate.error - reference.error
        if comparable and candidate.error is not None and reference.error is not None
        else None
    )
    if kind == "mount_registration":
        if baseline == "nominal_zero_error":
            if anchor["kind"] != "nominal":
                raise GeometryInputError(path + "/spacing/baseline", "A zero-error nominal baseline requires a nominal optical anchor.")
            if comparable and reference.error is not None and reference.error != 0:
                raise GeometryInputError(path + "/spacing/baseline", "The supplied reference mount does not have zero registration error.")
            applied = candidate.error
        else:
            if anchor["kind"] != "measured":
                raise GeometryInputError(path + "/spacing/baseline", "A measured mount baseline requires a measured optical anchor.")
            applied = comparison
        if applied is None:
            return NO_REFERENCE
    else:
        applied = Decimal(str(settings.get("added_mm", 0)))
        if comparison is not None and applied != comparison:
            field = "/added_mm" if kind == "explicit_net_change" else "/kind"
            raise GeometryInputError(path + "/spacing" + field, "Declared spacing contradicts the measured registration change.")
    if applied != 0 and (fixed_spacing or comparable and ref_config["spacing_setting_id"] == candidate_config["spacing_setting_id"]):
        raise GeometryInputError(path + "/spacing", "The same axial setting was declared with a nonzero spacing change.")
    if comparable and kind == "unchanged" and ref_config["spacing_setting_id"] != candidate_config["spacing_setting_id"]:
        raise GeometryInputError(path + "/spacing/kind", "The reference and candidate spacing settings differ.")
    if applied != 0 and anchor_config == candidate_config and anchor_config != ref_config:
        raise GeometryInputError(path + "/spacing", "A candidate-setting anchor already includes candidate spacing.")
    return applied


def mount_diagnostics(candidate, reference, change, observation, path):
    def diagnostic(value, *paths):
        if value is None:
            return NO_MOUNT
        if isinstance(value, Decimal):
            value = float(value)
            if not isfinite(value):
                return Unavailable("limit_reached", "A registration value exceeds finite response representation.")
        return observation(value, *paths)

    return MountDiagnostics(
        diagnostic(candidate.thread_match, "/mount"),
        diagnostic(candidate.camera, "/mount/camera_mount"),
        diagnostic(candidate.lens, "/mount/lens_mount"),
        diagnostic(candidate.installed, "/mount/installed_spacing_mm"),
        diagnostic(candidate.actual, "/mount"),
        diagnostic(candidate.error, "/mount"),
        diagnostic(reference.error, "/reference/mount"),
        change if isinstance(change, Unavailable) else diagnostic(
            change, "/mount", "/reference/mount", path + "/spacing"
        ),
    )
