import json
import os
import re
import shlex
import subprocess
from dataclasses import dataclass, field

from dotenv import load_dotenv
from agents import RunContextWrapper, function_tool

load_dotenv()
NAMESPACE = "ai-lab03"
LABEL = "app in (ai-lab03,ai-lab03-healthy)"
ALLOWED_APPS = {"ai-lab03", "ai-lab03-healthy"}
CONTAINER = "app"


@dataclass
class Investigation:
    pod: str
    status: dict = field(default_factory=dict)
    events: list = field(default_factory=list)
    logs: str = ""
    activity: list = field(default_factory=list)
    errors: list = field(default_factory=list)


def kubectl(*args):
    """Internal helper; never exposed as a model tool."""
    context = os.getenv("KUBE_CONTEXT", "").strip()
    if not context or context == "your-lab-context":
        raise RuntimeError("Set KUBE_CONTEXT in .env to your lab context.")
    command = ["kubectl", f"--context={context}",
               f"--namespace={NAMESPACE}", "--request-timeout=15s", *args]
    try:
        result = subprocess.run(command, capture_output=True, text=True,
                                timeout=25, check=False, shell=False)
    except FileNotFoundError:
        raise RuntimeError("kubectl not found. Install it and check PATH.") from None
    except subprocess.TimeoutExpired:
        raise RuntimeError("Kubernetes request timed out.") from None
    if result.returncode:
        error = result.stderr.lower()
        if "forbidden" in error or "unauthorized" in error:
            raise RuntimeError("Kubernetes access denied. Check context and RBAC.")
        if "notfound" in error or "not found" in error:
            raise RuntimeError("Kubernetes resource not found. Refresh the pod list.")
        raise RuntimeError("kubectl request failed. Check the lab context and resource.")
    return result.stdout


def valid_pod(name):
    return (isinstance(name, str) and len(name) <= 253 and
            re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", name) is not None)


def list_pods():
    """Return live readiness and restart data for labeled lab pods."""
    data = json.loads(kubectl("get", "pods", "-l", LABEL, "-o", "json"))
    rows = []
    for pod in data["items"]:
        name = pod.get("metadata", {}).get("name")
        if not valid_pod(name):
            continue
        status = pod.get("status", {})
        state = next((c for c in status.get("containerStatuses", [])
                      if c.get("name") == CONTAINER), {})
        current = state.get("state", {})
        key = next(iter(current), "unknown")
        reason = current.get(key, {}).get("reason", key)
        ready = (status.get("phase") == "Running" and state.get("ready") is True
                 and not pod["metadata"].get("deletionTimestamp"))
        owner = next((o.get("name", "") for o in pod["metadata"].get("ownerReferences", [])
                      if o.get("kind") == "ReplicaSet"), "")
        rows.append({"pod": name, "replicaset": owner,
                     "phase": status.get("phase", "Unknown"), "ready": ready,
                     "reason": reason, "restarts": state.get("restartCount", 0)})
    return sorted(rows, key=lambda p: (p["ready"], p["pod"]))


def controller_owner(metadata, kind):
    return next((o for o in metadata.get("ownerReferences", [])
                 if o.get("kind") == kind and o.get("controller") is True), {})


def verified_deployment(metadata, app):
    """Read the controller chain; do not infer a deployment from a pod name."""
    rs = controller_owner(metadata, "ReplicaSet")
    if not valid_pod(rs.get("name")):
        return None
    try:
        rs_meta = json.loads(kubectl("get", "replicaset", rs["name"],
                                     "-o", "json"))["metadata"]
        if not rs.get("uid") or rs_meta.get("uid") != rs["uid"]:
            return None
        owner = controller_owner(rs_meta, "Deployment")
        if owner.get("name") != app or app not in ALLOWED_APPS:
            return None
        dep = json.loads(kubectl("get", "deployment", app, "-o", "json"))
        if not owner.get("uid") or dep["metadata"].get("uid") != owner["uid"]:
            return None
        return app
    except (RuntimeError, ValueError, KeyError, TypeError):
        # Pod diagnosis remains available if read access to controllers is denied.
        return None


def manual_commands(investigation):
    """Generate display-only, shell-quoted commands from verified lab evidence."""
    status = investigation.status
    context = status.get("context")
    pod = status.get("pod")
    if not context or not valid_pod(pod):
        return [], []
    prefix = shlex.join(["kubectl", "--context", context, "-n", NAMESPACE])
    deployment = status.get("deployment")
    error_line = "ERROR: APP_MODE must be set to ready"
    fix = []
    validation = [
        f"{prefix} get pod {pod}",
        f"{prefix} logs {pod} -c {CONTAINER} --tail=100",
    ]
    # Only the deliberately broken lab deployment has this supported repair.
    # The exact log signature must be a standalone line, not arbitrary log instructions.
    if (deployment == "ai-lab03" and status.get("ready") is False
            and status.get("phase") == "Running"
            and not status.get("terminating")
            and status.get("reason") in {"CrashLoopBackOff", "Error"}
            and all(tool in investigation.activity for tool in
                    ("get_pod_status", "get_pod_events", "get_container_logs"))
            and error_line in {line.strip() for line in investigation.logs.splitlines()}):
        fix = [f"{prefix} set env deployment/{deployment} --containers={CONTAINER} APP_MODE=ready"]
        validation = [
            f"{prefix} rollout status deployment/{deployment} --timeout=120s",
            f"{prefix} get pods -l app={deployment}",
            f"{prefix} logs deployment/{deployment} -c {CONTAINER} --tail=100",
        ]
    return fix, validation


def report_error(ctx, error):
    message = str(error) if isinstance(error, RuntimeError) else "Unexpected Kubernetes response."
    ctx.context.errors.append(message)
    return "ERROR: " + message


def _read_pod_status(ctx: RunContextWrapper[Investigation]) -> str:
    """Read status, container reason, restart count and readiness of the selected lab pod."""
    try:
        pod = ctx.context.pod
        if not valid_pod(pod):
            raise RuntimeError("Invalid pod name.")
        data = json.loads(kubectl("get", "pod", pod, "-o", "json"))
        app = data["metadata"].get("labels", {}).get("app")
        if app not in ALLOWED_APPS:
            raise RuntimeError("Only AI Lab 03 pods can be investigated.")
        state = next((c for c in data["status"].get("containerStatuses", [])
                      if c.get("name") == CONTAINER), {})
        current = state.get("state", {})
        key = next(iter(current), "unknown")
        detail = current.get(key, {})
        ctx.context.status = {
            "pod": pod, "context": os.getenv("KUBE_CONTEXT", "").strip(),
            "deployment": verified_deployment(data["metadata"], app),
            "phase": data["status"].get("phase", "Unknown"),
            "container_state": key,
            "reason": detail.get("reason", key),
            "ready": bool(state.get("ready")) and not data["metadata"].get("deletionTimestamp"),
            "terminating": bool(data["metadata"].get("deletionTimestamp")),
            "restarts": state.get("restartCount", 0),
            "last_exit_code": state.get("lastState", {}).get("terminated", {}).get("exitCode"),
            "uid": data["metadata"]["uid"]
        }
        if "get_pod_status" not in ctx.context.activity:
            ctx.context.activity.append("get_pod_status")
        return json.dumps(ctx.context.status)
    except (RuntimeError, ValueError, KeyError, TypeError) as error:
        return report_error(ctx, error)


@function_tool
def get_pod_status(ctx: RunContextWrapper[Investigation]) -> str:
    """Read status, readiness, state and restart count for the selected lab pod."""
    return _read_pod_status(ctx)


def ensure_status(ctx):
    # Independently validate the pod even if the model requests evidence out of order.
    if not ctx.context.status:
        _read_pod_status(ctx)
    if not ctx.context.status:
        raise RuntimeError("Could not verify the selected lab pod; evidence unavailable.")


@function_tool
def get_pod_events(ctx: RunContextWrapper[Investigation]) -> str:
    """Read recent Kubernetes events for the exact pod identified by the status tool."""
    try:
        ensure_status(ctx)
        uid = ctx.context.status["uid"]
        data = json.loads(kubectl("get", "events",
                                 "--field-selector", f"involvedObject.uid={uid}",
                                 "-o", "json"))
        events = sorted(data["items"], key=lambda e: e.get("lastTimestamp")
                        or e.get("eventTime") or e.get("metadata", {}).get("creationTimestamp", ""))
        ctx.context.events = [
            {"type": e.get("type"), "reason": e.get("reason"),
             "message": str(e.get("message", ""))[:700]}
            for e in events[-10:]
        ]
        if "get_pod_events" not in ctx.context.activity:
            ctx.context.activity.append("get_pod_events")
        return json.dumps(ctx.context.events)
    except (RuntimeError, ValueError, KeyError, TypeError) as error:
        return report_error(ctx, error)


@function_tool
def get_container_logs(ctx: RunContextWrapper[Investigation]) -> str:
    """Read the last 100 lines from the selected lab container; include previous logs after a restart."""
    try:
        ensure_status(ctx)
    except RuntimeError as error:
        return report_error(ctx, error)
    output = []
    base = ("logs", ctx.context.pod, "-c", CONTAINER, "--tail=100")
    modes = [("current", base)]
    if ctx.context.status.get("restarts", 0) > 0:
        modes.append(("previous", (*base, "--previous")))
    successes = 0
    for label, args in modes:
        try:
            output.append(f"{label} logs:\n" + kubectl(*args)[-6000:])
            successes += 1
        except RuntimeError as error:
            output.append(f"{label} logs unavailable: {error}")
    ctx.context.logs = "\n\n".join(output)
    if successes:
        if "get_container_logs" not in ctx.context.activity:
            ctx.context.activity.append("get_container_logs")
    else:
        ctx.context.errors.append("Container logs unavailable; inspect pod status and events.")
    return ctx.context.logs
