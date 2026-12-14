"""
The XPath test of an EBA validation rule — parsed, and written in the rule engine's language.

Pipeline position:
    eba.assertions (a rule's ``test``)  ->  parse_test  ->  syntax tree
        ->  rule_expression (with each variable's cell reference)
        ->  eba.rulebook  ->  the rule book ``rwa_filer.boe`` runs

The EBA publishes each rule twice: as a row of its validation workbook, and as
an XBRL formula assertion, whose ``test`` is what a supervisor's gateway
executes. The test is the authority on the rule's arithmetic: it alone says
which comparisons allow for rounding (the ``iaf:`` interval functions) and
which are exact.

Key responsibilities:
- Parse the XPath 2.0 subset the EBA's own-funds rules use (measured over all
  1,343 of them): the ``iaf:`` interval functions, the plain comparison and
  arithmetic operators, ``and`` / ``or`` / ``not``, ``if .. then .. else``,
  ``empty`` and ``xff:has-fallback-value``, ``xs:QName`` and sequences of them,
  ``sum``, ``string-length``, numbers and the ``$ReportingLevel`` parameter.
- Write the tree as the rule engine reads it, the way the Bank of England's
  own rule books write the 510 rules they share with the EBA:
  ``iaf:numeric-equal(a, iaf:sum((b, c)))`` is ``a i= b i+ c``.
- Refuse what it does not understand, naming it. A rule this module cannot
  write is left unevaluated by the build, with the reason; it is never guessed.

References:
- XBRL Formula 1.0; XPath 2.0 (the test expression)
- Eurofiling interval arithmetic functions (``iaf:``) and ``xff:`` functions
- Bank of England Banking Taxonomy v4.1.1 rule workbooks — the same rules in
  the syntax ``rwa_filer.boe.grammar`` parses
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

# =============================================================================
# Constants
# =============================================================================

#: ``iaf:`` comparison -> the engine's operator that allows for rounding.
_INTERVAL_COMPARISONS: Final = {
    "iaf:numeric-equal": "i=",
    "iaf:numeric-unequal": "i!=",
    "iaf:numeric-greater-equal-than": "i>=",
    "iaf:numeric-less-equal-than": "i<=",
    "iaf:numeric-greater-than": "i>",
    "iaf:numeric-less-than": "i<",
}
#: ``iaf:`` two-operand arithmetic -> the engine's interval operator.
_INTERVAL_ARITHMETIC: Final = {
    "iaf:numeric-add": "i+",
    "iaf:numeric-subtract": "i-",
    "iaf:numeric-multiply": "i*",
    "iaf:numeric-divide": "i/",
}
#: Functions over a list of values -> the engine's function.
_AGGREGATES: Final = {
    "iaf:sum": "isum",
    "iaf:max": "imax",
    "iaf:min": "imin",
    "sum": "sum",
    "max": "max",
    "min": "min",
}
#: One-operand functions -> the engine's function.
_UNARY_FUNCTIONS: Final = {
    "iaf:abs": "iabs",
    "abs": "abs",
    "not": "not",
    "string-length": "stringlength",
}
_NEGATE: Final = "iaf:numeric-unary-minus"
#: XPath operators -> the engine's exact operators.
_OPERATORS: Final = {
    "=": "=",
    "!=": "!=",
    "<": "<",
    "<=": "<=",
    ">": ">",
    ">=": ">=",
    "eq": "=",
    "ne": "!=",
    "lt": "<",
    "le": "<=",
    "gt": ">",
    "ge": ">=",
    "+": "+",
    "-": "-",
    "*": "*",
    "div": "/",
}
_COMPARISONS: Final = frozenset(
    {"=", "!=", "<", "<=", ">", ">=", "eq", "ne", "lt", "le", "gt", "ge"}
)
#: The comparisons that, given a list, hold when they hold for any item of it.
_GENERAL_COMPARISONS: Final = frozenset({"=", "!=", "<", "<=", ">", ">="})
_WORD_OPERATORS: Final = frozenset({"eq", "ne", "lt", "le", "gt", "ge", "div", "and", "or"})

_TOKEN: Final = re.compile(
    r"""\s*(?:
        (?P<number>\d+(?:\.\d+)?|\.\d+)
      | (?P<string>'[^']*'|"[^"]*")
      | \$(?P<variable>[A-Za-z_][\w.\-]*(?::[A-Za-z_][\w.\-]*)?)
      | (?P<name>[A-Za-z_][\w\-]*(?::[A-Za-z_][\w\-]*)?)
      | (?P<symbol>!=|<=|>=|[=<>+\-*(),])
    )""",
    re.VERBOSE,
)


# =============================================================================
# The syntax tree
# =============================================================================


class XPathError(ValueError):
    """A test this module does not read, or cannot write for the rule engine."""


@dataclass(frozen=True)
class Number:
    """A numeric literal, kept as written."""

    text: str


@dataclass(frozen=True)
class String:
    """A string literal."""

    value: str


@dataclass(frozen=True)
class Variable:
    """``$name`` — a fact variable of the rule, or a parameter of the module."""

    name: str


@dataclass(frozen=True)
class Call:
    """``name(arguments)``."""

    name: str
    arguments: tuple[Node, ...]


@dataclass(frozen=True)
class Sequence:
    """``(a, b, c)`` — a parenthesised list. One item in parentheses is that item."""

    items: tuple[Node, ...]


@dataclass(frozen=True)
class Binary:
    """``left operator right``, the operator as XPath writes it."""

    operator: str
    left: Node
    right: Node


@dataclass(frozen=True)
class Negation:
    """``-operand``."""

    operand: Node


@dataclass(frozen=True)
class Conditional:
    """``if (condition) then consequent else alternative``."""

    condition: Node
    consequent: Node
    alternative: Node


type Node = Number | String | Variable | Call | Sequence | Binary | Negation | Conditional


# =============================================================================
# Public entry points
# =============================================================================


def parse_test(test: str) -> Node:
    """Parse the ``test`` of a value assertion.

    Raises:
        XPathError: the text is outside the subset this module reads.
    """
    parser = _Parser(_tokens(test), test)
    tree = parser.expression()
    parser.expect_end()
    return tree


def variables_in(tree: Node) -> tuple[str, ...]:
    """Every ``$name`` of ``tree``, in reading order, once per occurrence.

    The name inside ``xff:has-fallback-value(QName('', 'a'))`` is a string, not
    a variable, and is not listed.
    """
    found: list[str] = []
    _collect(tree, found)
    return tuple(found)


def rule_expression(
    tree: Node,
    references: Mapping[str, str],
    *,
    sequences: Collection[str] = (),
    parameters: Mapping[str, str] | None = None,
) -> str:
    """Write ``tree`` as an expression of the rule engine.

    Args:
        tree: The parsed test.
        references: Fact variable name -> the cell reference it reads, as the
            engine writes one (``{t: C 01.00, r: 0010, ..., id: a}``).
        sequences: The variables bound as a sequence: the operand of a sum.
        parameters: Module parameter name -> its value for the module the rule
            book is for (``{"ReportingLevel": "ind"}``). A comparison of a
            parameter with a string is decided here and written as ``true()``
            or ``false()``.

    Raises:
        XPathError: the test uses a function, a parameter or a literal the rule
            engine has no counterpart for.
    """
    writer = _Writer(references, frozenset(sequences), dict(parameters or {}))
    return writer.write(tree)


# =============================================================================
# Private helpers
# =============================================================================


def _tokens(text: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    position = 0
    while position < len(text):
        if text[position:].strip() == "":
            break
        match = _TOKEN.match(text, position)
        if match is None:
            raise XPathError(f"cannot read the test at {text[position : position + 20]!r}")
        kind = match.lastgroup or ""
        tokens.append((kind, match.group(kind)))
        position = match.end()
    return tokens


class _Parser:
    """Recursive descent over the token list; XPath 2.0 precedence."""

    def __init__(self, tokens: list[tuple[str, str]], text: str) -> None:
        self._tokens = tokens
        self._text = text
        self._at = 0

    def expression(self) -> Node:
        if self._peek() == ("name", "if") and self._peek(1) == ("symbol", "("):
            return self._conditional()
        return self._chain(self._and, ("or",))

    def expect_end(self) -> None:
        if self._at != len(self._tokens):
            raise XPathError(f"unexpected {self._tokens[self._at][1]!r} in {self._text!r}")

    def _conditional(self) -> Node:
        self._at += 1
        self._take("(")
        condition = self.expression()
        self._take(")")
        self._take_name("then")
        consequent = self.expression()
        self._take_name("else")
        return Conditional(condition, consequent, self.expression())

    def _and(self) -> Node:
        return self._chain(self._comparison, ("and",))

    def _comparison(self) -> Node:
        left = self._additive()
        token = self._peek()
        if token is not None and token[1] in _COMPARISONS and token[0] in ("symbol", "name"):
            self._at += 1
            return Binary(token[1], left, self._additive())
        return left

    def _additive(self) -> Node:
        return self._chain(self._multiplicative, ("+", "-"))

    def _multiplicative(self) -> Node:
        return self._chain(self._unary, ("*", "div"))

    def _chain(self, operand, operators: tuple[str, ...]) -> Node:  # noqa: ANN001 - a bound method
        left = operand()
        while (token := self._peek()) is not None and token[1] in operators:
            if token[0] == "name" and token[1] not in _WORD_OPERATORS:
                break
            self._at += 1
            left = Binary(token[1], left, operand())
        return left

    def _unary(self) -> Node:
        if self._peek() == ("symbol", "-"):
            self._at += 1
            return Negation(self._unary())
        return self._primary()

    def _primary(self) -> Node:
        token = self._peek()
        if token is None:
            raise XPathError(f"the test ends early: {self._text!r}")
        kind, value = token
        self._at += 1
        if kind == "number":
            return Number(value)
        if kind == "string":
            return String(value[1:-1])
        if kind == "variable":
            return Variable(value)
        if kind == "name":
            self._take("(")
            return Call(value, self._arguments())
        if value == "(":
            items = self._arguments()
            return items[0] if len(items) == 1 else Sequence(items)
        raise XPathError(f"unexpected {value!r} in {self._text!r}")

    def _arguments(self) -> tuple[Node, ...]:
        """The comma-separated expressions up to the closing parenthesis, consumed."""
        items: list[Node] = []
        if self._peek() == ("symbol", ")"):
            self._at += 1
            return ()
        while True:
            items.append(self.expression())
            if self._peek() == ("symbol", ","):
                self._at += 1
                continue
            self._take(")")
            return tuple(items)

    def _peek(self, ahead: int = 0) -> tuple[str, str] | None:
        index = self._at + ahead
        return self._tokens[index] if index < len(self._tokens) else None

    def _take(self, symbol: str) -> None:
        if self._peek() != ("symbol", symbol):
            raise XPathError(f"expected {symbol!r} in {self._text!r}")
        self._at += 1

    def _take_name(self, name: str) -> None:
        if self._peek() != ("name", name):
            raise XPathError(f"expected {name!r} in {self._text!r}")
        self._at += 1


def _collect(node: Node, found: list[str]) -> None:
    if isinstance(node, Variable):
        found.append(node.name)
    elif isinstance(node, Call):
        for argument in node.arguments:
            _collect(argument, found)
    elif isinstance(node, Sequence):
        for item in node.items:
            _collect(item, found)
    elif isinstance(node, Binary):
        _collect(node.left, found)
        _collect(node.right, found)
    elif isinstance(node, Negation):
        _collect(node.operand, found)
    elif isinstance(node, Conditional):
        _collect(node.condition, found)
        _collect(node.consequent, found)
        _collect(node.alternative, found)


@dataclass(frozen=True)
class _Writer:
    """Writes one tree; holds what the variables of the rule stand for."""

    references: Mapping[str, str]
    sequences: frozenset[str]
    parameters: Mapping[str, str]

    def write(self, node: Node) -> str:  # noqa: PLR0911 - one branch per node type
        if isinstance(node, Number):
            return node.text
        if isinstance(node, Variable):
            return self._reference(node.name)
        if isinstance(node, Negation):
            return f"-{self._operand(node.operand)}"
        if isinstance(node, Conditional):
            return (
                f"if {self._operand(node.condition, conditional=True)} "
                f"then {self._operand(node.consequent, conditional=True)} "
                f"else {self._operand(node.alternative, conditional=True)}"
            )
        if isinstance(node, Binary):
            return self._binary(node)
        if isinstance(node, Call):
            return self._call(node)
        if isinstance(node, String):
            raise XPathError(f"a string literal {node.value!r} has no place in a rule")
        raise XPathError("a list of values where one value is expected")

    def _operand(self, node: Node, *, conditional: bool = False) -> str:
        """``node`` written so that it reads as one operand: in parentheses if compound."""
        text = self.write(node)
        compound = isinstance(node, Conditional) or (
            not conditional and (isinstance(node, Binary) or self._is_infix_call(node))
        )
        return f"({text})" if compound and not _is_wrapped(text) else text

    def _is_infix_call(self, node: Node) -> bool:
        """Whether a call is written with an infix operator rather than as a function."""
        if not isinstance(node, Call):
            return False
        if node.name in _INTERVAL_COMPARISONS or node.name in _INTERVAL_ARITHMETIC:
            return True
        return _AGGREGATES.get(node.name) in ("isum", "sum") and len(self._listed(node)) > 1

    def _reference(self, name: str) -> str:
        if name in self.references:
            return self.references[name]
        raise XPathError(f"${name} is not a cell: the rule engine reads no such parameter")

    def _binary(self, node: Binary) -> str:
        if node.operator in ("and", "or"):
            if (null := self._null_test(node)) is not None:
                return null
            return f"{self._operand(node.left)} {node.operator} {self._operand(node.right)}"
        if (decided := self._decided(node)) is not None:
            return decided
        operator = _OPERATORS[node.operator]
        if node.operator in _GENERAL_COMPARISONS and isinstance(node.right, Sequence):
            # An XPath general comparison with a list holds if it holds for any item.
            left = self._operand(node.left)
            return " or ".join(f"{left} {operator} {self.write(item)}" for item in node.right.items)
        return f"{self._operand(node.left)} {operator} {self._operand(node.right)}"

    def _null_test(self, node: Binary) -> str | None:
        """``empty($a) or xff:has-fallback-value(QName('', 'a'))`` is ``isnull(a)``."""
        left, right = node.left, node.right
        if not (
            node.operator == "or"
            and isinstance(left, Call)
            and left.name == "empty"
            and isinstance(right, Call)
            and right.name == "xff:has-fallback-value"
            and len(left.arguments) == 1
            and isinstance(left.arguments[0], Variable)
        ):
            return None
        return f"isnull({self._reference(left.arguments[0].name)})"

    def _decided(self, node: Binary) -> str | None:
        """A parameter compared with a string, decided for this module."""
        sides = (node.left, node.right)
        parameter = next((s for s in sides if isinstance(s, Variable)), None)
        literal = next((s for s in sides if isinstance(s, String)), None)
        if parameter is None or literal is None or parameter.name in self.references:
            return None
        if parameter.name not in self.parameters or node.operator not in ("=", "eq", "!=", "ne"):
            raise XPathError(f"${parameter.name} is a parameter the rule engine does not read")
        equal = self.parameters[parameter.name] == literal.value
        return "true()" if equal == (node.operator in ("=", "eq")) else "false()"

    def _call(self, node: Call) -> str:  # noqa: PLR0911 - one branch per function family
        name, arguments = node.name, node.arguments
        if name in _INTERVAL_COMPARISONS or name in _INTERVAL_ARITHMETIC:
            operator = _INTERVAL_COMPARISONS.get(name) or _INTERVAL_ARITHMETIC[name]
            left, right = self._two(node)
            return f"{self._operand(left)} {operator} {self._operand(right)}"
        if name == _NEGATE:
            return f"-{self._operand(self._one(node))}"
        if name in _AGGREGATES:
            return self._aggregate(node)
        if name in _UNARY_FUNCTIONS:
            return f"{_UNARY_FUNCTIONS[name]}({self.write(self._one(node))})"
        if name == "empty":
            operand = self._one(node)
            if isinstance(operand, Variable):
                return f"isnull({self._reference(operand.name)})"
        if name in ("true", "false") and not arguments:
            return f"{name}()"
        if name == "xs:QName" and len(arguments) == 1 and isinstance(arguments[0], String):
            return f"[{arguments[0].value}]"
        raise XPathError(f"{name}() has no counterpart in the rule engine")

    def _aggregate(self, node: Call) -> str:
        function = _AGGREGATES[node.name]
        items = self._listed(node)
        if len(items) == 1:
            only = items[0]
            if isinstance(only, Variable) and only.name in self.sequences:
                return f"{function}({self._reference(only.name)})"
            # The sum, the largest or the smallest of one value is that value.
            return self.write(only)
        if function not in ("isum", "sum"):
            # The engine's max and min take two values: more are taken pairwise.
            written = self.write(items[0])
            for item in items[1:]:
                written = f"{function}({written}, {self.write(item)})"
            return written
        plus, minus = ("i+", "i-") if function == "isum" else ("+", "-")
        parts: list[str] = []
        for index, item in enumerate(items):
            negated = isinstance(item, Call) and item.name == _NEGATE
            term = self._operand(self._one(item) if isinstance(item, Call) and negated else item)
            if index == 0:
                parts.append(f"-{term}" if negated else term)
            else:
                parts.append(f"{minus if negated else plus} {term}")
        return " ".join(parts)

    def _listed(self, node: Call) -> tuple[Node, ...]:
        """The values an aggregate is taken over: its one list argument, spread out."""
        if len(node.arguments) != 1:
            raise XPathError(f"{node.name}() takes one argument, a list of values")
        argument = node.arguments[0]
        return argument.items if isinstance(argument, Sequence) else (argument,)

    def _one(self, node: Call) -> Node:
        if len(node.arguments) != 1:
            raise XPathError(f"{node.name}() takes one argument")
        return node.arguments[0]

    def _two(self, node: Call) -> tuple[Node, Node]:
        if len(node.arguments) != 2:  # noqa: PLR2004 - a binary function
            raise XPathError(f"{node.name}() takes two arguments")
        return node.arguments[0], node.arguments[1]


def _is_wrapped(text: str) -> bool:
    """Whether ``text`` is already one parenthesised group."""
    if not (text.startswith("(") and text.endswith(")")):
        return False
    depth = 0
    for index, character in enumerate(text):
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth == 0 and index != len(text) - 1:
                return False
    return True
