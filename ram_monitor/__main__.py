import argparse
import sys

from . import APP_NAME, __version__


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ram-monitor",
                                 description=f"{APP_NAME}: memory use grouped by app, like Windows Task Manager.")
    ap.add_argument("--list", action="store_true", help="print the grouped list in the terminal and exit")
    ap.add_argument("--json", action="store_true", help="print the grouped list as JSON and exit")
    ap.add_argument("--flat", action="store_true", help="with --list or --json: one row per process")
    ap.add_argument("--top", type=int, default=15, help="with --list: rows per section (default 15)")
    ap.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    args = ap.parse_args(argv)
    if args.list or args.json:
        from . import cli
        return cli.run(as_json=args.json, top=args.top, flat=args.flat)
    from . import gui
    return gui.main()


if __name__ == "__main__":
    sys.exit(main())
