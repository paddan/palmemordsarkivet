"""Entrypoint för operationen neo4j-restore."""

from _bootstrap import run

if __name__ == "__main__":
    raise SystemExit(run("neo4j-restore"))
