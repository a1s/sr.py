"""Starlark on Python's parser: from source text to a callable.

doc/expressions.md#compilation says what to build -- "a function whose
parameters are the names it references" -- and this is the four passes
that build it.

1. **Parse** with ``ast.parse(source, mode="eval")``.  Python's
   expression grammar is a superset of Starlark's, so precedence,
   associativity and comprehension scoping are correct for free.
   Its literals are not, and nor is its tokenizer, which skips
   a form feed between tokens where Starlark's refuses one.
   So :mod:`sr.expr.literals` reads the tokens first, by Starlark's
   rules, and the parser gets the text with the literals blanked.
2. **Reject** every node kind the dialect does not have.  This is what
   makes the superset a subset again: no ``**``, no f-string, no walrus,
   no chained comparison, no starred argument, no ``is``.
3. **Rewrite** ``a.b`` into ``getattr_(a, "b")``, ``a[i]`` into
   ``getitem_(a, i)``, ``a[i:j]`` into ``getslice_(...)``, and ``a % b``
   into ``mod_(a, b)``, and wrap each lambda in the function value
   the language has.  Attribute and index resolution then run through
   the engine's own tables rather than through Python's, which is what
   keeps ``__class__`` out of the language and what makes ``%`` on a
   string Starlark's formatter instead of Python's.
4. **Compile** a function of the free names and hand back the callable.

What runs afterwards is CPython bytecode with no interpreter loop above
it, which is the whole reason this is written rather than an existing
Starlark being embedded: a tree-walking evaluator costs about 15 µs per
expression and this costs about 0.05 µs.

The sandbox is the rejection pass plus the empty ``__builtins__`` the
function is given.  Nothing reaches a dunder, because no expression
that mentions one compiles: an attribute is a call into a whitelist,
and a name that is not a global and not a parameter is a compile error
rather than a lookup that might find something.

"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from sr.errors import ExpressionError
from sr.expr.builtins import GLOBALS, PREDEFINED, getattr_, getitem_, getslice_, mod_
from sr.expr.literals import Lexed, lex
from sr.expr.values import Function, Namespace

__all__ = [
    "Expression",
    "FinalNames",
    "compile_expression",
    "evaluate",
    "runtime_with",
]

# The name the compiled function is given, and the prefix its helpers
# share.  An expression may not use a name beginning with this, which is
# what keeps a template from reaching the machinery it is compiled into.
RESERVED: Final = "_sr_"
FUNCTION_NAME: Final = "_sr_expr"

# What the compiled code runs against: the language's names, the four
# resolvers, and an empty `__builtins__` where Python's would be.
# Every expression shares this one dict.  The exception is a template
# load with modules: `runtime_with` gives that load a copy to add them to.
RUNTIME: Final[dict[str, Any]] = {
    "__builtins__": {},
    **GLOBALS,
    "_sr_getattr": getattr_,
    "_sr_getitem": getitem_,
    "_sr_getslice": getslice_,
    "_sr_mod": mod_,
    "_sr_function": Function,
}

# Names Python's parser takes as a parameter and its compiler then
# refuses to bind.  Starlark has no such list, so the reference
# takes them; supporting one here would mean renaming it throughout
# the body, and the name it would buy is one no template wants.
# doc/expressions.md#functions registers the difference.
UNBINDABLE: Final[frozenset[str]] = frozenset({"__debug__"})

# The names an expression may read without them being in scope, which is
# the runtime minus the one name in it that is Python's rather than ours.
# `__builtins__` is a dict like any other to the resolvers, so a name
# test that let it through would hand a template `setdefault` on the
# namespace every expression in the process shares.  Left out, it is
# a free name like any other, and every caller has the same answer
# for a free name nothing defines: undefined.
DEFINED: Final[frozenset[str]] = frozenset(RUNTIME) - {"__builtins__"}

# What ends a line for Python's tokenizer, and so for a line number
# that `ast` or a SyntaxError gives.
LINE_END: Final = re.compile(r"\r\n|\r|\n")

# Node kinds the dialect does not have, and what to say about each.
# The message names the Starlark spelling wherever there is one, because
# a template author reading it wants the alternative rather than the rule.
REFUSED: Final[dict[type[ast.AST], str]] = {
    ast.NamedExpr: "there is no := operator",
    ast.JoinedStr: "there are no f-strings; use the format() builtin",
    ast.FormattedValue: "there are no f-strings; use the format() builtin",
    ast.Starred: "an argument may not be starred",
    ast.GeneratorExp: "there are no generator expressions; write a list comprehension",
    ast.SetComp: "there are no set comprehensions; write set([...])",
    ast.Set: "there is no set literal; write set([...])",
    ast.Await: "there is nothing to await",
    ast.Yield: "there is no yield",
    ast.YieldFrom: "there is no yield",
    ast.Slice: "a slice is only valid inside a subscript",
    # Python 3.14's template strings, on the Pythons that have them.
    **{
        kind: "there are no t-strings; use the format() builtin"
        for kind in (
            getattr(ast, "TemplateStr", None),
            getattr(ast, "Interpolation", None),
        )
        if kind is not None
    },
}

# Operators the dialect does not have.  `**` is the interesting one: it
# is free here, because Python's parser already takes it, and expensive
# in the reference, where it would mean forking the Starlark parser --
# which is exactly the asymmetry to refuse.
REFUSED_OPERATORS: Final[dict[type[ast.AST], str]] = {
    ast.Pow: "there is no ** operator; write math.pow(x, y)",
    ast.MatMult: "there is no @ operator",
    ast.Is: "there is no `is`; write ==",
    ast.IsNot: "there is no `is not`; write !=",
}


def line_start(source: str, line: int) -> int:
    r"""Return the character offset where a 1-based line begins.

    A line ends where Python's tokenizer ends one: at ``\n``,
    ``\r\n``, or ``\r``.  :meth:`str.splitlines` also ends one at
    a form feed, U+2028, and the rest, which a string literal may hold,
    and counting those would put every later line too far down.

    Args:
        source: The expression.
        line: The line number, as :mod:`ast` and :exc:`SyntaxError`
            give it.

    """
    starts = [0, *(found.end() for found in LINE_END.finditer(source))]
    return starts[line - 1] if line <= len(starts) else len(source)


def offset_of(node: ast.AST, source: str) -> int | None:
    """Return where a node begins, as an offset into the whole expression.

    An expression is usually one line, but a KDL property may hold
    a newline, so the line is folded in rather than assumed away.
    :mod:`ast` counts the column in UTF-8 bytes and the offset counts
    characters, so the column is turned back into characters through
    the line's encoding: after 'Šķ' the two differ by two.

    Args:
        node: The node to locate.
        source: The expression it came from.

    """
    line = getattr(node, "lineno", None)
    column = getattr(node, "col_offset", None)
    if line is None or column is None:
        return None
    start = line_start(source, line)
    head = source[start:].encode("utf-8")[:column].decode("utf-8")
    return start + len(head)


class Rejector(ast.NodeVisitor):
    """The pass that turns Python's grammar back into Starlark's.

    Attributes:
        source: The text the tree was parsed from,
            for locating a diagnostic in it.

    """

    def __init__(self, source: str) -> None:
        """Prepare to check one expression.

        Args:
            source: The text the tree was parsed from,
                which is the expression with its literals blanked.
                Every character is where the template wrote it.

        """
        self.source = source

    def refuse(self, node: ast.AST, message: str) -> ExpressionError:
        """Return the error for a construct the dialect does not have.

        Args:
            node: Where the construct is.
            message: What is wrong with it.

        """
        return ExpressionError(message, offset=offset_of(node, self.source))

    def generic_visit(self, node: ast.AST) -> None:
        """Check one node against the refusals, then its children."""
        message = REFUSED.get(type(node))
        if message is not None:
            raise self.refuse(node, message)
        super().generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        """Allow a slice where it belongs, which is inside a subscript."""
        self.visit(node.value)
        if isinstance(node.slice, ast.Slice):
            for part in (node.slice.lower, node.slice.upper, node.slice.step):
                if part is not None:
                    self.visit(part)
        else:
            self.visit(node.slice)

    def visit_BinOp(self, node: ast.BinOp) -> None:
        """Check a binary operator, and then its operands."""
        message = REFUSED_OPERATORS.get(type(node.op))
        if message is not None:
            raise self.refuse(node, message)
        self.generic_visit(node)

    def visit_Compare(self, node: ast.Compare) -> None:
        """Refuse a chained comparison, and the two identity operators."""
        if len(node.ops) > 1:
            raise self.refuse(
                node,
                "there are no chained comparisons; write a < b and b < c",
            )
        message = REFUSED_OPERATORS.get(type(node.ops[0]))
        if message is not None:
            raise self.refuse(node, message)
        self.generic_visit(node)

    def visit_Dict(self, node: ast.Dict) -> None:
        """Refuse the dict unpacking a ``None`` key stands for.

        ``{**a}`` is Python's spelling and Starlark has no equivalent
        inside a literal, which is why it is refused at a call.
        The union operator does the job and both engines have it.

        """
        if any(key is None for key in node.keys):
            raise self.refuse(node, "there is no ** in a dict literal; write a | b")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        """Refuse a call that spreads a dict over its keywords."""
        for keyword in node.keywords:
            if keyword.arg is None:
                raise self.refuse(node, "an argument may not be starred")
        self.generic_visit(node)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        """Refuse the parameter forms this dialect's lambda leaves out.

        Starlark's own ``lambda`` takes the whole ``def`` parameter
        grammar.  This one takes plain parameters and their defaults,
        and the rest waits for doc/expressions.md to ask for it.
        Python's ``/`` is not Starlark's in any case.

        """
        arguments = node.args
        if arguments.vararg is not None or arguments.kwarg is not None:
            raise self.refuse(node, "a lambda parameter may not be starred")
        if arguments.posonlyargs or arguments.kwonlyargs:
            raise self.refuse(
                node, "a lambda takes plain parameters; there is no / or bare *"
            )
        taken: set[str] = set()
        for parameter in arguments.args:
            if parameter.arg in taken:
                raise self.refuse(parameter, f"duplicate parameter: {parameter.arg}")
            taken.add(parameter.arg)
        self.generic_visit(node)

    def visit_arg(self, node: ast.arg) -> None:
        """Refuse a parameter named for the compiler's own machinery.

        A parameter is an ``ast.arg`` rather than an ``ast.Name``, so
        :meth:`visit_Name` never sees one, and a lambda that took
        ``_sr_getattr`` would shadow the helper that every rewritten
        attribute access in its body calls.

        """
        if node.arg.startswith(RESERVED):
            raise self.refuse(
                node, f"a name may not begin with {RESERVED!r}: {node.arg}"
            )
        if node.arg in UNBINDABLE:
            raise self.refuse(node, f"a parameter may not be named {node.arg}")

    def visit_Constant(self, node: ast.Constant) -> None:
        """Refuse the literal kinds the language has no values for.

        A string or bytes literal Starlark has not got never reaches
        the tree: :mod:`sr.expr.literals` refuses it first.

        """
        if isinstance(node.value, complex):
            raise self.refuse(node, "there are no complex numbers")
        if node.value is Ellipsis:
            raise self.refuse(node, "there is no ...")

    def visit_comprehension(self, node: ast.comprehension) -> None:
        """Refuse an asynchronous comprehension, and check the rest."""
        if node.is_async:
            raise self.refuse(node.iter, "there is nothing to await")
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        """Refuse a name reserved for the compiler's own machinery."""
        if node.id.startswith(RESERVED):
            raise self.refuse(
                node, f"a name may not begin with {RESERVED!r}: {node.id}"
            )


def bound_by(target: ast.expr) -> set[str]:
    """Return the names a comprehension target binds.

    Args:
        target: The target, which may be a name or a tuple of them.

    """
    if isinstance(target, ast.Name):
        return {target.id}
    if isinstance(target, ast.Tuple | ast.List):
        return (
            set().union(*(bound_by(item) for item in target.elts))
            if target.elts
            else set()
        )
    return set()


class Names(ast.NodeVisitor):
    """The pass that finds the names an expression reads from outside.

    Comprehension variables are local to their comprehension, as they
    are in Starlark, so ``[x for x in xs]`` reads ``xs`` and not ``x``.
    A lambda's parameters are local to the lambda the same way.

    Attributes:
        bound: The names a comprehension has bound around the current node.
        found: The free names, in the order they first appear.

    """

    def __init__(self) -> None:
        """Start with nothing bound and nothing found."""
        self.bound: set[str] = set()
        self.found: list[str] = []

    def visit_Name(self, node: ast.Name) -> None:
        """Record a name that is neither bound nor already found."""
        if node.id not in self.bound and node.id not in self.found:
            self.found.append(node.id)

    def visit_ListComp(self, node: ast.ListComp) -> None:
        """Visit a list comprehension with its variables bound."""
        self.comprehend(node.generators, node.elt)

    def visit_DictComp(self, node: ast.DictComp) -> None:
        """Visit a dict comprehension with its variables bound."""
        self.comprehend(node.generators, node.key, node.value)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        """Visit a lambda with its parameters bound.

        A default belongs to the scope the lambda is written in rather
        than to the lambda, so the defaults are visited before the
        parameters bind and the body after.  Only plain parameters
        arrive here: :class:`Rejector` has refused the other forms.

        """
        for default in node.args.defaults:
            self.visit(default)
        was = set(self.bound)
        self.bound |= {parameter.arg for parameter in node.args.args}
        self.visit(node.body)
        self.bound = was

    def comprehend(
        self, generators: list[ast.comprehension], *bodies: ast.expr
    ) -> None:
        """Visit a comprehension, binding its targets for the duration.

        Args:
            generators: The ``for`` clauses.
            *bodies: The expressions evaluated once per iteration.

        """
        was = set(self.bound)
        for generator in generators:
            self.visit(generator.iter)
            self.bound |= bound_by(generator.target)
            for condition in generator.ifs:
                self.visit(condition)
        for body in bodies:
            self.visit(body)
        self.bound = was


class FinalNames(Names):
    """The pass that finds the members an expression reads out of ``FINAL``.

    Both spellings are read: ``FINAL.total`` and ``FINAL["total"]``.
    A subscript by anything but a literal string names something
    only the run knows, and is left out rather than reported.

    What makes this a subclass rather than a walk of its own is that
    ``FINAL`` is a name like any other, and a lambda parameter or a
    comprehension variable may be called that.  The inherited passes
    bind those, so an expression that shadows ``FINAL`` reads nothing
    out of the predefined one.

    Attributes:
        members: The members read, in the order they first appear.

    """

    def __init__(self) -> None:
        """Start with nothing bound, nothing found, and nothing read."""
        super().__init__()
        self.members: list[str] = []

    def visit_Attribute(self, node: ast.Attribute) -> None:
        """Record the member ``FINAL.total`` reads."""
        if self.reads_final(node.value):
            self.members.append(node.attr)
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        """Record the member ``FINAL["total"]`` reads."""
        if (
            self.reads_final(node.value)
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, str)
        ):
            self.members.append(node.slice.value)
        self.generic_visit(node)

    def reads_final(self, node: ast.expr) -> bool:
        """Report whether a node is the predefined ``FINAL`` itself.

        Args:
            node: The node the member is being read from.

        """
        return (
            isinstance(node, ast.Name)
            and node.id == "FINAL"
            and "FINAL" not in self.bound
        )


class Rewriter(ast.NodeTransformer):
    """The pass that routes attribute, index and ``%`` through the engine.

    Every rewrite is a call to one of four helpers, so what the compiled
    bytecode does with ``customer.last_name`` is call a function that
    consults a whitelist -- and what it does not do is anything Python
    would have done with a dot.

    """

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        """Rewrite ``a.b`` into a call to the attribute resolver."""
        self.generic_visit(node)
        return call("_sr_getattr", node, node.value, ast.Constant(node.attr))

    def visit_Subscript(self, node: ast.Subscript) -> ast.AST:
        """Rewrite ``a[i]`` and ``a[i:j]`` into calls to their resolvers."""
        self.generic_visit(node)
        if isinstance(node.slice, ast.Slice):
            bounds = [
                part if part is not None else ast.Constant(None)
                for part in (node.slice.lower, node.slice.upper, node.slice.step)
            ]
            return call("_sr_getslice", node, node.value, *bounds)
        return call("_sr_getitem", node, node.value, node.slice)

    def visit_BinOp(self, node: ast.BinOp) -> ast.AST:
        """Rewrite ``a % b``, which on a string is not Python's operator."""
        self.generic_visit(node)
        if isinstance(node.op, ast.Mod):
            return call("_sr_mod", node, node.left, node.right)
        return node

    def visit_Lambda(self, node: ast.Lambda) -> ast.AST:
        """Wrap a lambda in the value the language calls a function.

        Python's own function would do for calling, and for nothing
        else: it names its type after the compiler's wrapper, prints
        an address, recurses as deep as the interpreter allows, and
        describes a bad argument list in Python's words.  The wrapper
        answers all four, and takes its parameter names and its count
        of required ones from here, where they are already known.

        """
        self.generic_visit(node)
        parameters = tuple(parameter.arg for parameter in node.args.args)
        required = len(parameters) - len(node.args.defaults)
        return call(
            "_sr_function",
            node,
            node,
            ast.Tuple(elts=[ast.Constant(name) for name in parameters], ctx=ast.Load()),
            ast.Constant(required),
        )


def call(helper: str, at: ast.AST, *args: ast.expr) -> ast.Call:
    """Return a call to one of the runtime helpers, placed at a node.

    Args:
        helper: The helper's name in the runtime namespace.
        at: The node being replaced, whose position the call takes.
        *args: The call's arguments.

    """
    made = ast.Call(
        func=ast.Name(id=helper, ctx=ast.Load()), args=list(args), keywords=[]
    )
    return ast.copy_location(made, at)


@dataclass(frozen=True)
class Expression:
    """One compiled expression, and the names it needs to be evaluated.

    Attributes:
        source: The expression as the template wrote it.
        names: The free names, which are the function's parameters,
            in the order it takes them.
        function: The compiled callable.

    """

    source: str
    names: tuple[str, ...]
    function: Callable[..., Any]

    @property
    def uses_final(self) -> bool:
        """Report whether the expression reads an end-of-scope value.

        doc/expressions.md makes ``FINAL`` and ``evaltime`` require each
        other, and this is the half of that check the compiler can answer.

        """
        return "FINAL" in self.names

    def __call__(self, *values: Any) -> Any:
        """Evaluate with the values positionally, in :attr:`names` order.

        Args:
            *values: One value per name, which a caller that has already
                arranged them avoids re-arranging.

        """
        try:
            return self.function(*values)
        except ExpressionError:
            raise
        except Exception as error:
            raise ExpressionError(f"{type(error).__name__}: {error}") from error

    def evaluate(self, environment: Mapping[str, Any]) -> Any:
        """Evaluate against an environment, taking only what is needed.

        Args:
            environment: Every name in scope, of which this reads its own.

        Raises:
            ExpressionError: A name has no value, or evaluation failed.

        """
        values = []
        for name in self.names:
            try:
                values.append(environment[name])
            except KeyError:
                raise ExpressionError(f"undefined: {name}") from None
        return self(*values)


def runtime_with(modules: Mapping[str, Namespace]) -> dict[str, Any]:
    """Return the globals to compile against, with a program's modules.

    doc/template.md#modules-from-the-library: when a program gives
    a template load modules, the load compiles every expression against
    the dict this returns.  A module is then a global, as ``math`` is,
    and not a name that evaluation looks up in the environment.
    With no modules, this returns :data:`RUNTIME` itself.

    The names every expression has are the globals and the predefined
    variables.  A module named like a global would replace it, and one
    named like a predefined variable would stop being a free name,
    so that the expression read the module rather than the variable.

    Args:
        modules: The modules, by name.

    Raises:
        ValueError: A module's name is one every expression has already.

    """
    if not modules:
        return RUNTIME
    for name in modules:
        if name in RUNTIME or name in PREDEFINED:
            raise ValueError(f"{name!r} is a name every expression has already")
    return {**RUNTIME, **modules}


def compile_expression(
    source: str,
    *,
    known: frozenset[str] | set[str] | None = None,
    runtime: dict[str, Any] = RUNTIME,
) -> Expression:
    """Return an expression compiled to a function of its free names.

    Args:
        source: The expression, as the template wrote it.
        known: The names that may appear besides the globals --
            the predefined variables, the parameters, the variables
            and the declared fields.  ``None`` accepts any name and
            leaves the check to evaluation, which is what a test
            harness wants and a template load does not.
        runtime: The globals to compile against: :data:`RUNTIME`,
            or what :func:`runtime_with` made for a load's modules.
            A name it holds is not a free name.

    Raises:
        ExpressionError: The expression does not parse, uses a construct
            the dialect lacks, or names something not in scope.

    """
    lexed = lex(source)
    tree = parse(lexed)
    Rejector(lexed.text).visit(tree)
    finder = Names()
    finder.visit(tree)
    defined = DEFINED if runtime is RUNTIME else frozenset(runtime) - {"__builtins__"}
    free = tuple(name for name in finder.found if name not in defined)
    if known is not None:
        unknown = [name for name in free if name not in known]
        if unknown:
            raise ExpressionError(f"undefined: {unknown[0]}")
    rewritten = Rewriter().visit(tree)
    return Expression(source, free, build(rewritten, free, source, runtime))


def parse(lexed: Lexed) -> ast.Expression:
    """Return the syntax tree of an expression, holding Starlark's literals.

    Args:
        lexed: The expression with its literals read and blanked.

    Raises:
        ExpressionError: The text does not parse.

    """
    source = lexed.text
    try:
        tree = ast.parse(source, mode="eval")
    except SyntaxError as error:
        # Unlike a node's column, the error's
        # is in characters already, and 1-based.
        offset = None
        if error.lineno is not None and error.offset is not None:
            offset = line_start(source, error.lineno) + error.offset - 1
        raise ExpressionError(f"{error.msg}", offset=offset) from None
    except ValueError as error:
        raise ExpressionError(str(error)) from None
    if lexed.unread is not None:
        # The tokenizer refused what the parser took, so no literal
        # in it was read by Starlark's rules.
        raise ExpressionError(lexed.unread)
    Literals(lexed).visit(tree)
    return tree


class Literals(ast.NodeVisitor):
    """The pass that gives each literal what Starlark reads in it.

    Each blanked literal is a constant where the literal began, and
    what it holds is what :func:`sr.expr.literals.lex` read there.

    Attributes:
        lexed: The expression with its literals read and blanked.

    """

    def __init__(self, lexed: Lexed) -> None:
        """Prepare to fill in one expression's literals.

        Args:
            lexed: The expression with its literals read and blanked.

        """
        self.lexed = lexed

    def visit_JoinedStr(self, node: ast.JoinedStr) -> None:
        """Pass over an f-string, which was not read: it is refused."""

    def visit_TemplateStr(self, node: ast.AST) -> None:
        """Pass over a t-string, which was not read: it is refused."""

    def visit_Constant(self, node: ast.Constant) -> None:
        """Give a string or bytes constant the value read for it."""
        if not isinstance(node.value, str | bytes):
            return
        at = offset_of(node, self.lexed.text)
        if at is None or at not in self.lexed.values:
            raise ExpressionError(
                "internal error: this literal was not read by Starlark's rules",
                offset=at,
            )
        node.value = self.lexed.values[at]


def build(
    tree: ast.Expression,
    names: tuple[str, ...],
    source: str,
    runtime: dict[str, Any],
) -> Callable[..., Any]:
    """Return the callable a rewritten tree compiles to.

    The wrapper is produced by parsing a ``def`` and grafting
    the expression into it, rather than by assembling nodes here.
    The AST's own node fields have changed twice in recent Python
    versions and the text of a function definition has not.

    Args:
        tree: The rewritten expression.
        names: The free names, which become the parameters.
        source: The original text, for the diagnostic and the code name.
        runtime: The globals the callable runs against.

    """
    shell = ast.parse(f"def {FUNCTION_NAME}({', '.join(names)}):\n    return None")
    definition = shell.body[0]
    assert isinstance(definition, ast.FunctionDef)
    body = definition.body[0]
    assert isinstance(body, ast.Return)
    body.value = tree.body
    ast.fix_missing_locations(shell)
    try:
        code = compile(shell, filename=f"<expr {source!r}>", mode="exec")
    except SyntaxError as error:
        # The rejection pass refuses what is known to reach here,
        # so this is a backstop: a template that found another way
        # gets a diagnostic naming the expression rather than
        # a traceback out of the loader.
        raise ExpressionError(error.msg) from None
    made: dict[str, Any] = {}
    exec(code, runtime, made)  # noqa: S102 -- this is the sandbox
    function: Callable[..., Any] = made[FUNCTION_NAME]
    return function


def evaluate(source: str, environment: Mapping[str, Any] | None = None) -> Any:
    """Compile an expression and evaluate it once.

    For a caller with one expression and no reason to keep it -- a test,
    or a `defaultexpr` read at load.  Everything on the layout path
    compiles once and evaluates many times instead.

    Args:
        source: The expression, as the template wrote it.
        environment: The names in scope.

    """
    return compile_expression(source).evaluate(environment or {})
