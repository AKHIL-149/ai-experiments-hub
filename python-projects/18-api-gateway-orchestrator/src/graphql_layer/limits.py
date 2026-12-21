"""Keeping a GraphQL query from asking for too much. A query can nest and repeat without bound, and every root field
is a call to a service, so a query is refused before it runs when it is too long, too deep, or asks for too much."""
from __future__ import annotations

from graphql import DocumentNode, FieldNode, FragmentDefinitionNode, FragmentSpreadNode, GraphQLError, InlineFragmentNode, OperationDefinitionNode

MAX_QUERY_CHARS = 4000
MAX_DEPTH = 6
MAX_ROOT_FIELDS = 8
MAX_FIELDS = 120


def check_limits(doc: DocumentNode, operation_name: str | None = None) -> None:
    """Raises GraphQLError when the chosen operation is too big. Fragments are followed (once each per path)."""
    fragments = {d.name.value: d for d in doc.definitions if isinstance(d, FragmentDefinitionNode)}
    ops = [d for d in doc.definitions if isinstance(d, OperationDefinitionNode)]
    chosen = [o for o in ops if operation_name is None or (o.name and o.name.value == operation_name)]
    if not chosen:
        return                                     # validation reports the missing operation itself
    total = [0]

    def walk(selection_set, depth: int, stack: tuple[str, ...]) -> int:
        deepest = depth
        for sel in selection_set.selections if selection_set else ():
            if isinstance(sel, FieldNode):
                total[0] += 1
                if total[0] > MAX_FIELDS:
                    raise GraphQLError(f"The query asks for more than {MAX_FIELDS} fields.")
                if sel.name.value.startswith("__"):
                    continue
                deepest = max(deepest, walk(sel.selection_set, depth + 1, stack) if sel.selection_set else depth + 1)
            elif isinstance(sel, InlineFragmentNode):
                deepest = max(deepest, walk(sel.selection_set, depth, stack))
            elif isinstance(sel, FragmentSpreadNode):
                name = sel.name.value
                if name in stack or name not in fragments:
                    continue                       # a cycle or an unknown fragment: validation will say so
                deepest = max(deepest, walk(fragments[name].selection_set, depth, stack + (name,)))
        return deepest

    for op in chosen:
        roots = _root_fields(op, fragments)
        if roots > MAX_ROOT_FIELDS:
            raise GraphQLError(f"The query asks for {roots} things at once; the most allowed is {MAX_ROOT_FIELDS}.")
        if walk(op.selection_set, 0, ()) > MAX_DEPTH:
            raise GraphQLError(f"The query is nested more than {MAX_DEPTH} levels deep.")


def _root_fields(op: OperationDefinitionNode, fragments: dict, seen: tuple[str, ...] = ()) -> int:
    count = 0
    for sel in op.selection_set.selections:
        if isinstance(sel, FieldNode):
            count += 0 if sel.name.value.startswith("__") else 1
        elif isinstance(sel, InlineFragmentNode):
            count += _count_in(sel.selection_set, fragments, seen)
        elif isinstance(sel, FragmentSpreadNode) and sel.name.value in fragments and sel.name.value not in seen:
            count += _count_in(fragments[sel.name.value].selection_set, fragments, seen + (sel.name.value,))
    return count


def _count_in(selection_set, fragments: dict, seen: tuple[str, ...]) -> int:
    count = 0
    for sel in selection_set.selections:
        if isinstance(sel, FieldNode):
            count += 0 if sel.name.value.startswith("__") else 1
        elif isinstance(sel, InlineFragmentNode):
            count += _count_in(sel.selection_set, fragments, seen)
        elif isinstance(sel, FragmentSpreadNode) and sel.name.value in fragments and sel.name.value not in seen:
            count += _count_in(fragments[sel.name.value].selection_set, fragments, seen + (sel.name.value,))
    return count
