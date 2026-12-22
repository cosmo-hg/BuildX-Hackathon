"""SiteProof: website questions, answered with checkable numbers."""

import argparse
import json
import logging
import os
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(prog="siteproof", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the web demo")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8080)
    commands.add_parser("mcp", help="run as a tool server for Claude Code, Codex and other agents")
    make = commands.add_parser("build", help="create the sample shop")
    make.add_argument("database", type=Path)
    query = commands.add_parser("query", help="check one SQL query and run it sealed")
    query.add_argument("sql")
    worker = commands.add_parser("worker", help="run the sealed worker (inside its own container)")
    worker.add_argument("--socket", type=Path, required=True)
    args = parser.parse_args()
    database = Path(os.getenv("SITEPROOF_DB", "data/shop.duckdb"))

    logging.basicConfig(level=logging.WARNING)
    if args.command == "serve":
        import uvicorn

        from siteproof.web import create_app

        logging.getLogger("siteproof").setLevel(logging.INFO)
        uvicorn.run(create_app(), host=args.host, port=args.port)
    elif args.command == "mcp":
        from siteproof.agent import server

        server().run()
    elif args.command == "build":
        from siteproof.data import build

        args.database.parent.mkdir(parents=True, exist_ok=True)
        build(args.database, keep_raw=False)
    elif args.command == "query":
        from siteproof.sandbox import find_runner

        runner = find_runner(database)
        if runner is None:
            raise SystemExit("There is no verified wall here, so nothing was run.")
        result = runner.run(args.sql)
        print(json.dumps(result))
        raise SystemExit(1 if "error" in result else 0)
    else:
        from siteproof.worker_server import serve as serve_worker

        serve_worker(args.socket, database.resolve())


if __name__ == "__main__":
    main()
