"""Lists that stand in the order that somebody chose, such as the questions at sign-up. Each row keeps its place in .position."""


def number(rows) -> None:
    """Number them 1, 2, 3 in this order."""
    for position, row in enumerate(rows, start=1):
        if row.position != position:
            row.position = position
            type(row).objects.filter(pk=row.pk).update(position=position)


def move(row, rows, *, up: bool) -> None:
    """Swap one of these rows with the one before or after it."""
    order = list(rows)
    here = order.index(row)
    there = here - 1 if up else here + 1
    if 0 <= there < len(order):
        order[here], order[there] = order[there], order[here]
    number(order)


def last(rows) -> int:
    """The number of the last one, or 0 when there is none."""
    return max((row.position for row in rows), default=0)
