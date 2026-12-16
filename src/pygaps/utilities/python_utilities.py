"""Collections of various python utilities."""

import warnings
from collections import abc

import numpy


def numpy_json_default(value):
    """Convert supported NumPy scalars for JSON serialization."""
    if isinstance(value, numpy.generic) and value.dtype.kind in 'biufU':
        scalar = value.item()
        if type(scalar) in (bool, int, float, str):
            return scalar
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def normalize_numpy_scalars(value):
    """Convert NumPy scalars in metadata containers without modifying them."""
    if isinstance(value, numpy.generic):
        return numpy_json_default(value)
    if isinstance(value, dict):
        return {key: normalize_numpy_scalars(item) for key, item in value.items()}
    if isinstance(value, list):
        return [normalize_numpy_scalars(item) for item in value]
    if isinstance(value, tuple):
        return tuple(normalize_numpy_scalars(item) for item in value)
    return value


def _one_pass(iters):
    i = 0
    while i < len(iters):
        try:
            yield next(iters[i])
        except StopIteration:
            del iters[i]
        else:
            i += 1


def zip_varlen(*iterables):
    """Variable length zip() function."""
    iters = [iter(it) for it in iterables]
    while True:  # broken when an empty tuple is given by _one_pass
        val = tuple(_one_pass(iters))
        if val:
            yield val
        else:
            break


def grouped(iterable, n):
    """Divide an iterable in subgroups of max n elements."""
    return zip_varlen(*[iter(iterable)] * n)


def deep_merge(a, b, path=None, update=True):
    """Recursive updates of a dictionary."""
    if path is None:
        path = []
    for key, val in b.items():
        if key in a:
            if isinstance(a[key], abc.Mapping) and isinstance(val, abc.Mapping):
                deep_merge(a[key], val, path + [str(key)], update)
            elif a[key] == val:
                pass  # same leaf value
            elif update:
                a[key] = val
            else:
                raise Exception(f"Conflict at {'.'.join(path + [str(key)])}")
        else:
            a[key] = val
    return a


class SimpleWarning:
    """Context manager overrides warning formatter to remove unneeded info."""

    old_formatter = None

    def __enter__(self):
        """Override the warning formatter to only display the message."""

        # ignore everything except the message
        def custom_formatwarning(msg, *args, **kwargs):
            return str(msg) + '\n'

        self.old_formatter = warnings.formatwarning
        warnings.formatwarning = custom_formatwarning
        return True

    def __exit__(self, typ, value, traceback):
        """Restore the original warning formatter."""
        warnings.formatwarning = self.old_formatter
        return False
