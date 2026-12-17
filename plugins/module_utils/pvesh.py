import subprocess
import json
import os
import re

from ansible.module_utils.common.text.converters import to_text

try:
    from ansible.module_utils.secrets import register_secrets as _core_register_secrets
except ImportError:  # ansible-core < 2.22
    _core_register_secrets = None


def register_secrets(values):
    """Register dynamically discovered secrets with the ansible-core >= 2.22 masker.

    Older cores only scrub argument_spec no_log values in module output; tasks
    returning newly generated secrets must set task-level no_log=true.
    """
    if _core_register_secrets is not None:
        _core_register_secrets([value for value in values if value])


class ProxmoxShellError(Exception):
    """Exception raised when an unexpected response code is thrown from pvesh."""
    def __init__(self, response):
        self.status_code = response["status"]
        self.message = response["message"]
        self.data = response.get("data")
        super().__init__(self.message)


def run_command(handler, resource, **params):
    # pvesh strips these before handling, so might as well
    resource = resource.strip('/')
    # pvesh only has lowercase handlers
    handler = handler.lower()
    command = [
        "/usr/bin/pvesh",
        handler,
        resource,
        "--output=json"]
    for parameter, values in params.items():
        if not isinstance(values, list):
            values = [values]
        for value in values:
            command += ["--{}".format(parameter), "{}".format(value)]

    cmd_env = dict(os.environ)
    cmd_env["LC_ALL"] = "C"
    pipe = subprocess.Popen(command, env=cmd_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    (result, stderr) = pipe.communicate()
    result = to_text(result)
    stderr = to_text(stderr).splitlines()

    # pvesh may warn on stderr while still succeeding, trust the exit code.
    if pipe.returncode == 0:
        if not result:
            return {u"status": 200}

        # Attempt to marshall the data into JSON
        try:
            data = json.loads(result)
        except ValueError:
            return {u"status": 200, u"data": result}

        # Otherwise return data as a string
        return {u"status": 200, u"data": data}

    if len(stderr) >= 1:
        # This will occur when a param's value is invalid
        if stderr[0] == "400 Parameter verification failed.":
            return {u"status": 400, u"message": "\n".join(stderr[1:])}

        if stderr[0] == "no '{}' handler for '{}'".format(handler, resource):
            return {u"status": 405, u"message": stderr[0]}

        if handler == "get":
            if any(re.match(pattern, stderr[0]) for pattern in [
                    r"^no such user \('.{3,64}?'\)$",
                    r"^(group|role|pool) '[A-Za-z0-9\.\-_]+' does not exist$",
                    r"^domain '[A-Za-z][A-Za-z0-9\.\-_]+' does not exist$"]):
                return {u"status": 404, u"message": stderr[0]}

        # This will occur when a param is invalid
        if any(line.startswith("400 unable to parse") for line in stderr):
            return {u"status": 400, u"message": "\n".join(stderr)}

        return {u"status": 500, u"message": u"\n".join(stderr), u"data": result}

    return {u"status": 500, u"message": u"Unexpected result occurred but no error message was provided by pvesh."}


def get(resource):
    response = run_command("get", resource)

    if response["status"] == 404:
        return None

    if response["status"] == 200:
        return response.get("data")

    raise ProxmoxShellError(response)


def delete(resource):
    response = run_command("delete", resource)

    if response["status"] != 200:
        raise ProxmoxShellError(response)


def create(resource, **params):
    response = run_command("create", resource, **params)

    if response["status"] != 200:
        raise ProxmoxShellError(response)

    return response.get("data")


def set(resource, **params):
    response = run_command("set", resource, **params)

    if response["status"] != 200:
        raise ProxmoxShellError(response)
