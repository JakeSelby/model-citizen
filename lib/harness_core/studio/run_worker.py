"""Detached owner for one allowlisted Studio run."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import stat
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

from . import free_suites, run_store, spend_guard
from .runs import (RunError, RunSupervisor, SuiteCatalog, TERMINAL, charge_spend_cap,
                   process_identity, terminate_owned_group, utc_now)

MAX_FREE_RESULT_BYTES = 4 * 1024 * 1024


def _failure_reason(exc: BaseException) -> str:
    return "run worker failed: " + (str(exc) if isinstance(exc, RunError) else "I/O failure")


def _free_case_results(supervisor, run_id, record, returncode):
    if record.get("suite_id") != "unit-tests":
        identities = record.get("case_identities")
        if (returncode not in (0, 1) or not isinstance(identities, list)
                or len(identities) != 1 or not isinstance(identities[0], str)
                or not identities[0]):
            return None
        return [{"id": identities[0],
                 "status": "passed" if returncode == 0 else "failed", "detail": ""}]
    directory = supervisor._run_directory(run_id)
    descriptor = -1
    try:
        descriptor = os.open("stderr.log", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FREE_RESULT_BYTES
                or stat.S_IMODE(info.st_mode) != 0o600
                or (hasattr(os, "getuid") and info.st_uid != os.getuid())):
            return None
        output = os.pread(descriptor, info.st_size, 0).decode("utf-8")
        parsed = free_suites.parse_unit_output(output)
        allowed = record.get("case_identities") or []
        by_id = {}
        for item in parsed:
            if (not isinstance(item, dict) or set(item) != {"id", "status", "detail"}
                    or item.get("id") not in allowed or item["id"] in by_id
                    or item.get("status") not in ("passed", "failed", "skipped")
                    or not isinstance(item.get("detail"), str)):
                continue
            by_id[item["id"]] = item
        results = [by_id[identity] for identity in allowed if identity in by_id]
        candidate = dict(record, case_results=results)
        encoded = json.dumps(candidate, sort_keys=True, ensure_ascii=False, allow_nan=False,
                             separators=(",", ":")).encode("utf-8")
        return results if len(encoded) <= min(MAX_FREE_RESULT_BYTES,
                                              run_store.MAX_RECORD_BYTES) else None
    except (OSError, UnicodeDecodeError):
        return None
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        os.close(directory)


def execute(supervisor: RunSupervisor, run_id: str, admission_token: str) -> int:
    with supervisor.lock():
        record = supervisor._read(run_id)
        authenticated = record.get("admission_token") == admission_token
        if record["status"] == "admitted" and authenticated:
            record.pop("admission_token", None)
            record["status"] = "failed"
            record["completed_at"] = utc_now()
            record["reason"] = "run worker handoff was not committed"
            supervisor._write(record)
            supervisor._admit_locked()
            return 1
        if record["status"] == "cancel_requested" and authenticated:
            record.pop("admission_token", None)
            record["status"] = "cancelled"
            record["completed_at"] = utc_now()
            supervisor._write(record)
            supervisor._admit_locked()
            return 0
        if record["status"] != "starting" or not authenticated:
            return 0
        suite = SuiteCatalog.load(supervisor.catalog_path).get(record["suite_id"])
        rendered = suite.render(record["parameters"], record["target"]["kind"],
                                record["target"]["ref"])
        if record["cost_class"] == "spends_usage":
            try:
                rendered = spend_guard.guarded_argv(rendered, {"caps": record["spend_cap"]})
            except spend_guard.SpendGuardError:
                rendered = []
        if rendered != record.get("argv") or suite.version != record.get("suite_version"):
            record["status"] = "failed"
            record.pop("admission_token", None)
            record["completed_at"] = utc_now()
            record["reason"] = "catalog changed before launch"
            supervisor._write(record)
            supervisor._admit_locked()
            return 1
        run_dir = supervisor._run_path(run_id).parent
        profile = supervisor.prepare_profile(run_id)
        source = supervisor.prepare_source(run_id)
        if (record["target"].get("profile_path") != str(profile)
                or record["target"].get("source_path") != str(source)):
            record["status"] = "failed"
            record.pop("admission_token", None)
            record["completed_at"] = utc_now()
            record["reason"] = "prepared target paths do not match the run record"
            supervisor._write(record)
            supervisor._admit_locked()
            return 1
        environment = dict(os.environ)
        environment.update({
            "HOME": str(profile),
            "HARNESS_HOME": str(profile),
            "CLAUDE_CONFIG_DIR": str(profile / ".claude"),
            "CODEX_HOME": str(profile / ".codex"),
            "XDG_CONFIG_HOME": str(profile / ".config"),
            "XDG_DATA_HOME": str(profile / ".local" / "share"),
            "XDG_STATE_HOME": str(profile / ".local" / "state"),
            "XDG_CACHE_HOME": str(profile / ".cache"),
        })
        if record["cost_class"] == "spends_usage":
            environment.update({
                "CITIZEN_STUDIO_RUN_ID": run_id,
                "CITIZEN_STUDIO_RESULT": str(run_dir / spend_guard.RESULT_NAME),
                "CITIZEN_STUDIO_PRICING_SOURCE": record["pricing_identity"]["source"],
            })
        stdout = supervisor.open_run_output(run_id, "stdout.log")
        stderr = supervisor.open_run_output(run_id, "stderr.log")
        try:
            process = subprocess.Popen(rendered, cwd=str(source), stdin=subprocess.DEVNULL,
                                       stdout=stdout, stderr=stderr, close_fds=True,
                                       start_new_session=True, env=environment)
        except OSError as exc:
            stdout.close()
            stderr.close()
            record["status"] = "failed"
            record.pop("admission_token", None)
            record["completed_at"] = utc_now()
            record["reason"] = "suite process could not start"
            supervisor._write(record)
            supervisor._admit_locked()
            return 1
        record["status"] = "running"
        record.pop("admission_token", None)
        record["command_pid"] = process.pid
        record["command_identity"] = process_identity(process.pid)
        record["started_at"] = utc_now()
        if record["command_identity"] is None:
            stopped = terminate_owned_group(process.pid, process=process)
            stdout.close()
            stderr.close()
            record.pop("command_pid", None)
            record.pop("command_identity", None)
            record["status"] = "failed" if stopped else "orphaned"
            record["completed_at"] = utc_now()
            record["reason"] = "suite process identity could not be established"
            if not stopped:
                # The command leads its own session; its pid stays watchable as a group id.
                record["capacity_reserved"] = True
                record["capacity_group"] = process.pid
            else:
                supervisor._record_final_spend_locked(record)
            supervisor._write(record)
            if stopped:
                supervisor._settle_usage_locked(record)
                supervisor._admit_locked()
            return 1
        try:
            supervisor._write(record)
        except (OSError, RunError) as exc:
            stopped = terminate_owned_group(process.pid, process=process)
            stdout.close()
            stderr.close()
            if stopped:
                if record["cost_class"] == "spends_usage":
                    # The stored record shows no start, so the ordinary failure path would
                    # settle no spend for a paid command that did run.
                    with contextlib.suppress(OSError, RunError):
                        current = supervisor._read(run_id)
                        if current["status"] not in TERMINAL:
                            current.pop("admission_token", None)
                            current["status"] = "failed"
                            current["started_at"] = record["started_at"]
                            current["completed_at"] = utc_now()
                            current["reason"] = _failure_reason(exc)
                            supervisor._record_final_spend_locked(current)
                            supervisor._write(current)
                            supervisor._settle_usage_locked(current)
                raise
            # The command outlived its stop: keep its slot reserved rather than letting the
            # ordinary failure path admit queued work beside it.
            with contextlib.suppress(OSError, RunError):
                current = supervisor._read(run_id)
                if current["status"] not in TERMINAL:
                    current.pop("admission_token", None)
                    current["status"] = "orphaned"
                    current["command_pid"] = record["command_pid"]
                    current["command_identity"] = record["command_identity"]
                    current.setdefault("started_at", record["started_at"])
                    current["completed_at"] = utc_now()
                    current["reason"] = "owned process group could not be stopped"
                    current["capacity_reserved"] = True
                    supervisor._write(current)
            return 1
        timeout = record["timeout_seconds"]
    timed_out = False
    try:
        returncode = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        returncode = -9
    finally:
        group_stopped = terminate_owned_group(process.pid, process=process)
        if process.returncode is None:
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=0.2)
        if process.returncode is not None:
            returncode = process.returncode
        stdout.close()
        stderr.close()
    paid_result = None
    paid_error = None
    # A cancelled or timed-out paid run still reports what it spent when its runner wrote a result.
    if record["cost_class"] == "spends_usage" and group_stopped:
        descriptor = supervisor._run_directory(run_id)
        try:
            paid_result = spend_guard.read_result(descriptor, run_id,
                                                  record["case_identities"])
        except spend_guard.SpendGuardError as exc:
            paid_error = str(exc)
        finally:
            os.close(descriptor)
    free_results = None
    if (record["cost_class"] == "free"
            and record.get("suite_id") in free_suites.FREE_SUITE_IDS):
        free_results = _free_case_results(supervisor, run_id, record, returncode)
    with supervisor.lock():
        record = supervisor._read(run_id)
        if record["status"] not in TERMINAL:
            if not group_stopped:
                record["status"] = "orphaned"
                record["capacity_reserved"] = True
                record["reason"] = "owned process group could not be stopped"
            elif record["status"] == "cancel_requested" or timed_out:
                record["status"] = "cancelled" if record["status"] == "cancel_requested" \
                    else "timed_out"
                if paid_result is not None:
                    record["spend_actual"] = paid_result["spend_usd"]
                    record["case_results"] = paid_result["cases"]
                    if paid_result["stop_reason"] is not None:
                        record["spend_stop_reason"] = paid_result["stop_reason"]
                else:
                    charge_spend_cap(record)
            elif paid_error is not None:
                record["status"] = "failed"
                record["reason"] = paid_error
                charge_spend_cap(record)
            elif paid_result is not None:
                record["spend_actual"] = paid_result["spend_usd"]
                record["case_results"] = paid_result["cases"]
                if paid_result["stop_reason"] is not None:
                    record["spend_stop_reason"] = paid_result["stop_reason"]
                if paid_result["stop_reason"] == "runner_failure":
                    record["status"] = "failed"
                    record["reason"] = "paid suite runner failed after reporting spend"
                elif paid_result["stop_reason"] == "usage_limit":
                    record["status"] = "limited"
                    record["reason"] = "subscription or API usage limit reached"
                elif (paid_result["stop_reason"] == "spend_cap"
                      or Decimal(str(paid_result["spend_usd"]))
                      >= Decimal(record["spend_cap"]["spend_cap_usd"])):
                    record["status"] = "capped"
                    record["spend_stop_reason"] = "spend_cap"
                    record["reason"] = "spend cap reached"
                else:
                    record["status"] = "succeeded" if returncode == 0 else "failed"
            else:
                record["status"] = "succeeded" if returncode == 0 else "failed"
            record["returncode"] = returncode
            record["completed_at"] = utc_now()
            if free_results is not None:
                record["case_results"] = free_results
            if paid_result is not None:
                record["usage_ledger_state"] = "pending"
            supervisor._write(record)
            supervisor._settle_usage_locked(record)
        supervisor._recover_locked()
        if group_stopped:
            supervisor._admit_locked()
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-root", required=True)
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--max-running", type=int, required=True)
    parser.add_argument("--admission-token", required=True)
    args = parser.parse_args(argv)
    supervisor = None
    try:
        supervisor = RunSupervisor(Path(args.state_root), Path(args.catalog), args.max_running)
        return execute(supervisor, args.run_id, args.admission_token)
    except (OSError, RunError) as exc:
        if supervisor is not None:
            with contextlib.suppress(OSError, RunError):
                supervisor.fail(args.run_id, _failure_reason(exc),
                                admission_token=args.admission_token)
        return 2


if __name__ == "__main__":
    sys.exit(main())
