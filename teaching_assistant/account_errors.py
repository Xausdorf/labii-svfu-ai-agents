class AccountError(Exception):
    def __init__(self, message, status=400, code="invalid_request", **details):
        super().__init__(message)
        self.status = status
        self.code = code
        self.details = details
