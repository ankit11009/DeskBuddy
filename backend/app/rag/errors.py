from uuid import UUID


class ChatError(Exception):
    def __init__(self, code: str, status: int = 503, *, run_id: UUID | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.run_id = run_id
