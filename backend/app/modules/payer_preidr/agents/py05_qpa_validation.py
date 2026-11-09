"""PY-05 QPA Validation agent entry point."""

from ..qpa_schemas import QPAValidationConfig, QPAValidationInput, QPAValidationOutput
from ..services.qpa_validation_service import validate_qpa


def run_py05(payload: QPAValidationInput, config: QPAValidationConfig | None = None) -> QPAValidationOutput:
    return validate_qpa(payload, config)
