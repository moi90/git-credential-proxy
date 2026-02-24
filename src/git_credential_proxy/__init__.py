import argparse
import io
import logging
import os
import shlex
import socket
import subprocess
import threading
from pathlib import Path
from textwrap import indent

import werkzeug.datastructures

SOCKET_PATH = os.path.expanduser("~/.git-credential-cache/socket")

logger = logging.getLogger()


def parse_payload_lines(lines) -> werkzeug.datastructures.MultiDict:
    """Parse lines of the form 'name=value' into a MultiDict."""
    multi_dict = werkzeug.datastructures.MultiDict()

    for name_value in lines:
        name, has_eq, value = name_value.strip().partition("=")
        if not has_eq:
            raise ValueError(f"Invalid query line: {name_value}")

        multi_dict.add(name, value)

    return multi_dict


def format_payload(
    request: werkzeug.datastructures.MultiDict, obfuscate_sensitive: bool = False
) -> str:
    lines = []
    for key in request.keys():
        for value in request.getlist(key):
            if obfuscate_sensitive and key in {
                "password",
                "oauth_refresh_token",
                "credential",
            }:
                value = "*****"
            lines.append(f"{key}={value}")
    lines.append("")  # empty line to terminate
    return "\n".join(lines)


def read_payload_lines(f) -> list[str]:
    """Read lines from a file-like object until an empty line is encountered."""
    lines = []
    while True:
        line = f.readline().strip()

        if not line:
            break

        lines.append(line)

    return lines


def prepare_child_request(
    request: werkzeug.datastructures.MultiDict,
) -> werkzeug.datastructures.MultiDict:
    """Prepare the request to be sent to the git-credential helper.

    This involves stripping unnecessary fields based on the action.
    """
    child_request = werkzeug.datastructures.MultiDict()

    # Common fields to include
    allowed_keys = [
        "protocol",
        "host",
        "path",
        "username",
        "password",
        "password_expiry_utc",
        "oauth_refresh_token",
        "url",
        "authtype",
        "credential",
        "ephemeral",
        "state[]",
        "continue",
        "wwwauth[]",
        "capability[]",
    ]

    for key in allowed_keys:
        if key in request:
            child_request.setlist(key, request.getlist(key))

    return child_request


def handle_client(conn: socket.socket):
    try:
        # Read action line ("action=get|store")
        with conn.makefile("r") as f:
            request_lines = read_payload_lines(f)

        request = parse_payload_lines(request_lines)

        action = request["action"]

        if action == "get":
            git_credential_action = "fill"
        elif action == "store":
            git_credential_action = "approve"
        elif action == "erase":
            git_credential_action = "reject"
        else:
            logger.warning(f"Unsupported action: {action}")
            return

        # Call `git credential fill|approve` locally
        args = ["git", "credential", git_credential_action]
        cmd = shlex.join(args)

        logger.info(f"Running command: `{cmd}`")

        proc = subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            # Do not redirect stderr
            stderr=None,
            text=True,
            env={
                **os.environ,
                # Disable any interactive prompts
                # We pass the config as ENV vars because -c does not work.
                # See <https://git-scm.com/docs/git-config#ENVIRONMENT>.
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "credential.interactive",
                "GIT_CONFIG_VALUE_0": "false",
            },
        )

        # Prepare the child request
        # We need to strip information that the git-credential helper does not need.
        child_request = prepare_child_request(request)

        if logger.isEnabledFor(logging.DEBUG):
            # Show request that will be sent to the command
            debug_child_request_str = format_payload(
                child_request, obfuscate_sensitive=True
            )
            if not debug_child_request_str:
                debug_child_request_str = "(empty request)"
            logger.debug(indent(debug_child_request_str, f"{cmd}< "))

        # Bug: `git credential` asks for input from the user although proc.communicate closes stdin
        child_request_str = format_payload(child_request)
        stdout, _ = proc.communicate(child_request_str)

        if proc.returncode != 0:
            logger.error(f"Command failed with exit code {proc.returncode}")
            return

        # Parse the result
        child_response_lines = read_payload_lines(io.StringIO(stdout))
        child_response = parse_payload_lines(child_response_lines)

        if logger.isEnabledFor(logging.DEBUG):
            # Show result of the command
            debug_response_str = format_payload(
                child_response, obfuscate_sensitive=True
            )
            if not debug_response_str:
                debug_response_str = "(empty response)"
            logger.debug(indent(debug_response_str, f"{cmd}> "))

        if action == "get":
            # If no username and password, it means no credentials were found
            if (not child_response.get("username", "")) and (
                not child_response.get("password", "")
                and (not child_response.get("credential", ""))
            ):
                logger.info(f"No credentials found in response: {child_response}")
                return

            # Send response back
            response = format_payload(child_response)
            conn.sendall(response.encode())
    except:
        logger.exception("Error handling client request", exc_info=True)
        raise
    finally:
        conn.sendall(b"\n")
        conn.close()


def main():
    argparser = argparse.ArgumentParser(description="git-credential-proxy")
    argparser.add_argument(
        "--socket-path",
        type=Path,
        default=SOCKET_PATH,
        help="Path to the UNIX domain socket to listen on",
    )
    argparser.add_argument(
        "-v",
        "--verbose",
        action="count",
        default=0,
        help="Increase verbosity (use multiple times for more verbose output)",
    )
    # Logging
    argparser.add_argument(
        "--log-file",
        type=Path,
        help="Path to a log file to write debug output to (only used if --debug is enabled)",
    )
    args = argparser.parse_args()

    assert isinstance(args.socket_path, Path)

    # Setup logging
    log_level = logging.WARNING
    if args.verbose >= 2:
        log_level = logging.DEBUG
    elif args.verbose == 1:
        log_level = logging.INFO
    log_handlers = [logging.StreamHandler()]
    if args.log_file:
        log_handlers.append(logging.FileHandler(args.log_file, mode="w"))
    logging.basicConfig(level=log_level, handlers=log_handlers)

    if logger.isEnabledFor(logging.INFO):
        if args.log_file:
            logger.info(f"Logging to file: {args.log_file}")
        logger.info(f"Log level set to: {logging.getLevelName(log_level)}")

    # Ensure socket directory exists and remove existing socket file
    args.socket_path.parent.mkdir(parents=True, exist_ok=True)
    args.socket_path.unlink(missing_ok=True)

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(args.socket_path.as_posix())
        # restrict access to user only
        args.socket_path.chmod(0o600)
        server.listen()

        logger.info(f"Listening on {args.socket_path}")

        try:
            while True:
                conn, _ = server.accept()
                threading.Thread(
                    target=handle_client, args=(conn,), daemon=True
                ).start()
        except KeyboardInterrupt:
            # Graceful shutdown on Ctrl+C
            logger.info("Shutting down...")
            pass


if __name__ == "__main__":
    main()
