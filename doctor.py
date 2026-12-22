"""Check local MCP registration. Contact a configured server only with --online."""

import argparse
from installer import (
    PROFILE,
    RECORD,
    cli,
    codex,
    entrypoint,
    is_client_command,
    matches,
    probe,
    read,
    registration,
    require,
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--codex")
    parser.add_argument("--online", action="store_true")
    args = parser.parse_args()
    exe = codex(args.codex)
    print(cli(exe, "--version").decode().strip())
    row = registration(exe)
    require(row and RECORD.exists() and row["enabled"], "No enabled local installation")
    cmd = read(RECORD)
    require(
        is_client_command(cmd) and matches(row, cmd),
        "MCP registration differs from this environment",
    )
    probe(cmd)
    if args.online:
        from transport import post

        require(PROFILE.exists(), "Configure the server address first")
        require(
            post(read(PROFILE), {"op": "ping"}) == {"gptalk": 1}, "Incompatible server"
        )
        print("Server reachable")


if __name__ == "__main__":
    entrypoint(main)
