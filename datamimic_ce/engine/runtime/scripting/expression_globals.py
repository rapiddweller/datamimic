# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""The global namespace of DSL script expressions.

Under ``<setup rngSeed>`` no name reachable from a script expression may draw uncontrolled entropy:

- controlled (replays with the seed): ``random.*`` and ``random.Random()`` without a seed, ``uuid.uuid4()``,
  ``fake``, and the clock: ``datetime.datetime.now/utcnow/today``, ``datetime.date.today``,
  ``pd.Timestamp.now/utcnow/today`` return the deterministic anchor
- rejected (raise): ``random.SystemRandom``, ``np.random``, ``os.urandom``, ``os.getrandom``, ``uuid.uuid1``
- outside the contract (not entropy, not controlled): external input such as ``requests`` or
  ``os.environ``, ``"now"`` string literals (``np.datetime64("now")``, ``pd.to_datetime("now")``), and the
  iteration order of sets of strings across processes (``PYTHONHASHSEED``)

Every name a proxied library exposes to an expression is written in the tables below. An expression cannot
choose an arbitrary attribute of a stand-in: an unlisted name raises an error that names the allowed ones.
Unseeded runs keep the raw modules for ``random``, ``datetime``, ``uuid`` and ``os``; ``pd``, ``np`` and
``requests`` use the same written tables so loading stays lazy in both cases.
A ``where=`` condition refuses every controlled and rejected name above, seeded or not (``row_expression_globals``).

``base64`` pairs a binary payload with its b64/hex form. ``__builtins__`` is an empty dict rather than
None: it still blocks every builtin, but an unresolvable name raises a NameError carrying the
identifier, which evaluate_python_expression turns into an error naming the missing name.
"""

from __future__ import annotations

import ast
import base64
import builtins
import calendar
import collections
import datetime
import functools
import hashlib
import itertools
import json
import math
import os
import random
import re
import statistics
import sys
import uuid
from collections.abc import Callable, Container, Iterable, MutableSequence, Sequence
from dataclasses import dataclass
from enum import StrEnum
from random import Random
from types import ModuleType
from typing import Any, NamedTuple, NoReturn, TypeVar

from faker import Faker

from datamimic_ce.domains.api import resolve_clock, uuid4_from_random
from datamimic_ce.errors import IssueCode, task_config_error
from datamimic_ce.randomness import RandomSource


class _Lazy:
    """A written value whose library loads on first read, not when the namespace is built.

    Call members use their own import-at-call helper directly; wrapping a helper here would call it with no
    arguments when the expression reads the name.
    """

    __slots__ = ("_supplier",)

    def __init__(self, supplier: Callable[[], object]) -> None:
        self._supplier = supplier

    def get(self) -> object:
        return self._supplier()


class _Names:
    """A closed namespace of expression names. There is no target to forward to: a name an expression
    chooses can only index the table passed here.

    ``class_target`` and ``call`` keep a class stand-in usable for ``isinstance``, ``issubclass`` and
    construction without giving expressions a way to reach any other member of that class. A copied
    namespace would fork or lose the run's stream; generator= keys deep-copy the script namespace.
    """

    __slots__ = ("_members", "_class_target", "_call", "_label")

    def __init__(
        self,
        members: dict[str, object],
        *,
        label: str,
        class_target: Callable[[], type] | None = None,
        call: Callable[..., object] | None = None,
    ) -> None:
        self._members = members
        self._class_target = class_target
        self._call = call
        self._label = label

    def __getattr__(self, name: str) -> object:
        # An unpickled copy has no state yet; its own fields must read as missing, not recurse.
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            value = self._members[name]
        except KeyError:
            allowed = ", ".join(sorted(self._members))
            raise task_config_error(
                code=IssueCode.TASK_EXPRESSION_EVAL_FAILED,
                expr=name,
                error=f"'{name}' is not an allowed {self._label} name; allowed names: {allowed}",
            ) from None
        if isinstance(value, _Lazy):
            value = value.get()
            self._members[name] = value
        return value

    def __call__(self, *args: object, **kwargs: object) -> object:
        if self._call is None:
            raise TypeError(f"'{self._label}' is not callable")
        return self._call(*args, **kwargs)

    def __instancecheck__(self, instance: object) -> bool:
        target = self._class_target
        return target is not None and isinstance(instance, target())

    def __subclasscheck__(self, subclass: type) -> bool:
        target = self._class_target
        return target is not None and issubclass(subclass, target())

    def __deepcopy__(self, memo: dict[int, object]) -> _Names:
        return self


# Each helper names one written library member. Static imports keep numpy, pandas and requests out of a run
# that never reads them; importing by name also keeps ArchKeel's module reach explicit.
def _numpy_sin(*args: Any, **kwargs: Any) -> object:
    import numpy

    return numpy.sin(*args, **kwargs)


def _numpy_exp(*args: Any, **kwargs: Any) -> object:
    import numpy

    return numpy.exp(*args, **kwargs)


def _numpy_log(*args: Any, **kwargs: Any) -> object:
    import numpy

    return numpy.log(*args, **kwargs)


def _numpy_sqrt(*args: Any, **kwargs: Any) -> object:
    import numpy

    return numpy.sqrt(*args, **kwargs)


def _numpy_sum(*args: Any, **kwargs: Any) -> object:
    import numpy

    return numpy.sum(*args, **kwargs)


def _numpy_zeros(*args: Any, **kwargs: Any) -> object:
    import numpy

    return numpy.zeros(*args, **kwargs)


def _numpy_frombuffer(*args: Any, **kwargs: Any) -> object:
    import numpy

    return numpy.frombuffer(*args, **kwargs)


def _numpy_uint8() -> type:
    import numpy

    return numpy.uint8


def _numpy_random() -> object:
    import numpy

    return numpy.random


def _numpy_members(*, random_member: object | None = None) -> dict[str, object]:
    return {
        "sin": _numpy_sin,
        "exp": _numpy_exp,
        "log": _numpy_log,
        "sqrt": _numpy_sqrt,
        "sum": _numpy_sum,
        "zeros": _numpy_zeros,
        "frombuffer": _numpy_frombuffer,
        "uint8": _Lazy(_numpy_uint8),
        "random": _Lazy(_numpy_random) if random_member is None else random_member,
    }


def _pandas_dataframe_class() -> type:
    from pandas import DataFrame

    return DataFrame


def _pandas_series_class() -> type:
    from pandas import Series

    return Series


def _pandas_read_csv(*args: Any, **kwargs: Any) -> object:
    import pandas

    return pandas.read_csv(*args, **kwargs)


def _pandas_to_datetime(*args: Any, **kwargs: Any) -> object:
    import pandas

    return pandas.to_datetime(*args, **kwargs)


def _pandas_timestamp_class() -> type:
    from pandas import Timestamp

    return Timestamp


def _pandas_timestamp(*args: Any, **kwargs: Any) -> object:
    return _pandas_timestamp_class()(*args, **kwargs)


def _pandas_members(*, timestamp: object | None = None) -> dict[str, object]:
    return {
        "DataFrame": _Lazy(_pandas_dataframe_class),
        "Series": _Lazy(_pandas_series_class),
        "Timestamp": _Lazy(_pandas_timestamp_class) if timestamp is None else timestamp,
        "read_csv": _pandas_read_csv,
        "to_datetime": _pandas_to_datetime,
    }


def _urllib3_socket() -> ModuleType:
    """The socket module behind the bounded containment models' one transitive requests expression.

    Import the same module directly instead of through ``requests.packages``: the expression path stays
    ``requests.packages.urllib3...``, but typing does not need a vendor namespace and nothing imports until
    the expression reads a member.
    """
    from urllib3.util import connection

    return connection.socket


def _socket_class() -> object:
    return _urllib3_socket().socket


def _socket_af_unix() -> object:
    return _urllib3_socket().AF_UNIX


def _requests_packages() -> _Names:
    """The only transitive requests name any descriptor uses: the AF_UNIX socket reached through urllib3.

    Both members stay lazy: AF_UNIX does not exist on Windows, and the old proxy failed there only when the
    expression was read, not when a namespace was built.
    """
    return _Names(
        {
            "urllib3": _Names(
                {
                    "util": _Names(
                        {
                            "connection": _Names(
                                {
                                    "socket": _Names(
                                        {"socket": _Lazy(_socket_class), "AF_UNIX": _Lazy(_socket_af_unix)},
                                        label="socket",
                                    )
                                },
                                label="requests.packages.urllib3.util.connection",
                            )
                        },
                        label="requests.packages.urllib3.util",
                    )
                },
                label="requests.packages.urllib3",
            )
        },
        label="requests.packages",
    )


def _os_chown(
    path: int | str | bytes | os.PathLike[str] | os.PathLike[bytes],
    uid: int,
    gid: int,
    *,
    dir_fd: int | None = None,
    follow_symlinks: bool = True,
) -> None:
    import os

    os.chown(path, uid, gid, dir_fd=dir_fd, follow_symlinks=follow_symlinks)


def _os_mkfifo(
    path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
    mode: int = 0o666,
    *,
    dir_fd: int | None = None,
) -> None:
    import os

    os.mkfifo(path, mode, dir_fd=dir_fd)


def _os_mknod(
    path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
    mode: int = 0o600,
    device: int = 0,
    *,
    dir_fd: int | None = None,
) -> None:
    import os

    os.mknod(path, mode, device, dir_fd=dir_fd)


def _row_refuse(*_args: object, **_kwargs: object) -> NoReturn:
    raise task_config_error(code=IssueCode.TASK_EXPRESSION_EVAL_FAILED, expr="where", error=ROW_DRAW_REFUSED)


def _seeded_datetime_class(anchor: datetime.datetime) -> _Names:
    """``datetime.datetime`` under a seed: real class semantics, only named members, anchored clocks."""

    def now(tz: datetime.tzinfo | None = None) -> datetime.datetime:
        return anchor if tz is None else anchor.replace(tzinfo=datetime.UTC).astimezone(tz)

    return _Names(
        {
            "now": now,
            "utcnow": lambda: anchor,
            "today": lambda: anchor,
            "fromisoformat": datetime.datetime.fromisoformat,
            "combine": datetime.datetime.combine,
            "strptime": datetime.datetime.strptime,
            "fromtimestamp": datetime.datetime.fromtimestamp,
        },
        label="datetime.datetime",
        class_target=lambda: datetime.datetime,
        call=datetime.datetime,
    )


def _row_datetime_class() -> _Names:
    return _Names(
        {
            "now": _row_refuse,
            "utcnow": _row_refuse,
            "today": _row_refuse,
            "fromisoformat": datetime.datetime.fromisoformat,
            "combine": datetime.datetime.combine,
            "strptime": datetime.datetime.strptime,
            "fromtimestamp": datetime.datetime.fromtimestamp,
        },
        label="datetime.datetime",
        class_target=lambda: datetime.datetime,
        call=datetime.datetime,
    )


def _seeded_date_class(anchor: datetime.datetime) -> _Names:
    return _Names(
        {
            "today": lambda: anchor.date(),
            "fromisoformat": datetime.date.fromisoformat,
            "fromordinal": datetime.date.fromordinal,
        },
        label="datetime.date",
        class_target=lambda: datetime.date,
        call=datetime.date,
    )


def _row_date_class() -> _Names:
    return _Names(
        {
            "today": _row_refuse,
            "fromisoformat": datetime.date.fromisoformat,
            "fromordinal": datetime.date.fromordinal,
        },
        label="datetime.date",
        class_target=lambda: datetime.date,
        call=datetime.date,
    )


def _seeded_timestamp_class(anchor: datetime.datetime) -> _Names:
    def now(tz: datetime.tzinfo | None = None) -> object:
        value = anchor if tz is None else anchor.replace(tzinfo=datetime.UTC).astimezone(tz)
        return _pandas_timestamp_class()(value)

    def utcnow() -> object:
        return _pandas_timestamp_class()(anchor, tz="UTC")

    return _Names(
        {"now": now, "utcnow": utcnow, "today": now},
        label="pd.Timestamp",
        class_target=_pandas_timestamp_class,
        call=_pandas_timestamp,
    )


def _row_timestamp_class() -> _Names:
    return _Names(
        {"now": _row_refuse, "utcnow": _row_refuse, "today": _row_refuse},
        label="pd.Timestamp",
        class_target=_pandas_timestamp_class,
        call=_pandas_timestamp,
    )


def _datetime_module_members(datetime_class: _Names, date_class: _Names) -> dict[str, object]:
    """The module names an expression can reach. Clocks are members of the classes, not of the module:
    ``datetime.datetime.now()`` and ``datetime.date.today()`` keep their documented stand-ins.
    """
    return {
        "datetime": datetime_class,
        "date": date_class,
        "time": datetime.time,
        "timedelta": datetime.timedelta,
        "timezone": datetime.timezone,
    }


def _uuid_members(uuid1_member: object, uuid4_member: object) -> dict[str, object]:
    return {
        "UUID": uuid.UUID,
        "NAMESPACE_DNS": uuid.NAMESPACE_DNS,
        "NAMESPACE_URL": uuid.NAMESPACE_URL,
        "NAMESPACE_OID": uuid.NAMESPACE_OID,
        "NAMESPACE_X500": uuid.NAMESPACE_X500,
        "uuid1": uuid1_member,
        "uuid3": uuid.uuid3,
        "uuid4": uuid4_member,
        "uuid5": uuid.uuid5,
    }


def _os_members(urandom_member: object, getrandom_member: object) -> dict[str, object]:
    """Every os name used by a descriptor, script or scenario, plus the refusal overrides for entropy."""
    return {
        "O_CREAT": os.O_CREAT,
        "O_RDONLY": os.O_RDONLY,
        "O_WRONLY": os.O_WRONLY,
        "chmod": os.chmod,
        "chown": _os_chown,
        "cpu_count": os.cpu_count,
        "devnull": os.devnull,
        "environ": os.environ,
        "fsdecode": os.fsdecode,
        "getcwd": os.getcwd,
        "getenv": os.getenv,
        "getpid": os.getpid,
        "getrandom": getrandom_member,
        "link": os.link,
        "linesep": os.linesep,
        "listdir": os.listdir,
        "mkdir": os.mkdir,
        "mkfifo": _os_mkfifo,
        "mknod": _os_mknod,
        "name": os.name,
        "open": os.open,
        "path": os.path,
        "pathsep": os.pathsep,
        "remove": os.remove,
        "rename": os.rename,
        "replace": os.replace,
        "rmdir": os.rmdir,
        "scandir": os.scandir,
        "stat": os.stat,
        "symlink": os.symlink,
        "system": os.system,
        "truncate": os.truncate,
        "urandom": urandom_member,
        "utime": os.utime,
        "walk": os.walk,
    }


def _random_members(
    rng: RandomSource,
    *,
    seed: Callable[..., None],
    constructor: Callable[..., Random],
    system_random: object,
    refused: object | None = None,
) -> dict[str, object]:
    """All ``random.__all__`` names, bound lazily to one rng or to the row-condition refusal.

    Lazy binding keeps a caller that only reads ``getrandbits`` from needing every distribution method; a
    seeded expression still gets the run's bound method when it names one.
    """
    members: dict[str, object] = {
        "Random": constructor,
        "SystemRandom": system_random,
        "betavariate": _Lazy(lambda: rng.betavariate),
        "choice": _Lazy(lambda: rng.choice),
        "choices": _Lazy(lambda: rng.choices),
        "expovariate": _Lazy(lambda: rng.expovariate),
        "gammavariate": _Lazy(lambda: rng.gammavariate),
        "gauss": _Lazy(lambda: rng.gauss),
        "getrandbits": _Lazy(lambda: rng.getrandbits),
        "getstate": _Lazy(lambda: rng.getstate),
        "lognormvariate": _Lazy(lambda: rng.lognormvariate),
        "normalvariate": _Lazy(lambda: rng.normalvariate),
        "paretovariate": _Lazy(lambda: rng.paretovariate),
        "randbytes": _Lazy(lambda: rng.randbytes),
        "randint": _Lazy(lambda: rng.randint),
        "random": _Lazy(lambda: rng.random),
        "randrange": _Lazy(lambda: rng.randrange),
        "sample": _Lazy(lambda: rng.sample),
        "seed": seed,
        "setstate": _Lazy(lambda: rng.setstate),
        "shuffle": _Lazy(lambda: rng.shuffle),
        "triangular": _Lazy(lambda: rng.triangular),
        "uniform": _Lazy(lambda: rng.uniform),
        "vonmisesvariate": _Lazy(lambda: rng.vonmisesvariate),
        "weibullvariate": _Lazy(lambda: rng.weibullvariate),
    }
    if sys.version_info >= (3, 12):
        members["binomialvariate"] = _Lazy(lambda: rng.binomialvariate)
    if refused is not None:
        # A where= condition reads one row: even a state read would make the row set depend on evaluation order.
        for name in tuple(members):
            if name not in ("Random", "seed"):
                members[name] = refused
    return members


BUILTINS_KEY = "__builtins__"
SAFE_GLOBALS: dict[str, object] = {
    "math": math,
    "random": random,
    "datetime": datetime,
    "uuid": uuid,
    "json": json,
    "os": os,
    "pd": _Names(_pandas_members(), label="pd"),
    "np": _Names(_numpy_members(), label="np"),
    "re": re,
    "calendar": calendar,
    "itertools": itertools,
    "functools": functools,
    "collections": collections,
    "statistics": statistics,
    "requests": _Names({"packages": _Lazy(_requests_packages)}, label="requests"),
    "fake": Faker(),
    "len": len,
    "range": range,
    "int": int,
    "float": float,
    "str": str,
    "bool": bool,
    "list": list,
    "dict": dict,
    "set": set,
    "tuple": tuple,
    "sum": sum,
    "abs": abs,
    "max": max,
    "min": min,
    "round": round,
    "sorted": sorted,
    "map": map,
    "filter": filter,
    "reduce": functools.reduce,
    "all": all,
    "any": any,
    "bin": bin,
    "hex": hex,
    "oct": oct,
    "type": type,
    "hashlib": hashlib,
    "base64": base64,
    BUILTINS_KEY: {},
}
# A script that calls one of these Python builtins fails with I957 (SCRIPT_BUILTIN_NAMES are the offered ones).
UNOFFERED_BUILTINS = frozenset(dir(builtins)) - SAFE_GLOBALS.keys()


class _Uncontrolled:
    """An entropy source (or, in where=, a clock) an expression must not reach: using it in any way raises."""

    def __init__(self, name: str, error: str | None = None) -> None:
        self._name = name
        self._error = (
            f"'{name}' draws entropy that <setup rngSeed> cannot replay; use random.* or a generator instead"
            if error is None
            else error
        )

    def _refuse(self) -> ValueError:
        return task_config_error(code=IssueCode.TASK_EXPRESSION_EVAL_FAILED, expr=self._name, error=self._error)

    def __getattr__(self, attr: str) -> object:
        # An unpickled copy has no state yet; its own fields must read as missing, not recurse into the refusal.
        if attr in ("_name", "_error"):
            raise AttributeError(attr)
        raise self._refuse()

    def __call__(self, *args: object, **kwargs: object) -> object:
        raise self._refuse()


_RandomSeed = int | float | str | bytes | bytearray | None


def _random_seed(rng: RandomSource, x: _RandomSeed) -> _RandomSeed:
    """Random() and Random(None) would seed from OS entropy; in a seeded run they start from the run's stream."""
    return rng.getrandbits(64) if x is None else x


def _seeded_random(rng: RandomSource, x: _RandomSeed = None) -> Random:
    return Random(_random_seed(rng, x))


class _SeededFaker:
    """``fake`` under a seed: every provider access reseeds the run's Faker from the rng, so a Faker
    value costs one rng draw and expressions without ``fake`` draw nothing."""

    def __init__(self, rng: RandomSource, faker_supplier: Callable[[], Faker]) -> None:
        self._rng = rng
        self._faker_supplier = faker_supplier

    def __getattr__(self, name: str) -> object:
        faker = self._faker_supplier()
        faker.seed_instance(self._rng.getrandbits(64))
        return getattr(faker, name)


# Values an expression may not return: they are namespace helpers, not data.
NON_VALUE_TYPES = frozenset({Faker, _Names, _Uncontrolled, _SeededFaker})


def _ignore_seed(*_args: object, **_kwargs: object) -> None:
    """random.seed() inside an expression would rewind the run's seeded stream, so it is a no-op."""


def _refuse_keyed_seed(a: _RandomSeed = None, version: int = 2) -> None:
    """random.seed() in a seeded script: without a value it would draw OS entropy, so it is a no-op. With a value,
    later draws come from the run's stream, not from that key, so it is refused rather than silently ignored."""
    if a is None:
        return
    raise task_config_error(
        code=IssueCode.TASK_EXPRESSION_EVAL_FAILED,
        expr="random.seed",
        error="random.seed(x) in a script cannot reseed a <setup rngSeed> run; use random.Random(x) for a keyed stream",
    )


class _SeededObjects(NamedTuple):
    """The seeded stand-ins of one expression scope; built once, shared by expression globals and scripts."""

    random: _Names
    uuid: _Names
    uuid4: Callable[[], uuid.UUID]
    datetime: _Names
    anchored_datetime: _Names
    anchored_date: _Names
    pd: _Names
    np: _Names
    os: _Names
    fake: _SeededFaker


def _seeded_objects(
    rng: RandomSource,
    seeded_faker_supplier: Callable[[], Faker],
    random_constructor: Callable[..., Random],
    seed: Callable[..., None],
) -> _SeededObjects:
    anchor = resolve_clock(deterministic=True)

    def uuid4() -> uuid.UUID:
        return uuid.UUID(uuid4_from_random(rng))

    anchored_datetime = _seeded_datetime_class(anchor)
    anchored_date = _seeded_date_class(anchor)
    return _SeededObjects(
        random=_Names(
            _random_members(
                rng,
                seed=seed,
                constructor=random_constructor,
                system_random=_Uncontrolled("random.SystemRandom"),
            ),
            label="random",
        ),
        uuid=_Names(_uuid_members(_Uncontrolled("uuid.uuid1"), uuid4), label="uuid"),
        uuid4=uuid4,
        datetime=_Names(_datetime_module_members(anchored_datetime, anchored_date), label="datetime"),
        anchored_datetime=anchored_datetime,
        anchored_date=anchored_date,
        pd=_Names(_pandas_members(timestamp=_seeded_timestamp_class(anchor)), label="pd"),
        np=_Names(_numpy_members(random_member=_Uncontrolled("np.random")), label="np"),
        os=_Names(
            _os_members(_Uncontrolled("os.urandom"), _Uncontrolled("os.getrandom")),
            label="os",
        ),
        fake=_SeededFaker(rng, seeded_faker_supplier),
    )


def expression_globals(
    is_seeded: bool,
    rng: RandomSource | None,
    seeded_faker_supplier: Callable[[], Faker],
) -> dict[str, object]:
    """Globals for one expression, using explicit dependencies for seeded behavior."""
    if not is_seeded:
        return SAFE_GLOBALS
    assert rng is not None
    seeded = _seeded_objects(rng, seeded_faker_supplier, functools.partial(_seeded_random, rng), _ignore_seed)
    return {
        **SAFE_GLOBALS,
        "random": seeded.random,
        "uuid": seeded.uuid,
        "datetime": seeded.datetime,
        "pd": seeded.pd,
        "np": seeded.np,
        "os": seeded.os,
        "fake": seeded.fake,
    }


_T = TypeVar("_T")
ROW_DRAW_REFUSED = "where reads one row and must not read the clock or draw random values"


class _RefusedDraws:
    """The random source of a row condition: every draw raises, so the length pass and every worker keep the same
    rows. Keyed streams (random.Random(5)) stay deterministic and allowed."""

    def _refuse(self) -> NoReturn:
        raise task_config_error(code=IssueCode.TASK_EXPRESSION_EVAL_FAILED, expr="where", error=ROW_DRAW_REFUSED)

    def betavariate(self, alpha: float, beta: float) -> float:
        self._refuse()

    def choice(self, seq: Sequence[_T]) -> _T:
        self._refuse()

    def choices(
        self,
        population: Sequence[_T],
        weights: Sequence[float] | None = None,
        *,
        cum_weights: Sequence[float] | None = None,
        k: int = 1,
    ) -> list[_T]:
        self._refuse()

    def expovariate(self, lambd: float) -> float:
        self._refuse()

    def gammavariate(self, alpha: float, beta: float) -> float:
        self._refuse()

    def gauss(self, mu: float, sigma: float) -> float:
        self._refuse()

    def getrandbits(self, k: int) -> int:
        self._refuse()

    def getstate(self) -> object:
        self._refuse()

    def lognormvariate(self, mu: float, sigma: float) -> float:
        self._refuse()

    def normalvariate(self, mu: float, sigma: float) -> float:
        self._refuse()

    def paretovariate(self, alpha: float) -> float:
        self._refuse()

    def randbytes(self, n: int) -> bytes:
        self._refuse()

    def randint(self, a: int, b: int) -> int:
        self._refuse()

    def random(self) -> float:
        self._refuse()

    def randrange(self, start: int, stop: int | None = None, step: int = 1) -> int:
        self._refuse()

    def sample(self, population: Sequence[_T], k: int) -> list[_T]:
        self._refuse()

    def setstate(self, state: object) -> None:
        self._refuse()

    def shuffle(self, x: MutableSequence[_T]) -> None:
        self._refuse()

    def triangular(self, low: float = 0, high: float | None = None, mode: float | None = None) -> float:
        self._refuse()

    def uniform(self, a: float, b: float) -> float:
        self._refuse()

    def vonmisesvariate(self, mu: float, kappa: float) -> float:
        self._refuse()

    def weibullvariate(self, alpha: float, beta: float) -> float:
        self._refuse()

    if sys.version_info >= (3, 12):

        def binomialvariate(self, n: int, p: float = 0.5) -> int:
            self._refuse()


def row_expression_globals() -> dict[str, object]:
    """Globals for a where= condition, in a seeded and an unseeded run alike: every random draw, entropy source and
    clock read raises with the row rule. A seeded anchor and an unseeded wall clock would keep other rows than the
    keys of the same run see."""
    refused = _RefusedDraws()
    no = _Uncontrolled("where", ROW_DRAW_REFUSED)

    return {
        **SAFE_GLOBALS,
        "random": _Names(
            _random_members(
                refused,
                seed=_ignore_seed,
                constructor=functools.partial(_seeded_random, refused),
                system_random=no,
                refused=no,
            ),
            label="random",
        ),
        "uuid": _Names(_uuid_members(no, no), label="uuid"),
        "datetime": _Names(_datetime_module_members(_row_datetime_class(), _row_date_class()), label="datetime"),
        "pd": _Names(_pandas_members(timestamp=_row_timestamp_class()), label="pd"),
        "np": _Names(_numpy_members(random_member=no), label="np"),
        "os": _Names(_os_members(no, no), label="os"),
        "fake": no,
    }


def rebind_seeded_script_names(
    namespace: dict[str, object], rng: RandomSource, seeded_faker_supplier: Callable[[], Faker]
) -> frozenset[str]:
    """Give a seeded project script the seeded stand-ins instead of the raw modules, so its helpers replay (#357).

    Script-level names bound to the raw modules or to members imported by name (``from random import randint``,
    ``from datetime import datetime``) are rebound by identity; helpers resolve globals at call time. The names
    expressions also know (random, uuid, datetime, pd, np, os) are set to the seeded stand-ins and returned: they
    stay private to the scripts, so expressions keep their own seeded globals. Other names, such as aliases, remain
    shared.

    ``random.seed(x)`` with a value is refused: a keyed stream is ``random.Random(x)``.

    Outside this rebinding, and therefore not replayed: draws made while the script body itself executes
    (module-level values, default arguments), imports inside helper bodies, and members of uuid, datetime and os
    that are not listed below.
    A plain run does not detect them. Build refuses imports inside bodies and replays every seeded model that loads
    Python, which catches the rest when they change the captured rows (#332).
    """

    # Built here, not per expression: a class definition costs several times an expression evaluation.
    class SeededRandom(Random):
        """random.Random for project scripts, seeded like the expression override, and still a real Random
        subclass, so annotations, isinstance and subclassing keep working."""

        def __init__(self, x: _RandomSeed = None) -> None:
            Random.__init__(self, _random_seed(rng, x))

    # Scripts reach Random both directly and as random.Random; both must stay the class.
    seeded = _seeded_objects(rng, seeded_faker_supplier, SeededRandom, _refuse_keyed_seed)
    counterparts: tuple[tuple[object, object], ...] = (
        (random, seeded.random),
        (uuid, seeded.uuid),
        (uuid.uuid4, seeded.uuid4),
        (datetime, seeded.datetime),
        (datetime.datetime, seeded.anchored_datetime),
        (datetime.date, seeded.anchored_date),
        (os, seeded.os),
        # Members imported by name are the module's own objects, so identity finds them too. One pair for each name
        # in random.__all__ (#391); test_every_public_random_member_imported_by_name_is_rebound fails when a Python
        # version adds one. The stand-in is what an expression gets for random.<name>, with the Random, seed and
        # SystemRandom overrides.
        (random.Random, seeded.random.Random),
        (random.SystemRandom, seeded.random.SystemRandom),
        (random.betavariate, seeded.random.betavariate),
        (random.choice, seeded.random.choice),
        (random.choices, seeded.random.choices),
        (random.expovariate, seeded.random.expovariate),
        (random.gammavariate, seeded.random.gammavariate),
        (random.gauss, seeded.random.gauss),
        (random.getrandbits, seeded.random.getrandbits),
        (random.getstate, seeded.random.getstate),
        (random.lognormvariate, seeded.random.lognormvariate),
        (random.normalvariate, seeded.random.normalvariate),
        (random.paretovariate, seeded.random.paretovariate),
        (random.randbytes, seeded.random.randbytes),
        (random.randint, seeded.random.randint),
        (random.random, seeded.random.random),
        (random.randrange, seeded.random.randrange),
        (random.sample, seeded.random.sample),
        (random.seed, seeded.random.seed),
        (random.setstate, seeded.random.setstate),
        (random.shuffle, seeded.random.shuffle),
        (random.triangular, seeded.random.triangular),
        (random.uniform, seeded.random.uniform),
        (random.vonmisesvariate, seeded.random.vonmisesvariate),
        (random.weibullvariate, seeded.random.weibullvariate),
        (uuid.uuid1, seeded.uuid.uuid1),
        (os.urandom, seeded.os.urandom),
    )
    if sys.version_info >= (3, 12):
        counterparts += ((random.binomialvariate, seeded.random.binomialvariate),)
    # Only a library the script already loaded can be bound in its namespace; this lookup never imports one (#443).
    pandas_module = sys.modules.get("pandas")
    numpy_module = sys.modules.get("numpy")
    for name, value in list(namespace.items()):
        for raw, stand_in in counterparts:
            if value is raw:
                namespace[name] = stand_in
        if pandas_module is not None and value is pandas_module:
            namespace[name] = seeded.pd
        if numpy_module is not None and value is numpy_module:
            namespace[name] = seeded.np
    shared_with_expressions: tuple[tuple[str, object], ...] = (
        ("random", seeded.random),
        ("uuid", seeded.uuid),
        ("datetime", seeded.datetime),
        ("pd", seeded.pd),
        ("np", seeded.np),
        ("os", seeded.os),
    )
    private = set()
    for name, stand_in in shared_with_expressions:
        if name not in namespace or namespace[name] is stand_in:
            namespace[name] = stand_in
            private.add(name)
    return frozenset(private)


# Entropy a seeded <execute> script draws while it loads (#359). A script's names are rebound to the seeded
# stand-ins after its body has run, so a module-level call, a default argument or an import inside a function body
# is not seeded. The scan is static, recognises only unambiguous constructs and never reports source text.
class LoadTimeDraw(StrEnum):
    MODULE_LEVEL_CALL = "draws entropy while the script loads (module level or default argument)"
    IMPORT_IN_BODY = "imports an entropy module inside a function or class body and draws from it"


@dataclass(frozen=True)
class LoadTimeFinding:
    draw: LoadTimeDraw
    line: int


# Only the draws the run's seeded names stand in for, so that moving the draw into a function is a true remedy.
# module -> the attributes that draw; None means any attribute of the module does.
_DRAWING_ATTRIBUTES: dict[str, frozenset[str] | None] = {
    "random": None,
    "uuid": frozenset({"uuid1", "uuid4"}),
    "datetime": frozenset({"now", "utcnow", "today"}),
    "os": frozenset({"urandom"}),
}
# Given a seed value (not None) these build or seed a deterministic generator instead of drawing.
_SEEDED_WHEN_GIVEN_A_SEED = frozenset({"Random", "seed"})


def load_time_entropy(source: str) -> tuple[LoadTimeFinding, ...]:
    """Findings in source order. Unparseable source has none: the runtime reports its syntax error itself."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return ()
    modules, members = _bindings(_module_scope_nodes(tree), _DRAWING_ATTRIBUTES)
    findings: list[LoadTimeFinding] = []
    for call in _load_time_calls(tree):
        if _draws(call, modules, members):
            findings.append(LoadTimeFinding(LoadTimeDraw.MODULE_LEVEL_CALL, call.lineno))
    for body in ast.walk(tree):
        if isinstance(body, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            local_modules, local_members = _bindings(ast.walk(body), _DRAWING_ATTRIBUTES)
            if any(
                isinstance(call, ast.Call) and _draws(call, local_modules, local_members) for call in ast.walk(body)
            ):
                for inner in ast.walk(body):
                    if isinstance(inner, ast.Import | ast.ImportFrom) and _imports_entropy(inner):
                        findings.append(LoadTimeFinding(LoadTimeDraw.IMPORT_IN_BODY, inner.lineno))
    return tuple(sorted(set(findings), key=lambda finding: (finding.line, finding.draw.value)))


def _root_module(name: str) -> str:
    return name.partition(".")[0]


def _imports_entropy(node: ast.Import | ast.ImportFrom) -> bool:
    if isinstance(node, ast.Import):
        return any(_root_module(alias.name) in _DRAWING_ATTRIBUTES for alias in node.names)
    return node.level == 0 and _root_module(node.module or "") in _DRAWING_ATTRIBUTES


def _module_scope_nodes(tree: ast.Module) -> list[ast.AST]:
    """The nodes of the module's own namespace: everything except function and lambda bodies, which have theirs."""
    nodes: list[ast.AST] = []
    pending: list[ast.AST] = list(tree.body)
    while pending:
        node = pending.pop()
        nodes.append(node)
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            pending.extend(ast.iter_child_nodes(node))
    return nodes


def _bindings(nodes: Iterable[ast.AST], roots: Container[str]) -> tuple[dict[str, str], dict[str, tuple[str, str]]]:
    """Names bound to one of the ``roots`` modules (``import random as r``) and to one of its members
    (``from random import randint``, ``from datetime import datetime``) by the imports among ``nodes``."""
    modules: dict[str, str] = {}
    members: dict[str, tuple[str, str]] = {}
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = _root_module(alias.name)
                if root in roots:
                    modules[alias.asname or root] = root
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module is not None and node.module in roots:
            for alias in node.names:
                members[alias.asname or alias.name] = (node.module, alias.name)
    return modules, members


# These only wrap a generator: it runs later, when something consumes it.
_LAZY_WRAPPERS = frozenset({"iter", "map", "zip", "filter", "enumerate", "reversed"})
# The stdlib does not mark which itertools are lazy, so this is a list; a name outside it stays reported. product,
# permutations and combinations consume their input at once.
LAZY_ITERTOOLS = frozenset(
    {
        "accumulate",
        "chain",
        "compress",
        "cycle",
        "dropwhile",
        "filterfalse",
        "groupby",
        "islice",
        "pairwise",
        "starmap",
        "takewhile",
        "tee",
        "zip_longest",
    }
)


def _callee_name(func: ast.expr) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    return func.attr if isinstance(func, ast.Attribute) else None


# A match star or mapping-rest capture binds a list or a dict, which no call consumes a generator through.
_Binder = (
    ast.Name
    | ast.ExceptHandler
    | ast.FunctionDef
    | ast.AsyncFunctionDef
    | ast.ClassDef
    | ast.Import
    | ast.ImportFrom
    | ast.MatchAs
)


def _bound_names(node: _Binder) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.asname or _root_module(alias.name) for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        return [alias.asname or alias.name for alias in node.names]
    if isinstance(node, ast.Name):
        return [] if isinstance(node.ctx, ast.Load) else [node.id]
    return [node.name] if node.name else []


def _itertools_bindings(scope: list[ast.AST]) -> tuple[dict[str, str], dict[str, tuple[str, str]]]:
    """The itertools imports still bound once the module has loaded. The last binding of a name in source order
    wins: an assignment, del, def, class, loop or with target, except or match capture name, or another import
    after the import drops it, and the name stays reported (fail safe). One decision covers the whole file."""
    binders = sorted(
        (node for node in scope if isinstance(node, _Binder)), key=lambda node: (node.lineno, node.col_offset)
    )
    modules: dict[str, str] = {}
    members: dict[str, tuple[str, str]] = {}
    for node in binders:
        for name in _bound_names(node):
            if name in modules:
                del modules[name]
            if name in members:
                del members[name]
        imported_modules, imported_members = _bindings((node,), ("itertools",))
        modules |= imported_modules
        members |= imported_members
    return modules, members


def _wraps_lazily(func: ast.expr, modules: dict[str, str], members: dict[str, tuple[str, str]]) -> bool:
    """A builtin lazy wrapper, or a lazy itertools function reached through an import (never a bare name alone)."""
    if _callee_name(func) in _LAZY_WRAPPERS:
        return True
    if isinstance(func, ast.Name):
        return func.id in members and members[func.id][1] in LAZY_ITERTOOLS
    return (
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
        and func.value.id in modules
        and func.attr in LAZY_ITERTOOLS
    )


def _stored_generators(tree: ast.Module) -> set[int]:
    """Generator expressions the module only stores or tests for truth: alone, inside lazy wrappers or containers,
    as a branch of a conditional expression, or through a walrus (`g = (x for x in y)`, `m = map(f, (x for x in y))`,
    `gens = [(x for x in y)]`, `if (g := (x for x in y)):`). Any other position consumes the generator while the
    module loads: a call, a loop, an unpacking, a starred element, a comprehension, a membership test. A default
    argument stays reported, as a decorator argument does: a call at load consumes it unseeded. A generator stored
    and consumed later at module level is missed."""
    stored: set[int] = set()
    modules, members = _itertools_bindings(_module_scope_nodes(tree))

    def mark(value: ast.expr | None) -> None:
        if isinstance(value, ast.GeneratorExp):
            stored.add(id(value))
        elif isinstance(value, ast.Call) and _wraps_lazily(value.func, modules, members):
            for argument in value.args:
                mark(argument)
        elif isinstance(value, ast.List | ast.Tuple | ast.Set):
            for element in value.elts:
                mark(element)  # a starred element is no generator here: it stays consumed
        elif isinstance(value, ast.Dict):
            for key, item in zip(value.keys, value.values, strict=True):
                if key is not None:  # a None key is a ** unpacking
                    mark(key)
                    mark(item)
        elif isinstance(value, ast.IfExp):
            for part in (value.test, value.body, value.orelse):
                mark(part)
        elif isinstance(value, ast.NamedExpr):
            mark(value.value)

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Tuple | ast.List | ast.Starred) for t in node.targets
        ):
            continue  # unpacking consumes the generator
        if isinstance(node, ast.Assign | ast.AnnAssign | ast.Expr):
            mark(node.value)
        elif isinstance(node, ast.If | ast.While):
            mark(node.test)
    return stored


def _generator_parts(generator: ast.GeneratorExp) -> list[ast.AST]:
    """The parts of a generator expression that run once something consumes it."""
    parts: list[ast.AST] = [generator.elt]
    for comprehension in generator.generators:
        parts.append(comprehension.iter)
        parts.extend(comprehension.ifs)
    return parts


def _load_time_calls(tree: ast.Module) -> list[ast.Call]:
    """Calls the module body runs while loading: everything except function and lambda bodies and the deferred
    parts of a generator expression. A function's decorators and default arguments run, a class body runs too.
    Annotations do not: the runtime compiles scripts with postponed annotations, so they stay strings."""
    calls: list[ast.Call] = []
    stored = _stored_generators(tree)
    pending: list[ast.AST] = list(tree.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Call):
            calls.append(node)
        if isinstance(node, ast.GeneratorExp):
            if id(node) in stored:
                pending.append(node.generators[0].iter)  # only the outermost iterable is evaluated eagerly
            else:
                pending.extend(_generator_parts(node))
            continue
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            if not isinstance(node, ast.Lambda):
                pending.extend(node.decorator_list)
            pending.extend(node.args.defaults)
            for default in node.args.kw_defaults:
                if default is not None:
                    pending.append(default)
            continue
        pending.extend(ast.iter_child_nodes(node))
    return calls


def _draws(call: ast.Call, modules: dict[str, str], members: dict[str, tuple[str, str]]) -> bool:
    func = call.func
    if isinstance(func, ast.Name):
        bound = members.get(func.id)
        return bound is not None and _attribute_draws(bound[0], bound[1], call)
    if isinstance(func, ast.Attribute):
        root = func.value
        while isinstance(root, ast.Attribute):
            root = root.value
        if not isinstance(root, ast.Name):
            return False
        module = modules.get(root.id) or (members[root.id][0] if root.id in members else None)
        return module is not None and _attribute_draws(module, func.attr, call)
    return False


def _supplies_seed(call: ast.Call) -> bool:
    """``Random(7)`` and ``seed(a=7)`` supply a seed; ``Random()``, ``Random(None)`` and ``seed(version=2)`` do not."""
    if call.args:
        seed = call.args[0]
    else:
        seeds = [keyword.value for keyword in call.keywords if keyword.arg in ("x", "a")]
        if not seeds:
            return False
        seed = seeds[0]
    return not (isinstance(seed, ast.Constant) and seed.value is None)


def _attribute_draws(module: str, attribute: str, call: ast.Call) -> bool:
    if module == "random" and attribute in _SEEDED_WHEN_GIVEN_A_SEED and _supplies_seed(call):
        return False
    drawing = _DRAWING_ATTRIBUTES[module]
    return drawing is None or attribute in drawing
