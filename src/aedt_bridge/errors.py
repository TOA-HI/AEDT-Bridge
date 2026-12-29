class BridgeError(Exception):
    """A failure an agent can branch on without parsing English text."""

    def __init__(self, code: str, message: str, hint: str = "", *, readout=None):
        super().__init__(message)
        self.code = code
        self.hint = hint
        self.readout = readout

    def as_dict(self):
        return {"code": self.code, "message": str(self), "hint": self.hint}


def require(condition, message, code="invalid_job"):
    if not condition:
        raise BridgeError(code, message)
