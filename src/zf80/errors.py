from zf80.lexer import Token


class CompileError(Exception):
    def __init__(self, message: str, token: Token) -> None:
        super().__init__(f"{token.line}:{token.column}: {message}")
        self.message = message
        self.line = token.line
        self.column = token.column
