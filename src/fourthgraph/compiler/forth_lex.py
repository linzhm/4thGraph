"""Lex the restricted Forth source profile used for path references."""
from dataclasses import dataclass

from fourthgraph.compiler.source import CompileError


@dataclass(frozen=True)
class _Token:
    text: str
    kind: str
    start: int
    end: int
    line: int
    column: int
    module: str | None

    @property
    def name(self):
        return self.text.casefold()

    def error(self, message):
        location = f"{self.module}, " if self.module else ""
        return CompileError(f"{location}line {self.line}, column {self.column}: {message}")


def _tokens(source, module):
    """Tokenize the accepted Forth subset, including stack comments and S-strings."""
    pos = 0
    length = len(source)
    while pos < length:
        if source[pos].isspace():
            pos += 1
            continue
        start = pos
        while pos < length and not source[pos].isspace():
            pos += 1
        raw = source[start:pos]
        line = source.count("\n", 0, start) + 1
        last_newline = source.rfind("\n", 0, start)
        column = start - last_newline
        if raw == "\\":
            end = source.find("\n", pos)
            pos = length if end < 0 else end
            continue
        if raw == "(":
            end = source.find(")", pos)
            if end < 0:
                raise _Token(raw, "word", start, pos, line, column, module).error("unterminated Forth comment")
            yield _Token(source[pos:end], "comment", start, end + 1, line, column, module)
            pos = end + 1
            continue
        if raw.casefold() == 's"':
            if pos >= length or not source[pos].isspace():
                raise _Token(raw, "word", start, pos, line, column, module).error('expected a space after S"')
            text_start = pos + 1
            end = source.find('"', text_start)
            if end < 0:
                raise _Token(raw, "word", start, pos, line, column, module).error('unterminated S" string')
            yield _Token(source[text_start:end], "string", start, end + 1, line, column, module)
            pos = end + 1
            if pos < length and not source[pos].isspace():
                raise _Token(raw, "word", start, pos, line, column, module).error('expected whitespace after S" string')
            continue
        yield _Token(raw, "word", start, pos, line, column, module)
