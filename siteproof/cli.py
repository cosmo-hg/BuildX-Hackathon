"""Command line: serve the demo, or connect an agent."""

import argparse
import logging


def main() -> None:
    parser = argparse.ArgumentParser(prog="siteproof", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the web demo")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8080)
    commands.add_parser("mcp", help="run as a tool server for Claude Code, Codex and other agents")
    args = parser.parse_args()
    if args.command == "serve":
        import uvicorn

        from siteproof.web import create_app

        logging.basicConfig(level=logging.INFO)
        uvicorn.run(create_app(), host=args.host, port=args.port)
    else:
        from siteproof.agent import server

        server().run()


if __name__ == "__main__":
    main()
