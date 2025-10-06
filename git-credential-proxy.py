#!/usr/bin/env python3
import os
import shlex
import socket
import subprocess
from textwrap import indent
import threading

SOCKET_PATH = os.path.expanduser("~/.git-credential-cache/socket")

def skip_prefix(s, prefix):
    if s.startswith(prefix):
        return s[len(prefix):]
    raise ValueError(f"String does not start with prefix: {prefix}")

def parse_lines(lines):
    return dict(line.strip().split("=", maxsplit=1) for line in lines)

def handle_client(conn: socket.socket):
    try:
        # Read action line ("action=get|store")
        f = conn.makefile("r")
        action_line = f.readline().strip()

        action = skip_prefix(action_line, "action=")

        if action == "get":
            git_credential_action = "fill"
        elif action == "store":
            git_credential_action = "approve"
        elif action == "erase":
            git_credential_action = "reject"
        else:
            print(f"Unsupported action: {action}")
            conn.close()
            return

        # Read query lines until empty line
        query_lines = []
        for line in f:
            if line.strip() == "":
                break
            query_lines.append(line)

        # Call `git credential fill|approve` locally
        args = ["git", "credential", git_credential_action]
        cmd = shlex.join(args)
        print(f"Running command: `{cmd}`")
        proc = subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            # Do not redirect stderr
            stderr=None,
            text=True,
        )
        request = "".join(query_lines) + "\n"
        print(indent(request, "> "))
        stdout, _ = proc.communicate(request)

        # Show result of the command
        prefix = " ".join(args) + "> "
        print(indent(stdout, prefix))

        if proc.returncode != 0:
            print(f"Command failed with exit code {proc.returncode}")
            conn.sendall(b"\n")
            return

        if action == "get":
            # Parse the result
            response = parse_lines(stdout.splitlines())

            # If no username and password, it means no credentials found
            if (not response.get("username", "")) and (not response.get("password", "")):
                print("No credentials found", response)
                conn.sendall(b"\n")
                return

            # Send response back
            conn.sendall(stdout.encode())
            if not stdout.endswith("\n\n"):
                conn.sendall(b"\n")
        else:
            # For store and erase, just send an empty response
            conn.sendall(b"\n")
    finally:
        conn.close()


def main():
    # Ensure socket directory exists
    os.makedirs(os.path.dirname(SOCKET_PATH), exist_ok=True)
    if os.path.exists(SOCKET_PATH):
        os.remove(SOCKET_PATH)

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(SOCKET_PATH)
        os.chmod(SOCKET_PATH, 0o600)  # restrict access
        server.listen()

        print(f"Listening on {SOCKET_PATH}")
        while True:
            conn, _ = server.accept()
            threading.Thread(target=handle_client, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    main()
