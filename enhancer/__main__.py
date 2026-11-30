import argparse
import json
import logging
import sys

from . import pipeline, service


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(prog="enhancer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="listen to Immich and process bursts as they arrive")
    sub.add_parser("once", help="process every ready burst once, then exit")
    sub.add_parser("status", help="show processed bursts")
    p = sub.add_parser("enhance", help="merge + develop local DNG frames")
    p.add_argument("frames", nargs="+")
    p.add_argument("--out", default=".")
    p.add_argument("--name", default="burst")
    args = ap.parse_args(argv)

    cfg = service.Config.from_env()
    if args.cmd == "serve":
        service.serve(cfg)
    elif args.cmd == "once":
        if not cfg.api_key:
            logging.info("waiting for IMMICH_API_KEY")
            return 0
        print(json.dumps(service.Service(cfg).run_once(), indent=2))
    elif args.cmd == "status":
        for row in service.State(cfg.data_dir / "state.sqlite").rows():
            print(*row, sep="\t")
    elif args.cmd == "enhance":
        jpg, dng, report = pipeline.enhance(args.frames, args.out, args.name)
        print(json.dumps({"jpeg": str(jpg), "dng": str(dng), **{k: v for k, v in report.items() if k != "sharpness"}},
                         indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
