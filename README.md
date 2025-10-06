# git-credential-proxy

**Forward your local Git HTTPS credentials to a remote machine over SSH -- without storing any secrets remotely.**

`git-credential-proxy` is a Python daemon that acts as a proxy for Git's [credential helper system](https://git-scm.com/docs/git-credential).
It listens on a local socket and forwards credential requests (get, store, erase) to the appropriate `git credential` subcommands, allowing for secure and flexible credential management.

## Example: Forward locally stored credentials to a remote machine

The intention behind this proxy is to forward remote Git credential requests to a local Git credential helper.

### 1. Start the proxy locally

```sh
python3 git-credential-proxy.py
```

### 2. Forward the socket to the remote machine

On the command line:

```sh
ssh -R /home/yourremoteuser/.git-credential-cache/socket:/home/yourlocaluser/.git-credential-cache/socket my-remote
```


Or permanently in ~/.ssh/config:

```
Host my-remote
    ...

    # Forward the local `.git-credential-cache/socket` unix socket to the remote machine.
    # NB: Use absolute paths here!
    RemoteForward /home/yourremoteuser/.git-credential-cache/socket /home/yourlocaluser/.git-credential-cache/socket
```


### 3. Configure Git on the remote

On the remote machine, configure Git to use the `cache` credential helper:

```bash
git config --global credential.helper 'cache'
```

### 4. Enjoy

Now when you run:

```sh
git clone https://github.com/youruser/private-repo.git
```

the remote Git will request credentials through `/home/yourremoteuser/.git-credential-cache/socket`, which is securely forwarded to your local machine.
`git-credential-proxy` runs `git credential get` locally (e.g. querying libsecret) and returns the result -- without storing any tokens on the remote.

```
remote git -> .git-credential-cache/socket -> SSH tunnel -> `git-credential-proxy` -> `git credential get`
```

This gives you agent-like behavior for Git HTTPS tokens, similar to ssh-agent forwarding — but for HTTPS instead of SSH keys.

## Related work:

- <https://github.com/sam-mfb/git-credential-forwarder>: Similar in spirit but requires to run an additional script on the remote machine.

## License

[MIT License](LICENSE)