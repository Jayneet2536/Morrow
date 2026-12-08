class PipelineError(RuntimeError):
    """A safe, actionable error that may be returned to the API client."""


class ModelContentError(PipelineError):
    """The model replied without a usable complete answer for this item."""
