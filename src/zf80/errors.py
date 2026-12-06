from zf80.lexer import Token


class CompileError(Exception):
    def __init__(self, message: str, token: Token | None = None) -> None:
        position = f"{token.line}:{token.column}: " if token else ""
        super().__init__(f"{position}{message}")
        self.message = message
        self.file = token.file if token else None
        self.line = token.line if token else None
        self.column = token.column if token else None
