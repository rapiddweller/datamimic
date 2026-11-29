# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Windows job-object supervision of authoring child process trees."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from ctypes import wintypes
from typing import Protocol

import psutil

_CREATE_SUSPENDED = 0x00000004
_PROCESS_TERMINATE = 0x0001
_PROCESS_SET_QUOTA = 0x0100
_JOB_BASIC_ACCOUNTING = 1
_JOB_PROCESS_ID_LIST = 3
_JOB_EXTENDED_LIMITS = 9
_JOB_KILL_ON_CLOSE = 0x00002000
_ERROR_MORE_DATA = 234


class SupervisedJob(Protocol):
    """The narrow process-tree surface the bounded executor needs from a job."""

    def terminate(self) -> None: ...

    def process_ids(self) -> tuple[int, ...]: ...

    def active_processes(self) -> int: ...

    def keep_tree_on_close(self) -> None: ...

    def close(self) -> None: ...


class _JobBasicLimits(ctypes.Structure):
    """JOBOBJECT_BASIC_LIMIT_INFORMATION."""

    _fields_ = [
        ("per_process_user_time", ctypes.c_int64),
        ("per_job_user_time", ctypes.c_int64),
        ("flags", wintypes.DWORD),
        ("minimum_working_set", ctypes.c_size_t),
        ("maximum_working_set", ctypes.c_size_t),
        ("active_process_limit", wintypes.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority_class", wintypes.DWORD),
        ("scheduling_class", wintypes.DWORD),
    ]


class _JobExtendedLimits(ctypes.Structure):
    """JOBOBJECT_EXTENDED_LIMIT_INFORMATION; only ``basic.flags`` is set."""

    _fields_ = [
        ("basic", _JobBasicLimits),
        ("io_counters", ctypes.c_uint64 * 6),
        ("process_memory_limit", ctypes.c_size_t),
        ("job_memory_limit", ctypes.c_size_t),
        ("peak_process_memory", ctypes.c_size_t),
        ("peak_job_memory", ctypes.c_size_t),
    ]


class _JobAccounting(ctypes.Structure):
    """JOBOBJECT_BASIC_ACCOUNTING_INFORMATION; only ``active`` is read."""

    _fields_ = [
        ("user_time", ctypes.c_int64),
        ("kernel_time", ctypes.c_int64),
        ("period_user_time", ctypes.c_int64),
        ("period_kernel_time", ctypes.c_int64),
        ("page_faults", wintypes.DWORD),
        ("total", wintypes.DWORD),
        ("active", wintypes.DWORD),
        ("terminated", wintypes.DWORD),
    ]


def _job_kernel() -> ctypes.CDLL:
    if sys.platform == "win32":
        return ctypes.WinDLL("kernel32", use_last_error=True)
    raise OSError("job objects require Windows")


def _job_error_code() -> int:
    if sys.platform == "win32":
        return ctypes.get_last_error()
    return 0


def _job_error() -> OSError:
    if sys.platform == "win32":
        return ctypes.WinError(ctypes.get_last_error())
    return OSError("job objects require Windows")


class WindowsJob:
    """A Windows job object that holds the child and every process it starts.

    Windows puts each new process into its creator's job, also when the creator exits later, so the job still
    counts an orphaned worker or a grandchild started at the last moment. The job allows no breakaway.
    With ``kill_on_close`` the tree also ends when the handle closes, so a parent that crashes takes it along.
    Without it, closing the handle after a normal exit leaves background processes running, as before.
    """

    def __init__(self, *, kill_on_close: bool) -> None:
        kernel = _job_kernel()
        self._kernel = kernel
        self._handle: int | None = None
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        kernel.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
        kernel.QueryInformationJobObject.argtypes = (
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.LPDWORD,
        )
        kernel.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.CreateJobObjectW(None, None)
        if not handle:
            raise _job_error()
        self._handle = handle
        if kill_on_close:
            limits = _JobExtendedLimits()
            limits.basic.flags = _JOB_KILL_ON_CLOSE
            if not kernel.SetInformationJobObject(
                handle, _JOB_EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)
            ):
                error = _job_error()
                self.close()
                raise error

    def assign(self, pid: int) -> None:
        # The caller's Popen keeps its own handle open, so this pid cannot name a reused process.
        process = self._kernel.OpenProcess(_PROCESS_TERMINATE | _PROCESS_SET_QUOTA, False, pid)
        if not process:
            raise _job_error()
        try:
            if not self._kernel.AssignProcessToJobObject(self._handle, process):
                raise _job_error()
        finally:
            self._kernel.CloseHandle(process)

    def process_ids(self) -> tuple[int, ...]:
        """List every member, growing the buffer while the kernel reports ERROR_MORE_DATA."""
        capacity = 64
        while True:

            class _ProcessIdList(ctypes.Structure):
                _fields_ = [
                    ("assigned", wintypes.DWORD),
                    ("listed", wintypes.DWORD),
                    ("ids", ctypes.c_size_t * capacity),
                ]

            info = _ProcessIdList()
            if self._kernel.QueryInformationJobObject(
                self._handle, _JOB_PROCESS_ID_LIST, ctypes.byref(info), ctypes.sizeof(info), None
            ):
                return tuple(int(pid) for pid in info.ids[: info.listed])
            if _job_error_code() != _ERROR_MORE_DATA:
                raise _job_error()
            capacity *= 4

    def active_processes(self) -> int:
        info = _JobAccounting()
        if not self._kernel.QueryInformationJobObject(
            self._handle, _JOB_BASIC_ACCOUNTING, ctypes.byref(info), ctypes.sizeof(info), None
        ):
            raise _job_error()
        return int(info.active)

    def terminate(self) -> None:
        if not self._kernel.TerminateJobObject(self._handle, 1):
            raise _job_error()

    def keep_tree_on_close(self) -> None:
        """Clear kill-on-close once a run has ended normally, so its background children may stay."""
        limits = _JobExtendedLimits()
        if not self._kernel.SetInformationJobObject(
            self._handle, _JOB_EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            raise _job_error()

    def close(self) -> None:
        """Release the handle once; without ``kill_on_close`` processes still in the job keep running."""
        handle, self._handle = self._handle, None
        if handle is not None:
            self._kernel.CloseHandle(handle)


def start_supervised(
    popen: Callable[..., subprocess.Popen[bytes]], command: list[str], *, kill_on_close: bool, **options: object
) -> tuple[subprocess.Popen[bytes], WindowsJob | None]:
    """Start the child; on Windows it starts suspended and runs only once a job holds it.

    A failed assignment or a resume interrupted by BaseException kills the still-held child and closes the
    job before the error continues. The caller's original exception is preserved: only an OS or psutil
    failure becomes an OSError explaining that the child could not be held in a job object.
    """
    if os.name != "nt":
        return popen(command, **options), None
    job = WindowsJob(kill_on_close=kill_on_close)
    try:
        process = popen(command, creationflags=_CREATE_SUSPENDED, **options)
    except BaseException:
        job.close()
        raise
    try:
        job.assign(process.pid)
        psutil.Process(process.pid).resume()
    except BaseException as error:
        # Also on an interrupt between assign and resume: never leave a suspended child or an open job behind.
        try:
            with suppress(OSError):
                process.kill()
            with suppress(OSError, subprocess.TimeoutExpired):
                process.wait(timeout=5)
        finally:
            job.close()
        if isinstance(error, (OSError, psutil.Error)):
            raise OSError("the child process could not be held in a job object") from error
        raise
    return process, job


def close_supervised(job: SupervisedJob | None) -> None:
    """Release the supervisor handle; without kill-on-close this leaves background children running."""
    if job is not None:
        job.close()


def _remember_members(job: SupervisedJob, members: dict[int, psutil.Process]) -> None:
    """Open each process the job lists now and keep it, so its handle can be waited on after the stop."""
    try:
        for pid in job.process_ids():
            if pid not in members:
                with suppress(psutil.NoSuchProcess):
                    members[pid] = psutil.Process(pid)
    except psutil.Error as error:
        raise OSError("bounded job members could not be opened") from error


def terminate_and_reap(job: SupervisedJob, *, process: subprocess.Popen[bytes]) -> None:
    """Stop the whole job first, then prove that the leader and every listed member have ended.

    The job is terminated before the leader is waited on: a worker whose launcher already exited is still a
    member, and a process started during the stop is caught by a later stop and by the job's own count. The
    count drops before a killed process has closed its handles, so members are listed before and after every
    stop and accumulated, then their handles are waited on (#765). A process that starts after one listing
    and has fully exited before the next is stopped and counted, but its handle is not waited on. That
    residual window includes the up-to-1 s leader wait plus the 10 ms sleep between stop rounds; it cannot
    be closed from outside the job. A fully exited process holds no file handles, so it cannot hide an open
    file.
    """
    members: dict[int, psutil.Process] = {}

    def stop_job() -> None:
        _remember_members(job, members)
        job.terminate()
        _remember_members(job, members)

    stop_job()
    deadline = time.monotonic() + 1
    try:
        process.wait(timeout=1)
    except subprocess.TimeoutExpired as error:
        raise OSError("bounded process tree could not be reaped") from error
    # Terminate again until the job counts no process: one started during the first stop is killed too.
    while (active := job.active_processes()) > 0:
        if time.monotonic() >= deadline:
            raise OSError(f"{active} process(es) of the bounded tree did not stop")
        time.sleep(0.01)
        stop_job()
    try:
        _, alive = psutil.wait_procs(list(members.values()), timeout=max(0, deadline - time.monotonic()))
    except psutil.Error as error:
        raise OSError("bounded job members could not be reaped") from error
    if alive:
        raise OSError(f"{len(alive)} process(es) of the bounded tree did not stop")
