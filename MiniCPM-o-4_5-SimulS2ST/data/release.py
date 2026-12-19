"""Candidate release ticks for phrases in target order."""


def release_times(ends_ms: list[int], duration_ms: int, unit_ms: int) -> list[int]:
    """Round evidence times up and prevent reordered phrases from overtaking."""
    if any(type(x) is not int or x <= 0 for x in (duration_ms, unit_ms)):
        raise ValueError("duration and unit must be positive integer milliseconds")
    ticks = []
    previous = 0
    for end in ends_ms:
        if type(end) is not int or not 0 < end <= duration_ms:
            raise ValueError("phrase evidence outside source audio")
        previous = max(previous, (end + unit_ms - 1) // unit_ms * unit_ms)
        ticks.append(previous)
    return ticks
